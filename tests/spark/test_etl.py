"""Pruebas de silver (deduplicación y banderas de calidad) sobre un DataFrame de 6 filas.

La imagen Spark no trae pytest, así que el archivo también corre como script:

    docker compose -f compose.spark.yaml run --rm spark \
        /opt/spark/bin/spark-submit tests/spark/test_etl.py

En el host, ``pytest -m "not spark"`` lo deselecciona y, si pyspark no está
instalado, se omite en la recolección.
"""

from __future__ import annotations

import os
import sys

try:
    import pytest

    pytestmark = pytest.mark.spark
    pytest.importorskip("pyspark")
except ImportError:  # dentro del contenedor Spark no hay pytest
    pytest = None

sys.path.insert(
    0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "spark_jobs")
)

from common import build_spark
from etl import build_silver, to_typed

COLS = ["product_id", "trade_id", "event_time_us", "price", "best_bid", "best_ask", "last_size"]
COLS += ["low_24h", "high_24h", "received_at", "connection"]


def _frames(spark):
    rows = [
        # normal
        (
            "BTC-USD",
            "1",
            "1795451889000000",
            "100",
            "99",
            "101",
            "0.5",
            "90",
            "110",
            "2026-11-23T16:00:01Z",
            "1",
        ),
        # reenvío del mismo trade tras reconectar: debe eliminarse
        (
            "BTC-USD",
            "1",
            "1795451889000000",
            "100",
            "99",
            "101",
            "0.5",
            "90",
            "110",
            "2026-11-23T16:00:05Z",
            "2",
        ),
        # cotización cruzada: se queda en silver con bandera y sin spread
        (
            "BTC-USD",
            "2",
            "1795451890000000",
            "100",
            "102",
            "101",
            "0.5",
            "90",
            "110",
            "2026-11-23T16:00:02Z",
            "1",
        ),
        # precio fuera del rango de 24 h: bandera
        (
            "ETH-USD",
            "7",
            "1795451890000000",
            "120",
            "119",
            "121",
            "1",
            "90",
            "110",
            "2026-11-23T16:00:02Z",
            "1",
        ),
        # precio no positivo: quarantine
        (
            "ETH-USD",
            "8",
            "1795451891000000",
            "0",
            "119",
            "121",
            "1",
            "90",
            "110",
            "2026-11-23T16:00:03Z",
            "1",
        ),
        # precio ilegible: quarantine (el cast deja nulo, no se inventa valor)
        (
            "ETH-USD",
            "9",
            "1795451892000000",
            "abc",
            "119",
            "121",
            "1",
            "90",
            "110",
            "2026-11-23T16:00:04Z",
            "1",
        ),
    ]
    df = spark.createDataFrame(rows, COLS)
    for c in ["bucket_start", "sequence", "best_bid_size", "best_ask_size", "side", "open_24h"]:
        df = df.withColumn(c, df["product_id"].substr(0, 0).cast("string"))
    for c in ["volume_24h", "volume_30d", "raw_json", "ingest_run_id"]:
        df = df.withColumn(c, df["product_id"].substr(0, 0).cast("string"))
    assets = spark.createDataFrame([("BTC-USD", "Bitcoin")], ["product_id", "asset_name"])
    return df, assets


def test_silver_dedup_and_flags():
    spark = build_spark("test-etl")
    df, assets = _frames(spark)
    silver, quarantine, n_dupes = build_silver(to_typed(df), assets)
    s = {(r["product_id"], r["trade_id"]): r for r in silver.collect()}
    q = {r["trade_id"]: r["quarantine_reason"] for r in quarantine.collect()}

    assert n_dupes == 1
    assert len(s) == 3
    assert s[("BTC-USD", 1)]["connection"] == 1  # se conserva la primera recepción
    assert s[("BTC-USD", 1)]["rel_spread_bps"] == 200.0  # (101-99)/100 * 1e4
    assert s[("BTC-USD", 2)]["flag_crossed_quote"] is True
    assert s[("BTC-USD", 2)]["rel_spread_bps"] is None
    assert s[("ETH-USD", 7)]["flag_price_outside_24h"] is True
    assert s[("BTC-USD", 1)]["flag_price_outside_24h"] is False
    assert s[("ETH-USD", 7)]["asset_name"] is None  # sin referencia: nulo, no inventado
    assert q == {8: "nonpositive_price", 9: "missing_or_invalid_price"}


if __name__ == "__main__":
    test_silver_dedup_and_flags()
    print("OK test_silver_dedup_and_flags")
