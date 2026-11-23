# ruff: noqa: UP017  (datetime.UTC no existe en Python 3.10, la versión del contenedor Spark)
"""ETL por lotes: bronze → silver (+ quarantine) → gold, en Parquet bajo ``data/lake/``.

Fuentes:
  * ``--source cassandra`` (principal): tabla ``crypto.ticks_by_product_bucket``
    leída con el Spark Cassandra Connector a LOCAL_QUORUM.
  * ``--source ndjson --path ...``: exportación ``cb export`` con los mismos
    nombres de columna (decimales como texto). Respaldo si el conector falla.
  * ``--source journal --path ...``: diario crudo de la sonda/colector
    (``{"received_at","connection","raw"}``). SOLO desarrollo: escribe en
    ``data/lake_dev/`` y nunca alimenta ``results/`` ni ``docs/img/``.

Capas:
  * bronze: lo leído, tal cual (tipos de la fuente).
  * silver: tipos explícitos (decimal(38,18), timestamps UTC), sin duplicados
    por ``(product_id, trade_id)``, banderas de calidad y enriquecimiento con
    ``reference/assets.csv``.
  * quarantine: filas inutilizables con su motivo.
  * gold: barras de 10 s por producto sobre una rejilla completa; las barras
    sin ticks quedan nulas (sin forward fill).
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from datetime import datetime, timezone

from pyspark.sql import DataFrame, Window
from pyspark.sql import functions as F
from pyspark.sql.types import DecimalType, LongType, StringType, StructField, StructType

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from common import BAR_SECONDS, DEV_LAKE, SCC_VERSION, build_spark, guard_outputs

DEC = DecimalType(38, 18)
DECIMAL_COLS = [
    "price",
    "best_bid",
    "best_ask",
    "best_bid_size",
    "best_ask_size",
    "last_size",
    "open_24h",
    "volume_24h",
    "low_24h",
    "high_24h",
    "volume_30d",
]
TICKER_COLS = [
    "product_id",
    "bucket_start",
    "event_time",
    "trade_id",
    "event_time_us",
    "sequence",
    *DECIMAL_COLS,
    "side",
    "raw_json",
    "received_at",
    "connection",
    "ingest_run_id",
]


# ---------------------------------------------------------------- fuentes


def read_cassandra(spark) -> DataFrame:
    return (
        spark.read.format("org.apache.spark.sql.cassandra")
        .options(keyspace="crypto", table="ticks_by_product_bucket")
        .load()
    )


def read_ndjson(spark, path: str) -> DataFrame:
    # Todo como texto: los decimales llegan como cadenas y se castean en silver,
    # así nunca pasan por float.
    schema = StructType([StructField(c, StringType()) for c in TICKER_COLS])
    return spark.read.schema(schema).json(path)


def read_journal(spark, path: str) -> DataFrame:
    """Convierte el diario crudo al mismo esquema de la tabla (solo para desarrollo)."""
    raw_schema = StructType(
        [
            StructField(c, StringType())
            for c in ["type", "product_id", "time", "side", *DECIMAL_COLS]
        ]
        + [StructField("trade_id", LongType()), StructField("sequence", LongType())]
    )
    j = spark.read.schema(
        StructType(
            [
                StructField("received_at", StringType()),
                StructField("connection", StringType()),
                StructField("raw", StringType()),
            ]
        )
    ).json(path)
    m = j.withColumn("m", F.from_json("raw", raw_schema)).filter(F.col("m.type") == "ticker")
    ts = F.col("m.time").cast("timestamp")
    us = F.unix_micros(ts)
    return m.select(
        F.col("m.product_id").alias("product_id"),
        F.timestamp_seconds(F.floor(F.unix_seconds(ts) / 900) * 900)
        .cast("string")
        .alias("bucket_start"),
        F.col("m.time").alias("event_time"),
        F.col("m.trade_id").cast("string").alias("trade_id"),
        us.cast("string").alias("event_time_us"),
        F.col("m.sequence").cast("string").alias("sequence"),
        *[F.col(f"m.{c}").alias(c) for c in DECIMAL_COLS],
        F.col("m.side").alias("side"),
        F.col("raw").alias("raw_json"),
        F.col("received_at"),
        F.col("connection"),
        F.lit("dev-journal").alias("ingest_run_id"),
    )


# ---------------------------------------------------------------- silver


def to_typed(bronze: DataFrame) -> DataFrame:
    """Casts explícitos; un valor que no se puede convertir queda nulo y cae en quarantine."""
    cols = [
        F.col("product_id").cast("string").alias("product_id"),
        F.col("bucket_start").cast("timestamp").alias("bucket_start"),
        F.col("trade_id").cast("long").alias("trade_id"),
        F.col("event_time_us").cast("long").alias("event_time_us"),
        F.col("sequence").cast("long").alias("sequence"),
        *[F.col(c).cast(DEC).alias(c) for c in DECIMAL_COLS],
        F.col("side").cast("string").alias("side"),
        F.col("raw_json").cast("string").alias("raw_json"),
        F.col("received_at").cast("timestamp").alias("received_at"),
        F.col("connection").cast("int").alias("connection"),
        F.col("ingest_run_id").cast("string").alias("ingest_run_id"),
    ]
    df = bronze.select(*cols)
    # event_time de Cassandra solo tiene milisegundos; event_time_us conserva los microsegundos.
    return df.withColumn("event_time", F.timestamp_micros("event_time_us"))


def quarantine_reason() -> F.Column:
    return (
        F.when(F.col("product_id").isNull(), "missing_product_id")
        .when(F.col("trade_id").isNull(), "missing_trade_id")
        .when(F.col("event_time_us").isNull(), "missing_event_time")
        .when(F.col("price").isNull(), "missing_or_invalid_price")
        .when(F.col("price") <= 0, "nonpositive_price")
        .when(F.col("last_size").isNotNull() & (F.col("last_size") <= 0), "nonpositive_last_size")
    )


def build_silver(typed: DataFrame, assets: DataFrame):
    flagged = typed.withColumn("quarantine_reason", quarantine_reason())
    quarantine = flagged.filter(F.col("quarantine_reason").isNotNull())
    good = flagged.filter(F.col("quarantine_reason").isNull()).drop("quarantine_reason")

    # Se conserva la primera recepción de cada evento; las demás son reenvíos
    # (p. ej. el ticker repetido tras reconectar).
    w = Window.partitionBy("product_id", "trade_id").orderBy(
        F.col("received_at").asc_nulls_last(), F.col("connection").asc_nulls_last()
    )
    ranked = good.withColumn("_rn", F.row_number().over(w))
    deduped = ranked.filter("_rn = 1").drop("_rn")

    valid_quote = (
        F.col("best_bid").isNotNull()
        & F.col("best_ask").isNotNull()
        & (F.col("best_bid") > 0)
        & (F.col("best_ask") > 0)
        & (F.col("best_bid") <= F.col("best_ask"))
    )
    mid = (F.col("best_bid") + F.col("best_ask")) / 2
    silver = (
        deduped.withColumn(
            "flag_crossed_quote", F.coalesce(F.col("best_bid") > F.col("best_ask"), F.lit(False))
        )
        .withColumn(
            "flag_price_outside_24h",
            F.coalesce(
                (F.col("price") < F.col("low_24h")) | (F.col("price") > F.col("high_24h")),
                F.lit(False),
            ),
        )
        .withColumn(
            "flag_nonpositive_quote",
            F.coalesce(
                (F.col("best_bid") <= 0)
                | (F.col("best_ask") <= 0)
                | (F.col("best_bid_size") <= 0)
                | (F.col("best_ask_size") <= 0),
                F.lit(False),
            ),
        )
        .withColumn("valid_quote", valid_quote)
        .withColumn("mid", F.when(valid_quote, mid.cast(DEC)))
        # Razón adimensional en double: la división decimal(38,18)/decimal(38,18) de
        # Spark recorta la escala y truncaba la mediana de BTC a 0.16 bps (real 0.1583).
        # La resta ask - bid sí es decimal exacta.
        .withColumn(
            "rel_spread_bps",
            F.when(
                valid_quote,
                (F.col("best_ask") - F.col("best_bid")).cast("double")
                / mid.cast("double")
                * 10000.0,
            ),
        )
        .join(F.broadcast(assets), "product_id", "left")
    )
    n_dupes = good.count() - deduped.count()
    return silver, quarantine, n_dupes


# ---------------------------------------------------------------- gold


def build_gold(spark, silver: DataFrame) -> DataFrame:
    bar_us = BAR_SECONDS * 1_000_000
    ticks = silver.withColumn("bar_us", F.floor(F.col("event_time_us") / bar_us) * bar_us)
    order_key = F.struct("event_time_us", "trade_id")
    bars = ticks.groupBy("product_id", "bar_us").agg(
        F.min_by("price", order_key).alias("open"),
        F.max_by("price", order_key).alias("close"),
        # Máximo/mínimo de los precios que el canal ticker mostró, no del libro completo.
        F.max("price").alias("high_sampled"),
        F.min("price").alias("low_sampled"),
        F.count("*").alias("n_ticks"),
        F.min("trade_id").alias("first_trade_id"),
        F.max("trade_id").alias("last_trade_id"),
        F.avg("rel_spread_bps").alias("mean_rel_spread_bps"),
        F.sum("last_size").alias("sum_last_size_observed"),
    )

    # Rejilla completa por producto: una barra sin ticks queda presente y nula.
    bounds = bars.groupBy("product_id").agg(
        F.min("bar_us").alias("lo"), F.max("bar_us").alias("hi")
    )
    grid = bounds.select(
        "product_id", F.explode(F.sequence("lo", "hi", F.lit(bar_us).cast("long"))).alias("bar_us")
    )
    g = grid.join(bars, ["product_id", "bar_us"], "left")

    w = Window.partitionBy("product_id").orderBy("bar_us")
    # El último trade_id observado antes de esta barra (aunque haya barras vacías en medio).
    prev_last = F.last("last_trade_id", ignorenulls=True).over(
        w.rowsBetween(Window.unboundedPreceding, -1)
    )
    trades_spanned = F.col("last_trade_id") - prev_last
    prev_close = F.lag("close").over(w)
    return (
        g.withColumn("bar_start", F.timestamp_micros("bar_us"))
        .withColumn("trades_spanned", trades_spanned)
        # Fracción de operaciones que el ticker sí mostró: sum_last_size solo
        # representa ese subconjunto, por eso viaja junto a la cobertura.
        .withColumn(
            "coverage",
            F.when(F.col("trades_spanned") > 0, F.col("n_ticks") / F.col("trades_spanned")),
        )
        # Retorno logarítmico en double (única excepción permitida a decimal); nulo
        # si esta barra o la anterior de la rejilla están vacías.
        .withColumn("log_return", F.log(F.col("close").cast("double") / prev_close.cast("double")))
        .drop("bar_us")
        .select(
            "product_id",
            "bar_start",
            "open",
            "high_sampled",
            "low_sampled",
            "close",
            "n_ticks",
            "first_trade_id",
            "last_trade_id",
            "trades_spanned",
            "coverage",
            "sum_last_size_observed",
            "mean_rel_spread_bps",
            "log_return",
        )
    )


# ---------------------------------------------------------------- main


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--source", choices=["cassandra", "ndjson", "journal"], default="cassandra")
    ap.add_argument("--path", help="archivo o directorio NDJSON (fuentes ndjson/journal)")
    ap.add_argument("--lake", default="data/lake")
    ap.add_argument("--out", default="results", help="directorio de etl_summary.json")
    ap.add_argument(
        "--ingest-run-id",
        default="auto",
        help="corrida a procesar: un id, 'auto' (la de más filas) o 'all'",
    )
    args = ap.parse_args()

    if args.source == "journal":
        args.lake, args.out = DEV_LAKE, f"{DEV_LAKE}/results"
    guard_outputs(args.lake, args.out)
    if args.source != "cassandra" and not args.path:
        ap.error("--path es obligatorio con --source ndjson/journal")

    spark = build_spark(f"cb-etl-{args.source}", cassandra=args.source == "cassandra")
    if args.source == "cassandra":
        bronze = read_cassandra(spark)
    elif args.source == "ndjson":
        bronze = read_ndjson(spark, args.path)
    else:
        bronze = read_journal(spark, args.path)

    # Bronze es una sola lectura materializada de la fuente: si la tabla sigue
    # recibiendo escrituras, todos los conteos salen de la misma instantánea.
    lake = args.lake.rstrip("/")
    bronze.write.mode("overwrite").parquet(f"{lake}/bronze/ticks")
    bronze = spark.read.parquet(f"{lake}/bronze/ticks")
    bronze_total = bronze.count()

    # La tabla puede contener varias corridas (p. ej. una prueba de humo antes de la
    # captura): se analiza una sola, elegida explícitamente o la de más filas.
    runs = {
        r["ingest_run_id"]: r["n"]
        for r in bronze.groupBy("ingest_run_id").agg(F.count("*").alias("n")).collect()
    }
    run_id = args.ingest_run_id
    if run_id == "auto":
        run_id = max(runs, key=lambda k: runs[k]) if runs else None
    if run_id and run_id != "all":
        if run_id not in runs:
            raise SystemExit(f"ingest_run_id {run_id} no está en la fuente: {runs}")
        bronze = bronze.filter(F.col("ingest_run_id") == run_id)

    assets = spark.read.option("header", True).csv("reference/assets.csv")
    silver, quarantine, n_dupes = build_silver(to_typed(bronze), assets)
    silver.write.mode("overwrite").partitionBy("product_id").parquet(f"{lake}/silver/ticks")
    quarantine.write.mode("overwrite").parquet(f"{lake}/quarantine/ticks")
    silver = spark.read.parquet(f"{lake}/silver/ticks")

    gold = build_gold(spark, silver)
    gold.write.mode("overwrite").partitionBy("product_id").parquet(f"{lake}/gold/bars_10s")
    gold = spark.read.parquet(f"{lake}/gold/bars_10s")

    per_product = {
        r["product_id"]: r["n"]
        for r in silver.groupBy("product_id").agg(F.count("*").alias("n")).collect()
    }
    win = silver.agg(F.min("event_time").alias("lo"), F.max("event_time").alias("hi")).first()
    flags = silver.agg(
        *[
            F.sum(F.col(c).cast("int")).alias(c)
            for c in ["flag_crossed_quote", "flag_price_outside_24h", "flag_nonpositive_quote"]
        ]
    ).first()
    reasons = {
        r["quarantine_reason"]: r["n"]
        for r in quarantine.groupBy("quarantine_reason").agg(F.count("*").alias("n")).collect()
    }
    gb = gold.agg(
        F.count("*").alias("bars"),
        F.sum(F.when(F.col("n_ticks").isNull(), 1).otherwise(0)).alias("empty_bars"),
    ).first()
    summary = {
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "source_mode": args.source,
        "source_path": args.path,
        "ingest_run_id": run_id,
        "rows_by_ingest_run_in_source": runs,
        "lake": lake,
        "spark_version": spark.version,
        "scc_version": SCC_VERSION if args.source == "cassandra" else None,
        "counts": {
            "bronze_all_runs": bronze_total,
            "bronze": bronze.count(),
            "silver": silver.count(),
            "quarantine": quarantine.count(),
            "duplicates_removed": n_dupes,
            "silver_by_product": dict(sorted(per_product.items())),
            "quarantine_by_reason": reasons,
            "quality_flags": flags.asDict(),
            "gold_bars": gb["bars"],
            "gold_empty_bars": gb["empty_bars"],
        },
        "event_time_window_utc": {
            "min": win["lo"].isoformat() if win["lo"] else None,
            "max": win["hi"].isoformat() if win["hi"] else None,
        },
        "bar_seconds": BAR_SECONDS,
    }
    os.makedirs(args.out, exist_ok=True)
    with open(f"{args.out}/etl_summary.json", "w", encoding="utf-8") as fh:
        json.dump(summary, fh, indent=2, ensure_ascii=False)
    print(json.dumps(summary, indent=2, ensure_ascii=False))
    spark.stop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
