"""Accesores con caché acotada y el cálculo del modo (grabado / conectado / en vivo).

- Archivos versionados: `cache_data` con la fecha de modificación en la clave, sin TTL.
- Cassandra: una observación (`live.LiveClient.observe`) con TTL de 5 s, compartida por todas las
  vistas; el sondeo TCP, 3 s. El colector publica su estado cada 5 s.
- Una sola instancia de `LiveClient` por proceso (`cache_resource`), con roles de solo lectura.
"""

from __future__ import annotations

import os
from datetime import UTC, datetime
from typing import Any

import streamlit as st

from dashboard import data, live

FORCE_KEY = "forced_recorded"


def _mtime(*paths) -> tuple[float, ...]:
    return tuple(p.stat().st_mtime if p.exists() else 0.0 for p in paths)


@st.cache_data(show_spinner=False)
def _bars(stamp):
    return data.load_bars()


def bars():
    return _bars(_mtime(data.RESULTS / "bars_10s.csv"))


@st.cache_data(show_spinner=False)
def _csv(name: str, stamp):
    return data.load_csv(name)


def csv(name: str):
    return _csv(name, _mtime(data.RESULTS / name))


@st.cache_data(show_spinner=False)
def _series(name: str, stamp):
    return data.load_series(name)


def series(name: str):
    return _series(name, _mtime(data.RESULTS / name))


@st.cache_data(show_spinner=False)
def _capture(stamp) -> data.Capture:
    return data.load_capture()


def capture() -> data.Capture:
    return _capture(_mtime(data.CAPTURE_REPORT, data.RESULTS / "etl_summary.json"))


@st.cache_data(show_spinner=False)
def _experiments(stamp):
    return data.load_experiments()


def experiments():
    return _experiments(
        _mtime(
            data.EVIDENCE / "cassandra_node_down.txt",
            data.EVIDENCE / "cassandra_two_nodes_down.txt",
        )
    )


@st.cache_data(show_spinner=False)
def _reconcile(stamp):
    return data.load_reconcile()


def reconcile():
    return _reconcile(
        _mtime(
            data.EVIDENCE / "reconcile_capture_before_replay.json",
            data.EVIDENCE / "reconcile_capture.json",
        )
    )


@st.cache_data(show_spinner=False)
def _trace_sections(stamp):
    return data.parse_trace_md()


def trace_sections():
    return _trace_sections(_mtime(data.TRACE_MD))


@st.cache_data(show_spinner=False)
def _etl_summary(stamp):
    return data.load_json(data.RESULTS / "etl_summary.json")


def etl_summary():
    return _etl_summary(_mtime(data.RESULTS / "etl_summary.json"))


@st.cache_resource(show_spinner=False)
def _journal_index(stamp):
    return data.build_journal_index(data.journal_dir())


def journal_index():
    """Índice del diario local (≈1 s la primera vez). Un fallo no se guarda en caché."""
    try:
        directory = data.journal_dir()
        files = sorted(directory.glob("*.ndjson")) if directory.is_dir() else []
        return _journal_index(_mtime(directory, *files)), None
    except data.SourceMissing as exc:
        return None, str(exc)


@st.cache_resource(show_spinner=False)
def live_client() -> live.LiveClient:
    return live.LiveClient()


@st.cache_data(ttl=3, show_spinner=False)
def node_probe() -> list[live.NodeProbe]:
    return live.probe_nodes()


@st.cache_resource(show_spinner=False)
def _last_good() -> dict[str, Any]:
    """Últimas lecturas válidas (por proceso), para no parpadear a GRABADO por un fallo aislado."""
    return {}


@st.cache_data(ttl=5, show_spinner=False)
def recent_ticks(product: str):
    """Ticks de los últimos 15 min de un producto (solo en modo EN VIVO), 5 s de caché."""
    return live_client().recent_ticks(product)


def live_snapshot() -> live.LiveSnapshot:
    """Foto viva; cualquier fallo inesperado degrada a GRABADO en lugar de tumbar la página."""
    try:
        return _live_snapshot()
    except Exception as exc:
        return live.LiveSnapshot(
            fetched_at=datetime.now(UTC), status_error=data.describe_error(exc)
        )


@st.cache_data(ttl=5, show_spinner=False)
def _live_snapshot() -> live.LiveSnapshot:
    """Una observación compartida por todas las vistas y sesiones durante 5 s.

    Si ningún puerto CQL acepta TCP, ni siquiera intenta conectar (respuesta inmediata). Si una
    lectura falla, se rellena con la última válida (≤30 s) y queda marcada como reutilizada: el
    modo deja de ser EN VIVO (`data.overall_mode`).
    """
    probe = node_probe()
    if not any(n.reachable for n in probe):
        return live.LiveSnapshot(
            fetched_at=datetime.now(UTC),
            probe=probe,
            status_error="ningún puerto CQL responde en 127.0.0.1:19041–19043",
            latest_error="ningún puerto CQL responde",
        )
    snap = live_client().observe(probe)
    return live.merge_last_good(snap, _last_good())


def forced_recorded() -> bool:
    if FORCE_KEY not in st.session_state:
        # `bash scripts/dashboard.sh grabado` arranca cada sesión nueva en modo grabado.
        st.session_state[FORCE_KEY] = os.environ.get("CB_DASHBOARD_RECORDED") == "1"
    return bool(st.session_state.get(FORCE_KEY, False))


def current() -> tuple[data.Mode, live.LiveSnapshot | None]:
    """Modo global y la observación que lo justifica (None en modo forzado: no se toca la red)."""
    if forced_recorded():
        return live.snapshot_mode(None, datetime.now(UTC), forced=True), None
    snap = live_snapshot()
    return live.snapshot_mode(snap, datetime.now(UTC), forced=False), snap
