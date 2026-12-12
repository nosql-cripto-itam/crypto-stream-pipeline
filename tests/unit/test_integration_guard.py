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


def _sequence(*outcomes):
    calls = []

    def attempt():
        outcome = outcomes[min(len(calls), len(outcomes) - 1)]
        calls.append(outcome)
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
