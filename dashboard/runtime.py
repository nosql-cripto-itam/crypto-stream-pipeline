"""Accesores con caché acotada y el cálculo del modo (grabado / conectado / en vivo).

- Archivos versionados: `cache_data` con la fecha de modificación en la clave, sin TTL.
- Cassandra: TTL de 5 s (el colector publica su estado cada 5 s); el sondeo TCP, 3 s.
- Una sola instancia de `LiveClient` por proceso (`cache_resource`), con roles de solo lectura.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

import streamlit as st

from dashboard import data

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
def capture() -> data.Capture:
    return data.load_capture()


@st.cache_data(show_spinner=False)
def experiments():
    return data.load_experiments()


@st.cache_data(show_spinner=False)
def reconcile():
    return data.load_reconcile()


@st.cache_data(show_spinner=False)
def trace_sections():
    return data.parse_trace_md()


@st.cache_data(show_spinner=False)
def etl_summary():
    return data.load_json(data.RESULTS / "etl_summary.json")


@st.cache_resource(show_spinner=False)
def journal_index():
    """Índice del diario local; se arma una vez por proceso (≈1 s)."""
    try:
        return data.build_journal_index(data.journal_dir()), None
    except data.SourceMissing as exc:
        return None, str(exc)


@st.cache_resource(show_spinner=False)
def live_client() -> data.LiveClient:
    return data.LiveClient()


@st.cache_data(ttl=3, show_spinner=False)
def node_probe() -> list[data.NodeProbe]:
    return data.probe_nodes()


@st.cache_resource(show_spinner=False)
def _last_good() -> dict[str, Any]:
    """Última foto válida (por proceso), para no parpadear a GRABADO por un timeout aislado."""
    return {}


GRACE_S = 30.0


@st.cache_data(ttl=5, show_spinner=False)
def live_snapshot() -> dict[str, Any]:
    """Una foto del estado vivo, compartida por todas las vistas durante 5 s.

    Si ningún puerto CQL responde, ni siquiera intenta conectar (respuesta inmediata).
    Los errores llegan ya saneados (`describe_error`): sin trazas ni credenciales.
    """
    snap: dict[str, Any] = {"fetched_at": datetime.now(UTC), "probe": node_probe()}
    if not any(n.reachable for n in snap["probe"]):
        snap["error"] = "ningún puerto CQL responde en 127.0.0.1:19041–19043"
        return snap
    client = live_client()
    last = _last_good()
    try:
        snap["status"] = client.status()
        snap["status_at"] = snap["fetched_at"]
    except data.SourceMissing as exc:
        age = (snap["fetched_at"] - last["status_at"]).total_seconds() if last else None
        if age is None or age > GRACE_S:
            snap["error"] = str(exc)
            return snap
        # Se reutiliza la lectura previa (≤30 s) y se avisa. La frescura sigue midiéndose con
        # `updated_at` contra el reloj actual, así que esto nunca vuelve «vivo» un dato viejo.
        snap.update(status=last["status"], status_at=last["status_at"], degraded=str(exc))
    try:
        snap["latest"] = client.latest()
        snap["latest_at"] = snap["fetched_at"]
    except data.SourceMissing as exc:
        if (
            last.get("latest") is not None
            and (snap["fetched_at"] - last["latest_at"]).total_seconds() <= GRACE_S
        ):
            snap.update(latest=last["latest"], latest_at=last["latest_at"], degraded=str(exc))
        else:
            snap["latest_error"] = str(exc)
    if "degraded" not in snap:
        last.update(snap)
    return snap


def forced_recorded() -> bool:
    return bool(st.session_state.get(FORCE_KEY, False))


def collector_freshness(snap: dict[str, Any], now: datetime):
    """Frescura del colector más reciente en `collector_status` (puede haber varios)."""
    rows = (snap.get("status") or {}).get("collectors") or []
    if not rows:
        return data.Freshness.NONE, None, None
    row = max(rows, key=lambda r: r["updated_at"] or datetime.min)
    state, age = data.classify_freshness(row["updated_at"], now)
    return state, age, row


def newest_tick(snap: dict[str, Any], now: datetime):
    latest = snap.get("latest") or {}
    times = [r["event_time"] for r in latest.values() if r]
    if not times:
        return data.Freshness.NONE, None
    return data.classify_freshness(max(times), now, data.TICK_MAX_AGE_S)


def current() -> tuple[data.Mode, dict[str, Any]]:
    """Modo global y la foto en vivo que lo justifica (vacía en modo forzado)."""
    if forced_recorded():
        mode = data.overall_mode(
            forced_recorded=True,
            cassandra_ok=False,
            collector=data.Freshness.NONE,
            newest_tick=data.Freshness.NONE,
        )
        return mode, {}
    snap = live_snapshot()
    now = datetime.now(UTC)
    collector, _, _ = collector_freshness(snap, now)
    tick, _ = newest_tick(snap, now)
    mode = data.overall_mode(
        forced_recorded=False,
        cassandra_ok="status" in snap,
        collector=collector,
        newest_tick=tick,
    )
    if mode.kind is data.ModeKind.RECORDED and snap.get("error"):
        mode = data.Mode(mode.kind, mode.label, f"Cassandra no disponible: {snap['error']}")
    elif snap.get("degraded"):
        age = (now - snap["status_at"]).total_seconds()
        mode = data.Mode(
            mode.kind,
            mode.label,
            f"{mode.detail} · última lectura falló ({snap['degraded']}); datos de {data.human_age(age)}",
        )
    return mode, snap
