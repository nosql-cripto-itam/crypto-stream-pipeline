# ruff: noqa: E501  (plantilla Markdown: líneas largas a propósito)
"""Traza de linaje de un evento real de BTC-USD: Cassandra → bronze → silver → gold → Q1/Q5.

Elige la operación que fija el cierre de una barra de 10 s con retorno y medias
móviles definidas (la barra mediana en el tiempo, para no escoger a mano un caso
cómodo) y escribe la traza en Markdown. Requiere haber corrido ``etl.py`` y
``analytics.py`` sobre el mismo lago.
"""

from __future__ import annotations

import argparse
import csv
import json
import math
import os
import sys

from pyspark.sql import functions as F

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from common import build_spark, guard_outputs

PRODUCT = "BTC-USD"


def _csv(path):
    with open(path, encoding="utf-8") as fh:
        return list(csv.DictReader(fh))


def _row_table(d: dict, keys) -> str:
    lines = ["| columna | valor |", "|---|---|"]
    for k in keys:
        v = d.get(k)
        if hasattr(v, "isoformat"):
            v = v.isoformat()
        lines.append(f"| `{k}` | `{v}` |")
    return "\n".join(lines)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--lake", default="data/lake")
    ap.add_argument("--results", default="results")
    ap.add_argument("--out", default="docs/TRACE.md")
    a = ap.parse_args()
    guard_outputs(a.lake, a.results)
    if a.lake.rstrip("/").endswith("lake_dev") and not a.out.startswith("data/lake_dev"):
        raise SystemExit("Lago de desarrollo: la traza va bajo data/lake_dev/")
    lake = a.lake.rstrip("/")

    q5 = [
        r
        for r in _csv(f"{a.results}/q5_ma_series.csv")
        if r["product_id"] == PRODUCT and r["sma_slow"]
    ]
    q1 = {r["product_id"]: r for r in _csv(f"{a.results}/q1_volatility.csv")}[PRODUCT]
    with open(f"{a.results}/etl_summary.json", encoding="utf-8") as fh:
        summary = json.load(fh)

    spark = build_spark("cb-trace")
    gold = spark.read.parquet(f"{lake}/gold/bars_10s").filter(F.col("product_id") == PRODUCT)
    rets = [
        r["log_return"]
        for r in gold.filter(F.col("log_return").isNotNull()).select("log_return").collect()
    ]
    candidates = (
        gold.filter(F.col("log_return").isNotNull())
        .filter(F.col("bar_start").isin([r["bar_start"].replace("T", " ") for r in q5]))
        .orderBy("bar_start")
        .collect()
    )
    if not candidates:
        raise SystemExit(
            "No hay barras de BTC-USD con retorno y SMA lenta: ventana demasiado corta"
        )
    bar = candidates[len(candidates) // 2]
    bar_iso = bar["bar_start"].isoformat()
    q5row = next(r for r in q5 if r["bar_start"] == bar_iso)

    silver = spark.read.parquet(f"{lake}/silver/ticks").filter(F.col("product_id") == PRODUCT)
    last = silver.filter(F.col("trade_id") == bar["last_trade_id"]).first()
    tid = last["trade_id"]
    bronze = (
        spark.read.parquet(f"{lake}/bronze/ticks")
        .filter((F.col("product_id") == PRODUCT) & (F.col("trade_id").cast("long") == tid))
        .first()
    )

    n = len(rets)
    mean = sum(rets) / n
    var = sum((x - mean) ** 2 for x in rets) / (n - 1)
    r = bar["log_return"]
    share_var = ((r - mean) ** 2 / (n - 1)) / var
    share_rv = r * r / sum(x * x for x in rets)

    raw = json.loads(last["raw_json"])
    silver_keys = [
        "product_id",
        "trade_id",
        "event_time",
        "event_time_us",
        "sequence",
        "price",
        "best_bid",
        "best_ask",
        "last_size",
        "side",
        "mid",
        "rel_spread_bps",
        "flag_crossed_quote",
        "flag_price_outside_24h",
        "flag_nonpositive_quote",
        "asset_name",
        "category",
        "received_at",
        "connection",
        "ingest_run_id",
    ]
    gold_keys = [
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
        "mean_rel_spread_bps",
        "log_return",
    ]
    bronze_keys = [
        "product_id",
        "bucket_start",
        "event_time",
        "trade_id",
        "event_time_us",
        "price",
        "received_at",
        "connection",
        "ingest_run_id",
    ]
    md = f"""# Traza de linaje de un evento (BTC-USD, trade_id {tid})

Generado por `spark_jobs/trace.py` sobre el lago `{lake}` (fuente: **{summary["source_mode"]}**,
Spark {summary["spark_version"]}). La operación elegida es la que fija el **cierre** de la barra
mediana (en el tiempo) de BTC-USD que tiene retorno y SMA lenta definidos, para no escoger un caso a mano.

## 1. Payload crudo de Coinbase (`raw_json`, guardado tal cual en Cassandra)

```json
{last["raw_json"]}
```

## 2. Fila en Cassandra / bronze (`crypto.ticks_by_product_bucket`)

Clave primaria `((product_id, bucket_start), event_time, trade_id)`; bronze es la lectura del
conector sin transformar.

{_row_table(bronze.asDict() if bronze else {}, bronze_keys)}

## 3. Silver (tipos explícitos, deduplicado, banderas y enriquecimiento)

`price` del payload `{raw.get("price")}` → silver `decimal(38,18)` `{last["price"]}` (mismo valor, sin pasar por float).
`event_time` se reconstruye desde `event_time_us` porque `timestamp` de Cassandra solo guarda milisegundos;
el campo `time` del payload es `{raw.get("time")}`.

{_row_table(last.asDict(), silver_keys)}

## 4. Gold: su barra de 10 s

La operación es la última de la barra por `(event_time_us, trade_id)`, así que su precio es el `close`.

{_row_table(bar.asDict(), gold_keys)}

`log_return = ln(close / close_barra_anterior)` = `{r:.10f}`.

## 5. Contribución a las métricas

**Q1 (volatilidad de {PRODUCT}):** la desviación estándar de los {n} retornos de 10 s es
`{math.sqrt(var):.10f}` (CSV: `{q1["std_10s"]}`). Este retorno aporta el {share_var:.2%} de la varianza
muestral y el {share_rv:.2%} de la suma de cuadrados (volatilidad realizada).

**Q5 (cruces SMA):** en esta barra `SMA6 = {float(q5row["sma_fast"]):.4f}` y `SMA18 = {float(q5row["sma_slow"]):.4f}`;
el cierre `{last["price"]}` entra con peso 1/6 en la SMA rápida y 1/18 en la lenta. Régimen SMA en la barra:
`{q5row["regime_sma"]}` (1 = alcista, -1 = bajista).
"""
    os.makedirs(os.path.dirname(a.out) or ".", exist_ok=True)
    with open(a.out, "w", encoding="utf-8") as fh:
        fh.write(md)
    print(md)
    spark.stop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
