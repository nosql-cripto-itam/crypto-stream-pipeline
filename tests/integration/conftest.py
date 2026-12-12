"""Las pruebas de integración solo corren contra el clúster DESECHABLE de `compose.test.yaml`.

Nunca contra el clúster académico: el entorno se fija aquí (no se lee `.env`) y, antes de
cualquier escritura, se exige una identidad positiva (`cluster_name = cb-test-cluster` en
`system.local`). Un puerto distinto no basta como prueba; el nombre del clúster sí.

Las contraseñas de abajo no son secretos: valen solo para ese clúster local, efímero (tmpfs) y
ligado a 127.0.0.1.

Arranque y apagado: `scripts/disposable_cluster.py` (nombre de proyecto fijo y configuración
verificada antes de tocar Docker). Esta suite se corre con
`uv run python scripts/disposable_cluster.py test`.
"""

from __future__ import annotations

import os
import socket
import time

import pytest

TEST_HOSTS = "127.0.0.1:19141"
TEST_CLUSTER_NAME = "cb-test-cluster"
TEST_ENV = {
    "CB_CASSANDRA_HOSTS": TEST_HOSTS,
    "CB_REPLICATION_FACTOR": "1",
    "CB_NODE_CONTAINERS": "cb-test-cassandra",
    "CB_ADMIN_PASSWORD": "solo-pruebas-admin",
    "CB_INGEST_PASSWORD": "solo-pruebas-ingest",
    "CB_ANALYTICS_PASSWORD": "solo-pruebas-analytics",
    "CB_MONITOR_PASSWORD": "solo-pruebas-monitor",
}
START = "uv run python scripts/disposable_cluster.py up"
IDENTITY_WAIT_S = 120.0  # arranque en frío: el rol `cassandra` aparece ~10 s después del puerto
IDENTITY_RETRY_S = 2.0
# Lo fija `scripts/disposable_cluster.py test`: ahí un CQL inalcanzable es un fallo, no un «saltar».
STRICT_ENV = "CB_INTEGRATION_STRICT"


def _reachable() -> bool:
    host, port = TEST_HOSTS.split(":")
    try:
        with socket.create_connection((host, int(port)), timeout=0.5):
            return True
    except OSError:
        return False


class NotReady(Exception):
    """Estado transitorio que SÍ se puede reintentar: nada se escribió y nada se autenticó."""

    def __init__(self, kind: str, detail: str) -> None:
        super().__init__(f"{kind}: {detail}")
        self.kind = kind  # "servidor no disponible" | "autenticación aún sin inicializar"


def _attempt_identity(remaining_s: float = IDENTITY_WAIT_S, hosts: str = TEST_HOSTS) -> str:
    """Una ronda de solo lectura: el `cluster_name` detrás de `hosts`, o `NotReady`.

    Usa como mucho `remaining_s` (lo que le queda al plazo total) para conectar y consultar. El
    driver no garantiza cortar `connect()` ni `shutdown()` justo en ese tiempo (puede pasarse unos
    segundos); por eso quien llama vuelve a mirar el reloj y descarta una respuesta tardía.

    Prueba `cb_admin` (existe tras `setup_db`) y luego `cassandra/cassandra` (solo en un clúster
    recién creado). Si las dos credenciales fallan en la AUTENTICACIÓN, es un clúster en frío al
    que aún no le crean los roles (o uno ajeno: el plazo acotado lo distingue). Cualquier otro
    fallo de conexión es «servidor no disponible». Una autenticación exitosa devuelve el nombre,
    sea cual sea: compararlo no es asunto de esta función.
    """
    from cassandra import AuthenticationFailed, OperationTimedOut
    from cassandra.auth import PlainTextAuthProvider
    from cassandra.cluster import Cluster, NoHostAvailable
    from cassandra.connection import DefaultEndPoint

    host, port = hosts.split(":")
    deadline = time.monotonic() + remaining_s
    auth_errors = []
    for user, password in (("cb_admin", TEST_ENV["CB_ADMIN_PASSWORD"]), ("cassandra", "cassandra")):
        left = deadline - time.monotonic()
        if left <= 0:
            raise NotReady("servidor no disponible", "se agotó el plazo dentro del intento")
        cluster = Cluster(
            contact_points=[DefaultEndPoint(host, int(port))],
            auth_provider=PlainTextAuthProvider(user, password),
            protocol_version=5,
            connect_timeout=min(10.0, left),
            control_connection_timeout=min(10.0, left),
        )
        try:
            try:
                session = cluster.connect()
            except NoHostAvailable as exc:
                errors = list(exc.errors.values())
                if errors and all(isinstance(e, AuthenticationFailed) for e in errors):
                    auth_errors.append(f"{user}: {errors[0]}")
                    continue
                raise NotReady("servidor no disponible", str(exc)) from None
            except OperationTimedOut as exc:
                raise NotReady("servidor no disponible", str(exc)) from None
            return (
                session.execute(
                    "SELECT cluster_name FROM system.local",
                    timeout=max(0.01, deadline - time.monotonic()),
                )
                .one()
                .cluster_name
            )
        finally:
            cluster.shutdown()
    raise NotReady("autenticación aún sin inicializar", "; ".join(auth_errors))


def wait_for_identity(
    attempt=_attempt_identity,
    *,
    timeout_s: float = IDENTITY_WAIT_S,
    retry_s: float = IDENTITY_RETRY_S,
    clock=time.monotonic,
    sleep=time.sleep,
) -> str:
    """Reintenta SOLO `NotReady`, con un plazo ABSOLUTO. Devuelve el primer nombre leído a tiempo.

    El plazo acota todo: no se empieza un intento sin tiempo restante, cada intento recibe solo lo
    que queda (conexión y consulta), la espera entre intentos se recorta, y una respuesta que llega
    después del plazo se rechaza aunque traiga el nombre correcto: no autoriza ninguna escritura.

    El nombre se compara fuera de aquí (`require_test_cluster`): una identidad inesperada no es un
    estado transitorio y nunca se «espera» hasta que cambie.
    """
    deadline = clock() + timeout_s
    last = "ningún intento"
    while (remaining := deadline - clock()) > 0:
        try:
            name = attempt(remaining)
        except NotReady as exc:
            last = str(exc)
            sleep(min(retry_s, max(0.0, deadline - clock())))
            continue
        if clock() > deadline:
            raise RuntimeError(
                f"la identidad del clúster ({name!r}) llegó después del plazo de {timeout_s:.0f} s:"
                " no se acepta"
            )
        return name
    raise RuntimeError(
        f"no se pudo identificar el clúster de pruebas en {timeout_s:.0f} s ({last})"
    )


def on_unreachable() -> None:
    """Puerto CQL cerrado: fuera del envoltorio se saltan las pruebas; con él, la sesión falla."""
    message = f"clúster de pruebas inalcanzable en {TEST_HOSTS}: `{START}`"
    if os.environ.get(STRICT_ENV) == "1":
        pytest.exit(message + " (modo estricto: no es un éxito)", returncode=3)
    pytest.skip(message)


def require_test_cluster(name: str) -> None:
    """Aborta TODA la sesión de pruebas si el clúster no es el desechable."""
    if name != TEST_CLUSTER_NAME:
        pytest.exit(
            f"{TEST_HOSTS} es el clúster {name!r}, no {TEST_CLUSTER_NAME!r}: "
            "se aborta antes de escribir nada",
            returncode=3,
        )


@pytest.fixture(scope="session", autouse=True)
def isolated_cluster():
    """Fija el entorno de pruebas, verifica la identidad y aplica `setup_db` (idempotente)."""
    saved = {key: os.environ.get(key) for key in TEST_ENV}
    os.environ.update(TEST_ENV)
    try:
        if not _reachable():
            on_unreachable()
        name = wait_for_identity()
        require_test_cluster(name)  # antes de setup_db: la primera escritura
        from coinbase_pipeline.ops import setup_db

        setup_db()
        yield name
    finally:
        for key, value in saved.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
