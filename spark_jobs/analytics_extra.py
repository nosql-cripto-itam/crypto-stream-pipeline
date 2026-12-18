"""Análisis adicionales sobre gold (barras de 10 s) y silver (ticks): salidas x1..x6.

Mismas convenciones que ``analytics.py``: cada salida es ``<out>/xN_*.csv`` escrita
con ``csv`` de la biblioteca estándar (la imagen Spark no trae pandas) y un
``analytics_extra_meta.json`` con los parámetros usados.

  x1 precios normalizados a índice 100 sobre el primer cierre no nulo de cada activo.
  x2 correlación móvil por pares de retornos log de 10 s.
  x3 volatilidad móvil por activo (desviación estándar y volatilidad realizada).
  x4 correlación por pares a 10, 30 y 60 s, construida desde silver.
  x5 actividad (mensajes ticker por barra, NO volumen) frente a |retorno|.
  x6 caída máxima (max drawdown) sobre los cierres no nulos.

Ventanas móviles (x2, x3): por TIEMPO, no por filas. Para cada barra de la rejilla
la ventana cubre las ``ROLL_BARS`` barras que terminan en ella (``rangeBetween``
sobre los segundos unix de ``bar_start``), así una barra vacía o ausente nunca
alarga la ventana hacia atrás. Bajo ``ROLL_MIN_OBS`` observaciones el estadístico
queda nulo (no cero) y ``n_obs`` siempre se reporta. Nunca hay forward fill: un
retorno nulo (barra vacía o anterior vacía) simplemente no cuenta.

Los precios viajan en decimal(38,18) hasta el cálculo de retornos o de razones;
solo retornos, índices, razones y estadísticos van en double (la división
decimal/decimal de Spark recorta la escala, ver ``rel_spread_bps`` en ``etl.py``).
``volume_24h`` es una métrica móvil del proveedor y no se usa ni se suma aquí.

Uso (solo dentro del contenedor Spark; ``--out`` es obligatorio y nunca ``results/``,
que guarda la corrida histórica intacta)::

    # corrida original (23 nov)
    spark-submit spark_jobs/analytics_extra.py --lake data/lake \
        --out runs/collect-20261123T184518Z/extra
    # corrida nueva (la invoca scripts/process_run.sh)
    spark-submit spark_jobs/analytics_extra.py --lake data/runs/<id>/lake \
        --out runs/<id>/results

Las marcas de tiempo salen en UTC sin desfase: ``collect()`` entrega datetimes
ingenuos en la zona local del proceso Python (``spark.sql.session.timeZone`` no lo
controla), por eso ``main()`` fija ``TZ=UTC`` antes de arrancar Spark.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from functools import reduce

from pyspark.sql import Window
from pyspark.sql import functions as F

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from common import BAR_SECONDS, PRODUCTS, build_spark, df_to_csv, guard_outputs, write_rows_csv

# 30 barras de 10 s = 5 min; con 20 retornos como mínimo una barra vacía ocasional
# no anula la ventana, pero un hueco largo sí.
ROLL_BARS = 30
ROLL_MIN_OBS = 20
FREQS = [10, 30, 60]
# Mismo umbral que Q2 (``analytics.q2_correlation``) para que x4 a 10 s la reproduzca.
CORR_MIN_N = 3


def pairs(products=None):
    """Pares (a, b) con a antes que b en el orden de ``PRODUCTS``."""
    ps = list(products or PRODUCTS)
    return [(a, b) for i, a in enumerate(ps) for b in ps[i + 1 :]]


def _time_window(partition, roll_bars=ROLL_BARS, bar_seconds=BAR_SECONDS):
    # Ventana [t - (roll_bars-1)*bar_seconds, t]: exactamente roll_bars barras de la
    # rejilla terminando en t. rangeBetween exige un orderBy numérico único.
    return (
        Window.partitionBy(*partition)
        .orderBy("t")
        .rangeBetween(-(roll_bars - 1) * bar_seconds, Window.currentRow)
    )


def _finite(c):
    """NaN a nulo: un CSV con ``nan`` no distingue «sin dato» de un cálculo inválido."""
    return F.when(~F.isnan(c), c)


def _gated(stat, n, min_obs):
    return F.when(n >= min_obs, _finite(stat))


# ---------------------------------------------------------------- x1


def x1_normalized(gold):
    """Índice 100 por activo sobre su primer cierre no nulo.

    La base es propia de cada activo (``base_bar_start`` la deja explícita): en la
    rejilla de gold la primera barra siempre tiene ticks, así que en la práctica es
    la primera barra de cada producto. Las barras vacías conservan close e índice nulos.
    """
    closes = gold.filter(F.col("close").isNotNull())
    base = closes.groupBy("product_id").agg(
        F.min("bar_start").alias("base_bar_start"),
        F.min_by("close", F.col("bar_start")).alias("base_close"),
    )
    return (
        gold.join(base, "product_id", "inner")
        .withColumn(
            "index_100",
            F.when(
                F.col("close").isNotNull(),
                F.col("close").cast("double") / F.col("base_close").cast("double") * 100.0,
            ),
        )
        .select("product_id", "bar_start", "close", "index_100", "base_bar_start", "base_close")
        .orderBy("product_id", "bar_start")
    )


# ---------------------------------------------------------------- x2


def x2_rolling_corr(gold, roll_bars=ROLL_BARS, min_obs=ROLL_MIN_OBS, products=None):
    """Correlación móvil por pares; una fila por barra de la UNIÓN de ambas rejillas.

    La unión (full outer join) cubre la rejilla completa de gold de cada par, como
    x3 por activo; una barra que solo está en una rejilla tiene el otro retorno
    nulo y no suma. Solo cuentan las barras donde AMBOS activos tienen retorno
    (como en Q2, sin forward fill); ``n_obs`` es ese número dentro de la ventana.
    """
    g = gold.select("product_id", "bar_start", "log_return")
    frames = []
    for i, (a, b) in enumerate(pairs(products)):
        ga = g.filter(F.col("product_id") == a).select("bar_start", F.col("log_return").alias("ra"))
        gb = g.filter(F.col("product_id") == b).select("bar_start", F.col("log_return").alias("rb"))
        # El join por nombre de columna en un full outer funde bar_start de ambos lados.
        frames.append(
            ga.join(gb, "bar_start", "full")
            .withColumn("t", F.unix_seconds("bar_start"))
            .select(
                F.lit(i).alias("pair_idx"),
                F.lit(a).alias("product_a"),
                F.lit(b).alias("product_b"),
                "bar_start",
                "t",
                "ra",
                "rb",
            )
        )
    if not frames:
        raise SystemExit("x2 necesita al menos dos productos")
    stacked = reduce(lambda x, y: x.unionByName(y), frames)

    both = F.col("ra").isNotNull() & F.col("rb").isNotNull()
    # Se enmascaran ambos lados a la vez para no depender de cómo Corr trata una
    # fila con un solo lado nulo.
    xa, xb = F.when(both, F.col("ra")), F.when(both, F.col("rb"))
    w = _time_window(["pair_idx"], roll_bars)
    n = F.count(xa).over(w)
    return (
        stacked.withColumn("n_obs", n)
        .withColumn("corr", _gated(F.corr(xa, xb).over(w), F.col("n_obs"), min_obs))
        .orderBy("pair_idx", "bar_start")
        .select("product_a", "product_b", "bar_start", "n_obs", "corr")
    )


# ---------------------------------------------------------------- x3


def x3_rolling_vol(gold, roll_bars=ROLL_BARS, min_obs=ROLL_MIN_OBS):
    """Volatilidad móvil por activo: ``std_10s`` (muestral) y ``rv_window`` = sqrt(sum r^2)."""
    g = gold.select("product_id", "bar_start", F.unix_seconds("bar_start").alias("t"), "log_return")
    w = _time_window(["product_id"], roll_bars)
    r = F.col("log_return")
    return (
        g.withColumn("n_obs", F.count(r).over(w))
        .withColumn("std_10s", _gated(F.stddev_samp(r).over(w), F.col("n_obs"), min_obs))
        .withColumn("rv_window", _gated(F.sqrt(F.sum(r * r).over(w)), F.col("n_obs"), min_obs))
        .select("product_id", "bar_start", "n_obs", "std_10s", "rv_window")
        .orderBy("product_id", "bar_start")
    )


# ---------------------------------------------------------------- x4


def bucket_returns(silver, seconds):
    """Retornos log de cierres por cubeta de ``seconds`` segundos, construidos desde silver.

    Replica ``etl.build_gold`` con otra cubeta: el cierre es el último precio por
    ``(event_time_us, trade_id)`` (el trade_id desempata eventos con el mismo
    instante), la rejilla va de la primera a la última cubeta con ticks de cada
    producto y el retorno es nulo si la cubeta o la anterior están vacías.
    """
    bucket_us = seconds * 1_000_000
    ticks = silver.withColumn("bucket_us", F.floor(F.col("event_time_us") / bucket_us) * bucket_us)
    closes = ticks.groupBy("product_id", "bucket_us").agg(
        F.max_by("price", F.struct("event_time_us", "trade_id")).alias("close")
    )
    bounds = closes.groupBy("product_id").agg(
        F.min("bucket_us").alias("lo"), F.max("bucket_us").alias("hi")
    )
    grid = bounds.select(
        "product_id",
        F.explode(F.sequence("lo", "hi", F.lit(bucket_us).cast("long"))).alias("bucket_us"),
    )
    g = grid.join(closes, ["product_id", "bucket_us"], "left")
    w = Window.partitionBy("product_id").orderBy("bucket_us")
    prev_close = F.lag("close").over(w)
    return g.withColumn(
        "log_return", F.log(F.col("close").cast("double") / prev_close.cast("double"))
    ).select("product_id", "bucket_us", "close", "log_return")


def x4_corr_by_freq(silver, freqs=FREQS, products=None):
    """Correlación por pares a varias frecuencias; filas (freq_s, a, b, n_obs, corr).

    A 10 s debe reproducir Q2 (``q2_correlation.csv``): mismas cubetas, mismo cierre
    (``max_by`` con desempate por trade_id, igual que gold), misma rejilla, mismo
    retorno nulo ante cubetas vacías, mismo emparejamiento (solo barras donde ambos
    tienen retorno) y mismo umbral ``n > 2``. Puede diferir en los últimos dígitos
    porque la agregación Corr suma en un orden que depende del plan y de las
    particiones (Q2 ya muestra 0.6822153333321888 frente a 0.682215333332189 para el
    mismo par). Diferencias mayores indicarían que silver cambió entre corridas
    o que el desempate de eventos con el mismo ``event_time_us`` no coincide.
    """
    ps = list(products or PRODUCTS)
    s = silver.select("product_id", "event_time_us", "trade_id", "price")
    rows = []
    for f in freqs:
        r = bucket_returns(s, f).filter(F.col("log_return").isNotNull()).cache()
        frames = []
        for a, b in pairs(ps):
            ra = r.filter(F.col("product_id") == a).select(
                "bucket_us", F.col("log_return").alias("ra")
            )
            rb = r.filter(F.col("product_id") == b).select(
                "bucket_us", F.col("log_return").alias("rb")
            )
            frames.append(
                ra.join(rb, "bucket_us", "inner").select(
                    F.lit(a).alias("product_a"), F.lit(b).alias("product_b"), "ra", "rb"
                )
            )
        got = {
            (row["product_a"], row["product_b"]): (row["n_obs"], row["corr"])
            for row in reduce(lambda x, y: x.unionByName(y), frames)
            .groupBy("product_a", "product_b")
            .agg(F.count("*").alias("n_obs"), _finite(F.corr("ra", "rb")).alias("corr"))
            .collect()
        }
        for a, b in pairs(ps):
            # Un par sin barras comunes no aparece en el groupBy: n_obs = 0, corr nula.
            n, c = got.get((a, b), (0, None))
            rows.append((f, a, b, n, c if n >= CORR_MIN_N else None))
        r.unpersist()
    return rows


# ---------------------------------------------------------------- x5


def x5_activity_vs_vol(gold, min_obs=ROLL_MIN_OBS):
    """Actividad = mensajes ticker por barra (``n_ticks``), NO volumen.

    Todo se calcula sobre las mismas barras: las que tienen retorno (la barra y la
    anterior con ticks), donde ``n_ticks`` nunca es nulo. Las barras vacías no se
    cuentan como cero. Por eso ``mean_ticks_per_bar`` (nombre fijado en el contrato)
    es el promedio por barra CON RETORNO, no por barra con ticks: excluye la primera
    barra tras cada hueco y sale algo mayor que el promedio sobre todas las barras
    con ticks. ``corr_ticks_absret`` es nula bajo ``min_obs`` barras.
    """
    r = gold.filter(F.col("log_return").isNotNull())
    return (
        r.groupBy("product_id")
        .agg(
            F.count("*").alias("n_bars_with_return"),
            F.avg("n_ticks").alias("mean_ticks_per_bar"),
            F.stddev_samp("log_return").alias("std_10s"),
            F.corr(F.col("n_ticks").cast("double"), F.abs("log_return")).alias("_c"),
            F.count("n_ticks").alias("n_obs"),
        )
        .withColumn("corr_ticks_absret", _gated(F.col("_c"), F.col("n_obs"), min_obs))
        .select(
            "product_id",
            "n_bars_with_return",
            "mean_ticks_per_bar",
            "std_10s",
            "corr_ticks_absret",
            "n_obs",
        )
        .orderBy("product_id")
    )


# ---------------------------------------------------------------- x6


def drawdown(series):
    """Caída máxima de una serie [(bar_start, close Decimal)] ya ordenada y sin nulos.

    Devuelve (peak_bar_start, peak_close, trough_bar_start, trough_close, pct) con
    pct <= 0. El valle es la primera barra con la peor caída; el pico, la última
    barra previa al valle con el máximo acumulado (de ahí empieza la caída). Sin
    caídas, pico = valle = primera barra y pct = 0.0.
    """
    best = None  # (dd, peak_bar, peak_close, trough_bar, trough_close)
    peak_bar = peak_close = None
    for bar, close in series:
        if peak_close is None or close >= peak_close:
            peak_bar, peak_close = bar, close
        dd = float(close) / float(peak_close) - 1.0
        if best is None or dd < best[0]:
            best = (dd, peak_bar, peak_close, bar, close)
    if best is None:
        return None
    return best[1], best[2], best[3], best[4], best[0] * 100.0


def x6_drawdown(gold):
    # Con barras de 10 s son a lo más unos miles de cierres por activo: se recorren
    # en el driver, como la EMA de Q5, y el desempate queda explícito en drawdown().
    rows = (
        gold.filter(F.col("close").isNotNull())
        .select("product_id", "bar_start", "close")
        .orderBy("product_id", "bar_start")
        .collect()
    )
    by_product = {}
    for r in rows:
        by_product.setdefault(r["product_id"], []).append((r["bar_start"], r["close"]))
    out = []
    for p in sorted(by_product):
        series = by_product[p]
        out.append((p, len(series), *drawdown(series)))
    return out


X6_HEADER = [
    "product_id",
    "n_bars",
    "peak_bar_start",
    "peak_close",
    "trough_bar_start",
    "trough_close",
    "max_drawdown_pct",
]


# ---------------------------------------------------------------- main


def single_run_id(silver):
    ids = [r[0] for r in silver.select("ingest_run_id").distinct().collect()]
    # Un único valor nulo tampoco sirve: el manifiesto no podría atar las salidas a una corrida.
    if len(ids) != 1 or not ids[0]:
        raise SystemExit(f"silver debe contener exactamente un ingest_run_id; hay {ids}")
    return ids[0]


def main() -> int:
    ap = argparse.ArgumentParser(description="Análisis adicionales x1-x6")
    ap.add_argument("--lake", default="data/lake")
    ap.add_argument(
        "--out",
        required=True,
        help="p. ej. runs/<id>/results o runs/collect-20261123T184518Z/extra; nunca results/",
    )
    args = ap.parse_args()
    if os.path.abspath(args.out) == os.path.abspath("results"):
        raise SystemExit(
            "results/ es la corrida histórica y no se toca: usa runs/<id>/results "
            "o runs/collect-20261123T184518Z/extra"
        )
    guard_outputs(args.lake, args.out)
    # Antes de arrancar la JVM y de cualquier collect(): los datetimes que devuelve
    # PySpark son ingenuos en la zona local del proceso; con TZ=UTC coinciden con
    # bars_10s.csv aunque el job corra fuera del contenedor.
    os.environ["TZ"] = "UTC"
    time.tzset()
    lake, out = args.lake.rstrip("/"), args.out.rstrip("/")
    os.makedirs(out, exist_ok=True)

    spark = build_spark("cb-analytics-extra")
    gold = spark.read.parquet(f"{lake}/gold/bars_10s").cache()
    silver = spark.read.parquet(f"{lake}/silver/ticks")
    run_id = single_run_id(silver)

    df_to_csv(x1_normalized(gold), f"{out}/x1_normalized.csv")
    df_to_csv(x2_rolling_corr(gold), f"{out}/x2_rolling_corr.csv")
    df_to_csv(x3_rolling_vol(gold), f"{out}/x3_rolling_vol.csv")
    write_rows_csv(
        f"{out}/x4_corr_by_freq.csv",
        ["freq_s", "product_a", "product_b", "n_obs", "corr"],
        x4_corr_by_freq(silver),
    )
    df_to_csv(x5_activity_vs_vol(gold), f"{out}/x5_activity_vs_vol.csv")
    write_rows_csv(f"{out}/x6_drawdown.csv", X6_HEADER, x6_drawdown(gold))

    window = gold.agg(F.min("bar_start").alias("min"), F.max("bar_start").alias("max")).first()
    meta = {
        "lake": lake,
        "bar_seconds": BAR_SECONDS,
        "roll_bars": ROLL_BARS,
        "roll_min_obs": ROLL_MIN_OBS,
        "freqs": FREQS,
        "gold_window": {
            k: (v.isoformat() if v is not None else None) for k, v in window.asDict().items()
        },
        "spark_version": spark.version,
        "ingest_run_id": run_id,
    }
    with open(f"{out}/analytics_extra_meta.json", "w", encoding="utf-8") as fh:
        json.dump(meta, fh, indent=2)
    print(json.dumps(meta, indent=2))
    spark.stop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
