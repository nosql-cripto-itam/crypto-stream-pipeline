"""Pruebas de ``spark_jobs/analytics_extra.py`` (x1..x6) sobre datos sintéticos pequeños.

Como ``test_etl.py``, corre solo dentro del contenedor Spark y también como script
(la imagen no trae pytest):

    docker compose -f compose.spark.yaml run --rm spark \
        /opt/spark/bin/spark-submit tests/spark/test_analytics_extra.py

En el host, la marca ``spark`` lo deselecciona en la suite por omisión y, si pyspark
no está instalado, se omite en la recolección.
"""

from __future__ import annotations

import math
import os
import random
import statistics
import sys
from decimal import Decimal

try:
    import pytest

    pytestmark = pytest.mark.spark
    pytest.importorskip("pyspark")
except ImportError:  # dentro del contenedor Spark no hay pytest
    pytest = None

sys.path.insert(
    0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "spark_jobs")
)

from pyspark.sql import functions as F
from pyspark.sql.types import (
    DecimalType,
    DoubleType,
    LongType,
    StringType,
    StructField,
    StructType,
)

from analytics import q2_correlation
from analytics_extra import (
    bucket_returns,
    drawdown,
    x1_normalized,
    x2_rolling_corr,
    x3_rolling_vol,
    x4_corr_by_freq,
    x6_drawdown,
)
from common import PRODUCTS, build_spark
from etl import build_gold

DEC = DecimalType(38, 18)
T0 = 1_797_000_000  # múltiplo de 10 s; las marcas se arman desde enteros, nunca desde datetime
GOLD_SCHEMA = StructType(
    [
        StructField("product_id", StringType()),
        StructField("t", LongType()),
        StructField("close", DEC),
        StructField("n_ticks", LongType()),
        StructField("log_return", DoubleType()),
    ]
)
SILVER_SCHEMA = StructType(
    [
        StructField("product_id", StringType()),
        StructField("event_time_us", LongType()),
        StructField("trade_id", LongType()),
        StructField("price", DEC),
        StructField("rel_spread_bps", DoubleType()),
        StructField("last_size", DEC),
    ]
)


def _spark():
    return build_spark("test-analytics-extra")


def _gold(spark, rows):
    """rows: (product_id, i, close|None, log_return|None); la barra i empieza en T0 + 10 i."""
    data = [
        (
            p,
            T0 + 10 * i,
            None if c is None else Decimal(str(c)),
            None if c is None else 1,
            r,
        )
        for p, i, c, r in rows
    ]
    df = spark.createDataFrame(data, GOLD_SCHEMA)
    return df.withColumn("bar_start", F.timestamp_seconds("t"))


def _by_i(df, *cols):
    out = {}
    for r in df.withColumn("_t", F.unix_seconds("bar_start")).collect():
        out[(r["_t"] - T0) // 10] = tuple(r[c] for c in cols)
    return out


def test_x3_time_window_with_empty_and_missing_bars():
    spark = _spark()
    # BTC: barra 3 vacía (retornos 3 y 4 nulos) y barra 8 AUSENTE de la rejilla: una
    # ventana por filas se estiraría hacia atrás; una por tiempo no.
    btc = {i: 0.001 * ((i * 7) % 5 - 2) + 0.0003 * i for i in range(12)}
    btc[0] = None
    btc[3] = btc[4] = None
    rows = [("BTC-USD", i, 100 + i, r) for i, r in btc.items() if i != 8]
    rows = [(p, i, None if i == 3 else c, r) for p, i, c, r in rows]
    # ETH: todos los retornos presentes, para fijar el ancho exacto de la ventana.
    rows += [("ETH-USD", i, 50 + i, 0.002 * (i % 3) - 0.001) for i in range(10)]
    roll, min_obs = 4, 3
    res = x3_rolling_vol(_gold(spark, rows), roll_bars=roll, min_obs=min_obs)

    btc_got = _by_i(res.filter(F.col("product_id") == "BTC-USD"), "n_obs", "std_10s", "rv_window")
    present = {i: r for i, r in btc.items() if i != 8}
    assert set(btc_got) == set(present)
    for i, (n, std, rv) in btc_got.items():
        window = [present[k] for k in range(i - roll + 1, i + 1) if present.get(k) is not None]
        assert n == len(window), (i, n, window)
        if n < min_obs:
            assert std is None and rv is None, (i, n)  # nulo, no cero
        else:
            assert math.isclose(std, statistics.stdev(window), rel_tol=1e-9)
            assert math.isclose(rv, math.sqrt(sum(x * x for x in window)), rel_tol=1e-9)
    # Barra 9: ventana [6, 9] con la 8 ausente: 3 retornos (6, 7, 9), no 4.
    assert btc_got[9][0] == 3
    # Barra 5: ventana [2, 5] con 3 y 4 nulos: 2 retornos, bajo el mínimo.
    assert btc_got[5][0] == 2 and btc_got[5][1] is None

    eth_got = _by_i(res.filter(F.col("product_id") == "ETH-USD"), "n_obs")
    assert max(v[0] for v in eth_got.values()) == roll
    assert [eth_got[i][0] for i in range(10)] == [1, 2, 3, 4, 4, 4, 4, 4, 4, 4]


def test_x2_rolling_corr_min_obs_and_pairing():
    spark = _spark()
    rng = random.Random(11)
    # rb no es lineal en ra y lleva ruido: la correlación cambia de ventana a ventana,
    # así que una ventana corrida o una máscara equivocada sí cambian el resultado.
    ra = {i: rng.gauss(0, 0.001) for i in range(1, 12)}
    rb = {i: 300.0 * v * v + 0.5 * v + rng.gauss(0, 0.0005) for i, v in ra.items()}
    rb[6] = None  # ETH sin retorno en 6: esa barra no cuenta para el par
    del rb[11]  # la rejilla de ETH termina en 10
    del ra[3]  # la barra 3 falta en la rejilla de BTC, no en la de ETH
    rows = [("BTC-USD", 0, 100, None), ("ETH-USD", 0, 50, None)]
    rows += [("BTC-USD", i, 100, r) for i, r in ra.items()]
    rows += [("ETH-USD", i, 50, r) for i, r in rb.items()]
    roll, min_obs = 5, 4
    res = x2_rolling_corr(
        _gold(spark, rows), roll_bars=roll, min_obs=min_obs, products=["BTC-USD", "ETH-USD"]
    )
    got = _by_i(res, "product_a", "product_b", "n_obs", "corr")
    # Unión de rejillas: la 3 (solo ETH) y la 11 (solo BTC) también tienen fila.
    assert set(got) == set(range(12))
    checked = 0
    for i, (a, b, n, c) in got.items():
        assert (a, b) == ("BTC-USD", "ETH-USD")
        ks = [
            k for k in range(i - roll + 1, i + 1) if ra.get(k) is not None and rb.get(k) is not None
        ]
        assert n == len(ks), (i, n, ks)
        if n < min_obs:
            assert c is None, (i, n, c)
        else:
            expected = statistics.correlation([ra[k] for k in ks], [rb[k] for k in ks])
            assert math.isclose(c, expected, rel_tol=1e-9, abs_tol=1e-12), (i, c, expected)
            checked += 1
    assert checked >= 3
    # Barra 11: solo BTC; la ventana [7, 11] cuenta 7..10 de ambos (4 barras).
    assert got[11][2] == 4 and got[11][3] is not None


def test_x1_index_100_on_first_non_null_close():
    spark = _spark()
    rows = [
        ("BTC-USD", 0, None, None),
        ("BTC-USD", 1, 50, None),
        ("BTC-USD", 2, 55, 0.0953),
        ("BTC-USD", 3, None, None),
        ("BTC-USD", 4, 45, None),
        ("ETH-USD", 0, 20, None),
        ("ETH-USD", 1, 25, 0.22),
    ]
    res = x1_normalized(_gold(spark, rows))
    btc = _by_i(res.filter(F.col("product_id") == "BTC-USD"), "close", "index_100", "base_close")
    base_t = {
        r["product_id"]: r["b"]
        for r in res.select("product_id", F.unix_seconds("base_bar_start").alias("b")).collect()
    }
    assert base_t == {"BTC-USD": T0 + 10, "ETH-USD": T0}
    assert btc[1][1] == 100.0 and btc[1][2] == Decimal(50)
    assert math.isclose(btc[2][1], 110.0, rel_tol=1e-12)
    assert math.isclose(btc[4][1], 90.0, rel_tol=1e-12)
    assert btc[0][1] is None and btc[3][1] is None  # sin close, sin índice
    eth = _by_i(res.filter(F.col("product_id") == "ETH-USD"), "index_100")
    assert eth[0][0] == 100.0 and math.isclose(eth[1][0], 125.0, rel_tol=1e-12)


def test_x6_known_drawdown():
    closes = [100, 110, 105, 120, None, 90, 95, 130]
    series = [(i, Decimal(c)) for i, c in enumerate(closes) if c is not None]
    peak_bar, peak, trough_bar, trough, pct = drawdown(series)
    assert (peak_bar, peak, trough_bar, trough) == (3, Decimal(120), 5, Decimal(90))
    assert math.isclose(pct, -25.0, rel_tol=1e-12)
    # Serie que solo sube: sin caída, pico = valle = primera barra.
    assert drawdown([(0, Decimal(1)), (1, Decimal(2))]) == (0, Decimal(1), 0, Decimal(1), 0.0)

    spark = _spark()
    gold = _gold(spark, [("SOL-USD", i, c, None) for i, c in enumerate(closes)])
    starts = {(r["t"] - T0) // 10: r["bar_start"] for r in gold.collect()}
    [row] = x6_drawdown(gold)
    assert row[0] == "SOL-USD" and row[1] == 7  # la barra vacía no cuenta
    assert row[2] == starts[3] and row[3] == Decimal(120)
    assert row[4] == starts[5] and row[5] == Decimal(90)
    assert math.isclose(row[6], -25.0, rel_tol=1e-12) and row[6] <= 0


def _silver(spark):
    rng = random.Random(7)
    rows, trade = [], 0
    for p in PRODUCTS:
        price = 100.0 * (1 + PRODUCTS.index(p))
        for bar in range(80):
            if bar not in (0, 79) and rng.random() < 0.15:
                continue  # barra vacía: su retorno y el siguiente quedan nulos
            base_us = (T0 + 10 * bar) * 1_000_000
            for _ in range(rng.randint(1, 4)):
                trade += 1
                price *= 1 + rng.gauss(0, 0.001)
                us = base_us + rng.randint(0, 9_999_999)
                rows.append((p, us, trade, Decimal(f"{price:.6f}"), 1.0, Decimal("0.1")))
            # Empate de event_time_us: el trade_id mayor (precio distinto) debe ser el cierre.
            if bar % 9 == 0:
                last_us = max(r[1] for r in rows if r[0] == p and r[1] >= base_us)
                trade += 1
                rows.append(
                    (p, last_us, trade, Decimal(f"{price * 1.002:.6f}"), 1.0, Decimal("0.1"))
                )
    return spark.createDataFrame(rows, SILVER_SCHEMA)


def test_close_tie_break_on_same_event_time():
    # Mismo event_time_us en dos ticks: gana el trade_id mayor aunque se inserte
    # primero; un trade_id aún mayor pero ANTERIOR en el tiempo no gana.
    spark = _spark()
    us = (T0 + 5) * 1_000_000
    rows = [
        ("BTC-USD", us, 20, Decimal("101"), 1.0, Decimal("0.1")),
        ("BTC-USD", us, 10, Decimal("99"), 1.0, Decimal("0.1")),
        ("BTC-USD", us - 1, 30, Decimal("500"), 1.0, Decimal("0.1")),
        ("BTC-USD", (T0 + 12) * 1_000_000, 40, Decimal("102"), 1.0, Decimal("0.1")),
    ]
    silver = spark.createDataFrame(rows, SILVER_SCHEMA)
    got = {
        (r["bucket_us"] // 1_000_000 - T0) // 10: r["close"]
        for r in bucket_returns(silver, 10).collect()
    }
    assert got == {0: Decimal("101"), 1: Decimal("102")}, got
    gold = _by_i(build_gold(spark, silver), "close")
    assert gold[0][0] == Decimal("101") and gold[1][0] == Decimal("102"), gold


def test_x4_at_10s_matches_q2_on_same_gold():
    spark = _spark()
    silver = _silver(spark).cache()
    corr_rows, n_rows, _ = q2_correlation(build_gold(spark, silver))
    x4 = x4_corr_by_freq(silver, freqs=[10])
    assert len(x4) == len(PRODUCTS) * (len(PRODUCTS) - 1) // 2
    for f, a, b, n, c in x4:
        i, j = PRODUCTS.index(a), PRODUCTS.index(b)
        assert f == 10 and i < j
        assert n == n_rows[i][j + 1], (a, b, n, n_rows[i][j + 1])
        q = corr_rows[i][j + 1]
        assert n > 2 and q is not None and c is not None, (a, b, n, q, c)
        # Tolerancia y no igualdad: Corr suma en un orden que depende del plan.
        assert math.isclose(c, q, rel_tol=1e-9, abs_tol=1e-12), (a, b, c, q)
    # Las otras frecuencias: siempre los 10 pares y n_obs presente.
    other = x4_corr_by_freq(silver, freqs=[30, 60])
    assert len(other) == 20 and all(isinstance(r[3], int) for r in other)


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
            print(f"OK {name}")
