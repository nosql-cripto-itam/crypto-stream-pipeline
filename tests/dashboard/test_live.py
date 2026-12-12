"""Contrato del modo en vivo: estados, presupuesto de tiempo, ciclo de vida de sesiones y quórum.

Sin clúster: los fallos de red se reproducen con sockets locales reales que aceptan TCP y nunca
hablan CQL (el síntoma de L14), y la lógica de modo se prueba con observaciones construidas.
"""

from __future__ import annotations

import contextlib
import os
import socket
import threading
import time
from datetime import UTC, datetime, timedelta

import pytest

pytest.importorskip("streamlit")

from dashboard import data, live

NOW = datetime(2026, 12, 11, 20, 0, tzinfo=UTC)
PROBE_OK = [live.NodeProbe("cb-cassandra-1", "127.0.0.1", 19041, True, 0.2)]


def _status(updated_s_ago: float = 2, run_id: str = "collect-A") -> dict:
    return {
        "collectors": [
            {"run_id": run_id, "updated_at": NOW - timedelta(seconds=updated_s_ago), "pending": 0}
        ],
        "release_version": "5.0.9",
        "data_center": "dc1",
        "driver_hosts": [],
    }


def _latest(event_s_ago: float = 1, run_id: str = "collect-A") -> dict:
    tick = {"event_time": NOW - timedelta(seconds=event_s_ago), "price": 1, "ingest_run_id": run_id}
    return {p: (tick if p == "BTC-USD" else None) for p in data.PRODUCTS}


def _ok(**kw) -> live.LiveSnapshot:
    base = dict(
        fetched_at=NOW,
        probe=PROBE_OK,
        status=_status(),
        status_at=NOW,
        latest=_latest(),
        latest_at=NOW,
        quorum=live.QuorumRead(True, "lectura de collector_status a LOCAL_QUORUM", "puerto 19041"),
    )
    base.update(kw)
    return live.LiveSnapshot(**base)


def _mode(snap, now=NOW):
    return live.snapshot_mode(snap, now, forced=False)


# --- A. Una lectura fallida nunca se presenta como observación viva ------------------------------


def test_healthy_observation_is_live():
    assert _mode(_ok()).kind is data.ModeKind.LIVE


def test_failed_read_reusing_recent_data_is_not_live():
    """La regresión de la fase 3A: antes, la foto reutilizada (≤30 s) mantenía EN VIVO."""
    store: dict = {}
    live.merge_last_good(_ok(), store)  # lectura buena: queda guardada
    later = NOW + timedelta(seconds=5)
    failed = live.LiveSnapshot(
        fetched_at=later,
        probe=PROBE_OK,
        status_error="tiempo de espera agotado",
        latest_error="tiempo de espera agotado",
    )
    merged = live.merge_last_good(failed, store)
    # Los datos sí se muestran (marcados) y siguen dentro de los umbrales de frescura...
    assert merged.status is not None and merged.status_at == NOW and merged.reused
    # ...pero el modo nombra el fallo actual y nunca dice EN VIVO.
    mode = _mode(merged, later)
    assert mode.kind is data.ModeKind.CONNECTED
    assert mode.label == "CONECTADO · LECTURA ACTUAL FALLÓ"
    assert "tiempo de espera agotado" in mode.detail and "hace 5 s" in mode.detail


def test_partial_failure_of_prices_alone_is_not_live():
    store: dict = {}
    live.merge_last_good(_ok(), store)
    snap = live.merge_last_good(_ok(latest=None, latest_at=None, latest_error="x"), store)
    assert snap.latest is not None  # reutilizado
    assert _mode(snap).kind is data.ModeKind.CONNECTED


def test_reused_data_expires_after_grace_and_mode_becomes_recorded():
    store: dict = {}
    live.merge_last_good(_ok(), store)
    late = NOW + timedelta(seconds=live.GRACE_S + 1)
    snap = live.merge_last_good(
        live.LiveSnapshot(fetched_at=late, probe=PROBE_OK, status_error="ningún nodo respondió"),
        store,
    )
    assert snap.status is None
    mode = _mode(snap, late)
    assert mode.kind is data.ModeKind.RECORDED and "ningún nodo respondió" in mode.detail


def test_recovery_after_a_failed_cycle_returns_to_live():
    store: dict = {}
    live.merge_last_good(_ok(), store)
    live.merge_last_good(live.LiveSnapshot(fetched_at=NOW, status_error="x"), store)
    assert _mode(live.merge_last_good(_ok(), store)).kind is data.ModeKind.LIVE


def test_connecting_without_data_is_recorded_and_says_so():
    snap = live.LiveSnapshot(fetched_at=NOW, probe=PROBE_OK, connecting=True, status_error="c")
    mode = _mode(snap)
    assert mode.kind is data.ModeKind.RECORDED and mode.label == "GRABADO · CONECTANDO"


def test_ticks_from_a_run_without_active_collector_are_not_live():
    snap = _ok(latest=_latest(run_id="replay-old"))
    mode = _mode(snap)
    assert mode.kind is data.ModeKind.CONNECTED and "OTRA CORRIDA" in mode.label


def test_future_collector_timestamp_is_not_live():
    snap = _ok(status=_status(updated_s_ago=-300))
    mode = _mode(snap)
    assert mode.kind is data.ModeKind.CONNECTED and "marca en el futuro" in mode.detail


def test_future_tick_timestamp_is_not_live():
    assert _mode(_ok(latest=_latest(event_s_ago=-120))).kind is data.ModeKind.CONNECTED


def test_empty_latest_names_the_missing_ticks():
    snap = _ok(latest=dict.fromkeys(data.PRODUCTS))
    mode = _mode(snap)
    assert mode.kind is data.ModeKind.CONNECTED and "dos últimas cubetas" in mode.detail


def test_stale_collector_reports_its_age():
    mode = _mode(_ok(status=_status(updated_s_ago=600)))
    assert mode.label == "CONECTADO · COLECTOR DETENIDO" and "hace 10 min" in mode.detail


def test_collector_rows_without_updated_at_do_not_crash():
    status = _status()
    status["collectors"].append({"run_id": "x", "updated_at": None})
    assert _mode(_ok(status=status)).kind is data.ModeKind.LIVE


def test_forced_recorded_ignores_any_snapshot():
    assert live.snapshot_mode(_ok(), NOW, forced=True).kind is data.ModeKind.RECORDED


def test_runtime_current_with_a_flaky_client(monkeypatch):
    """Extremo a extremo por `runtime.current()` (cachés de Streamlit incluidas)."""
    from dashboard import runtime

    class Flaky:
        fail = False

        def observe(self, probe):
            now = datetime.now(UTC)
            if self.fail:
                return live.LiveSnapshot(
                    fetched_at=now, probe=probe, status_error="t", latest_error="t"
                )
            status = _status()
            status["collectors"][0]["updated_at"] = now - timedelta(seconds=2)
            tick = {
                "event_time": now - timedelta(seconds=1),
                "price": 1,
                "ingest_run_id": "collect-A",
            }
            return live.LiveSnapshot(
                fetched_at=now,
                probe=probe,
                status=status,
                status_at=now,
                latest={"BTC-USD": tick},
                latest_at=now,
            )

    client = Flaky()
    monkeypatch.setattr(runtime, "live_client", lambda: client)
    monkeypatch.setattr(runtime, "node_probe", lambda: PROBE_OK)
    monkeypatch.setattr(runtime, "forced_recorded", lambda: False)
    runtime._live_snapshot.clear()
    runtime._last_good().clear()
    assert runtime.current()[0].kind is data.ModeKind.LIVE
    client.fail = True
    runtime._live_snapshot.clear()
    mode, snap = runtime.current()
    assert mode.kind is data.ModeKind.CONNECTED and snap.reused
    runtime._live_snapshot.clear()
    runtime._last_good().clear()


# --- B/D. Presupuesto de tiempo y ciclo de vida contra un nodo que acepta TCP y calla -------------


@contextlib.contextmanager
def silent_nodes(n: int = 3):
    """Puertos que completan el saludo TCP (backlog del kernel) y nunca responden CQL."""
    socks = []
    try:
        for _ in range(n):
            s = socket.socket()
            s.bind(("127.0.0.1", 0))
            s.listen(64)
            socks.append(s)
        yield ",".join(f"127.0.0.1:{s.getsockname()[1]}" for s in socks)
    finally:
        for s in socks:
            s.close()


def fake_credentials(monkeypatch) -> None:
    """Sin depender de .env: estas pruebas deben llegar a la red (un clon limpio no tiene .env)."""
    monkeypatch.setenv("CB_MONITOR_PASSWORD", "solo-pruebas")
    monkeypatch.setenv("CB_ANALYTICS_PASSWORD", "solo-pruebas")


def _drain(client: live.LiveClient) -> None:
    for future in list(client._opening.values()):
        with contextlib.suppress(Exception):
            future.result(timeout=10)
    time.sleep(0.2)


def _resources() -> tuple[int, int]:
    """(hilos ajenos al pool de apertura, descriptores abiertos) del proceso de pruebas."""
    threads = sum(1 for t in threading.enumerate() if not t.name.startswith("cb-open"))
    return threads, len(os.listdir("/proc/self/fd"))


def test_observation_respects_its_budget_when_cql_never_answers(monkeypatch):
    with silent_nodes() as hosts:
        monkeypatch.setenv("CB_CASSANDRA_HOSTS", hosts)
        fake_credentials(monkeypatch)
        probe = live.probe_nodes()
        assert all(p.reachable for p in probe)  # TCP sí: el síntoma de L14
        client = live.LiveClient(connect_timeout=1.5, cooldown_s=60)
        try:
            started = time.monotonic()
            snap = client.observe(probe, budget_s=0.6, connect_wait_s=0.4)
            elapsed = time.monotonic() - started
            assert elapsed < 0.9, elapsed  # no espera los 1.5 s del intento de conexión
            assert snap.connecting and snap.status is None
            assert _mode(snap, snap.fetched_at).label == "GRABADO · CONECTANDO"
            # Mientras esa apertura sigue en curso, los refrescos siguientes no esperan nada.
            started = time.monotonic()
            again = client.observe(probe, budget_s=0.6, connect_wait_s=0.4)
            assert time.monotonic() - started < 0.15 and again.connecting
            # El intento de fondo prueba los 3 puntos de contacto en serie (3 por 1.5 s) y falla.
            for future in list(client._opening.values()):
                with contextlib.suppress(Exception):
                    future.result(timeout=10)
            started = time.monotonic()
            snap = client.observe(probe, budget_s=0.6)
            assert time.monotonic() - started < 0.2
            assert not snap.connecting and snap.status_error
            mode = _mode(snap, snap.fetched_at)
            assert mode.kind is data.ModeKind.RECORDED and "GRABADO" in mode.label
        finally:
            client.close()


@pytest.mark.skipif(not os.path.isdir("/proc/self/fd"), reason="requiere /proc (Linux)")
def test_repeated_failed_connections_keep_resources_bounded(monkeypatch):
    with silent_nodes() as hosts:
        monkeypatch.setenv("CB_CASSANDRA_HOSTS", hosts)
        fake_credentials(monkeypatch)
        client = live.LiveClient(connect_timeout=0.2, cooldown_s=0)
        try:
            client.observe([], budget_s=1.5, connect_wait_s=1.2)  # primera vuelta: arranca hilos
            _drain(client)
            threads, fds = _resources()
            for _ in range(6):
                assert client.observe([], budget_s=1.5, connect_wait_s=1.2).status is None
                _drain(client)  # los reintentos van en segundo plano: se espera a que acaben
            time.sleep(0.3)
            more_threads, more_fds = _resources()
            assert more_threads <= threads + 1 and more_fds <= fds + 2
            assert not client._clusters and not client._sessions  # nada a medio abrir
        finally:
            client.close()


def test_credentials_are_checked_before_any_network_wait(monkeypatch):
    monkeypatch.setattr(live.config, "load_dotenv", lambda *_: None)
    monkeypatch.delenv("CB_ANALYTICS_PASSWORD", raising=False)
    monkeypatch.setenv("CB_MONITOR_PASSWORD", "x")
    with silent_nodes() as hosts:
        monkeypatch.setenv("CB_CASSANDRA_HOSTS", hosts)
        fake_credentials(monkeypatch)
        client = live.LiveClient(connect_timeout=0.3)
        try:
            snap = client.observe([], budget_s=0.5, connect_wait_s=0.3)
        finally:
            client.close()
    assert snap.latest_error == "Falta CB_ANALYTICS_PASSWORD (ver .env.example)"


def test_probe_runs_in_parallel(monkeypatch):
    # Puertos cerrados en un host de documentación (no enrutable): cada uno agota su plazo.
    monkeypatch.setenv("CB_CASSANDRA_HOSTS", "192.0.2.1:9,192.0.2.1:10,192.0.2.1:11")
    started = time.monotonic()
    probe = live.probe_nodes(timeout=0.3)
    assert time.monotonic() - started < 0.8  # en serie serían ≥0.9 s
    assert not any(p.reachable for p in probe)


# --- C. Interpretación de salud ----------------------------------------------------------------


def test_node_verdicts_distinguish_tcp_session_and_query():
    assert live.NodeCheck("n", 1, tcp=True, pool=1, query_ms=3.0).verdict == "cql"
    assert live.NodeCheck("n", 1, tcp=True, pool=0, query_error="x").verdict == "tcp-only"
    assert live.NodeCheck("n", 1, tcp=False, pool=0).verdict == "no-tcp"
    assert live.NodeCheck("n", 1, tcp=True).verdict == "unknown"  # sin sesión: no se sabe


def test_quorum_verdict_comes_only_from_a_real_read():
    from dashboard.views.resilience import quorum_verdict

    # Dos nodos sin CQL desde el cliente NO implican «quórum imposible».
    nodes = [
        live.NodeCheck("cb-cassandra-1", 19041, True, 0.1, 1, 3.0),
        live.NodeCheck("cb-cassandra-2", 19042, True, 0.1, 0, None, "tiempo de espera agotado"),
        live.NodeCheck("cb-cassandra-3", 19043, True, 0.1, 0, None, "tiempo de espera agotado"),
    ]
    confirmed = _ok(nodes=nodes)
    text, ok = quorum_verdict(confirmed)
    assert ok is True and "confirmada" in text and "imposible" not in text
    unknown = _ok(nodes=nodes, quorum=live.QuorumRead(None, "sin verificar: x"))
    assert quorum_verdict(unknown)[1] is None
    refused = _ok(quorum=live.QuorumRead(False, "el coordinador respondió Unavailable"))
    assert quorum_verdict(refused)[1] is False


def test_ring_never_claims_impossible_quorum_from_client_signals():
    from dashboard.views.resilience import ring_svg

    states = {"cb-cassandra-1": "cql", "cb-cassandra-2": "tcp-only", "cb-cassandra-3": "no-tcp"}
    svg = ring_svg(states, live_verdict=("quórum sin verificar · x", None))
    assert "imposible" not in svg and "sin quórum" not in svg
    assert "1 de 3 nodos responden CQL a este tablero" in svg


def test_unreachable_message_names_the_configured_hosts(monkeypatch):
    monkeypatch.setenv("CB_CASSANDRA_HOSTS", "127.0.0.1:19041,127.0.0.1:19042,127.0.0.1:19043")
    assert live.no_cql_text() == "ningún puerto CQL responde en 127.0.0.1:19041–19043"
    monkeypatch.setenv("CB_CASSANDRA_HOSTS", "127.0.0.1:19141")
    assert live.no_cql_text().endswith("127.0.0.1:19141")


def test_recent_ticks_line_breaks_across_collector_gaps():
    import pandas as pd
    from dashboard.views.market import gap_broken

    t0 = datetime(2026, 12, 12, 4, 44, tzinfo=UTC)
    times = pd.Series([t0, t0 + timedelta(seconds=5), t0 + timedelta(minutes=10)])
    xs, ys = gap_broken(times, pd.Series([1.0, 2.0, 3.0]))
    assert ys == [1.0, 2.0, None, 3.0] and xs[2] is None
