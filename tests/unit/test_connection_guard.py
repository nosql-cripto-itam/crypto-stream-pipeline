"""La barrera de tests/conftest.py contra conexiones reales desde pruebas simuladas (R08).

Se prueba en una sesión de pytest aparte (subproceso) con el mismo conftest: así la barrera de
ESTA sesión no se mezcla con la que se está probando. Ningún destino de abajo escucha, y eso se
comprueba antes: aun si la barrera faltara (como en el código anterior), la conexión no llegaría a
ningún clúster. El puerto «prohibido» es 9042 (el CQL por omisión, en la lista de la barrera), nunca
uno del clúster académico: una versión anterior de esta prueba usó 19041 y, corrida contra el código
sin barrera, intentó un inicio de sesión (rechazado) en el clúster académico.

Las pruebas de C02 (hilos que sobreviven a la sesión) ni siquiera cargan el driver: un paquete
`cassandra` doble en el directorio de la sesión interna lo reemplaza, registra en un archivo cada
`connect()` que le llega y no abre sockets. Los hilos tardíos además se niegan a llamar si
`Cluster` no es ese doble.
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


# --- C02: la barrera dura todo el proceso, también después de la sesión -------------------------

STUB_CLUSTER = """
from pathlib import Path

RECEIVED = Path(__file__).resolve().parent.parent / "recibidas.txt"


class Cluster:
    CB_STUB = True  # los hilos tardíos comprueban esto antes de llamar

    def __init__(self, contact_points=("127.0.0.1",), port=9042, **kwargs):
        self.contact_points, self.port = list(contact_points), port

    def connect(self, keyspace=None):  # si llega aquí, la barrera la dejó pasar
        with RECEIVED.open("a", encoding="utf-8") as f:
            f.write(f"{keyspace}\\n")
        return object()

    def shutdown(self):
        pass
"""

LATE_HOOKS = """
import threading
from pathlib import Path

import pytest

SESSION_FINISH, UNCONFIGURE = threading.Event(), threading.Event()
JOIN: list[threading.Thread] = []
OUTCOME = Path(__file__).resolve().parent / "resultado.txt"


def late(event, tag):
    \"\"\"Hilo NO demonio que espera `event` y entonces intenta conectar.\"\"\"
    from cassandra.cluster import Cluster

    def run():
        event.wait(30)
        if not getattr(Cluster, "CB_STUB", False):  # nunca contra el driver real
            outcome = "SIN DOBLE: no se intentó"
        else:
            try:
                Cluster(contact_points=["127.0.0.1"], port=9042).connect(tag)
                outcome = "PERMITIDA"
            except Exception as exc:
                outcome = type(exc).__name__
        with OUTCOME.open("a", encoding="utf-8") as f:
            f.write(f"{tag} {outcome}\\n")

    thread = threading.Thread(target=run, name=f"cb-tardio-{tag}")
    thread.start()
    return thread


@pytest.hookimpl(tryfirst=True)  # antes que el informe de la barrera en tests/conftest.py
def pytest_sessionfinish(session):
    SESSION_FINISH.set()
    for thread in JOIN:
        thread.join(10)


def pytest_unconfigure(config):
    UNCONFIGURE.set()  # el hilo corre mientras el intérprete espera hilos al salir
"""

LATE_SIMULATED = """
import latehooks


def test_simulated_test_leaves_late_background_work():
    latehooks.JOIN.append(latehooks.late(latehooks.SESSION_FINISH, "en-sessionfinish"))
    latehooks.late(latehooks.UNCONFIGURE, "al-salir")
"""

LATE_INTEGRATION = """
import latehooks
import pytest
from cassandra.cluster import Cluster

pytestmark = pytest.mark.integration


@pytest.fixture(scope="session", autouse=True)
def identity():  # como isolated_cluster: de sesión, antes de cualquier fixture por prueba
    Cluster(contact_points=["127.0.0.1"], port=9042).connect("identidad-de-sesion")
    yield


def test_integration_path_keeps_its_window():
    Cluster(contact_points=["127.0.0.1"], port=9042).connect("prueba-de-integracion")
    latehooks.JOIN.append(latehooks.late(latehooks.SESSION_FINISH, "tardia-de-integracion"))
"""


@pytest.fixture
def stubbed(pytester):
    """Sesión interna con el conftest real, el driver doble y los ganchos tardíos."""
    shutil.copy(ROOT / "tests" / "conftest.py", pytester.path / "conftest.py")
    pytester.makeini(
        "[pytest]\nmarkers =\n    real_driver: x\n    live_readonly: x\n    integration: x\n"
    )
    stub = pytester.mkpydir("cassandra")
    (stub / "cluster.py").write_text(STUB_CLUSTER, encoding="utf-8")
    pytester.makepyfile(latehooks=LATE_HOOKS)
    return pytester


def _run_late(pytester, test_file):
    result = pytester.runpytest_subprocess("-p", "no:cacheprovider", "-p", "latehooks", test_file)
    lines = (pytester.path / "resultado.txt").read_text(encoding="utf-8").split()
    outcome = dict(zip(lines[::2], lines[1::2], strict=True))
    received = pytester.path / "recibidas.txt"
    return (
        result,
        outcome,
        (received.read_text(encoding="utf-8").split() if received.exists() else []),
    )


def test_late_thread_after_session_teardown_never_reaches_the_driver(stubbed):
    """Repro de Codex (C02): hilo de una prueba simulada que conecta después del teardown."""
    stubbed.makepyfile(test_late=LATE_SIMULATED)
    result, outcome, received = _run_late(stubbed, "test_late.py")
    assert outcome == {
        "en-sessionfinish": "RealConnectionBlocked",  # en pytest_sessionfinish
        "al-salir": "RealConnectionBlocked",  # tras pytest_unconfigure, al salir el intérprete
    }
    assert received == []  # el doble nunca recibió el intento prohibido
    result.assert_outcomes(passed=1)
    assert result.ret == 1  # el intento en sessionfinish se informa y la sesión no es un éxito
    out = result.stdout.str()
    assert "conexiones reales bloqueadas fuera de las pruebas" in out
    assert "después de la sesión" in out and "'cb-tardio-en-sessionfinish'" in out
    assert "'cb-tardio-al-salir'" in result.stderr.str()  # después de pytest: solo stderr


RACE = """
import threading
from pathlib import Path

import latehooks
import pytest
from cassandra.cluster import Cluster

OUTCOME = Path(__file__).resolve().parent / "resultado.txt"


class Point:
    \"\"\"Contact point doble: resolver su dirección avisa `entered` y espera `release`.\"\"\"

    port = 9  # loopback y fuera de FORBIDDEN_PORTS: con la ventana abierta, `real_driver` pasa

    def __init__(self, entered, release):
        self.entered, self.release = entered, release

    @property
    def address(self):
        self.entered.set()
        assert self.release.wait(30)
        return "127.0.0.1"


def connect_in_thread(tag, release):
    \"\"\"Hilo que entra a `Cluster.connect` y queda detenido resolviendo los destinos.\"\"\"
    entered = threading.Event()

    def run():
        if not getattr(Cluster, "CB_STUB", False):  # nunca contra el driver real
            outcome = "SIN DOBLE: no se intentó"
        else:
            try:
                Cluster(contact_points=[Point(entered, release)]).connect(tag)
                outcome = "PERMITIDA"
            except Exception as exc:
                outcome = type(exc).__name__
        with OUTCOME.open("a", encoding="utf-8") as f:
            f.write(f"{tag} {outcome}\\n")

    thread = threading.Thread(target=run, name=f"cb-carrera-{tag}")
    thread.start()
    assert entered.wait(10)  # ya está dentro de guarded_connect, resolviendo el destino
    return thread


@pytest.mark.real_driver
def test_connect_blocked_while_resolving_targets():
    # Control: liberado con la ventana abierta, llega al doble (la prueba no es vacía).
    release = threading.Event()
    inside = connect_in_thread("dentro-de-la-ventana", release)
    release.set()
    inside.join(10)
    # La carrera de Codex: se libera en pytest_sessionfinish, con la ventana ya cerrada.
    latehooks.JOIN.append(connect_in_thread("ventana-cerrada", latehooks.SESSION_FINISH))
"""


def test_connect_resumed_after_its_window_closed_never_reaches_the_driver(stubbed):
    """Repro de Codex (C02 residual): un hilo entra a `guarded_connect` con la ventana abierta,
    se bloquea resolviendo los destinos y sigue cuando la ventana ya se cerró. Antes la política
    se leía al entrar y la conexión llegaba al driver."""
    stubbed.makepyfile(test_race=RACE)
    result, outcome, received = _run_late(stubbed, "test_race.py")
    assert outcome == {
        "dentro-de-la-ventana": "PERMITIDA",
        "ventana-cerrada": "RealConnectionBlocked",
    }
    assert received == ["dentro-de-la-ventana"]  # el intento prohibido nunca llegó al doble
    result.assert_outcomes(passed=1)
    assert result.ret == 1  # se informa en pytest_sessionfinish
    out = result.stdout.str()
    assert "conexiones reales bloqueadas fuera de las pruebas" in out
    assert "'cb-carrera-ventana-cerrada'" in out and "('127.0.0.1', 9)" in out


def test_integration_keeps_its_window_and_late_work_after_it_is_blocked(stubbed):
    stubbed.makepyfile(test_late_integration=LATE_INTEGRATION)
    result, outcome, received = _run_late(stubbed, "test_late_integration.py")
    assert received == ["identidad-de-sesion", "prueba-de-integracion"]
    assert outcome == {"tardia-de-integracion": "RealConnectionBlocked"}
    result.assert_outcomes(passed=1)
    assert result.ret == 1
