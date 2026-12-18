"""Acceso a datos del dashboard, separado de la presentación.

Dos fuentes, y nunca se mezclan sin etiqueta:

- **Grabada:** archivos versionados (`results/`, `evidence/`, `docs/TRACE.md`) y, si existen en
  el disco local, el diario y el lago (`data/`, no versionado). Siempre se presentan como
  históricos.
- **En vivo:** ver `dashboard/live.py` (roles `cb_monitor` y `cb_analytics`, solo lectura).

Este módulo no importa Streamlit, así que se prueba sin servidor. La caché vive en las vistas.
"""

from __future__ import annotations

import csv
import json
import logging
import math
import os
import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from pathlib import Path
from typing import Any

import pandas as pd

from coinbase_pipeline import config

log = logging.getLogger(__name__)

ROOT = Path(__file__).resolve().parent.parent
RECORDING_FLAG = "CB_DASHBOARD_RECORDING"  # = recording.ENV_FLAG (recording importa este módulo)


def recording_destination_block() -> str | None:
    """Con la grabación habilitada, por qué no se toca Cassandra; None si se puede (o si no se graba).

    En modo grabación el tablero solo habla con el clúster del proyecto (127.0.0.1:19041–19043):
    `live.probe_nodes`, `live.LiveClient._connect` y `runtime._live_snapshot` lo preguntan antes
    de abrir cualquier socket o sesión, así que un destino no aprobado no se contacta nunca, ni
    siquiera con un `streamlit run` directo que no pase por `scripts/dashboard.sh`. Los destinos se
    siguen leyendo de `config.hosts()`; aquí solo se valida.
    """
    if os.environ.get(RECORDING_FLAG) != "1":
        return None
    try:
        config.recording_hosts()
    except ValueError as exc:
        return str(exc)
    return None


def load_env(path: Path | None = None) -> None:
    """Carga `.env` sin pisar el entorno y, al grabar, fija el destino de Cassandra ya validado.

    CB_CASSANDRA_HOSTS debe valer también para el sondeo TCP, no solo para las sesiones. Al grabar
    se escribe explícitamente (también el de por omisión): así una carga posterior de `.env` (la de
    `LiveClient`, o un `.env` que cambió después de arrancar) ya no puede cambiarlo, porque
    `config.load_dotenv` solo rellena variables ausentes. Si no está aprobado no se fija nada y
    `recording_destination_block` lo bloquea.
    """
    try:
        config.load_dotenv(ROOT / ".env" if path is None else path)
    except OSError:
        log.warning("no se pudo leer .env; se usan las variables del entorno")
    if os.environ.get(RECORDING_FLAG) == "1" and recording_destination_block() is None:
        os.environ["CB_CASSANDRA_HOSTS"] = config.recording_hosts()


load_env()
RESULTS = ROOT / "results"
EVIDENCE = ROOT / "evidence"
TRACE_MD = ROOT / "docs" / "TRACE.md"
LAKE = ROOT / "data" / "lake"
CAPTURE_REPORT = EVIDENCE / "collect_20261123T184518Z.json"
HISTORIC_RECONCILE = EVIDENCE / "reconcile_capture.json"
# El diario de la captura original. Su ruta real sale de la evidencia de reconcile
# (`journal_dir()`); esta constante solo identifica la ruta histórica dentro de un bundle.
HISTORIC_JOURNAL = ROOT / "data" / "journal" / "capture-20261123T184518Z"
# Rutas históricas tal como quedaron al importar. Un bundle (`dashboard/runs.py`) cuyo campo es
# una de estas rutas se resuelve contra el atributo VIGENTE del módulo (`RESULTS`, `TRACE_MD`, ...):
# así la corrida original con manifiesto se lee exactamente igual que sin él, y las pruebas que
# sustituyen esos atributos siguen gobernando lo que se lee.
HISTORIC = {
    "results": RESULTS,
    "trace_md": TRACE_MD,
    "capture_report": CAPTURE_REPORT,
    "reconcile": HISTORIC_RECONCILE,
    "journal": HISTORIC_JOURNAL,
    "lake": LAKE,
}

PRODUCTS = ("BTC-USD", "ETH-USD", "SOL-USD", "XRP-USD", "DOGE-USD")
NODES = ("cb-cassandra-1", "cb-cassandra-2", "cb-cassandra-3")
REPLICATION_FACTOR = 3
QUORUM = REPLICATION_FACTOR // 2 + 1

# El colector escribe `collector_status` cada 5 s (collector.py): tres ciclos de margen.
LIVE_MAX_AGE_S = 15.0
# El tick más reciente debe ser de hace poco; DOGE es escaso, por eso se mira el máximo.
TICK_MAX_AGE_S = 30.0
# Un reloj adelantado no debe convertir un dato viejo en «vivo».
CLOCK_SKEW_S = 5.0


class SourceMissing(Exception):
    """Falta una fuente (archivo, credencial o servicio). El mensaje se muestra tal cual."""


class InvalidSource(SourceMissing):
    """El archivo existe pero no cumple su contrato (columnas, filas, pasos o claves)."""


# ---------------------------------------------------------------------------------------------
# Frescura y modo
# ---------------------------------------------------------------------------------------------


class Freshness(StrEnum):
    LIVE = "EN VIVO"
    STALE = "NO RECIENTE"  # más viejo que el umbral: no prueba que algo se haya detenido
    NONE = "SIN DATOS"


def as_utc(moment: datetime) -> datetime:
    """El driver de Cassandra devuelve `timestamp` sin zona, pero en UTC."""
    return moment.replace(tzinfo=UTC) if moment.tzinfo is None else moment.astimezone(UTC)


def classify_freshness(
    updated_at: datetime | None, now: datetime, max_age_s: float = LIVE_MAX_AGE_S
) -> tuple[Freshness, float | None]:
    """Regla única que decide si algo puede llamarse «en vivo». Devuelve (estado, edad en s)."""
    if updated_at is None:
        return Freshness.NONE, None
    age = (as_utc(now) - as_utc(updated_at)).total_seconds()
    if age < -CLOCK_SKEW_S:
        return Freshness.STALE, age  # marca en el futuro: no se confía en ella
    return (Freshness.LIVE if age <= max_age_s else Freshness.STALE), age


class ModeKind(StrEnum):
    LIVE = "live"
    CONNECTED = "connected"
    RECORDED = "recorded"


@dataclass(frozen=True)
class Mode:
    kind: ModeKind
    label: str
    detail: str


def overall_mode(
    *,
    forced_recorded: bool,
    cassandra_ok: bool,
    collector: Freshness,
    newest_tick: Freshness,
    prices_failed: bool = False,
    observation_failed: str | None = None,
    reused_age_s: float | None = None,
    provenance_ok: bool = True,
    collector_age_s: float | None = None,
    tick_age_s: float | None = None,
    unavailable_reason: str = "",
    connecting: bool = False,
) -> Mode:
    """Modo global: el más conservador. Regla única de lo que puede llamarse «EN VIVO».

    «EN VIVO» exige, a la vez: que la observación ACTUAL haya leído estado y precios con éxito,
    estado del colector reciente (≤15 s) y un tick reciente (≤30 s) que declare una corrida con
    estado reciente (`live.snapshot_mode`). Datos reutilizados de una lectura anterior nunca bastan.

    Fuera de «en vivo», la etiqueta nombra la señal que falló. Del colector solo se observa cuándo
    publicó estado: se dice «sin estado reciente», nunca que el proceso se detuvo.
    """
    if forced_recorded:
        return Mode(
            ModeKind.RECORDED,
            "GRABADO",
            "Modo grabado forzado (barra lateral o scripts/dashboard.sh): no se consulta la red",
        )
    if not cassandra_ok:
        if connecting:
            return Mode(
                ModeKind.RECORDED,
                "GRABADO · CONECTANDO",
                "Abriendo sesión con Cassandra en segundo plano; mientras, evidencia histórica",
            )
        reason = unavailable_reason or "evidencia histórica"
        return Mode(ModeKind.RECORDED, "GRABADO", f"Cassandra no disponible: {reason}")
    if observation_failed:
        shown = f"; se muestra la última lectura válida ({human_age(reused_age_s)})"
        return Mode(
            ModeKind.CONNECTED,
            "CONECTADO · LECTURA ACTUAL FALLÓ",
            f"La lectura de este ciclo falló ({observation_failed})"
            + (shown if reused_age_s is not None else ""),
        )
    if collector is Freshness.LIVE and newest_tick is Freshness.LIVE:
        if not provenance_ok:
            return Mode(
                ModeKind.CONNECTED,
                "CONECTADO · TICKS DE OTRA CORRIDA",
                "Ningún tick reciente declara una corrida con estado reciente del colector "
                "(¿replay, prueba o corrida anterior?)",
            )
        return Mode(
            ModeKind.LIVE,
            "EN VIVO",
            "Estado reciente del colector y ticks recientes de esa corrida en Cassandra",
        )
    if collector is Freshness.NONE:
        return Mode(ModeKind.CONNECTED, "CONECTADO · SIN COLECTOR", "collector_status está vacío")
    if collector is not Freshness.LIVE:
        return Mode(
            ModeKind.CONNECTED,
            "CONECTADO · SIN ESTADO RECIENTE DEL COLECTOR",
            "Cassandra responde; el último estado que publicó el colector es de "
            f"{human_age(collector_age_s)} (en vivo exige ≤{LIVE_MAX_AGE_S:.0f} s). Eso no prueba "
            "que el proceso se haya detenido",
        )
    if prices_failed:
        return Mode(
            ModeKind.CONNECTED,
            "CONECTADO · LECTURA DE PRECIOS FALLÓ",
            "Hay estado reciente del colector, pero no se pudo leer el último tick",
        )
    if newest_tick is Freshness.NONE:
        return Mode(
            ModeKind.CONNECTED,
            "CONECTADO · SIN TICKS RECIENTES",
            "Hay estado reciente del colector, pero no hay ticks en las dos últimas cubetas de 15 min",
        )
    return Mode(
        ModeKind.CONNECTED,
        "CONECTADO · SIN TICKS RECIENTES",
        f"Hay estado reciente del colector, pero el tick más reciente es de {human_age(tick_age_s)} "
        f"(en vivo exige ≤{TICK_MAX_AGE_S:.0f} s)",
    )


def human_age(seconds: float | None) -> str:
    if seconds is None:
        return "sin dato"
    if seconds < -CLOCK_SKEW_S:
        return "marca en el futuro"
    if seconds < 0:
        return "hace 0 s"  # desfase de reloj tolerado
    if seconds < 90:
        return f"hace {seconds:.0f} s"
    if seconds < 5400:
        return f"hace {seconds / 60:.0f} min"
    if seconds < 172800:
        return f"hace {seconds / 3600:.1f} h"
    return f"hace {seconds / 86400:.0f} d"


# ---------------------------------------------------------------------------------------------
# Rutas de una corrida (bundle)
# ---------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class RunPaths:
    """Rutas efectivas de una corrida. `trace_md` y `extra` pueden faltar (None)."""

    run_id: str | None
    results: Path
    trace_md: Path | None
    capture_report: Path
    reconcile: Path
    lake: Path
    extra: Path | None
    journal: Path | None  # None = la ruta histórica, que se lee de la evidencia de reconcile


def resolve(bundle: Any = None) -> RunPaths:
    """Rutas efectivas de `bundle` (un `runs.RunBundle`); None = las rutas históricas.

    Se resuelve al llamar, nunca al importar: una ruta histórica del bundle sigue al atributo
    vigente del módulo (`HISTORIC`).
    """
    current = {
        "results": RESULTS,
        "trace_md": TRACE_MD,
        "capture_report": CAPTURE_REPORT,
        "reconcile": EVIDENCE / HISTORIC_RECONCILE.name,
        "journal": None,
        "lake": LAKE,
    }
    if bundle is None:
        return RunPaths(None, extra=None, **current)

    def pick(name: str) -> Any:
        value = getattr(bundle, name)
        return current[name] if value is not None and value == HISTORIC[name] else value

    return RunPaths(
        bundle.run_id,
        results=pick("results"),
        trace_md=pick("trace_md"),
        capture_report=pick("capture_report"),
        reconcile=pick("reconcile"),
        lake=pick("lake"),
        extra=bundle.extra,
        journal=pick("journal"),
    )


# ---------------------------------------------------------------------------------------------
# Fuentes grabadas (versionadas)
# ---------------------------------------------------------------------------------------------


def _require(path: Path) -> Path:
    if not path.is_file():
        raise SourceMissing(f"No se encontró {rel(path)}")
    return path


def rel(path: Path) -> str:
    """Ruta relativa al repositorio, para las etiquetas de procedencia."""
    try:
        return str(path.relative_to(ROOT))
    except ValueError:
        return str(path)


def load_json(path: Path) -> dict[str, Any]:
    try:
        return json.loads(_require(path).read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise InvalidSource(f"{rel(path)}: JSON inválido (línea {exc.lineno})") from None


# Campos anidados de los JSON de `results/` que leen las vistas (ruta con puntos → tipo), y solo
# esos. Lo aplica la revisión previa; las vistas siguen leyendo cada campo en su panel, así que un
# campo roto tumba solo el panel que lo usa.
INT, NUMBER, TEXT, MAPPING = "entero", "número", "texto", "objeto"
JSON_CONTRACT: dict[str, dict[str, str]] = {
    "analytics_meta.json": {
        "bar_seconds": INT,          # Q1 (nota anualizada) y Q5 (regímenes)
        "q3.window_rows": INT, "q3.min_obs": INT, "q3.threshold": NUMBER,
        "q5.fast": INT, "q5.slow": INT,
    },
    "etl_summary.json": {
        "generated_at": TEXT, "ingest_run_id": TEXT, "spark_version": TEXT, "scc_version": TEXT,
        "bar_seconds": INT, "rows_by_ingest_run_in_source": MAPPING,
        "event_time_window_utc.min": TEXT, "event_time_window_utc.max": TEXT,
        "counts.bronze_all_runs": INT, "counts.bronze": INT, "counts.silver": INT,
        "counts.quarantine": INT, "counts.duplicates_removed": INT,
        "counts.gold_bars": INT, "counts.gold_empty_bars": INT,
        "counts.quality_flags": MAPPING, "counts.silver_by_product": MAPPING,
    },
}  # fmt: skip


def _has_type(value: Any, kind: str) -> bool:
    if isinstance(value, bool):  # en Python un bool es un int: nunca vale como cifra
        return False
    return {
        INT: isinstance(value, int),
        NUMBER: isinstance(value, int | float),
        TEXT: isinstance(value, str) and bool(value),
        MAPPING: isinstance(value, dict),
    }[kind]


def check_json(name: str, doc: dict[str, Any], label: str | None = None) -> dict[str, Any]:
    """`doc` si trae cada campo de `JSON_CONTRACT[name]` con su tipo; si no, `InvalidSource`."""
    problems = []
    for path, kind in JSON_CONTRACT[name].items():
        value: Any = doc
        for key in path.split("."):
            value = value.get(key) if isinstance(value, dict) else None
        if value is None:
            problems.append(f"falta {path}")
        elif not _has_type(value, kind):
            problems.append(f"{path} = {value!r} no es {kind}")
    if problems:
        raise InvalidSource(f"{label or 'results/' + name}: {'; '.join(problems)}")
    return doc


def load_checked_json(name: str, bundle: Any = None) -> dict[str, Any]:
    """Un JSON de los resultados de la corrida validado contra su contrato (revisión previa)."""
    path = resolve(bundle).results / name
    return check_json(name, load_json(path), None if bundle is None else rel(path))


def result_json(name: str, bundle: Any = None) -> dict[str, Any]:
    """Un JSON de los resultados de la corrida, sin validar (p. ej. `analytics_meta.json`)."""
    return load_json(resolve(bundle).results / name)


# Contrato de cada resultado: columnas que el tablero lee y si un archivo sin filas es un
# resultado válido. Lo comparten las vistas y la revisión previa (`preflight`): un CSV que se lee
# pero no trae lo que la vista necesita es evidencia inválida, no un panel vacío.
CSV_CONTRACT: dict[str, tuple[tuple[str, ...], bool]] = {
    "bars_10s.csv": (
        ("product_id", "bar_start", "open", "high_sampled", "low_sampled", "close", "n_ticks",
         "first_trade_id", "last_trade_id", "coverage", "mean_rel_spread_bps", "log_return"),
        False,
    ),
    "q1_volatility.csv": (
        ("product_id", "n_returns", "std_10s", "annualized_illustrative"), False
    ),
    "q2_correlation.csv": (("product_id", *PRODUCTS), False),
    "q2_pair_n.csv": (("product_id", *PRODUCTS), False),
    "q3_abrupt_by_product.csv": (("product_id", "n_scored", "n_abs_z_gt_3", "max_abs_z"), False),
    # Los |z| más altos; sin filas solo si no hubo retornos evaluados. No es una lista de alertas.
    # Que no esté vacío cuando sí hubo evaluados lo comprueba la revisión previa (preflight).
    "q3_abrupt_moves.csv": (("product_id", "bar_start", "z"), True),
    "q3_zscore_series.csv": (("product_id", "bar_start", "log_return", "z"), False),
    "q4_spread_vs_vol.csv": (("product_id", "n_quotes", "median_bps", "p95_bps", "std_10s"), False),
    "q5_crossovers.csv": (
        ("product_id", "n_bars", "n_regime_bars", "sma_crossovers", "sma_up", "sma_down",
         "ema_crossovers", "bull_bars", "bear_bars"),
        False,
    ),
    "q5_ma_series.csv": (
        ("product_id", "bar_start", "close", "sma_fast", "sma_slow", "regime_sma"),
        False,
    ),
}  # fmt: skip


def load_csv(name: str, bundle: Any = None) -> pd.DataFrame:
    """Un CSV de `results/` tal cual lo escribió Spark (sin recalcular nada), validado contra su contrato."""
    path = _require(resolve(bundle).results / name)
    try:
        frame = pd.read_csv(path)
    except pd.errors.EmptyDataError:
        raise InvalidSource(f"{rel(path)} está vacío (ni siquiera encabezado)") from None
    columns, may_be_empty = CSV_CONTRACT.get(name, ((), True))
    missing = [c for c in columns if c not in frame.columns]
    if missing:
        raise InvalidSource(f"{rel(path)}: faltan columnas {', '.join(missing)}")
    if frame.empty and not may_be_empty and not _empty_is_a_result(name, path.parent):
        raise InvalidSource(f"{rel(path)}: sin filas")
    return frame


def nothing_scored(results: Path) -> bool:
    """¿Q3 no evaluó ningún retorno? (la serie de z tiene filas y ninguna trae z).

    Pasa en una captura corta (2 min = 12 barras, menos que el mínimo de retornos previos): Spark
    deja `q3_abrupt_by_product.csv` solo con encabezado. Eso es un resultado («insuficiente»), no
    un archivo roto; con algún z en la serie, el mismo archivo vacío sí es inválido.
    """
    try:
        z = pd.read_csv(results / "q3_zscore_series.csv", usecols=["z"])
    except (OSError, ValueError):
        return False
    return not z.empty and not z["z"].notna().any()


def _empty_is_a_result(name: str, results: Path) -> bool:
    return name == "q3_abrupt_by_product.csv" and nothing_scored(results)


def _utc_column(frame: pd.DataFrame, column: str) -> pd.DataFrame:
    frame[column] = pd.to_datetime(frame[column]).dt.tz_localize("UTC")
    return frame


def load_bars(bundle: Any = None) -> pd.DataFrame:
    """Barras gold de 10 s (`results/bars_10s.csv`). Las vacías conservan `close` nulo."""
    return _utc_column(load_csv("bars_10s.csv", bundle), "bar_start").sort_values(
        ["product_id", "bar_start"]
    )


def load_series(name: str, bundle: Any = None) -> pd.DataFrame:
    return _utc_column(load_csv(name, bundle), "bar_start")


@dataclass(frozen=True)
class Capture:
    run_id: str
    start: datetime
    end: datetime
    duration_s: float
    journal_lines: int
    valid_tickers: int
    events_per_second: float
    by_product: dict[str, int]
    trade_id_range: dict[str, tuple[int, int]]
    gaps_by_product: dict[str, int]
    gaps: int
    duplicates: int
    reconnects: int
    write_latency_ms: dict[str, float]
    max_queue_depth: int
    written_live: int
    pending_for_replay: int


def load_capture(bundle: Any = None) -> Capture:
    """Resumen de una captura real (colector + ETL), desde su evidencia versionada.

    La duración y la ventana salen de los datos (reporte del colector y ventana de eventos del
    ETL), nunca de un literal: sirve igual para la captura de 12 min que para una de 1 h.
    """
    paths = resolve(bundle)
    report = load_json(paths.capture_report)
    etl = load_json(paths.results / "etl_summary.json")
    # El resumen junta dos fuentes: solo tiene sentido si ambas hablan de la misma corrida.
    if report.get("run_id") != etl.get("ingest_run_id"):
        raise InvalidSource(
            f"{rel(paths.capture_report)} es de {report.get('run_id')!r} pero etl_summary.json "
            f"analizó {etl.get('ingest_run_id')!r}"
        )
    if paths.run_id is not None and report.get("run_id") != paths.run_id:
        raise InvalidSource(
            f"{rel(paths.capture_report)} es de {report.get('run_id')!r}, no de {paths.run_id}"
        )
    try:
        return _capture(report, etl)
    except (KeyError, TypeError, ValueError, AttributeError) as exc:
        raise InvalidSource(
            f"{rel(paths.capture_report)} o etl_summary.json sin la forma esperada: {exc!r}"
        ) from None


def load_run_reconcile(bundle: Any = None) -> dict[str, Any]:
    """Reconciliación diario contra Cassandra de la captura de la corrida (no la del experimento).

    Para la corrida original es `evidence/reconcile_capture.json` (después del replay); para una
    corrida nueva, `runs/<id>/reconcile.json`.
    """
    path = resolve(bundle).reconcile
    doc = load_json(path)
    try:
        return {
            "matches": doc["matches"] is True,
            "missing": int(doc["missing"]),
            "found_in_cassandra": int(doc["found_in_cassandra"]),
            "source": rel(path),
        }
    except (KeyError, TypeError, ValueError) as exc:
        raise InvalidSource(f"{rel(path)}: estructura inválida ({type(exc).__name__})") from None


def _capture(report: dict, etl: dict) -> Capture:
    window = etl["event_time_window_utc"]
    continuity = report["stream"]["continuity_by_product"]
    ingestion = report["ingestion"]
    return Capture(
        run_id=report["run_id"],
        start=as_utc(datetime.fromisoformat(window["min"])),
        end=as_utc(datetime.fromisoformat(window["max"])),
        duration_s=report["observed_duration_s"],
        journal_lines=report["journal_lines"],
        valid_tickers=ingestion["valid_tickers"],
        events_per_second=report["stream"]["tickers"]["valid_events_per_second"],
        by_product=etl["counts"]["silver_by_product"],
        trade_id_range={
            p: (c["first_trade_id"], c["last_trade_id"]) for p, c in continuity.items()
        },
        gaps_by_product={p: c["gaps"] for p, c in continuity.items()},
        gaps=sum(c["gaps"] for c in continuity.values()),
        duplicates=sum(c["duplicates"] for c in continuity.values()),
        reconnects=report["connection"]["reconnects"],
        write_latency_ms=ingestion["write_latency_ms"],
        max_queue_depth=ingestion["max_queue_depth"],
        written_live=ingestion["written_ok"],
        pending_for_replay=ingestion["pending_total_for_replay"],
    )


def market_summary(bars: pd.DataFrame) -> pd.DataFrame:
    """Por activo: primer y último cierre, cambio en la ventana, tramo cubierto y n de ticks.

    Es lectura directa de las barras gold: primer y último `close` no nulo, sin rellenar.
    """
    rows = []
    for product in PRODUCTS:
        sub = bars[(bars["product_id"] == product) & bars["close"].notna()]
        if sub.empty:
            continue
        first, last = sub.iloc[0], sub.iloc[-1]
        rows.append(
            {
                "product_id": product,
                "last_close": float(last["close"]),
                "last_bar": last["bar_start"],
                "first_bar": first["bar_start"],
                "first_close": float(first["close"]),
                "change_pct": (float(last["close"]) / float(first["close"]) - 1) * 100,
                "n_ticks": int(sub["n_ticks"].sum()),
                "n_bars": len(sub),
            }
        )
    return pd.DataFrame(rows)


def indexed_bps(bars: pd.DataFrame) -> pd.DataFrame:
    """Cambio de cada cierre frente al primer cierre no nulo de su activo, en puntos base.

    Pone a los cinco activos en una misma base (0 = su primer cierre de la captura) para poder
    compararlos en un solo eje. Una barra vacía queda vacía: no se rellena ni se interpola.
    """
    parts = []
    for product in PRODUCTS:
        sub = bars[bars["product_id"] == product][["bar_start", "close"]].copy()
        closes = sub["close"].dropna()
        if closes.empty:
            continue
        sub["bps"] = (sub["close"].astype(float) / float(closes.iloc[0]) - 1) * 1e4
        sub["product_id"] = product
        parts.append(sub[["product_id", "bar_start", "bps"]])
    if not parts:
        return pd.DataFrame(columns=["product_id", "bar_start", "bps"])
    return pd.concat(parts, ignore_index=True)


def ticks_per_bar(bars: pd.DataFrame) -> pd.DataFrame:
    """Ticks por barra de 10 s (filas = `bar_start`, columnas = activo), por hora del evento.

    Una barra sin ticks conserva el nulo que trae gold: es «sin dato», no un cero dibujado.
    """
    table = bars.pivot_table(
        index="bar_start", columns="product_id", values="n_ticks", aggfunc="sum", dropna=False
    )
    # pivot_table suma nulos como 0: se restituye el nulo donde gold no tenía ticks.
    empty = bars[bars["n_ticks"].isna()]
    for _, row in empty.iterrows():
        table.loc[row["bar_start"], row["product_id"]] = float("nan")
    return table.reindex(columns=[p for p in PRODUCTS if p in table.columns]).sort_index()


# ---------------------------------------------------------------------------------------------
# Experimentos de falla (evidence/cassandra_*_down.txt)
# ---------------------------------------------------------------------------------------------

_TS = re.compile(r"(\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\.\d+Z)")
_INFO = re.compile(
    r"^(?P<local>\d{4}-\d\d-\d\d \d\d:\d\d:\d\d),\d+ INFO .*?recibidos=(?P<received>\d+) "
    r"válidos=(?P<valid>\d+) escritos=(?P<written>\d+) pendientes=(?P<pending>\d+) "
    r"cola=(?P<queue>\d+) reintentos=(?P<retries>\d+)"
)
_NODETOOL = re.compile(r"^(?P<state>[UD][NLJM])\s+(?P<ip>\d+\.\d+\.\d+\.\d+)\s")
_NODE = re.compile(r"cb-cassandra-(\d)")


@dataclass
class FaultStep:
    label: str
    at: datetime | None
    kind: str  # baseline | stop | during | start | healthy | repair
    lines: list[str] = field(default_factory=list)
    nodes_named: list[str] = field(default_factory=list)
    counters: dict[str, int] | None = None
    counters_at: datetime | None = None
    nodetool: list[tuple[str, str]] = field(default_factory=list)
    node_state: dict[str, str] = field(default_factory=dict)  # up | down | starting

    @property
    def nodes_up(self) -> int:
        return sum(1 for s in self.node_state.values() if s == "up")

    @property
    def quorum_ok(self) -> bool:
        return self.nodes_up >= QUORUM


@dataclass
class FaultExperiment:
    title: str
    source: str
    steps: list[FaultStep]

    def counter_series(self) -> list[dict[str, Any]]:
        return [
            {"at": s.counters_at, "step": s.label, **s.counters} for s in self.steps if s.counters
        ]


def _step_kind(label: str) -> str:
    low = label.lower()
    if low.startswith("antes"):
        return "baseline"
    if "docker stop" in low:
        return "stop"
    if "docker start" in low:
        return "start"
    if "sano" in low:
        return "healthy"
    if "repair" in low:
        return "repair"
    return "during"


def parse_fault_log(path: Path) -> FaultExperiment:
    """Convierte el registro textual de un experimento en pasos ordenados.

    Cada línea que no es eco de Docker, contador, salida de nodetool ni salida de repair abre un
    paso. El estado de los nodos se deriva de las acciones registradas (stop/start/«sano»), no se
    supone; las líneas de `nodetool status` se adjuntan como confirmación.
    """
    text = _require(path).read_text(encoding="utf-8").splitlines()
    title = ""
    steps: list[FaultStep] = []
    offset: timedelta | None = None
    for line in text:
        stripped = line.strip()
        if not stripped:
            continue
        if stripped.startswith("#"):
            title = stripped.lstrip("# ").strip()
            continue
        info = _INFO.match(stripped)
        tool = _NODETOOL.match(stripped)
        if info or tool or re.fullmatch(r"cb-cassandra-\d", stripped) or stripped.startswith("["):
            if not steps:
                continue
            step = steps[-1]
            step.lines.append(stripped)
            if info:
                local = datetime.fromisoformat(info["local"])
                if offset is None and step.at is not None:
                    # Los registros del colector están en hora local; el desfase se infiere de la
                    # primera marca UTC del mismo paso, redondeado a la hora.
                    delta = step.at.replace(tzinfo=None) - local
                    offset = timedelta(hours=round(delta.total_seconds() / 3600))
                step.counters = {
                    k: int(info[k])
                    for k in ("received", "valid", "written", "pending", "queue", "retries")
                }
                step.counters_at = as_utc(local + (offset or timedelta()))
            elif tool:
                step.nodetool.append((tool["state"], tool["ip"]))
            else:
                named = [f"cb-cassandra-{n}" for n in _NODE.findall(stripped)]
                step.nodes_named = list(dict.fromkeys(step.nodes_named + named))
            continue
        found = _TS.search(stripped)
        at = (
            as_utc(datetime.fromisoformat(found.group(1).replace("Z", "+00:00"))) if found else None
        )
        label = _TS.sub("", stripped).strip().rstrip(":").strip()
        steps.append(
            FaultStep(
                label=label,
                at=at,
                kind=_step_kind(label),
                lines=[stripped],
                nodes_named=[f"cb-cassandra-{n}" for n in _NODE.findall(label)],
            )
        )
    _derive_node_states(steps)
    return FaultExperiment(title=title, source=rel(path), steps=steps)


def _derive_node_states(steps: list[FaultStep]) -> None:
    state = dict.fromkeys(NODES, "up")
    for step in steps:
        if step.kind == "stop":
            for node in dict.fromkeys(step.nodes_named):
                state[node] = "down"
        elif step.kind == "start":
            targets = step.nodes_named or [n for n, s in state.items() if s == "down"]
            for node in dict.fromkeys(targets):
                state[node] = "starting"
        elif step.kind == "healthy" or (step.nodetool and all(s == "UN" for s, _ in step.nodetool)):
            state = dict.fromkeys(NODES, "up")
        step.node_state = dict(state)


def validate_experiment(exp: FaultExperiment) -> FaultExperiment:
    """Lo mínimo que la vista y el guion afirman de un experimento: falla, regreso y contadores."""
    problems = []
    if not exp.steps:
        problems.append("sin pasos reconocibles")
    else:
        for kind, text in (("stop", "docker stop"), ("start", "docker start")):
            if not any(s.kind == kind and s.at for s in exp.steps):
                problems.append(f"sin paso «{text}» con marca de tiempo")
        if not any(s.counters for s in exp.steps):
            problems.append("sin contadores del colector")
    if problems:
        raise InvalidSource(f"{exp.source}: {'; '.join(problems)}")
    return exp


def load_experiments() -> dict[str, FaultExperiment]:
    return {
        "Experimento 1 · un nodo caído": validate_experiment(
            parse_fault_log(EVIDENCE / "cassandra_node_down.txt")
        ),
        "Experimento 2 · dos nodos caídos": validate_experiment(
            parse_fault_log(EVIDENCE / "cassandra_two_nodes_down.txt")
        ),
    }


def load_reconcile() -> pd.DataFrame:
    """Diario vs Cassandra por producto, antes y después del replay (evidencia de `cb reconcile`)."""
    paths = (EVIDENCE / "reconcile_capture_before_replay.json", EVIDENCE / "reconcile_capture.json")
    before, after = (load_json(p) for p in paths)
    rows = []
    try:
        for product in PRODUCTS:
            b, a = before["by_product"].get(product), after["by_product"].get(product)
            if not b or not a:
                continue
            rows.append(
                {
                    "product_id": product,
                    "journal": int(b["journal"]),
                    "cassandra_before": int(b["cassandra"]),
                    "missing_before": int(b["journal"]) - int(b["cassandra"]),
                    "cassandra_after": int(a["cassandra"]),
                    "missing_after": int(a["journal"]) - int(a["cassandra"]),
                }
            )
    except (KeyError, TypeError, ValueError, AttributeError) as exc:
        names = " / ".join(rel(p) for p in paths)
        raise InvalidSource(f"{names}: estructura inválida ({type(exc).__name__}: {exc})") from None
    if not rows:
        raise InvalidSource(f"{rel(paths[0])}: ningún producto con diario y Cassandra")
    return pd.DataFrame(rows)


# ---------------------------------------------------------------------------------------------
# Traza verificada (docs/TRACE.md)
# ---------------------------------------------------------------------------------------------

_SECTION = re.compile(r"^## (\d+)\. (.+)$")
_ROW = re.compile(r"^\| `([^`]+)` \| `([^`]*)` \|$")


@dataclass
class TraceSection:
    number: int
    title: str
    prose: list[str] = field(default_factory=list)
    code: str | None = None
    table: dict[str, str] = field(default_factory=dict)


def parse_trace_md(path: Path | None = None, *, bundle: Any = None) -> dict[int, TraceSection]:
    """Secciones de `docs/TRACE.md`: texto, bloque JSON y tabla `columna | valor`, sin reinterpretar.

    Con `bundle`, la traza de esa corrida; una corrida sin traza es `SourceMissing` (nunca cae a la
    traza histórica, que es de otra corrida).
    """
    if path is None and bundle is not None:
        path = resolve(bundle).trace_md
        if path is None:
            raise SourceMissing(f"La corrida {bundle.run_id} no tiene traza verificada (TRACE.md)")
    path = TRACE_MD if path is None else path  # se resuelve al llamar (las pruebas lo sustituyen)
    sections: dict[int, TraceSection] = {}
    current: TraceSection | None = None
    in_code = False
    code: list[str] = []
    for line in _require(path).read_text(encoding="utf-8").splitlines():
        heading = _SECTION.match(line)
        if heading:
            current = TraceSection(int(heading[1]), heading[2].strip())
            sections[current.number] = current
            continue
        if current is None:
            continue
        if line.startswith("```"):
            if in_code:
                current.code = "\n".join(code)
                code = []
            in_code = not in_code
            continue
        if in_code:
            code.append(line)
        elif row := _ROW.match(line):
            current.table[row[1]] = row[2]
        elif line.strip() and not line.startswith("|"):
            current.prose.append(line.strip())
    return sections


def trace_metrics(sections: dict[int, TraceSection]) -> dict[str, Any]:
    """Cifras de la sección 5 de la traza, extraídas del texto (para mostrarlas como KPIs)."""
    text = " ".join(sections[5].prose) if 5 in sections else ""
    nums = {
        "n_returns": r"desviación estándar de los (\d+) retornos",
        "std_10s": r"retornos de 10 s es\s+`([\d.]+)`",
        "share_var_pct": r"aporta el ([\d.]+)% de la varianza",
        "share_rv_pct": r"y el ([\d.]+)% de la suma de cuadrados",
        "sma_fast": r"SMA6 = ([\d.]+)",
        "sma_slow": r"SMA18 = ([\d.]+)",
        "regime_sma": r"Régimen SMA en la barra:\s*`(-?\d+)`",
    }
    out: dict[str, Any] = {}
    for key, pattern in nums.items():
        found = re.search(pattern, text)
        if found:
            out[key] = float(found[1]) if "." in found[1] else int(found[1])
    return out


# ---------------------------------------------------------------------------------------------
# Traza de cualquier evento de la captura (fuentes disponibles)
# ---------------------------------------------------------------------------------------------


@dataclass
class TraceStage:
    key: str
    title: str
    available: bool
    source: str
    values: dict[str, Any] = field(default_factory=dict)
    raw: str | None = None
    note: str = ""


def journal_dir(bundle: Any = None) -> Path:
    """Directorio del diario de la captura: el del manifiesto o, en la corrida histórica, el que
    declara la evidencia de reconcile."""
    paths = resolve(bundle)
    if paths.journal is not None:
        return paths.journal
    return ROOT / load_json(paths.reconcile)["journal_dir"]


@dataclass(frozen=True)
class JournalHit:
    file: str
    line: int
    received_at: str
    connection: int
    raw: str


# El diario guarda el mensaje de Coinbase como texto JSON dentro de `raw`, así que en la línea sus
# comillas van escapadas (`\"`). Basta mirar los bytes para saber si es un ticker y cuál es su
# identidad; el JSON completo se lee solo de la línea que se consulta.
_J_TICKER = re.compile(rb'\\"type\\"\s*:\s*\\"ticker\\"')
_J_PRODUCT = re.compile(rb'\\"product_id\\"\s*:\s*\\"([^"\\]+)\\"')
_J_TRADE = re.compile(rb'\\"trade_id\\"\s*:\s*(?:\\")?(\d+)')
# Inicio de cada línea que escribe `coinbase_pipeline.journal.Journal.append` (las claves van en
# orden fijo: received_at, connection, raw).
_J_ENVELOPE = b'{"received_at"'
# Fin de una línea de ticker completa: el `}` del mensaje, la comilla que cierra `raw` y el `}` del
# sobre. Dentro de `raw` toda comilla va escapada, así que un prefijo roto no puede terminar así.
_J_END = b'}"}\n'


def _parse_journal_line(line: bytes | str) -> tuple[tuple[str, int], dict[str, Any]] | None:
    """(identidad, registro) de una línea del diario si es un ticker con trade_id; si no, None."""
    try:
        record = json.loads(line)
        message = json.loads(record["raw"])
    except (ValueError, KeyError, TypeError):
        return None  # línea parcial o corrupta: el diario la tolera, el índice también
    if not isinstance(message, dict) or message.get("type") != "ticker":
        return None
    if "trade_id" not in message:
        return None
    try:
        return (message.get("product_id"), int(message["trade_id"])), record
    except (TypeError, ValueError):
        return None


class JournalIndex(Mapping):
    """Índice `(product_id, trade_id)` → línea del diario, guardando solo (archivo, offset, línea).

    Con ~180 k tickers, decodificar dos veces el JSON de cada línea tardaba 16 s; aquí se recorren
    los bytes con tres expresiones regulares y el JSON se lee solo al consultar (`__getitem__`),
    verificando que la línea sea de verdad ese ticker. Si un ticker se repitió (reconexión), queda
    la primera aparición VÁLIDA, como antes.

    El atajo de bytes solo se usa en líneas con la forma de UN sobre del diario completo (empiezan
    con `{"received_at"`, terminan con `}"}` y salto, y tienen una sola clave `received_at` y una
    sola `raw`; dentro de `raw` las comillas van escapadas, así que no cuentan). Un colector que muere a media línea y otro que
    sigue escribiendo en la misma carpeta dejan un prefijo roto pegado a un registro completo: esa
    línea no es JSON válido y el constructor anterior la descartaba entera. Con el atajo, las
    expresiones regulares tomarían la identidad del prefijo (o del registro pegado) y bloquearían
    una copia válida posterior, o dejarían una clave que `__getitem__` no puede resolver. Por eso
    esas líneas pasan por la lectura completa, que las descarta igual que antes.
    """

    def __init__(self, files: list[Path]) -> None:
        self._files = files
        self._where: dict[tuple[str, int], tuple[int, int, int]] = {}
        for number, path in enumerate(files):
            self._scan(number, path)

    def _scan(self, file_no: int, path: Path) -> None:
        where = self._where
        offset = 0
        with path.open("rb") as fh:
            for line_no, line in enumerate(fh, start=1):
                start, offset = offset, offset + len(line)
                if b"ticker" not in line:
                    continue
                key = None
                if (
                    line.endswith(_J_END)
                    and line.startswith(_J_ENVELOPE)
                    and line.count(b'"received_at"') == 1
                    and line.count(b'"raw"') == 1
                    and _J_TICKER.search(line)
                ):
                    product, trade = _J_PRODUCT.search(line), _J_TRADE.search(line)
                    if product and trade:
                        key = (product.group(1).decode("utf-8"), int(trade.group(1)))
                if key is None:  # forma inesperada o última línea sin salto: lectura completa
                    parsed = _parse_journal_line(line)
                    if parsed is None:
                        continue
                    key = parsed[0]
                if key not in where:
                    where[key] = (file_no, start, line_no)

    def __getitem__(self, key: tuple[str, int]) -> JournalHit:
        file_no, offset, line_no = self._where[key]
        path = self._files[file_no]
        with path.open("rb") as fh:
            fh.seek(offset)
            parsed = _parse_journal_line(fh.readline())
        if parsed is None or parsed[0] != key:
            raise KeyError(key)  # el archivo cambió o la línea no era ese ticker: no se inventa
        record = parsed[1]
        return JournalHit(
            rel(path), line_no, record.get("received_at", ""), record.get("connection", 0),
            record["raw"],
        )  # fmt: skip

    def __iter__(self):
        return iter(self._where)

    def __len__(self) -> int:
        return len(self._where)

    def __contains__(self, key: object) -> bool:
        return key in self._where


def build_journal_index(directory: Path) -> JournalIndex:
    """Índice `(product_id, trade_id)` → línea del diario (ver `JournalIndex`).

    Solo mira el `type` y la identidad del ticker; la validación completa ya la hizo el colector.
    Medido en un diario sintético de 180 000 tickers (2 archivos, 102 MB): ver
    `tests/dashboard/test_runs.py::test_journal_index_scales`.
    """
    if not directory.is_dir():
        raise SourceMissing(f"No existe {rel(directory)} (data/ no se versiona)")
    return JournalIndex(sorted(directory.glob("*.ndjson")))


def read_silver(product: str, trade_id: int, lake: Path | None = None) -> dict[str, Any] | None:
    """Fila silver del evento (Parquet particionado por producto). None si no está."""
    import pyarrow.dataset as ds  # viene con Streamlit; solo hace falta si existe el lago

    base = (LAKE if lake is None else lake) / "silver" / "ticks"  # se resuelve al llamar
    if not base.is_dir():
        raise SourceMissing(f"No existe {rel(base)} (data/ no se versiona)")
    dataset = ds.dataset(base, format="parquet", partitioning="hive")
    table = dataset.to_table(
        filter=(ds.field("product_id") == product) & (ds.field("trade_id") == trade_id)
    )
    rows = table.to_pylist()
    return rows[0] if rows else None


def _fmt(value: Any) -> str:
    if isinstance(value, datetime | pd.Timestamp):
        return value.isoformat()
    return str(value)


# Un received_at anterior al `time` del evento no es una medición: es el reloj del host desfasado
# respecto al de Coinbase (en WSL2 el reloj de pared salta, LESSONS L15).
NEGATIVE_LATENCY = "no fiable: received_at anterior al time del evento (reloj del host, L15)"


def _latency_text(latency_ms: float | None) -> float | str | None:
    """Latencia de recepción en ms (1 decimal), o el aviso si sale negativa; nunca un negativo."""
    if latency_ms is None:
        return None
    return NEGATIVE_LATENCY if latency_ms < 0 else round(latency_ms, 1)


def trace_event(
    product: str,
    trade_id: int,
    *,
    capture: Capture,
    bars: pd.DataFrame,
    q5: pd.DataFrame,
    q3: pd.DataFrame,
    q1: pd.DataFrame,
    journal_index: dict[tuple[str, int], JournalHit] | None,
    journal_error: str | None = None,
    cassandra_row: dict[str, Any] | None = None,
    cassandra_error: str | None = None,
    silver_reader=None,
    bundle: Any = None,
) -> list[TraceStage]:
    """Recorre las capas con lo que haya disponible. Cada etapa dice de dónde sale o por qué falta.

    Gold y métricas salen de los resultados de la corrida (versionados) y funcionan siempre. Las
    fórmulas de la contribución a Q1 son las mismas de `spark_jobs/trace.py`. `bundle` fija el lago
    y las rutas que se citan; None = las rutas históricas.
    """
    paths = resolve(bundle)
    if silver_reader is None:

        def silver_reader(product: str, trade_id: int) -> dict[str, Any] | None:
            return read_silver(product, trade_id, paths.lake)

    res = rel(paths.results)
    silver_src = f"{rel(paths.lake)}/silver"
    journal_src = rel(paths.journal) if paths.journal is not None else "data/journal"
    low, high = capture.trade_id_range.get(product, (None, None))
    if low is None or not (low <= trade_id <= high):
        raise SourceMissing(
            f"{product} {trade_id} no pertenece a la captura (rango {low}–{high})"
            if low is not None
            else f"Producto desconocido: {product}"
        )
    stages: list[TraceStage] = []

    # 0–1. Diario y payload crudo
    hit = journal_index.get((product, trade_id)) if journal_index else None
    raw_payload: dict[str, Any] | None = json.loads(hit.raw) if hit else None
    if hit:
        latency_ms = None
        if raw_payload and hit.received_at:
            event = datetime.fromisoformat(raw_payload["time"].replace("Z", "+00:00"))
            latency_ms = (datetime.fromisoformat(hit.received_at) - event).total_seconds() * 1000
        stages.append(
            TraceStage(
                "journal",
                "Diario durable",
                True,
                f"{hit.file}, línea {hit.line}",
                {
                    "received_at": hit.received_at,
                    "connection": hit.connection,
                    "latencia_recepcion_ms": _latency_text(latency_ms),
                },
                raw=hit.raw,
            )
        )
    else:
        reason = journal_error or "el evento no aparece en el diario"
        stages.append(TraceStage("journal", "Diario durable", False, journal_src, note=reason))

    # 2. Cassandra (lectura puntual con la clave primaria completa)
    if cassandra_row:
        same = hit is not None and cassandra_row.get("raw_json") == hit.raw
        stages.append(
            TraceStage(
                "cassandra",
                "Cassandra",
                True,
                "crypto.ticks_by_product_bucket · LOCAL_QUORUM · cb_analytics",
                {k: _fmt(v) for k, v in cassandra_row.items() if k != "raw_json"},
                note=(
                    "raw_json idéntico al diario, carácter por carácter"
                    if same
                    else "raw_json distinto del diario o diario no disponible"
                ),
            )
        )
    else:
        stages.append(
            TraceStage(
                "cassandra",
                "Cassandra",
                False,
                "crypto.ticks_by_product_bucket",
                note=cassandra_error or "sin conexión",
            )
        )

    # 3. Silver
    try:
        silver = silver_reader(product, trade_id)
        if silver is None:
            stages.append(
                TraceStage("silver", "Silver", False, silver_src, note="evento no hallado")
            )
        else:
            keep = (
                "event_time", "price", "best_bid", "best_ask", "mid", "rel_spread_bps",
                "flag_crossed_quote", "flag_price_outside_24h", "flag_nonpositive_quote",
                "asset_name", "category", "ingest_run_id",
            )  # fmt: skip
            stages.append(
                TraceStage(
                    "silver",
                    "Silver",
                    True,
                    f"{silver_src}/ticks (Parquet)",
                    {k: _fmt(silver[k]) for k in keep if k in silver},
                )
            )
    except SourceMissing as exc:
        stages.append(TraceStage("silver", "Silver", False, silver_src, note=str(exc)))

    # 4. Gold: la barra cuyo rango de trade_id contiene al evento
    prod_bars = bars[bars["product_id"] == product]
    bar = prod_bars[
        (prod_bars["first_trade_id"] <= trade_id) & (prod_bars["last_trade_id"] >= trade_id)
    ]
    if bar.empty:
        stages.append(
            TraceStage("gold", "Gold · barra 10 s", False, f"{res}/bars_10s.csv", note="sin barra")
        )
        return stages
    b = bar.iloc[0]
    is_close = int(b["last_trade_id"]) == trade_id
    stages.append(
        TraceStage(
            "gold",
            "Gold · barra 10 s",
            True,
            f"{res}/bars_10s.csv",
            {
                "bar_start": b["bar_start"].isoformat(),
                "open": b["open"],
                "high_sampled": b["high_sampled"],
                "low_sampled": b["low_sampled"],
                "close": b["close"],
                "n_ticks": int(b["n_ticks"]),
                "first_trade_id": int(b["first_trade_id"]),
                "last_trade_id": int(b["last_trade_id"]),
                "coverage": b["coverage"],
                "log_return": b["log_return"],
            },
            note=(
                "Es la última operación de la barra: su precio es el close."
                if is_close
                else "Operación intermedia: aporta al spread y al conteo, no fija el close."
            ),
        )
    )

    # 5. Métricas
    metrics: dict[str, Any] = {}
    rets = prod_bars["log_return"].dropna().tolist()
    r = b["log_return"]
    if is_close and pd.notna(r) and len(rets) > 1:
        n = len(rets)
        mean = sum(rets) / n
        var = sum((x - mean) ** 2 for x in rets) / (n - 1)
        metrics["q1_std_10s_recalculada"] = math.sqrt(var)
        q1_row = q1[q1["product_id"] == product]
        if not q1_row.empty:
            metrics["q1_std_10s_csv"] = float(q1_row.iloc[0]["std_10s"])
        metrics["q1_aporte_varianza_pct"] = round(((r - mean) ** 2 / (n - 1)) / var * 100, 2)
        metrics["q1_aporte_suma_cuadrados_pct"] = round(r * r / sum(x * x for x in rets) * 100, 2)
    q5_row = q5[(q5["product_id"] == product) & (q5["bar_start"] == b["bar_start"])]
    if not q5_row.empty and pd.notna(q5_row.iloc[0]["sma_slow"]):
        row = q5_row.iloc[0]
        metrics.update(
            q5_sma6=float(row["sma_fast"]),
            q5_sma18=float(row["sma_slow"]),
            q5_regimen=int(row["regime_sma"]),
        )
    q3_row = q3[(q3["product_id"] == product) & (q3["bar_start"] == b["bar_start"])]
    if not q3_row.empty and pd.notna(q3_row.iloc[0]["z"]):
        metrics["q3_z"] = float(q3_row.iloc[0]["z"])
    stages.append(
        TraceStage(
            "metrics",
            "Métricas Q1 · Q3 · Q5",
            bool(metrics),
            f"{res}/q1_volatility.csv · q3_zscore_series.csv · q5_ma_series.csv",
            metrics,
            note=(
                ""
                if is_close
                else "Q1 y Q5 usan el close de la barra; esta operación no lo fija, así que no "
                "tiene aporte individual."
            ),
        )
    )
    return stages


def describe_error(exc: BaseException) -> str:
    """Mensaje breve y seguro: nunca el texto completo del driver ni una traza."""
    name = type(exc).__name__
    known = {
        "NoHostAvailable": "ningún nodo respondió",
        "AuthenticationFailed": "credenciales rechazadas",
        "OperationTimedOut": "tiempo de espera agotado",
        "ReadTimeout": "tiempo de espera de lectura agotado",
        "Unavailable": "sin réplicas suficientes para LOCAL_QUORUM",
        "Unauthorized": "el rol no tiene permiso para esta lectura",
    }
    if isinstance(exc, SourceMissing):
        return str(exc)
    return known.get(name, f"error del cliente ({name})")


def csv_rows(path: Path) -> list[dict[str, str]]:
    """Lectura textual de un CSV (para pruebas de fidelidad sin pasar por pandas)."""
    with _require(path).open(encoding="utf-8") as fh:
        return list(csv.DictReader(fh))


# ---------------------------------------------------------------------------------------------
# Análisis adicionales (`spark_jobs/analytics_extra.py`, salidas x1..x6 en `bundle.extra`)
# ---------------------------------------------------------------------------------------------


class ExtraMissing(SourceMissing):
    """La grabación no trae los análisis adicionales (o ese archivo en particular).

    Es distinto de un archivo presente pero roto (`InvalidSource`): una corrida sin extras es
    válida y la vista lo dice en tono neutro, sin la caja de «no disponible» de un panel caído.
    """


# Mismo formato que `CSV_CONTRACT`: columnas que lee el tablero y si sin filas vale. Los nulos son
# datos (ventana bajo el mínimo, barra vacía): el tablero los deja como huecos, nunca como cero.
EXTRA_CSV_CONTRACT: dict[str, tuple[tuple[str, ...], bool]] = {
    "x1_normalized.csv": (
        ("product_id", "bar_start", "close", "index_100", "base_bar_start", "base_close"), False
    ),
    "x2_rolling_corr.csv": (("product_a", "product_b", "bar_start", "n_obs", "corr"), False),
    "x3_rolling_vol.csv": (("product_id", "bar_start", "n_obs", "std_10s", "rv_window"), False),
    "x4_corr_by_freq.csv": (("freq_s", "product_a", "product_b", "n_obs", "corr"), False),
    "x5_activity_vs_vol.csv": (
        ("product_id", "n_bars_with_return", "mean_ticks_per_bar", "std_10s",
         "corr_ticks_absret", "n_obs"),
        False,
    ),
    "x6_drawdown.csv": (
        ("product_id", "n_bars", "peak_bar_start", "peak_close", "trough_bar_start",
         "trough_close", "max_drawdown_pct"),
        False,
    ),
}  # fmt: skip
# Las que traen una serie de tiempo en `bar_start` (se lee como UTC).
EXTRA_SERIES = ("x1_normalized.csv", "x2_rolling_corr.csv", "x3_rolling_vol.csv")


def extra_path(name: str, bundle: Any = None) -> Path:
    """Ruta de un archivo de extras de la corrida; `ExtraMissing` si la corrida no los trae."""
    directory = resolve(bundle).extra
    if directory is None:
        raise ExtraMissing("esta grabación no trae los análisis adicionales (x1–x6)")
    path = directory / name
    if not path.is_file():
        raise ExtraMissing(f"esta grabación no trae {name} ({rel(directory)})")
    return path


def load_extra_csv(name: str, bundle: Any = None) -> pd.DataFrame:
    """Un CSV de `analytics_extra.py` tal cual, validado contra `EXTRA_CSV_CONTRACT`."""
    path = extra_path(name, bundle)
    try:
        frame = pd.read_csv(path)
    except pd.errors.EmptyDataError:
        raise InvalidSource(f"{rel(path)} está vacío (ni siquiera encabezado)") from None
    columns, may_be_empty = EXTRA_CSV_CONTRACT.get(name, ((), True))
    missing = [c for c in columns if c not in frame.columns]
    if missing:
        raise InvalidSource(f"{rel(path)}: faltan columnas {', '.join(missing)}")
    if frame.empty and not may_be_empty:
        raise InvalidSource(f"{rel(path)}: sin filas")
    if name in EXTRA_SERIES:
        frame = _utc_column(frame, "bar_start")
    return frame


def load_extra_json(name: str = "analytics_extra_meta.json", bundle: Any = None) -> dict[str, Any]:
    """`analytics_extra_meta.json` (parámetros de las ventanas y frecuencias) de la corrida."""
    return load_json(extra_path(name, bundle))
