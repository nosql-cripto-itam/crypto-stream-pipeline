"""Cinco consultas analíticas sobre gold (barras de 10 s) y silver (ticks).

Cada consulta escribe ``<out>/qN_*.csv``; las gráficas se dibujan en el host con
``scripts/plot_results.py`` porque la imagen Spark no trae matplotlib.

  Q1 volatilidad realizada por activo (retornos log de 10 s).
  Q2 matriz de correlación de retornos alineados (inner join por barra, sin forward fill).
  Q3 movimientos abruptos: z-score contra las 30 barras previas, |z| > 3.
  Q4 spread relativo bid-ask por activo frente a su volatilidad.
  Q5 cruces de medias SMA/EMA (6 vs 18 barras) y regímenes de tendencia.
"""

from __future__ import annotations

import argparse
import json
import math
import os
import sys

from pyspark.sql import Window
from pyspark.sql import functions as F

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from common import (
    BAR_SECONDS,
    PRODUCTS,
    SECONDS_PER_YEAR,
    build_spark,
    df_to_csv,
    guard_outputs,
    write_rows_csv,
)

ANNUALIZE = math.sqrt(SECONDS_PER_YEAR / BAR_SECONDS)
Z_WINDOW = 30
Z_MIN_OBS = 20
Z_THRESHOLD = 3.0
FAST, SLOW = 6, 18


def q1_volatility(gold):
    return (
        gold.filter(F.col("log_return").isNotNull())
        .groupBy("product_id")
        .agg(
            F.count("*").alias("n_returns"),
            F.stddev_samp("log_return").alias("std_10s"),
            F.sqrt(F.sum(F.col("log_return") * F.col("log_return"))).alias("realized_vol_window"),
            F.min("bar_start").alias("first_bar"),
            F.max("bar_start").alias("last_bar"),
        )
        # Ilustrativo: extrapolar minutos a un año supone retornos i.i.d., algo que
        # una ventana tan corta no permite comprobar.
        .withColumn("annualized_illustrative", F.col("std_10s") * F.lit(ANNUALIZE))
        .orderBy(F.desc("std_10s"))
    )


def q2_correlation(gold):
    """Correlación por pares sobre barras alineadas por par (inner join, sin forward fill).

    Un inner join de los cinco activos quedaría dominado por el menos líquido
    (DOGE-USD tiene muchas barras vacías); por pares cada correlación usa todas las
    barras donde ambos activos tienen retorno, y se reporta su n.
    """
    wide = (
        gold.filter(F.col("log_return").isNotNull())
        .groupBy("bar_start")
        .pivot("product_id", PRODUCTS)
        .agg(F.first("log_return"))
        .cache()
    )
    corr_rows, n_rows = [], []
    for a in PRODUCTS:
        cr, nr = [a], [a]
        for b in PRODUCTS:
            pair = wide.select(a, b).dropna()
            n = pair.count()
            nr.append(n)
            cr.append(pair.stat.corr(a, b) if n > 2 else None)
        corr_rows.append(cr)
        n_rows.append(nr)
    n_all5 = wide.dropna(subset=PRODUCTS).count()
    return corr_rows, n_rows, n_all5


def q3_abrupt(gold):
    w = Window.partitionBy("product_id").orderBy("bar_start").rowsBetween(-Z_WINDOW, -1)
    r = gold.filter(F.col("log_return").isNotNull())
    z = (
        r.withColumn("prev_mean", F.avg("log_return").over(w))
        .withColumn("prev_std", F.stddev_samp("log_return").over(w))
        .withColumn("prev_n", F.count("log_return").over(w))
        .withColumn(
            "z",
            F.when(
                (F.col("prev_n") >= Z_MIN_OBS) & (F.col("prev_std") > 0),
                (F.col("log_return") - F.col("prev_mean")) / F.col("prev_std"),
            ),
        )
    )
    scored = z.filter(F.col("z").isNotNull())
    top = (
        # Top 10 por |z| aunque ninguno supere el umbral: la columna
        # exceeds_threshold dice cuáles cuentan como movimiento abrupto.
        scored.withColumn("abs_z", F.abs("z"))
        .withColumn("exceeds_threshold", F.col("abs_z") > Z_THRESHOLD)
        .withColumn("rank", F.row_number().over(Window.orderBy(F.desc("abs_z"))))
        .filter(F.col("rank") <= 10)
        .select(
            "rank",
            "product_id",
            "bar_start",
            "close",
            "log_return",
            "prev_mean",
            "prev_std",
            "prev_n",
            "z",
            "exceeds_threshold",
        )
        .orderBy("rank")
    )
    per_product = scored.groupBy("product_id").agg(
        F.count("*").alias("n_scored"),
        F.sum(F.when(F.abs("z") > Z_THRESHOLD, 1).otherwise(0)).alias("n_abs_z_gt_3"),
        F.max(F.abs("z")).alias("max_abs_z"),
    )
    series = z.select("product_id", "bar_start", "log_return", "z").orderBy(
        "product_id", "bar_start"
    )
    return top, per_product, series


def q4_spread(silver, vol):
    s = silver.filter(F.col("rel_spread_bps").isNotNull()).withColumn(
        "bps", F.col("rel_spread_bps").cast("double")
    )
    stats = s.groupBy("product_id").agg(
        F.count("*").alias("n_quotes"),
        F.avg("bps").alias("mean_bps"),
        F.percentile("bps", 0.5).alias("median_bps"),
        F.percentile("bps", 0.95).alias("p95_bps"),
    )
    return stats.join(
        vol.select("product_id", "std_10s", "n_returns"), "product_id", "left"
    ).orderBy("mean_bps")


def _ema(values, span):
    """EMA recursiva estándar (alpha = 2/(span+1)).

    Se siembra con la SMA de las primeras ``span`` barras.
    """
    alpha = 2.0 / (span + 1)
    out, ema = [], None
    for i, v in enumerate(values):
        if i + 1 < span:
            out.append(None)
            continue
        if ema is None:
            ema = sum(values[i + 1 - span : i + 1]) / span
        else:
            ema = alpha * v + (1 - alpha) * ema
        out.append(ema)
    return out


def q5_crossover(gold):
    bars = gold.filter(F.col("close").isNotNull())
    w = Window.partitionBy("product_id").orderBy("bar_start")
    sma = (
        bars.withColumn("close_d", F.col("close").cast("double"))
        .withColumn("n_fast", F.count("close").over(w.rowsBetween(-(FAST - 1), 0)))
        .withColumn("n_slow", F.count("close").over(w.rowsBetween(-(SLOW - 1), 0)))
        .withColumn(
            "sma_fast",
            F.when(F.col("n_fast") == FAST, F.avg("close_d").over(w.rowsBetween(-(FAST - 1), 0))),
        )
        .withColumn(
            "sma_slow",
            F.when(F.col("n_slow") == SLOW, F.avg("close_d").over(w.rowsBetween(-(SLOW - 1), 0))),
        )
        .select("product_id", "bar_start", "close", "close_d", "sma_fast", "sma_slow")
        .orderBy("product_id", "bar_start")
        .collect()
    )
    # La EMA es recursiva: con unas decenas de barras por activo basta calcularla
    # en el driver sobre el resultado ya ordenado por Spark.
    series, counts = [], []
    for p in PRODUCTS:
        rows = [r for r in sma if r["product_id"] == p]
        closes = [r["close_d"] for r in rows]
        ef, es = _ema(closes, FAST), _ema(closes, SLOW)
        prev_sma, prev_ema = None, None
        x_sma = x_ema = up = down = 0
        for r, a, b in zip(rows, ef, es, strict=True):
            reg_sma = (
                None if r["sma_slow"] is None else (1 if r["sma_fast"] > r["sma_slow"] else -1)
            )
            reg_ema = None if b is None else (1 if a > b else -1)
            if reg_sma is not None and prev_sma is not None and reg_sma != prev_sma:
                x_sma += 1
                up += reg_sma == 1
                down += reg_sma == -1
            if reg_ema is not None and prev_ema is not None and reg_ema != prev_ema:
                x_ema += 1
            prev_sma = reg_sma if reg_sma is not None else prev_sma
            prev_ema = reg_ema if reg_ema is not None else prev_ema
            series.append(
                (
                    p,
                    r["bar_start"],
                    r["close"],
                    r["sma_fast"],
                    r["sma_slow"],
                    a,
                    b,
                    reg_sma,
                    reg_ema,
                )
            )
        n_reg = [s for s in series if s[0] == p and s[7] is not None]
        bull = sum(1 for s in n_reg if s[7] == 1)
        counts.append((p, len(rows), len(n_reg), x_sma, up, down, x_ema, bull, len(n_reg) - bull))
    return series, counts


def main() -> int:
    ap = argparse.ArgumentParser(description="Consultas Q1-Q5")
    ap.add_argument("--lake", default="data/lake")
    ap.add_argument("--out", default="results")
    args = ap.parse_args()
    guard_outputs(args.lake, args.out)
    lake, out = args.lake.rstrip("/"), args.out.rstrip("/")
    os.makedirs(out, exist_ok=True)

    spark = build_spark("cb-analytics")
    gold = spark.read.parquet(f"{lake}/gold/bars_10s").cache()
    silver = spark.read.parquet(f"{lake}/silver/ticks")

    df_to_csv(gold.orderBy("product_id", "bar_start"), f"{out}/bars_10s.csv")

    vol = q1_volatility(gold).cache()
    df_to_csv(vol, f"{out}/q1_volatility.csv")

    corr_rows, n_rows, n_aligned = q2_correlation(gold)
    write_rows_csv(f"{out}/q2_correlation.csv", ["product_id", *PRODUCTS], corr_rows)
    write_rows_csv(f"{out}/q2_pair_n.csv", ["product_id", *PRODUCTS], n_rows)

    top, per_product, series = q3_abrupt(gold)
    df_to_csv(top, f"{out}/q3_abrupt_moves.csv")
    df_to_csv(per_product, f"{out}/q3_abrupt_by_product.csv")
    df_to_csv(series, f"{out}/q3_zscore_series.csv")

    df_to_csv(q4_spread(silver, vol), f"{out}/q4_spread_vs_vol.csv")

    s5, c5 = q5_crossover(gold)
    write_rows_csv(
        f"{out}/q5_ma_series.csv",
        [
            "product_id",
            "bar_start",
            "close",
            "sma_fast",
            "sma_slow",
            "ema_fast",
            "ema_slow",
            "regime_sma",
            "regime_ema",
        ],
        s5,
    )
    write_rows_csv(
        f"{out}/q5_crossovers.csv",
        [
            "product_id",
            "n_bars",
            "n_regime_bars",
            "sma_crossovers",
            "sma_up",
            "sma_down",
            "ema_crossovers",
            "bull_bars",
            "bear_bars",
        ],
        c5,
    )

    meta = {
        "lake": lake,
        "bar_seconds": BAR_SECONDS,
        "annualize_factor": ANNUALIZE,
        "q2_aligned_observations_all5": n_aligned,
        "q2_method": "pairwise inner join per pair, no forward fill",
        "q3": {"window_rows": Z_WINDOW, "min_obs": Z_MIN_OBS, "threshold": Z_THRESHOLD},
        "q5": {"fast": FAST, "slow": SLOW},
        "gold_window": {
            k: v.isoformat()
            for k, v in gold.agg(F.min("bar_start").alias("min"), F.max("bar_start").alias("max"))
            .first()
            .asDict()
            .items()
        },
        "spark_version": spark.version,
    }
    with open(f"{out}/analytics_meta.json", "w", encoding="utf-8") as fh:
        json.dump(meta, fh, indent=2)
    print(json.dumps(meta, indent=2))
    spark.stop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
