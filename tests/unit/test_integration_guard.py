"""La barrera de las pruebas de integración, probada sin ningún clúster."""

from __future__ import annotations

import pytest

from integration.conftest import TEST_ENV, TEST_HOSTS, require_test_cluster


def test_academic_cluster_name_aborts_the_whole_session():
    with pytest.raises(pytest.exit.Exception, match="se aborta antes de escribir"):
        require_test_cluster("cb-cluster")  # nombre del clúster académico (compose.yaml)


def test_only_the_disposable_cluster_passes():
    require_test_cluster("cb-test-cluster")


def test_test_environment_never_points_at_academic_ports():
    assert TEST_HOSTS == "127.0.0.1:19141"
    assert TEST_ENV["CB_CASSANDRA_HOSTS"] == TEST_HOSTS
    assert all(port not in TEST_HOSTS for port in ("19041", "19042", "19043"))


# --- Arranque en frío: reintento acotado de la identidad (F02) ---------------------------------

from integration.conftest import NotReady, wait_for_identity  # noqa: E402


class _Clock:
    def __init__(self) -> None:
        self.t = 0.0

    def __call__(self) -> float:
        return self.t

    def sleep(self, s: float) -> None:
        self.t += s


def _sequence(*outcomes, clock=None, cost=0.0):
    """Intentos simulados; con `clock`, cada uno consume `cost` s de ese reloj."""
    calls = []

    def attempt(remaining_s):
        calls.append(remaining_s)
        outcome = outcomes[min(len(calls) - 1, len(outcomes) - 1)]
        if clock is not None:
            clock.t += cost
        if isinstance(outcome, Exception):
            raise outcome
        return outcome

    return attempt, calls


def test_cold_start_waits_through_unavailable_and_pending_auth():
    clock = _Clock()
    attempt, calls = _sequence(
        NotReady("servidor no disponible", "conexión rechazada"),
        NotReady("autenticación aún sin inicializar", "cassandra: credenciales incorrectas"),
        "cb-test-cluster",
    )
    name = wait_for_identity(attempt, timeout_s=60, retry_s=2, clock=clock, sleep=clock.sleep)
    assert name == "cb-test-cluster" and len(calls) == 3
    require_test_cluster(name)


def test_unexpected_identity_is_never_retried_and_aborts():
    clock = _Clock()
    attempt, calls = _sequence(
        NotReady("autenticación aún sin inicializar", "x"), "cb-cluster", "cb-test-cluster"
    )
    name = wait_for_identity(attempt, timeout_s=60, retry_s=2, clock=clock, sleep=clock.sleep)
    assert name == "cb-cluster" and len(calls) == 2  # se devuelve en cuanto se lee: sin esperar
    with pytest.raises(pytest.exit.Exception, match="se aborta antes de escribir"):
        require_test_cluster(name)


def test_identity_wait_is_bounded():
    clock = _Clock()
    attempt, calls = _sequence(NotReady("autenticación aún sin inicializar", "x"))
    with pytest.raises(RuntimeError, match="en 10 s"):
        wait_for_identity(attempt, timeout_s=10, retry_s=2, clock=clock, sleep=clock.sleep)
    assert 5 <= len(calls) <= 7


def test_other_errors_are_not_treated_as_transient():
    attempt, calls = _sequence(ValueError("respuesta inesperada"))
    with pytest.raises(ValueError):
        wait_for_identity(attempt, timeout_s=60, sleep=lambda s: None)
    assert len(calls) == 1


# --- R03: el plazo de identidad es absoluto ------------------------------------------------------


def test_a_correct_identity_that_arrives_after_the_deadline_is_rejected():
    """Lo que reprodujo Codex: plazo 10 s; el 2.º intento empieza a los 8 s y responde a los 14."""
    clock = _Clock()
    attempt, calls = _sequence(
        NotReady("servidor no disponible", "x"), "cb-test-cluster", clock=clock, cost=6.0
    )
    with pytest.raises(RuntimeError, match="después del plazo de 10 s"):
        wait_for_identity(attempt, timeout_s=10, retry_s=2, clock=clock, sleep=clock.sleep)
    assert clock.t == 14.0 and len(calls) == 2


def test_each_attempt_gets_only_the_remaining_time_and_sleeps_are_clipped():
    clock = _Clock()
    attempt, calls = _sequence(NotReady("servidor no disponible", "x"), clock=clock, cost=3.0)
    with pytest.raises(RuntimeError, match="en 10 s"):
        wait_for_identity(attempt, timeout_s=10, retry_s=2, clock=clock, sleep=clock.sleep)
    # 0→3, duerme 2; 5→8, duerme 2; 10: sin tiempo, no hay un tercer intento.
    assert calls == [10.0, 5.0] and clock.t == 10.0


def test_no_attempt_starts_without_remaining_time():
    clock = _Clock()
    attempt, calls = _sequence(NotReady("servidor no disponible", "x"), clock=clock, cost=9.5)
    with pytest.raises(RuntimeError):
        wait_for_identity(attempt, timeout_s=10, retry_s=2, clock=clock, sleep=clock.sleep)
    assert calls == [10.0] and clock.t == 10.0  # la espera se recortó a 0.5 s; no hubo otro


def test_unexpected_identity_on_time_is_still_returned_at_once_for_the_terminal_abort():
    clock = _Clock()
    attempt, calls = _sequence("cb-cluster", clock=clock, cost=1.0)
    name = wait_for_identity(attempt, timeout_s=10, retry_s=2, clock=clock, sleep=clock.sleep)
    assert name == "cb-cluster" and len(calls) == 1
    with pytest.raises(pytest.exit.Exception):
        require_test_cluster(name)


# --- R02: con el envoltorio, un CQL inalcanzable es un fallo -------------------------------------

from integration.conftest import STRICT_ENV, on_unreachable  # noqa: E402


def test_unreachable_cluster_fails_the_session_in_strict_mode(monkeypatch):
    monkeypatch.setenv(STRICT_ENV, "1")
    with pytest.raises(pytest.exit.Exception, match="modo estricto") as err:
        on_unreachable()
    assert err.value.returncode == 3


def test_unreachable_cluster_only_skips_outside_the_wrapper(monkeypatch):
    monkeypatch.delenv(STRICT_ENV, raising=False)
    with pytest.raises(pytest.skip.Exception):
        on_unreachable()


# --- Un intento usa solo el tiempo que le queda (R03, dentro de `_attempt_identity`) -----------

import types  # noqa: E402
from typing import ClassVar  # noqa: E402

from integration import conftest as guard  # noqa: E402


class _ClusterDouble:
    """`Cluster` del driver sin red: cada `connect()` consume tiempo del reloj falso."""

    made: ClassVar[list[_ClusterDouble]] = []
    plan: ClassVar[list[tuple[float, str]]] = []  # (segundos, "auth" | "ok") por credencial
    clock: _Clock

    def __init__(self, **kwargs):
        self.kwargs, self.timeouts = kwargs, []
        _ClusterDouble.made.append(self)

    def connect(self):
        from cassandra import AuthenticationFailed
        from cassandra.cluster import NoHostAvailable

        cost, outcome = _ClusterDouble.plan.pop(0)
        self.clock.t += cost
        if outcome == "auth":
            raise NoHostAvailable("x", {"127.0.0.1:19141": AuthenticationFailed("credenciales")})
        cluster = self

        class _Session:
            def execute(self, cql, timeout=None):
                cluster.timeouts.append(timeout)
                return types.SimpleNamespace(
                    one=lambda: types.SimpleNamespace(cluster_name="cb-test-cluster")
                )

        return _Session()

    def shutdown(self):
        pass


@pytest.fixture
def driver_double(monkeypatch):
    pytest.importorskip("cassandra")
    import cassandra.cluster

    clock = _Clock()
    _ClusterDouble.made, _ClusterDouble.clock = [], clock
    monkeypatch.setattr(cassandra.cluster, "Cluster", _ClusterDouble)
    monkeypatch.setattr(guard, "time", types.SimpleNamespace(monotonic=clock))
    return _ClusterDouble


def test_each_connection_gets_only_the_remaining_time(driver_double):
    driver_double.plan = [(3.0, "auth"), (0.5, "ok")]  # cb_admin aún no existe; cassandra sí
    assert guard._attempt_identity(4.0) == "cb-test-cluster"
    first, second = driver_double.made
    assert first.kwargs["connect_timeout"] == first.kwargs["control_connection_timeout"] == 4.0
    assert second.kwargs["connect_timeout"] == second.kwargs["control_connection_timeout"] == 1.0
    assert second.timeouts == [pytest.approx(0.5)]  # la consulta, con lo que queda del plazo


def test_connection_timeouts_never_exceed_the_driver_cap(driver_double):
    driver_double.plan = [(0.1, "ok")]
    guard._attempt_identity(30.0)
    assert driver_double.made[0].kwargs["connect_timeout"] == 10.0


def test_no_second_credential_once_the_time_is_spent(driver_double):
    driver_double.plan = [(5.0, "auth"), (0.1, "ok")]
    with pytest.raises(NotReady, match="se agotó el plazo"):
        guard._attempt_identity(4.0)
    assert len(driver_double.made) == 1  # no se construyó un segundo Cluster
