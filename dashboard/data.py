"""Acceso a datos del dashboard, separado de la presentación.

Dos fuentes, y nunca se mezclan sin etiqueta:

- **Grabada:** archivos versionados (`results/`, `evidence/`, `docs/TRACE.md`) y, si existen en
  el disco local, el diario y el lago (`data/`, no versionado). Siempre se presentan como
  históricos.
- **En vivo:** lecturas de solo lectura contra el clúster propio con los roles `cb_monitor`
  (estado del colector) y `cb_analytics` (último precio, partición actual). Nunca con
  `cb_admin`, nunca un escaneo completo de la tabla y nunca escrituras.

Este módulo no importa Streamlit, así que se prueba sin servidor. La caché vive en las vistas.
"""

from __future__ import annotations

import contextlib
import csv
import json
import logging
import math
import re
import socket
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from pathlib import Path
from typing import Any

import pandas as pd

from coinbase_pipeline import config
from coinbase_pipeline.store import bucket_start

log = logging.getLogger(__name__)

ROOT = Path(__file__).resolve().parent.parent
# `.env` se carga una vez y sin pisar el entorno: CB_CASSANDRA_HOSTS debe valer también para el
# sondeo TCP, no solo para las sesiones.
try:
    config.load_dotenv(ROOT / ".env")
except OSError:
    log.warning("no se pudo leer .env; se usan las variables del entorno")
RESULTS = ROOT / "results"
EVIDENCE = ROOT / "evidence"
TRACE_MD = ROOT / "docs" / "TRACE.md"
LAKE = ROOT / "data" / "lake"
CAPTURE_REPORT = EVIDENCE / "collect_20261123T184518Z.json"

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


# ---------------------------------------------------------------------------------------------
# Frescura y modo
# ---------------------------------------------------------------------------------------------


class Freshness(StrEnum):
    LIVE = "EN VIVO"
    STALE = "DETENIDO"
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
) -> Mode:
    """Modo global: el más conservador. «En vivo» exige colector fresco Y ticks frescos.

    Fuera de «en vivo», la etiqueta nombra la señal que falló; no se afirma que el colector se
    detuvo si lo que falta son los ticks o la lectura de precios.
    """
    if forced_recorded:
        return Mode(ModeKind.RECORDED, "GRABADO", "Modo grabado forzado desde la barra lateral")
    if not cassandra_ok:
        return Mode(ModeKind.RECORDED, "GRABADO", "Cassandra no disponible: evidencia histórica")
    if collector is Freshness.LIVE and newest_tick is Freshness.LIVE:
        return Mode(ModeKind.LIVE, "EN VIVO", "Colector activo y ticks recientes en Cassandra")
    if collector is Freshness.NONE:
        return Mode(ModeKind.CONNECTED, "CONECTADO · SIN COLECTOR", "collector_status está vacío")
    if collector is not Freshness.LIVE:
        return Mode(
            ModeKind.CONNECTED,
            "CONECTADO · COLECTOR DETENIDO",
            "Cassandra responde; el colector no publica estado desde hace >15 s",
        )
    if prices_failed:
        return Mode(
            ModeKind.CONNECTED,
            "CONECTADO · LECTURA DE PRECIOS FALLÓ",
            "El colector publica estado, pero no se pudo leer el último tick",
        )
    return Mode(
        ModeKind.CONNECTED,
        "CONECTADO · SIN TICKS RECIENTES",
        "El colector publica estado, pero el tick más reciente tiene >30 s",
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
    return json.loads(_require(path).read_text(encoding="utf-8"))


def load_csv(name: str) -> pd.DataFrame:
    """Un CSV de `results/` tal cual lo escribió Spark (sin recalcular nada)."""
    return pd.read_csv(_require(RESULTS / name))


def _utc_column(frame: pd.DataFrame, column: str) -> pd.DataFrame:
    frame[column] = pd.to_datetime(frame[column]).dt.tz_localize("UTC")
    return frame


def load_bars() -> pd.DataFrame:
    """Barras gold de 10 s (`results/bars_10s.csv`). Las vacías conservan `close` nulo."""
    return _utc_column(load_csv("bars_10s.csv"), "bar_start").sort_values(
        ["product_id", "bar_start"]
    )


def load_series(name: str) -> pd.DataFrame:
    return _utc_column(load_csv(name), "bar_start")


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
    gaps: int
    duplicates: int
    reconnects: int
    write_latency_ms: dict[str, float]
    max_queue_depth: int
    written_live: int
    pending_for_replay: int


def load_capture() -> Capture:
    """Resumen de la captura real de 12 min (colector + ETL), desde la evidencia versionada."""
    report = load_json(CAPTURE_REPORT)
    etl = load_json(RESULTS / "etl_summary.json")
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
        gaps=sum(c["gaps"] for c in continuity.values()),
        duplicates=sum(c["duplicates"] for c in continuity.values()),
        reconnects=report["connection"]["reconnects"],
        write_latency_ms=ingestion["write_latency_ms"],
        max_queue_depth=ingestion["max_queue_depth"],
        written_live=ingestion["written_ok"],
        pending_for_replay=ingestion["pending_total_for_replay"],
    )


def market_summary(bars: pd.DataFrame) -> pd.DataFrame:
    """Por activo: último cierre, cambio en la ventana, spread mediano por barra y n de ticks.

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
                "first_close": float(first["close"]),
                "change_pct": (float(last["close"]) / float(first["close"]) - 1) * 100,
                "n_ticks": int(sub["n_ticks"].sum()),
                "n_bars": len(sub),
            }
        )
    return pd.DataFrame(rows)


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


def load_experiments() -> dict[str, FaultExperiment]:
    return {
        "Experimento 1 · un nodo caído": parse_fault_log(EVIDENCE / "cassandra_node_down.txt"),
        "Experimento 2 · dos nodos caídos": parse_fault_log(
            EVIDENCE / "cassandra_two_nodes_down.txt"
        ),
    }


def load_reconcile() -> pd.DataFrame:
    """Diario vs Cassandra por producto, antes y después del replay (evidencia de `cb reconcile`)."""
    before = load_json(EVIDENCE / "reconcile_capture_before_replay.json")
    after = load_json(EVIDENCE / "reconcile_capture.json")
    rows = []
    for product in PRODUCTS:
        b, a = before["by_product"].get(product), after["by_product"].get(product)
        if not b or not a:
            continue
        rows.append(
            {
                "product_id": product,
                "journal": b["journal"],
                "cassandra_before": b["cassandra"],
                "missing_before": b["journal"] - b["cassandra"],
                "cassandra_after": a["cassandra"],
                "missing_after": a["journal"] - a["cassandra"],
            }
        )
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


def parse_trace_md(path: Path = TRACE_MD) -> dict[int, TraceSection]:
    """Secciones de `docs/TRACE.md`: texto, bloque JSON y tabla `columna | valor`, sin reinterpretar."""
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


def journal_dir() -> Path:
    """Directorio del diario de la captura, según la evidencia de reconcile."""
    return ROOT / load_json(EVIDENCE / "reconcile_capture.json")["journal_dir"]


@dataclass(frozen=True)
class JournalHit:
    file: str
    line: int
    received_at: str
    connection: int
    raw: str


def build_journal_index(directory: Path) -> dict[tuple[str, int], JournalHit]:
    """Índice `(product_id, trade_id)` → línea del diario. Se arma una vez (≈16 k entradas).

    Solo mira el `type` y la identidad del ticker; la validación completa ya la hizo el colector.
    Si un ticker se repitió (reconexión), queda la primera aparición.
    """
    if not directory.is_dir():
        raise SourceMissing(f"No existe {rel(directory)} (data/ no se versiona)")
    index: dict[tuple[str, int], JournalHit] = {}
    for path in sorted(directory.glob("*.ndjson")):
        with path.open(encoding="utf-8") as fh:
            for number, line in enumerate(fh, start=1):
                try:
                    record = json.loads(line)
                    message = json.loads(record["raw"])
                except (ValueError, KeyError, TypeError):
                    continue  # línea parcial o corrupta: el diario la tolera, el índice también
                if message.get("type") != "ticker" or "trade_id" not in message:
                    continue
                key = (message.get("product_id"), int(message["trade_id"]))
                index.setdefault(
                    key,
                    JournalHit(
                        rel(path),
                        number,
                        record.get("received_at", ""),
                        record.get("connection", 0),
                        record["raw"],
                    ),
                )
    return index


def read_silver(product: str, trade_id: int, lake: Path = LAKE) -> dict[str, Any] | None:
    """Fila silver del evento (Parquet particionado por producto). None si no está."""
    import pyarrow.dataset as ds  # viene con Streamlit; solo hace falta si existe el lago

    base = lake / "silver" / "ticks"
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
    silver_reader=read_silver,
) -> list[TraceStage]:
    """Recorre las capas con lo que haya disponible. Cada etapa dice de dónde sale o por qué falta.

    Gold y métricas salen de `results/` (versionado) y funcionan siempre. Las fórmulas de la
    contribución a Q1 son las mismas de `spark_jobs/trace.py`.
    """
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
                    "latencia_recepcion_ms": None if latency_ms is None else round(latency_ms, 1),
                },
                raw=hit.raw,
            )
        )
    else:
        reason = journal_error or "el evento no aparece en el diario"
        stages.append(TraceStage("journal", "Diario durable", False, "data/journal", note=reason))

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
                TraceStage("silver", "Silver", False, "data/lake/silver", note="evento no hallado")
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
                    "data/lake/silver/ticks (Parquet)",
                    {k: _fmt(silver[k]) for k in keep if k in silver},
                )
            )
    except SourceMissing as exc:
        stages.append(TraceStage("silver", "Silver", False, "data/lake/silver", note=str(exc)))

    # 4. Gold: la barra cuyo rango de trade_id contiene al evento
    prod_bars = bars[bars["product_id"] == product]
    bar = prod_bars[
        (prod_bars["first_trade_id"] <= trade_id) & (prod_bars["last_trade_id"] >= trade_id)
    ]
    if bar.empty:
        stages.append(
            TraceStage("gold", "Gold · barra 10 s", False, "results/bars_10s.csv", note="sin barra")
        )
        return stages
    b = bar.iloc[0]
    is_close = int(b["last_trade_id"]) == trade_id
    stages.append(
        TraceStage(
            "gold",
            "Gold · barra 10 s",
            True,
            "results/bars_10s.csv",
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
            "results/q1_volatility.csv · q3_zscore_series.csv · q5_ma_series.csv",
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


# ---------------------------------------------------------------------------------------------
# Fuentes en vivo (solo lectura)
# ---------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class NodeProbe:
    name: str
    host: str
    port: int
    reachable: bool
    latency_ms: float | None


def probe_nodes(timeout: float = 0.5) -> list[NodeProbe]:
    """¿Acepta conexiones el puerto CQL de cada nodo? Sin credenciales, sin Docker.

    Es la señal más barata y honesta disponible: un puerto abierto no garantiza que el nodo esté
    `UN` en el anillo, y así se rotula en la interfaz.
    """
    import time

    try:
        targets = config.hosts()
    except ValueError:  # CB_CASSANDRA_HOSTS mal formado: se trata como inalcanzable
        return [NodeProbe(name, "?", 0, False, None) for name in NODES]
    out = []
    for name, (host, port) in zip(NODES, targets, strict=False):
        started = time.perf_counter()
        try:
            with socket.create_connection((host, port), timeout=timeout):
                out.append(
                    NodeProbe(name, host, port, True, (time.perf_counter() - started) * 1000)
                )
        except OSError:
            out.append(NodeProbe(name, host, port, False, None))
    return out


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


class LiveClient:
    """Sesiones de solo lectura reutilizables (una por rol). Nunca usa `cb_admin`."""

    ROLES = ("monitor", "analytics")

    def __init__(self, timeout: float = 4.0) -> None:
        self.timeout = timeout
        self._clusters: dict[str, Any] = {}
        self._sessions: dict[str, Any] = {}
        self._statements: dict[tuple[int, str], Any] = {}
        config.load_dotenv(ROOT / ".env")

    def session(self, role: str):
        if role not in self.ROLES:
            raise ValueError(f"rol no permitido en el dashboard: {role}")
        if role not in self._sessions:
            try:
                user, password = config.credentials(role)
            except SystemExit as exc:  # config.credentials avisa con SystemExit
                raise SourceMissing(str(exc)) from None
            cluster, session = self._connect(user, password)
            self._clusters[role], self._sessions[role] = cluster, session
        return self._sessions[role]

    def _connect(self, user: str, password: str):
        """Como `store.connect`, pero pensado para lecturas de un tablero, no para ingesta.

        Sin token-aware y con ejecución especulativa: si una réplica tarda >300 ms (p. ej. un
        nodo recién reiniciado que acepta TCP pero no responde), la misma lectura idempotente se
        envía al siguiente nodo en lugar de esperar al timeout. La consistencia no cambia.
        """
        from cassandra import ConsistencyLevel
        from cassandra.auth import PlainTextAuthProvider
        from cassandra.cluster import EXEC_PROFILE_DEFAULT, Cluster, ExecutionProfile
        from cassandra.connection import DefaultEndPoint
        from cassandra.policies import ConstantSpeculativeExecutionPolicy, DCAwareRoundRobinPolicy

        profile = ExecutionProfile(
            load_balancing_policy=DCAwareRoundRobinPolicy(local_dc="dc1"),
            speculative_execution_policy=ConstantSpeculativeExecutionPolicy(0.3, 2),
            consistency_level=ConsistencyLevel.LOCAL_QUORUM,
            request_timeout=self.timeout,
        )
        cluster = Cluster(
            contact_points=[DefaultEndPoint(h, p) for h, p in config.hosts()],
            auth_provider=PlainTextAuthProvider(user, password),
            execution_profiles={EXEC_PROFILE_DEFAULT: profile},
            # Abrir conexión con un nodo sano tarda <0.5 s; esperar más solo retrasa la
            # primera carga cuando un nodo acepta TCP pero no completa el saludo CQL.
            connect_timeout=2.0,
            protocol_version=5,
        )
        return cluster, cluster.connect()

    def _prepared(self, session, cql: str):
        """Sentencia preparada una vez por sesión y marcada idempotente (solo SELECT)."""
        key = (id(session), cql)
        if key not in self._statements:
            statement = session.prepare(cql)
            statement.is_idempotent = True  # habilita la ejecución especulativa
            self._statements[key] = statement
        return self._statements[key]

    def reset(self, role: str | None = None) -> None:
        for name in [role] if role else list(self._clusters):
            cluster = self._clusters.pop(name, None)
            session = self._sessions.pop(name, None)
            self._statements = {k: v for k, v in self._statements.items() if k[0] != id(session)}
            if cluster is not None:
                with contextlib.suppress(Exception):  # cerrar una sesión rota no debe fallar
                    cluster.shutdown()

    # Errores de conexión: la sesión se descarta. Un timeout aislado no la invalida (otras vistas
    # la están usando en paralelo) y merece un reintento: con el host local cargado, el driver ha
    # agotado 3 s esporádicamente aunque el nodo responda en milisegundos.
    _RESET_ON = frozenset({"NoHostAvailable", "AuthenticationFailed", "ConnectionShutdown"})
    _RETRY_ON = frozenset({"OperationTimedOut", "ReadTimeout"})

    def _run(self, role: str, fn, attempts: int = 2):
        for attempt in range(attempts):
            try:
                return fn(self.session(role))
            except SourceMissing:
                raise
            except Exception as exc:
                name = type(exc).__name__
                # El detalle va al registro del servidor (terminal local), nunca a la interfaz.
                log.warning(
                    "lectura en vivo como cb_%s falló (intento %d): %r", role, attempt + 1, exc
                )
                if name in self._RESET_ON:
                    self.reset(role)
                if name not in self._RETRY_ON or attempt + 1 == attempts:
                    raise SourceMissing(describe_error(exc)) from None
        raise AssertionError("inalcanzable")

    def status(self) -> dict[str, Any]:
        """Estado del colector y del clúster, como `cb_monitor`."""

        def read(session) -> dict[str, Any]:
            rows = [
                r._asdict()
                for r in session.execute(
                    self._prepared(session, "SELECT * FROM crypto.collector_status")
                )
            ]
            local = session.execute(
                self._prepared(
                    session, "SELECT release_version, data_center, cluster_name FROM system.local"
                )
            ).one()
            peers = list(
                session.execute(self._prepared(session, "SELECT peer FROM system.peers_v2"))
            )
            pools = session.get_pool_state()
            hosts = [
                (str(h.endpoint), bool(h.is_up), int((pools.get(h) or {}).get("open_count", 0)))
                for h in session.cluster.metadata.all_hosts()
            ]
            return {
                "collectors": rows,
                "release_version": local.release_version,
                "data_center": local.data_center,
                "cluster_name": local.cluster_name,
                "peers": len(peers),
                "driver_hosts": hosts,
            }

        return self._run("monitor", read)

    def latest(self) -> dict[str, dict[str, Any] | None]:
        """Último tick por producto con ≤2 lecturas puntuales (el patrón de `store.latest_price`).

        Misma consulta que `cb latest`; se prepara aquí para marcarla idempotente.
        """
        cql = (
            "SELECT product_id, event_time, trade_id, price, best_bid, best_ask, received_at "
            f"FROM {config.KEYSPACE}.ticks_by_product_bucket "
            "WHERE product_id = ? AND bucket_start = ? LIMIT 1"
        )

        def read(session) -> dict[str, dict[str, Any] | None]:
            statement = self._prepared(session, cql)
            current = bucket_start(datetime.now(UTC))
            out: dict[str, dict[str, Any] | None] = {}
            for product in PRODUCTS:
                out[product] = None
                for bucket in (current, current - timedelta(minutes=15)):
                    row = session.execute(statement, (product, bucket)).one()
                    if row is not None:
                        out[product] = dict(row._asdict(), bucket_start=bucket)
                        break
            return out

        return self._run("analytics", read)

    def recent_ticks(
        self, product: str, minutes: int = 15, limit: int = 30000
    ) -> tuple[pd.DataFrame, bool]:
        """Ticks de UN producto en los últimos `minutes`: rango por `event_time` en ≤2 particiones.

        El rango se acota por tiempo (no por número de filas), así la ventana es completa. `limit`
        es solo un tope de seguridad (~30 min de BTC a 15 ev/s); devuelve si se alcanzó.
        """
        now = datetime.now(UTC)
        since = now - timedelta(minutes=minutes)
        current = bucket_start(now)

        def read(session) -> tuple[pd.DataFrame, bool]:
            statement = self._prepared(
                session,
                "SELECT event_time, trade_id, price, best_bid, best_ask "
                f"FROM {config.KEYSPACE}.ticks_by_product_bucket "
                "WHERE product_id = ? AND bucket_start = ? AND event_time >= ? LIMIT ?",
            )
            rows, capped = [], False
            for bucket in (current, current - timedelta(minutes=15)):
                part = [
                    r._asdict() for r in session.execute(statement, (product, bucket, since, limit))
                ]
                capped |= len(part) >= limit
                rows += part
            return pd.DataFrame(rows), capped

        frame, capped = self._run("analytics", read)
        if frame.empty:
            return frame, capped
        frame["event_time"] = pd.to_datetime(frame["event_time"]).dt.tz_localize("UTC")
        return frame.sort_values("event_time"), capped

    def tick(self, product: str, trade_id: int, event_time_iso: str) -> dict[str, Any] | None:
        """Lectura puntual con la clave primaria completa (requiere conocer `event_time`)."""
        event_time = datetime.fromisoformat(event_time_iso.replace("Z", "+00:00"))

        def read(session) -> dict[str, Any] | None:
            statement = self._prepared(
                session,
                "SELECT product_id, bucket_start, event_time, trade_id, event_time_us, price, "
                "received_at, connection, ingest_run_id, raw_json "
                f"FROM {config.KEYSPACE}.ticks_by_product_bucket "
                "WHERE product_id = ? AND bucket_start = ? AND event_time = ? AND trade_id = ?",
            )
            row = session.execute(
                statement, (product, bucket_start(event_time), event_time, trade_id)
            ).one()
            return row._asdict() if row else None

        return self._run("analytics", read)


def csv_rows(path: Path) -> list[dict[str, str]]:
    """Lectura textual de un CSV (para pruebas de fidelidad sin pasar por pandas)."""
    with _require(path).open(encoding="utf-8") as fh:
        return list(csv.DictReader(fh))
