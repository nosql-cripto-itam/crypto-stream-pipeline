"""La barrera de tests/conftest.py contra conexiones reales desde pruebas simuladas (R08).

Se prueba en una sesión de pytest aparte (subproceso) con el mismo conftest: así la barrera de
ESTA sesión no se mezcla con la que se está probando. Ningún destino de abajo escucha, y eso se
comprueba antes: aun si la barrera faltara (como en el código anterior), la conexión no llegaría a
ningún clúster. El puerto «prohibido» es 9042 (el CQL por omisión, en la lista de la barrera), nunca
uno del clúster académico: una versión anterior de esta prueba usó 19041 y, corrida contra el código
sin barrera, intentó un inicio de sesión (rechazado) en el clúster académico.
"""

from __future__ import annotations

import shutil
import socket
from pathlib import Path

import pytest

pytest_plugins = ["pytester"]
pytest.importorskip("cassandra")

ROOT = Path(__file__).resolve().parents[2]

INNER = '''
import time

import pytest
from cassandra.auth import PlainTextAuthProvider
from cassandra.cluster import Cluster, NoHostAvailable
from cassandra.connection import DefaultEndPoint


def _connect(host, port):
    cluster = Cluster(
        contact_points=[DefaultEndPoint(host, port)],
        auth_provider=PlainTextAuthProvider("cb_monitor", "x"),
        protocol_version=5,
        connect_timeout=0.5,
    )
    try:
        cluster.connect()
    finally:
        cluster.shutdown()


def test_incomplete_double_in_a_background_thread():
    """Como el tablero: el error se absorbe en un hilo y la prueba «pasaría» sin la barrera."""
    import threading

    def background():
        try:
            _connect("127.0.0.1", 9)
        except Exception:
            pass

    started = time.monotonic()
    t = threading.Thread(target=background, name="cb-open-simulado")
    t.start()
    t.join(5)
    assert time.monotonic() - started < 0.5  # bloqueada en el acto, sin intentar la red


@pytest.mark.real_driver
def test_real_driver_test_cannot_reach_a_forbidden_port():
    with pytest.raises(RuntimeError, match="bloqueada"):  # en el acto, en el mismo hilo
        _connect("127.0.0.1", 9042)


@pytest.mark.real_driver
def test_real_driver_test_reaches_its_own_loopback_socket():
    with pytest.raises(NoHostAvailable):  # la rechaza el sistema operativo: la barrera la dejó
        _connect("127.0.0.1", 9)
'''

BETWEEN = """
import pytest
from test_inner import _connect


@pytest.fixture(scope="module")
def late():
    yield
    try:  # corre después de la política de la prueba: el intento no es de ninguna prueba
        _connect("127.0.0.1", 9)
    except Exception:
        pass


def test_uses_late_fixture(late):
    pass
"""

LIVE = """
import pytest
from cassandra.cluster import NoHostAvailable
from test_inner import _connect


@pytest.mark.live_readonly
def test_live_readonly_stays_authorized():
    with pytest.raises(NoHostAvailable):
        _connect("127.0.0.1", 9)
"""

MIXED = """
import pytest


def test_simulated():
    pass


@pytest.mark.live_readonly
def test_real():
    pass
"""


def _listening(port: int) -> bool:
    with socket.socket() as s:
        s.settimeout(0.3)
        return s.connect_ex(("127.0.0.1", port)) == 0


@pytest.fixture
def inner(pytester):
    if _listening(9) or _listening(9042):
        pytest.skip("127.0.0.1:9 o :9042 escuchan en este equipo: la prueba exige que no")
    shutil.copy(ROOT / "tests" / "conftest.py", pytester.path / "conftest.py")
    pytester.makeini(
        "[pytest]\nmarkers =\n    real_driver: x\n    live_readonly: x\n    integration: x\n"
    )
    pytester.makepyfile(test_inner=INNER)
    return pytester


def test_guard_blocks_simulated_tests_and_only_authorizes_marked_real_paths(inner):
    inner.makepyfile(test_between=BETWEEN)
    result = inner.runpytest_subprocess("-p", "no:cacheprovider", "-rA")
    out = result.stdout.str()
    # 4 pasan; fallan al terminar las dos bloqueadas y, al cerrar la sesión, el intento huérfano
    result.assert_outcomes(passed=4, errors=3)
    assert "ERROR at teardown of test_incomplete_double_in_a_background_thread" in out
    assert "ERROR at teardown of test_real_driver_test_cannot_reach_a_forbidden_port" in out
    assert "conexión REAL a Cassandra bloqueada" in out and "'cb-open-simulado'" in out
    assert "('127.0.0.1', 9042)" in out and "márcala `real_driver`" in out
    assert "un hilo que sobrevivió a test_between.py::test_uses_late_fixture" in out


def test_live_readonly_alone_stays_authorized(inner):
    inner.makepyfile(test_live=LIVE)
    inner.runpytest_subprocess("-p", "no:cacheprovider", "test_live.py").assert_outcomes(passed=1)


def test_a_session_mixing_real_and_simulated_tests_is_refused(inner):
    inner.makepyfile(test_mixed=MIXED)
    result = inner.runpytest_subprocess("-p", "no:cacheprovider", "test_mixed.py")
    assert result.ret == 4
    assert "mezcla 1 prueba(s) con conexión real" in result.stdout.str()
    result.assert_outcomes()  # ninguna llegó a correr
