"""Configuración global de pruebas."""

from hypothesis import HealthCheck, settings

# Las propiedades comprueban corrección, no velocidad: con la máquina cargada (Docker, capturas
# en paralelo) el chequeo `too_slow` y el plazo por ejemplo producían fallos intermitentes que no
# dicen nada del código bajo prueba.
settings.register_profile(
    "proyecto", deadline=None, suppress_health_check=[HealthCheck.too_slow], max_examples=100
)
settings.load_profile("proyecto")


# --- Ninguna prueba simulada abre una conexión real a Cassandra (R08, C02) ----------------------
#
# Apuntar los hosts a un puerto cerrado no basta: un doble incompleto llegaba al driver real (y un
# `.env` cargado por otra prueba ponía credenciales de verdad). Aquí el límite es el propio driver:
# `Cluster.connect` se reemplaza al importar este conftest y NO se restaura nunca, ni al cerrar la
# sesión ni al salir el intérprete: un hilo de fondo que sobreviva a todo (C02: antes, el teardown
# devolvía el `connect` real y un hilo tardío llegaba al driver) sigue encontrando la barrera. Cada
# llamada se decide por la ventana abierta en ese momento; fuera de toda ventana, bloqueada.
#
# - Por omisión: bloqueada. Una llamada bloqueada se lanza en el acto (el hilo de fondo del
#   tablero la convierte en un error de lectura) y, como ese error puede quedar absorbido, además
#   se informa: en la prueba en curso (falla al terminar), al cerrar la sesión (intentos entre
#   pruebas) o en `pytest_sessionfinish` (antes de la primera prueba o después de la última: la
#   sesión termina con código 1). Después de `pytest_sessionfinish` (p. ej. hilos que el intérprete
#   espera al salir) sigue bloqueada y solo se puede avisar por stderr.
# - `real_driver`: durante la prueba, solo hacia 127.0.0.1 y nunca a un puerto de los clústeres
#   conocidos (académico, desechable, el del curso y el CQL por omisión). Es una lista de
#   exclusión: el puerto lo elige cada prueba (sus propios sockets locales que callan, o el 9).
# - `live_readonly`: permitida durante la prueba (el camino real, con sus propias barreras).
# - `integration`: permitida durante TODO el protocolo de la prueba (preparación, prueba y cierre),
#   porque su barrera de identidad (`tests/integration/conftest.py`, de alcance de sesión) corre en
#   la preparación de la primera prueba, antes que cualquier fixture por prueba.
#
# Una sesión no puede mezclar pruebas con conexión real (`integration`, `live_readonly`) con otras:
# un hilo que sobreviviera a una prueba simulada heredaría el permiso de la siguiente. Se aborta
# antes de la primera prueba.
#
# La autorización se decide al despachar: `guarded_connect` resuelve los destinos y solo entonces
# lee la política, justo antes de llamar al `connect` real. La única sincronización es que `state`
# se reemplaza entero (una tupla, lectura atómica); un candado no agregaría nada (soltarlo antes de
# despachar deja el mismo hueco, y retenerlo durante `connect` bloquearía a los demás). Lo ya
# despachado no se revoca: una conexión que el driver ya está abriendo termina aunque la ventana
# se cierre.
#
# Límite conocido: la política es la de la ventana en curso, no la del código que creó el hilo. Un
# intento tardío durante otra prueba simulada se le atribuye a esa otra (y la hace fallar: sigue
# siendo un fallo cerrado); en una sesión de solo `integration` o solo `live_readonly`, un hilo de
# una prueba anterior hereda el permiso de la siguiente (todas son del camino real).

import sys  # noqa: E402
import threading  # noqa: E402

import pytest  # noqa: E402

# 19041-19043 académico, 19141 desechable, 9041-9043 clúster del curso (../labs-setup), 9042 CQL
FORBIDDEN_PORTS = frozenset({9041, 9042, 9043, 19041, 19042, 19043, 19141})
REAL_MARKERS = ("integration", "live_readonly")
_OUTSIDE: list[str] = []  # intentos fuera de la sesión de fixtures: se informan al terminar
# `state` se reemplaza entero (una tupla) para que un hilo nunca lea política y destino mezclados.
_GUARD: dict = {
    "state": ("block", "(fuera de una prueba: antes de la sesión)", _OUTSIDE),
    "baseline": "block",  # política fuera de la ventana de la prueba, dentro de su protocolo
    "orphans": _OUTSIDE,  # adónde van los intentos entre pruebas
    "finished": False,  # pytest_sessionfinish ya informó: lo que llegue solo puede ir a stderr
}


class RealConnectionBlocked(RuntimeError):
    """Una prueba simulada intentó abrir una conexión real del driver de Cassandra."""


def _set(policy: str, label: str, sink: list[str]) -> None:
    _GUARD["state"] = (policy, label, sink)


def _targets(cluster) -> list[tuple[str, int]]:
    out = []
    for point in getattr(cluster, "contact_points", None) or []:
        address = getattr(point, "address", point)
        port = getattr(point, "port", None) or getattr(cluster, "port", 9042)
        out.append((str(address), int(port)))
    return out


def _allowed(policy: str, targets: list[tuple[str, int]]) -> bool:
    if policy == "any":
        return True
    if policy == "loopback":
        return bool(targets) and all(
            host == "127.0.0.1" and port not in FORBIDDEN_PORTS for host, port in targets
        )
    return False


def _real(item) -> bool:
    return any(item.get_closest_marker(m) for m in REAL_MARKERS)


def _install_guard() -> None:
    """Reemplaza `Cluster.connect` para el resto del proceso (una sola vez)."""
    try:
        from cassandra.cluster import Cluster
    except ImportError:  # sin driver no hay nada que bloquear
        return
    if getattr(Cluster.connect, "_cb_connection_guard", False):
        return
    real_connect = Cluster.connect

    def guarded_connect(self, *args, **kwargs):
        # Primero los destinos: resolverlos puede bloquear (un `contact_point` que calcula su
        # dirección) y la ventana cerrarse mientras tanto. La política se lee DESPUÉS, en una sola
        # lectura de la tupla y sin nada que toque el clúster antes de despachar (C02 residual).
        targets = _targets(self)
        policy, label, sink = _GUARD["state"]
        if _allowed(policy, targets):
            return real_connect(self, *args, **kwargs)
        message = (
            f"conexión REAL a Cassandra bloqueada: {label} llamó a Cluster.connect() hacia "
            f"{targets} desde el hilo {threading.current_thread().name!r}. En una prueba "
            "simulada, sustituye `LiveClient._connect` por un doble; si la prueba debe usar el "
            "driver real contra sus propios sockets locales, márcala `real_driver`."
        )
        sink.append(message)
        if _GUARD["finished"]:
            print(message, file=sys.stderr, flush=True)
        raise RealConnectionBlocked(message)

    guarded_connect._cb_connection_guard = True
    Cluster.connect = guarded_connect


_install_guard()


@pytest.hookimpl(wrapper=True)
def pytest_runtest_protocol(item, nextitem):
    """Ventana de `integration`: todo el protocolo de la prueba (incluye fixtures de sesión)."""
    _GUARD["baseline"] = "any" if item.get_closest_marker("integration") else "block"
    _, label, sink = _GUARD["state"]
    _set(_GUARD["baseline"], label, sink)
    try:
        return (yield)
    finally:
        _GUARD["baseline"] = "block"
        _, label, sink = _GUARD["state"]
        _set("block", label, sink)


@pytest.hookimpl(trylast=True)
def pytest_sessionfinish(session):
    """Último punto en que pytest todavía puede informar: intentos antes o después de la sesión."""
    _set("block", "(fuera de una prueba: después de la sesión)", _OUTSIDE)
    _GUARD["finished"] = True
    if not _OUTSIDE:
        return
    reporter = session.config.pluginmanager.get_plugin("terminalreporter")
    if reporter is not None:
        reporter.write_sep("=", "conexiones reales bloqueadas fuera de las pruebas", red=True)
        for message in _OUTSIDE:
            reporter.write_line(message)
    else:
        print("\n".join(_OUTSIDE), file=sys.stderr)
    if session.exitstatus == pytest.ExitCode.OK:
        session.exitstatus = pytest.ExitCode.TESTS_FAILED


@pytest.fixture(scope="session", autouse=True)
def _cassandra_connection_guard(request):
    items = request.session.items
    real = [item for item in items if _real(item)]
    if real and len(real) != len(items):
        pytest.exit(
            f"esta sesión mezcla {len(real)} prueba(s) con conexión real (integration/"
            f"live_readonly) con {len(items) - len(real)} simulada(s): la barrera de conexiones "
            "(tests/conftest.py, R08) no puede cubrir ambas. Córrelas por separado: la suite por "
            "omisión sin -m, `pytest -m live_readonly`, o `scripts/disposable_cluster.py test`.",
            returncode=4,
        )
    orphans: list[str] = []
    _GUARD["orphans"] = orphans
    _set(_GUARD["baseline"], "(fuera de una prueba: entre pruebas)", orphans)
    try:
        yield
    finally:
        # Desde aquí, lo tardío ya no es de esta sesión de fixtures: lo informa sessionfinish.
        _GUARD["orphans"] = _OUTSIDE
        _set("block", "(fuera de una prueba: después de la sesión)", _OUTSIDE)
    if orphans:  # intentos entre pruebas: nadie más los informó
        pytest.fail("\n".join(orphans), pytrace=False)


@pytest.fixture(autouse=True)
def _cassandra_connection_policy(request):
    node = request.node
    if _real(node):
        policy = "any"
    elif node.get_closest_marker("real_driver"):
        policy = "loopback"
    else:
        policy = "block"
    blocked: list[str] = []
    _set(policy, node.nodeid, blocked)
    yield
    # Lo que llegue desde ahora (un hilo que sobrevivió) va a la lista de la sesión, con la
    # política de fuera de la prueba (bloqueada, salvo dentro del protocolo de `integration`).
    _set(_GUARD["baseline"], f"un hilo que sobrevivió a {node.nodeid}", _GUARD["orphans"])
    if blocked:
        pytest.fail("\n".join(blocked), pytrace=False)
