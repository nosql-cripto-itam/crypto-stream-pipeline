"""Utilidades compartidas por los trabajos Spark (sintaxis compatible con Python 3.10).

Estos módulos se ejecutan solo dentro del contenedor ``apache/spark`` (ver
``compose.spark.yaml``); la imagen no trae pandas ni matplotlib, así que las
salidas tabulares se escriben con ``csv`` de la biblioteca estándar y las
gráficas se dibujan en el host con ``scripts/plot_results.py``.
"""

from __future__ import annotations

import csv
import os
from decimal import Decimal

from pyspark.sql import SparkSession

SCC_VERSION = "3.5.1"
PRODUCTS = ["BTC-USD", "ETH-USD", "XRP-USD", "SOL-USD", "DOGE-USD"]
# La captura dura minutos, no horas: barras de 10 s dan decenas de observaciones
# por activo, que es lo mínimo para hablar de volatilidad o correlación.
BAR_SECONDS = 10
SECONDS_PER_YEAR = 365.25 * 24 * 3600

# Las salidas de desarrollo (fixture del diario de la sonda) nunca se mezclan con
# las finales, que deben provenir de Cassandra.
DEV_LAKE = "data/lake_dev"


def build_spark(app_name: str, cassandra: bool = False) -> SparkSession:
    builder = (
        SparkSession.builder.appName(app_name)
        .master(os.environ.get("SPARK_MASTER", "local[*]"))
        # Todo el proyecto razona en UTC; sin esto Spark usaría la zona del contenedor.
        .config("spark.sql.session.timeZone", "UTC")
        .config("spark.sql.shuffle.partitions", "8")
        .config("spark.ui.enabled", "false")
    )
    if cassandra:
        hosts = os.environ.get(
            "CB_CASSANDRA_HOSTS", "127.0.0.1:19041,127.0.0.1:19042,127.0.0.1:19043"
        )
        password = os.environ.get("CB_ANALYTICS_PASSWORD")
        if not password:
            raise SystemExit("Falta CB_ANALYTICS_PASSWORD (se lee de .env vía compose.spark.yaml)")
        builder = (
            builder.config("spark.cassandra.connection.host", hosts)
            .config("spark.cassandra.connection.localDC", "dc1")
            .config(
                "spark.cassandra.auth.username", os.environ.get("CB_ANALYTICS_USER", "cb_analytics")
            )
            .config("spark.cassandra.auth.password", password)
            # Lectura con quórum local: cada fila la confirman 2 de 3 réplicas.
            .config("spark.cassandra.input.consistency.level", "LOCAL_QUORUM")
        )
    spark = builder.getOrCreate()
    spark.sparkContext.setLogLevel("WARN")
    return spark


def guard_outputs(lake: str, out: str) -> None:
    """Impide que resultados derivados del fixture de desarrollo lleguen a results/ o docs/img/."""
    if lake.rstrip("/").endswith("lake_dev") and not out.startswith(DEV_LAKE):
        raise SystemExit(
            f"El lago {lake} es de desarrollo: escribe sus resultados bajo {DEV_LAKE}/"
        )


def write_rows_csv(path: str, header: list[str], rows) -> None:
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    with open(path, "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(header)
        for r in rows:
            w.writerow([_fmt(v) for v in r])


def _fmt(v):
    if v is None:
        return ""
    if isinstance(v, Decimal):
        # Notación fija y sin ceros de relleno de decimal(38,18).
        s = format(v, "f")
        return s.rstrip("0").rstrip(".") if "." in s else s
    if isinstance(v, float):
        return repr(v)
    if hasattr(v, "isoformat"):
        return v.isoformat()
    return v


def df_to_csv(df, path: str) -> int:
    rows = df.collect()
    write_rows_csv(path, df.columns, [tuple(r) for r in rows])
    return len(rows)
