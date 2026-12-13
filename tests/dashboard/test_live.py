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
    assert mode.label == "CONECTADO · SIN ESTADO RECIENTE DEL COLECTOR"
    assert (
        "hace 10 min" in mode.detail and "no prueba que el proceso se haya detenido" in mode.detail
    )


def test_collector_rows_without_updated_at_do_not_crash():
    status = _status()
    status["collectors"].append({"run_id": "x", "updated_at": None})
    assert _mode(_ok(status=status)).kind is data.ModeKind.LIVE


def test_forced_recorded_ignores_any_snapshot():
    assert live.snapshot_mode(_ok(), NOW, forced=True).kind is data.ModeKind.RECORDED


def test_runtime_current_with_a_flaky_client(monkeypatch):
    """Extremo a extremo por `runtime.observe_now()` (cachés de Streamlit incluidas)."""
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
    assert runtime.observe_now().mode.kind is data.ModeKind.LIVE
    client.fail = True
    runtime._live_snapshot.clear()
    obs = runtime.observe_now()
    assert obs.mode.kind is data.ModeKind.CONNECTED and obs.snap.reused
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


@pytest.mark.real_driver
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


@pytest.mark.real_driver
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


@pytest.mark.real_driver
def test_credentials_are_checked_before_any_network_wait(monkeypatch):
    monkeypatch.setattr(live.config, "load_dotenv", lambda *_: None)
    monkeypatch.delenv("CB_ANALYTICS_PASSWORD", raising=False)
    monkeypatch.setenv("CB_MONITOR_PASSWORD", "x")
    with silent_nodes() as hosts:
        monkeypatch.setenv("CB_CASSANDRA_HOSTS", hosts)
        client = live.LiveClient(connect_timeout=0.3)
        try:
            snap = client.observe([], budget_s=0.5, connect_wait_s=0.3)
        finally:
            client.close()
    assert snap.latest_error == "Falta CB_ANALYTICS_PASSWORD (ver .env.example)"


def test_probe_runs_in_parallel(monkeypatch):
    """F14: los tres sondeos se solapan de verdad. En serie, la barrera nunca se completa."""
    monkeypatch.setenv("CB_CASSANDRA_HOSTS", "127.0.0.1:1,127.0.0.1:2,127.0.0.1:3")
    barrier = threading.Barrier(3, timeout=5)
    inside, peak, lock = [0], [0], threading.Lock()

    def overlapping(address, timeout):
        with lock:
            inside[0] += 1
            peak[0] = max(peak[0], inside[0])
        try:
            barrier.wait()  # BrokenBarrierError (no OSError) si alguna vez corren de a uno
        finally:
            with lock:
                inside[0] -= 1
        return contextlib.nullcontext()

    monkeypatch.setattr(live.socket, "create_connection", overlapping)
    probe = live.probe_nodes(timeout=0.3)
    assert peak[0] == 3 and all(p.reachable for p in probe)


# --- C. Interpretación de salud ----------------------------------------------------------------


def test_node_verdicts_distinguish_tcp_session_and_query():
    assert live.NodeCheck("n", 1, tcp=True, pool=1, query_ms=3.0).verdict == "cql"
    assert live.NodeCheck("n", 1, tcp=True, pool=0, query_error="x").verdict == "tcp-only"
    assert live.NodeCheck("n", 1, tcp=False, pool=0).verdict == "no-tcp"
    assert live.NodeCheck("n", 1, tcp=True).verdict == "tcp"  # sin sesión: CQL sin verificar
    assert live.NodeCheck("n", 1).verdict == "unknown"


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


# --- Ciclo de vida del cliente con eventos controlados (F03, F04) y plazos (F05) -----------------
# Dobles del driver: sin red ni puertos. Los errores llevan el nombre de clase que el cliente mira.


class NoHostAvailable(Exception):
    def __init__(self, message: str = "", errors: dict | None = None):
        super().__init__(message)
        self.errors = errors or {}


class OperationTimedOut(Exception):
    pass


class ConnectionShutdown(Exception):
    pass


class Unavailable(Exception):
    pass


class FakeRow(dict):
    def __getattr__(self, name):
        return self[name]

    def _asdict(self):
        return dict(self)


class FakeResult(list):
    def one(self):
        return self[0] if self else None


class FakeFuture:
    """Como ResponseFuture: `result()` espera hasta el plazo dado al enviar, y no más."""

    def __init__(self, outcome, delay: float = 0.0, timeout: float | None = None):
        self.outcome, self.delay, self.timeout = outcome, delay, timeout
        self.sent = (
            time.monotonic()
        )  # el plazo y la demora corren desde el envío, como en el driver

    def _until(self, seconds: float) -> None:
        time.sleep(max(0.0, self.sent + seconds - time.monotonic()))

    def result(self):
        if self.timeout is not None and self.delay > self.timeout:
            self._until(self.timeout)
            raise OperationTimedOut()
        self._until(self.delay)
        if isinstance(self.outcome, BaseException):
            raise self.outcome
        return self.outcome


class FakeCluster:
    def __init__(self, shutdown_gate: threading.Event | None = None):
        self.gate, self.shutdowns = shutdown_gate, 0
        self.entered = threading.Event()  # shutdown() empezó (aunque siga retenido por `gate`)
        self.metadata = type("M", (), {"all_hosts": staticmethod(lambda: [])})()

    def shutdown(self):
        self.entered.set()
        if self.gate is not None:
            assert self.gate.wait(10)
        self.shutdowns += 1


class FakeSession:
    """Responde según el texto de la consulta; `answers` mapea fragmento → resultado o excepción."""

    def __init__(self, cluster: FakeCluster, answers: dict, delay: float | list = 0.0):
        # `delay` puede ser una lista: una demora por envío, en orden (p. ej. solo la 2.ª cubeta).
        self.cluster, self.answers, self.delay = cluster, answers, delay
        self.sent: list[tuple[str, float | None, object]] = []

    def execute_async(self, statement, params=None, timeout=None, host=None):
        text = getattr(statement, "query_string", statement)
        self.sent.append((text, timeout, getattr(statement, "fetch_size", None)))
        for fragment, outcome in self.answers.items():
            if fragment in text:
                delay = (
                    self.delay[len(self.sent) - 1] if isinstance(self.delay, list) else self.delay
                )
                return FakeFuture(outcome, delay, timeout)
        return FakeFuture(FakeResult())

    def execute(self, statement, params=None, timeout=None):  # API síncrona (código anterior)
        return self.execute_async(statement, params, timeout).result()

    def get_pool_state(self):
        return {}


def _healthy_answers() -> dict:
    now = datetime.now(UTC)
    return {
        "collector_status": FakeResult(
            [FakeRow(run_id="collect-A", updated_at=now - timedelta(seconds=1), pending=0)]
        ),
        "release_version, data_center": FakeResult(
            [FakeRow(release_version="5.0.9", data_center="dc1", cluster_name="cb-cluster")]
        ),
    }


def _client_with(monkeypatch, sessions: dict) -> live.LiveClient:
    """Cliente con sesiones ya publicadas. Nunca abre una conexión real: un rol sin sesión falla."""
    fake_credentials(monkeypatch)
    monkeypatch.setenv("CB_CASSANDRA_HOSTS", "127.0.0.1:1")  # y aun así no se llega a usar

    def no_network(user, password):
        raise NoHostAvailable("prueba sin red")

    client = live.LiveClient(cooldown_s=0)
    monkeypatch.setattr(client, "_connect", no_network)
    for role, (cluster, session) in sessions.items():
        client._clusters[role], client._sessions[role] = cluster, session
    return client


def test_connection_opened_after_close_is_shut_down_not_published(monkeypatch):
    """F03: una apertura que termina después de close() no entra al registro y se cierra."""
    fake_credentials(monkeypatch)
    started, release = threading.Event(), threading.Event()
    cluster = FakeCluster()

    def slow_connect(user, password):
        started.set()
        assert release.wait(5)
        return cluster, FakeSession(cluster, {})

    client = live.LiveClient(cooldown_s=0)
    monkeypatch.setattr(client, "_connect", slow_connect)
    opening = client._start("monitor")
    assert started.wait(5)
    assert client.close() is False  # todavía hay una apertura en curso
    release.set()
    with contextlib.suppress(data.SourceMissing):
        opening.result(timeout=5)  # no se cancela: se espera a que termine por sí sola
    assert cluster.shutdowns == 1
    assert not client._sessions and not client._clusters and not client._opening
    with pytest.raises(data.SourceMissing, match="cerrado"):
        client.session("monitor")
    # Cerrar y retirar de nuevo es seguro.
    assert client.close() is True and client.close(wait_s=0.1) is True
    client.reset()
    client.reset("analytics")


def test_close_is_not_done_while_a_late_connection_is_still_shutting_down(monkeypatch):
    """`close()` no informa «todo cerrado» mientras el driver de una apertura tardía sigue cerrando."""
    fake_credentials(monkeypatch)
    started, release, gate = threading.Event(), threading.Event(), threading.Event()
    cluster = FakeCluster(shutdown_gate=gate)

    def slow_connect(user, password):
        started.set()
        assert release.wait(5)
        return cluster, FakeSession(cluster, {})

    client = live.LiveClient(cooldown_s=0)
    monkeypatch.setattr(client, "_connect", slow_connect)
    opening = client._start("monitor")
    assert started.wait(5)
    assert client.close() is False
    release.set()  # la apertura termina tarde y empieza a cerrar; su shutdown queda retenido
    assert cluster.entered.wait(5)
    assert client.close(wait_s=0.2) is False and cluster.shutdowns == 0
    gate.set()
    with contextlib.suppress(data.SourceMissing):
        opening.result(timeout=5)
    assert cluster.shutdowns == 1 and client.close(wait_s=1) is True


def test_failed_read_does_not_wait_for_driver_shutdown(monkeypatch):
    """F04: el refresco no paga el shutdown del driver, y los cierres pendientes están acotados."""
    gate = threading.Event()
    broken = {k: (c := FakeCluster(gate), FakeSession(c, {"": NoHostAvailable()})) for k in ("monitor", "analytics")}  # fmt: skip
    client = _client_with(monkeypatch, broken)
    try:
        started = time.monotonic()
        snap = client.observe([], budget_s=1.0)
        assert time.monotonic() - started < 0.25  # el shutdown sigue bloqueado en `gate`
        assert snap.status is None and snap.status_error == "ningún nodo respondió"
        # Retiradas al instante: ninguna lectura vuelve a recibir esas sesiones.
        assert not client._sessions and set(client._disposing) == {"monitor", "analytics"}
        threads = sum(t.name.startswith("cb-open") for t in threading.enumerate())
        for _ in range(20):  # fallos repetidos mientras los cierres siguen colgados
            again = client.observe([], budget_s=0.3)
            assert "cerrando la sesión anterior" in again.status_error
        assert len(client._disposing) == 2 and not client._opening
        assert sum(t.name.startswith("cb-open") for t in threading.enumerate()) <= max(threads, 2)
        # El endpoint vuelve: terminan los cierres y la siguiente observación reabre y lee.
        healthy = FakeCluster()
        monkeypatch.setattr(
            client, "_connect", lambda u, p: (healthy, FakeSession(healthy, _healthy_answers()))
        )
        gate.set()
        for _ in range(50):
            if not client._disposing:
                break
            time.sleep(0.02)
        assert [c.shutdowns for c, _ in broken.values()] == [1, 1]
        snap = client.observe([], budget_s=1.0, connect_wait_s=0.8)
        assert snap.status is not None and snap.status_error is None
    finally:
        gate.set()
        assert client.close(wait_s=2) is True


def test_late_failure_of_a_retired_session_spares_its_replacement(monkeypatch):
    old_cluster, new_cluster = FakeCluster(), FakeCluster()
    old_session = FakeSession(old_cluster, {})
    client = _client_with(monkeypatch, {"monitor": (old_cluster, old_session)})
    client._note_failure("monitor", NoHostAvailable(), old_session)
    new_session = FakeSession(new_cluster, {})
    client._clusters["monitor"], client._sessions["monitor"] = new_cluster, new_session
    client._note_failure("monitor", NoHostAvailable(), old_session)  # fallo tardío de la vieja
    assert client._sessions["monitor"] is new_session
    assert client.close(wait_s=2) is True and new_cluster.shutdowns == 1


@pytest.mark.skipif(not os.path.isdir("/proc/self/fd"), reason="requiere /proc (Linux)")
def test_repeated_refresh_stress_keeps_work_bounded(monkeypatch):
    """200 refrescos alternando fallos y recuperaciones: hilos, cierres y sesiones no crecen."""
    clusters: list[FakeCluster] = []

    def connect(user, password):
        cluster = FakeCluster()
        clusters.append(cluster)
        fail = len(clusters) % 3 == 0
        answers = {"": ConnectionShutdown()} if fail else _healthy_answers()
        return cluster, FakeSession(cluster, answers)

    client = _client_with(monkeypatch, {})
    monkeypatch.setattr(client, "_connect", connect)
    try:
        client.observe([], budget_s=0.5, connect_wait_s=0.4)
        baseline = _resources()
        for _ in range(200):
            client.observe([], budget_s=0.2, connect_wait_s=0.1)
            assert len(client._opening) + len(client._disposing) <= len(client.ROLES)
            assert len(client._clusters) <= len(client.ROLES)
        time.sleep(0.2)
        threads, fds = _resources()
        assert threads <= baseline[0] + 1 and fds <= baseline[1] + 2
        # Los hilos de ESTE cliente (otros clientes de pruebas previas pueden seguir terminando).
        assert len(client._executor._threads) <= len(client.ROLES)
    finally:
        assert client.close(wait_s=2) is True
    alive = [c for c in clusters if c.shutdowns == 0]
    assert not alive, f"{len(alive)} de {len(clusters)} clústeres sin cerrar"


def _ticks_session(
    rows: int, query_delay: float | list = 0.0, row_delay: float = 0.0
) -> FakeSession:
    now = datetime.now(UTC)

    class SlowRows(FakeResult):
        def __iter__(self):
            for row in list.__iter__(self):
                time.sleep(row_delay)
                yield row

    result = SlowRows(
        FakeRow(event_time=(now - timedelta(seconds=i)).replace(tzinfo=None), trade_id=i,
                price=1, best_bid=1, best_ask=1, ingest_run_id="collect-A")
        for i in range(rows)
    )  # fmt: skip
    cluster = FakeCluster()
    return FakeSession(cluster, {"ticks_by_product_bucket": result}, delay=query_delay)


@pytest.mark.parametrize(
    ("label", "rows", "query_delay", "row_delay"),
    [
        ("consulta lenta", 10, 5.0, 0.0),
        ("solo la cubeta anterior lenta", 10, [0.0, 5.0], 0.0),
        ("tabla lenta", 4000, 0.0, 0.002),
    ],
)
def test_recent_ticks_respects_one_end_to_end_deadline(
    monkeypatch, label, rows, query_delay, row_delay
):
    """F05: consultas lentas o materialización lenta: la gráfica se degrada dentro del plazo."""
    session = _ticks_session(rows, query_delay, row_delay)
    client = _client_with(monkeypatch, {"analytics": (session.cluster, session)})
    before = threading.active_count()
    try:
        started = time.monotonic()
        with pytest.raises(data.SourceMissing, match=r"tiempo de espera agotado|presupuesto"):
            client.recent_ticks("BTC-USD")  # presupuesto por omisión: live.RECENT_BUDGET_S
        elapsed = time.monotonic() - started
        assert elapsed < live.RECENT_BUDGET_S + 0.35, (label, elapsed)
        # Sin paginación (el driver reinicia el plazo por página) y cada envío con el plazo restante.
        assert all(fetch is None and t <= live.RECENT_BUDGET_S for _, t, fetch in session.sent)
        # A lo sumo el hilo de la gráfica, y el trabajo tardío se abandona en el siguiente control.
        assert len(client._chart_pool._threads) <= 1
        with contextlib.suppress(Exception):
            client._chart_job.result(timeout=1.0)
        assert client._chart_job.done() and threading.active_count() <= before + 1
        assert client._sessions.get("analytics") is session  # un plazo agotado no retira la sesión
    finally:
        client.close(wait_s=1)


def test_recent_ticks_carry_their_run_and_stay_within_budget(monkeypatch):
    session = _ticks_session(1200)
    client = _client_with(monkeypatch, {"analytics": (session.cluster, session)})
    try:
        frame, capped = client.recent_ticks("BTC-USD")
        assert len(frame) == 2400 and not capped  # dos cubetas
        assert "ingest_run_id" in frame.columns and frame["event_time"].dt.tz is not None
        assert any("ingest_run_id" in text for text, _, _ in session.sent)
    finally:
        client.close(wait_s=1)


# --- R06: la conversión y el orden de la gráfica también están dentro del plazo -----------------


def test_slow_chart_transformation_is_cut_at_the_deadline_without_duplicate_work(monkeypatch):
    """Repro de Codex: horas y orden después del último control devolvían la tabla fuera de plazo."""
    import pandas as pd

    release, calls = threading.Event(), []
    real = pd.to_datetime

    def held_to_datetime(*args, **kwargs):  # transformación que la página no puede interrumpir
        calls.append(1)
        release.wait(5)
        return real(*args, **kwargs)

    session = _ticks_session(50)
    client = _client_with(monkeypatch, {"analytics": (session.cluster, session)})
    monkeypatch.setattr(pd, "to_datetime", held_to_datetime)
    try:
        started = time.monotonic()
        with pytest.raises(data.SourceMissing, match="presupuesto"):
            client.recent_ticks("BTC-USD", budget_s=0.3)
        assert time.monotonic() - started < 0.5  # la página no espera a la transformación
        # Refrescos mientras sigue retenida: fallan al instante y no se acumula otro cálculo.
        for _ in range(5):
            started = time.monotonic()
            with pytest.raises(data.SourceMissing, match="sigue terminando"):
                client.recent_ticks("BTC-USD", budget_s=0.3)
            assert time.monotonic() - started < 0.05
        assert len(calls) == 1 and len(client._chart_pool._threads) == 1
        release.set()
        # El resultado tardío se descarta (el trabajo lo detecta en su propio control de plazo)...
        with pytest.raises(live._OverBudget):
            client._chart_job.result(timeout=2)
        # ...y el siguiente ciclo calcula de nuevo, dentro del plazo.
        frame, _ = client.recent_ticks("BTC-USD", budget_s=1.0)
        assert len(frame) == 100 and frame["event_time"].is_monotonic_increasing
        assert client._sessions.get("analytics") is session
    finally:
        release.set()
        assert client.close(wait_s=2) is True


def test_two_sessions_asking_for_charts_at_once_both_get_them(monkeypatch):
    """Dos pestañas (productos distintos) a la vez: la segunda espera a la primera, sana, dentro de
    su propio plazo; no se la rechaza como si la primera se hubiera pasado del suyo."""
    session = _ticks_session(10, query_delay=0.2)
    client = _client_with(monkeypatch, {"analytics": (session.cluster, session)})
    results: dict[str, object] = {}

    def ask(product):
        try:
            frame, _ = client.recent_ticks(product, budget_s=2.0)
            results[product] = len(frame)
        except data.SourceMissing as exc:
            results[product] = str(exc)

    try:
        threads = [threading.Thread(target=ask, args=(p,)) for p in ("BTC-USD", "ETH-USD")]
        threads[0].start()
        time.sleep(0.02)
        threads[1].start()
        for t in threads:
            t.join(5)
        assert results == {"BTC-USD": 20, "ETH-USD": 20}
        assert len(client._chart_pool._threads) == 1  # siguen siendo de a una
    finally:
        assert client.close(wait_s=2) is True


def test_chart_cancelled_by_close_reports_the_closed_client(monkeypatch):
    """Una gráfica todavía encolada cuando llega close(): se informa el cierre, no un error crudo."""
    session = _ticks_session(10)
    client = _client_with(monkeypatch, {"analytics": (session.cluster, session)})
    gate, outcome = threading.Event(), {}
    client._chart_pool.submit(gate.wait, 5)  # ocupa al único trabajador de la gráfica

    def ask():
        try:
            client.recent_ticks("BTC-USD", budget_s=2.0)
        except Exception as exc:  # se registra el tipo para comprobar que es el esperado
            outcome["exc"] = exc

    t = threading.Thread(target=ask)
    t.start()
    for _ in range(100):  # hasta que su trabajo quede encolado detrás del que ocupa el hilo
        if client._chart_job is not None:
            break
        time.sleep(0.01)
    client.close()
    gate.set()
    t.join(3)
    assert isinstance(outcome.get("exc"), data.SourceMissing), outcome
    assert "cliente en vivo cerrado" in str(outcome["exc"])


def test_stalled_opening_cleanup_is_not_reported_as_connecting(monkeypatch):
    """R05 por el otro camino: la apertura que limpia un Cluster a medio abrir y se cuelga ahí."""
    fake_credentials(monkeypatch)
    gate, entered = threading.Event(), threading.Event()
    healthy = FakeCluster()

    def stuck_connect(user, password):
        entered.set()
        gate.wait(5)  # como el `cluster.shutdown()` del except de `_connect`, colgado
        return healthy, FakeSession(healthy, _healthy_answers())

    client = live.LiveClient(cooldown_s=0, connect_timeout=0.01, dispose_stall_s=0.05)
    monkeypatch.setattr(client, "_connect", stuck_connect)
    try:
        snap = client.observe([], budget_s=0.3, connect_wait_s=0.01)
        assert entered.wait(2) and snap.connecting  # al principio sí es «abriendo»
        time.sleep(0.15)  # más que 3 * connect_timeout + dispose_stall_s
        for _ in range(5):
            started = time.monotonic()
            snap = client.observe([], budget_s=0.3)
            assert time.monotonic() - started < 0.1
            assert not snap.connecting and "la apertura de la sesión de cb_monitor" in (
                snap.status_error or ""
            )
            assert (
                "deshabilitada" in snap.status_error and "reinicia el tablero" in snap.status_error
            )
        assert len(client._executor._threads) <= len(client.ROLES)
        gate.set()  # el driver termina: se recupera solo
        for _ in range(50):
            if not client._opening:
                break
            time.sleep(0.02)
        snap = client.observe([], budget_s=1.0)
        assert snap.status is not None and snap.status_error is None
    finally:
        gate.set()
        assert client.close(wait_s=2) is True


# --- C03: un pedido de gráfica vencido no envía trabajo nuevo -----------------------------------


class FakeClock:
    """Reloj monotónico manual para `live.time` (el resto de `time` es el real)."""

    def __init__(self, now: float = 1000.0):
        self.now = now

    def monotonic(self) -> float:
        return self.now

    def __getattr__(self, name):
        return getattr(time, name)


class AdvancingLock:
    """El candado del cliente; en la adquisición número `at`, el reloj salta a `to`."""

    def __init__(self, clock: FakeClock, at: int, to: float):
        self.inner, self.clock, self.at, self.to, self.count = threading.Lock(), clock, at, to, 0

    def __enter__(self):
        self.inner.acquire()
        self.count += 1
        if self.count == self.at:
            self.clock.now = self.to
        return self

    def __exit__(self, *exc):
        self.inner.release()


def _chart_client_with_clock(monkeypatch):
    session = _ticks_session(10)
    client = _client_with(monkeypatch, {"analytics": (session.cluster, session)})
    clock = FakeClock()
    monkeypatch.setattr(live, "time", clock)
    return client, session, clock


@pytest.mark.parametrize("expires", ["durante la espera", "al retomar el candado"])
def test_chart_request_that_expired_waiting_for_another_session_sends_no_cql(monkeypatch, expires):
    """Repro de Codex (C03): B espera la gráfica de A (dentro del plazo de A); el plazo de B vence
    y entonces A termina. Antes, B encolaba trabajo nuevo y el hilo enviaba CQL igual."""
    from concurrent.futures import Future

    client, session, clock = _chart_client_with_clock(monkeypatch)
    previous = Future()  # la gráfica de otra sesión, en curso y dentro de SU plazo
    client._chart_job, client._chart_deadline = previous, clock.now + 10
    budget = 1.0
    expired = clock.now + budget + 0.5

    real_wait, waits = live.wait, []

    def other_session_finishes(fs, timeout=None):
        if waits:  # solo la espera de B; el resto (close) es la real
            return real_wait(fs, timeout=timeout)
        waits.append(timeout)
        assert list(fs) == [previous] and timeout == pytest.approx(budget)
        if expires == "durante la espera":
            clock.now = expired
        previous.set_result((None, False))  # A termina: el hueco queda libre
        return real_wait(fs, timeout=0)

    monkeypatch.setattr(live, "wait", other_session_finishes)
    if expires == "al retomar el candado":  # 1.ª adquisición: antes de esperar; 2.ª: después
        client._lock = AdvancingLock(clock, at=2, to=expired)
    try:
        with pytest.raises(data.SourceMissing, match="presupuesto"):
            client.recent_ticks("BTC-USD", budget_s=budget)
        assert waits == [pytest.approx(budget)]  # esperó a A una sola vez
        assert client._chart_job is previous  # no se encoló trabajo nuevo
        assert not client._chart_pool._threads  # ni llegó a haber hilo de gráfica
        assert session.sent == []  # cero consultas CQL
    finally:
        client.close(wait_s=1)


def test_chart_request_that_expired_inspecting_the_previous_chart_sends_no_cql(monkeypatch):
    """Repro de Codex (C03 residual): el plazo de B vence mientras `current.done()` está bloqueado
    (la gráfica de A ya terminó). Antes, B encolaba trabajo nuevo al volver de `done()`."""
    from concurrent.futures import Future

    from dashboard import components

    client, session, clock = _chart_client_with_clock(monkeypatch)
    budget = 1.0
    expired = clock.now + budget + 0.5
    inspected = []

    class SlowDone(Future):
        """La gráfica de A, terminada; mirarla tarda lo suficiente para que venza el plazo de B."""

        def done(self):
            if not inspected:  # solo la primera mirada (la de B); close() ve la real
                inspected.append(clock.now)
                clock.now = expired
            return super().done()

    previous = SlowDone()
    previous.set_result((None, False))
    client._chart_job, client._chart_deadline = previous, clock.now + 10
    shown = []
    monkeypatch.setattr(components, "unavailable", lambda title, why: shown.append((title, why)))
    try:
        with components.guard("Ticks recientes"):  # el mismo aislamiento de la vista Mercado
            client.recent_ticks("BTC-USD", budget_s=budget)
        assert len(inspected) == 1  # B sí miró la gráfica anterior
        assert client._chart_job is previous  # no se encoló trabajo nuevo
        assert not client._chart_pool._threads  # ni llegó a haber hilo de gráfica
        assert session.sent == []  # cero consultas CQL
        [(title, why)] = shown  # solo la gráfica degrada, con el motivo del plazo
        assert title == "Ticks recientes" and "presupuesto" in why
    finally:
        client.close(wait_s=1)


def test_chart_job_that_starts_after_its_deadline_sends_no_cql(monkeypatch):
    """Encolado a tiempo, empezado tarde: el trabajo mira el plazo antes de pedir sesión o CQL."""
    client, session, clock = _chart_client_with_clock(monkeypatch)
    client._chart_pool = ManualExecutor()  # el trabajo queda encolado hasta run_all()
    asked = []
    real_session = client.session
    monkeypatch.setattr(client, "session", lambda *a, **k: asked.append(a) or real_session(*a, **k))
    try:
        with pytest.raises(data.SourceMissing, match="presupuesto"):
            client.recent_ticks("BTC-USD", budget_s=0.05)  # la página deja de esperar
        job = client._chart_job
        clock.now += 1.0  # el hilo de la gráfica recién lo toma, ya vencido
        client._chart_pool.run_all()
        with pytest.raises(live._OverBudget):
            job.result(timeout=0)
        assert asked == [] and session.sent == []
    finally:
        client.close(wait_s=1)


# --- R04 y R05: aperturas encoladas y cierres del driver retenidos -------------------------------


class ManualExecutor:
    """Ejecutor controlado: las tareas quedan encoladas hasta `run_all()`."""

    def __init__(self):
        self.queue = []

    def submit(self, fn, *args):
        from concurrent.futures import Future

        future = Future()
        self.queue.append((future, fn, args))
        return future

    def run_all(self):
        while self.queue:
            future, fn, args = self.queue.pop(0)
            if not future.set_running_or_notify_cancel():
                continue
            try:
                future.set_result(fn(*args))
            except BaseException as exc:  # se entrega por el Future, como el ejecutor real
                future.set_exception(exc)

    def shutdown(self, wait=True, cancel_futures=False):
        pass


def test_open_queued_before_close_never_connects_after_it(monkeypatch):
    """Repro de Codex: la apertura encolada empezaba después de close() y se autenticaba."""
    fake_credentials(monkeypatch)
    connects = []
    client = live.LiveClient(cooldown_s=0)
    client._executor = ManualExecutor()
    monkeypatch.setattr(client, "_connect", lambda u, p: connects.append(u) or (None, None))
    opening = client._start("monitor")  # encolada, todavía sin hilo
    assert client.close() is False
    client._executor.run_all()  # ahora empieza: el cliente ya está cerrado
    assert connects == [] and not client._opening and not client._sessions
    with pytest.raises(data.SourceMissing, match="cerrado"):
        opening.result(timeout=0)
    assert client.close() is True


def test_held_driver_shutdown_keeps_refreshes_fast_and_recovers_when_it_finishes(monkeypatch):
    """R05, cierre finito pero lento: refrescos acotados y sin trabajo nuevo; al terminar, reabre."""
    gate = threading.Event()
    broken = {k: (c := FakeCluster(gate), FakeSession(c, {"": ConnectionShutdown()})) for k in ("monitor", "analytics")}  # fmt: skip
    client = _client_with(monkeypatch, broken)
    try:
        client.observe([], budget_s=0.5)  # retira las dos sesiones; sus shutdown quedan retenidos
        held = {role: client._disposing[role][0] for role in client.ROLES}
        for _ in range(30):
            started = time.monotonic()
            snap = client.observe([], budget_s=0.5)
            assert time.monotonic() - started < 0.1
            assert "se reabre cuando el driver termine" in snap.status_error
            assert "reinicia" not in snap.status_error  # todavía no es un bloqueo
        # Nada se acumuló: los mismos dos cierres, ninguna apertura, a lo sumo un hilo por rol.
        assert {r: f for r, (f, _) in client._disposing.items()} == held and not client._opening
        assert len(client._executor._threads) <= len(client.ROLES)
        healthy = FakeCluster()
        monkeypatch.setattr(
            client, "_connect", lambda u, p: (healthy, FakeSession(healthy, _healthy_answers()))
        )
        gate.set()
        for future in held.values():
            future.result(timeout=2)
        snap = client.observe([], budget_s=1.0, connect_wait_s=0.8)
        assert snap.status is not None and snap.status_error is None
    finally:
        gate.set()
        assert client.close(wait_s=2) is True


def test_stalled_driver_shutdown_disables_the_role_and_says_how_to_recover(monkeypatch):
    """R05, cierre que no termina: no se presenta como temporal; el resto sigue funcionando."""
    gate = threading.Event()
    stuck = FakeCluster(gate)
    sessions = {
        "monitor": (stuck, FakeSession(stuck, {"": ConnectionShutdown()})),
        "analytics": (ok := FakeCluster(), FakeSession(ok, {})),
    }
    client = _client_with(monkeypatch, sessions)
    client.dispose_stall_s = 0.05
    try:
        client.observe([], budget_s=0.5)
        assert stuck.entered.wait(2)
        time.sleep(0.1)  # más que `dispose_stall_s`
        for _ in range(10):
            started = time.monotonic()
            snap = client.observe([], budget_s=0.5)
            assert time.monotonic() - started < 0.1
            assert "sin que el driver devuelva el control" in snap.status_error
            assert (
                "deshabilitada" in snap.status_error and "reinicia el tablero" in snap.status_error
            )
            assert "próximo ciclo" not in snap.status_error
        # El otro rol no se ve afectado y no se abrió nada encima del cierre retenido.
        assert snap.latest_error is None and client._sessions.get("analytics") is not None
        assert list(client._disposing) == ["monitor"] and not client._opening
        assert client.close(wait_s=0.1) is False  # honesto: queda un cierre sin terminar
    finally:
        gate.set()
    assert client.close(wait_s=2) is True and stuck.shutdowns == 1


# --- Procedencia por evento (F06) ----------------------------------------------------------------


def _mixed_latest(**ticks) -> dict:
    out = dict.fromkeys(data.PRODUCTS)
    for product, (age, run) in ticks.items():
        out[product.replace("_", "-")] = {
            "event_time": NOW - timedelta(seconds=age),
            "price": 1,
            "ingest_run_id": run,
        }
    return out


def test_each_tick_needs_its_own_run_to_be_live():
    """Repro de Codex: BTC de la corrida A (activa) y ETH de la corrida B, ambos rotulados EN VIVO."""
    snap = _ok(latest=_mixed_latest(BTC_USD=(3, "collect-A"), ETH_USD=(1, "collect-B")))
    assert _mode(snap).kind is data.ModeKind.LIVE  # hay un tick reciente de la corrida activa
    runs = live.live_runs(snap, NOW)
    assert runs == {"collect-A"}
    assert live.tick_status(snap.latest["BTC-USD"], runs, NOW) == (True, "")
    assert live.tick_status(snap.latest["ETH-USD"], runs, NOW) == (
        False,
        "corrida sin estado reciente (collect-B)",
    )


def test_null_run_id_is_not_evidence_of_the_active_run():
    snap = _ok(latest=_mixed_latest(BTC_USD=(1, None)))
    mode = _mode(snap)
    assert mode.kind is data.ModeKind.CONNECTED and "OTRA CORRIDA" in mode.label
    assert live.tick_status(snap.latest["BTC-USD"], {"collect-A"}, NOW) == (
        False,
        "sin corrida registrada",
    )


def test_stale_tick_of_the_active_run_is_not_live():
    snap = _ok(latest=_mixed_latest(BTC_USD=(45, "collect-A")))
    assert _mode(snap).label == "CONECTADO · SIN TICKS RECIENTES"
    assert live.tick_status(snap.latest["BTC-USD"], {"collect-A"}, NOW) == (False, "hace 45 s")


def test_transition_between_collector_runs():
    """A dejó de publicar, B empezó: los ticks recientes de A ya no cuentan como vivos."""
    status = _status(run_id="collect-B", updated_s_ago=1)
    status["collectors"].append({"run_id": "collect-A", "updated_at": NOW - timedelta(seconds=40)})
    only_a = _ok(status=status, latest=_mixed_latest(BTC_USD=(2, "collect-A")))
    assert _mode(only_a).label == "CONECTADO · TICKS DE OTRA CORRIDA"
    both = _ok(
        status=status, latest=_mixed_latest(BTC_USD=(2, "collect-A"), ETH_USD=(4, "collect-B"))
    )
    assert _mode(both).kind is data.ModeKind.LIVE


def test_recent_chart_separates_events_of_other_runs():
    import pandas as pd
    from dashboard.views.market import split_by_run

    frame = pd.DataFrame(
        {
            "event_time": [NOW - timedelta(seconds=s) for s in (50, 40, 20, 10)],
            "price": [1.0, 2.0, 3.0, 4.0],
            "ingest_run_id": ["collect-A", None, "collect-B", "collect-B"],
        }
    )
    own, other = split_by_run(frame, {"collect-B"})
    assert list(own["price"]) == [3.0, 4.0] and list(other["price"]) == [1.0, 2.0]
    own, other = split_by_run(frame, set())
    assert own.empty and len(other) == 4


# --- La lectura replicada no se pierde por un metadato que falla después (F09) -------------------


@pytest.mark.parametrize(
    ("failing", "error", "retired"),
    [
        ("release_version, data_center", OperationTimedOut(), False),
        ("system.peers_v2", OperationTimedOut(), False),
        ("release_version, data_center", Unavailable(), False),
        ("system.peers_v2", ConnectionShutdown(), True),
    ],
)
def test_quorum_read_survives_a_later_metadata_failure(monkeypatch, failing, error, retired):
    answers = {**_healthy_answers(), failing: error}
    cluster = FakeCluster()
    session = FakeSession(cluster, answers)
    client = _client_with(monkeypatch, {"monitor": (cluster, session)})
    try:
        snap = client.observe([], budget_s=1.0)
        assert snap.status is not None and snap.status_error is None
        assert snap.status["collectors"][0]["run_id"] == "collect-A"
        assert snap.quorum.ok is True and snap.quorum.at is not None
        assert "collector_status" in snap.quorum.detail
        table = "system.local" if "release" in failing else "system.peers_v2"
        assert snap.meta_error and snap.meta_error.startswith(f"{table}: ")
        unknown = "release_version" if "release" in failing else "peers"
        assert snap.status[unknown] is None  # no se supo: no se inventa ni se pone 0
        assert ("monitor" not in client._sessions) is retired
    finally:
        client.close(wait_s=1)


@pytest.mark.parametrize(
    ("error", "negative", "retired"),
    [
        (Unavailable(), True, False),
        # Lo que entrega el driver real: la política por omisión reintenta un Unavailable en el
        # siguiente host y, sin más hosts, lanza NoHostAvailable({host: Unavailable}).
        (NoHostAvailable("sin hosts", {"h1": Unavailable()}), True, False),
        (NoHostAvailable("sin hosts", {"h1": ConnectionShutdown()}), False, True),
    ],
    ids=["Unavailable", "NoHostAvailable(Unavailable)", "NoHostAvailable(ConnectionShutdown)"],
)
def test_unavailable_on_the_replicated_read_is_a_negative_quorum_verdict(
    monkeypatch, error, negative, retired
):
    cluster = FakeCluster()
    session = FakeSession(cluster, {**_healthy_answers(), "collector_status": error})
    client = _client_with(monkeypatch, {"monitor": (cluster, session)})
    try:
        snap = client.observe([], budget_s=1.0)
        assert snap.status is None
        assert snap.quorum.ok is (False if negative else None)
        # Quórum insuficiente no es una sesión rota: no se retira (sí con ConnectionShutdown).
        assert (client._sessions.get("monitor") is not session) is retired
    finally:
        client.close(wait_s=1)


def test_releasing_the_cached_client_closes_it(monkeypatch):
    """F04: limpiar la caché de recursos cierra el cliente (on_release)."""
    from dashboard import runtime

    fake_credentials(monkeypatch)
    runtime.live_client.clear()
    client = runtime.live_client()
    assert client._closed is False
    runtime.live_client.clear()
    assert client._closed is True
    assert runtime.live_client() is not client  # el siguiente uso abre un cliente nuevo
    runtime.live_client.clear()
