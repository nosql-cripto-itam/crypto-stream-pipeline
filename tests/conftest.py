"""Configuración global de pruebas."""

from hypothesis import HealthCheck, settings

# Las propiedades comprueban corrección, no velocidad: con la máquina cargada (Docker, capturas
# en paralelo) el chequeo `too_slow` y el plazo por ejemplo producían fallos intermitentes que no
# dicen nada del código bajo prueba.
settings.register_profile(
    "proyecto", deadline=None, suppress_health_check=[HealthCheck.too_slow], max_examples=100
)
settings.load_profile("proyecto")


# --- Ninguna prueba simulada abre una conexión real a Cassandra (R08) ---------------------------
#
# Apuntar los hosts a un puerto cerrado no basta: un doble incompleto llegaba al driver real (y un
# `.env` cargado por otra prueba ponía credenciales de verdad). Aquí el límite es el propio driver:
# `Cluster.connect` se reemplaza durante TODA la sesión y cada llamada se decide por la prueba en
# curso. Una llamada bloqueada se lanza en el acto (el hilo de fondo del tablero la convierte en un
# error de lectura) y, como ese error puede quedar absorbido, la prueba además falla al terminar.
#
# - Por omisión: bloqueada.
# - `real_driver`: solo hacia 127.0.0.1 y puertos que no sean del clúster académico ni del
#   desechable (sockets locales que abre la propia prueba).
# - `live_readonly` e `integration`: permitidas (son el camino real, con sus propias barreras).
#
# Una sesión que recoge pruebas `integration` no instala el bloqueo: su barrera de identidad (de
# alcance de sesión) corre antes que cualquier política por prueba.

import threading  # noqa: E402

import pytest  # noqa: E402

FORBIDDEN_PORTS = frozenset({9042, 19041, 19042, 19043, 19141})  # académico y desechable
_GUARD: dict = {"policy": "block", "test": "(fuera de una prueba)", "blocked": []}


class RealConnectionBlocked(RuntimeError):
    """Una prueba simulada intentó abrir una conexión real del driver de Cassandra."""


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


@pytest.fixture(scope="session", autouse=True)
def _cassandra_connection_guard(request):
    if any(item.get_closest_marker("integration") for item in request.session.items):
        yield
        return
    try:
        from cassandra.cluster import Cluster
    except ImportError:  # sin driver no hay nada que bloquear
        yield
        return
    real_connect = Cluster.connect

    def guarded_connect(self, *args, **kwargs):
        targets = _targets(self)
        if _allowed(_GUARD["policy"], targets):
            return real_connect(self, *args, **kwargs)
        message = (
            f"conexión REAL a Cassandra bloqueada: {_GUARD['test']} llamó a Cluster.connect() "
            f"hacia {targets} desde el hilo {threading.current_thread().name!r}. En una prueba "
            "simulada, sustituye `LiveClient._connect` por un doble; si la prueba debe usar el "
            "driver real contra sus propios sockets locales, márcala `real_driver`."
        )
        _GUARD["blocked"].append(message)
        raise RealConnectionBlocked(message)

    Cluster.connect = guarded_connect
    try:
        yield
    finally:
        Cluster.connect = real_connect


@pytest.fixture(autouse=True)
def _cassandra_connection_policy(request):
    node = request.node
    if node.get_closest_marker("live_readonly") or node.get_closest_marker("integration"):
        policy = "any"
    elif node.get_closest_marker("real_driver"):
        policy = "loopback"
    else:
        policy = "block"
    blocked: list[str] = []
    _GUARD.update(policy=policy, test=node.nodeid, blocked=blocked)
    yield
    _GUARD.update(policy="block", test=f"un hilo que sobrevivió a {node.nodeid}")
    if blocked:
        pytest.fail("\n".join(blocked), pytrace=False)
