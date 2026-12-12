"""Las pruebas de integración solo corren contra el clúster DESECHABLE de `compose.test.yaml`.

Nunca contra el clúster académico: el entorno se fija aquí (no se lee `.env`) y, antes de
cualquier escritura, se exige una identidad positiva (`cluster_name = cb-test-cluster` en
`system.local`). Un puerto distinto no basta como prueba; el nombre del clúster sí.

Las contraseñas de abajo no son secretos: valen solo para ese clúster local, efímero (tmpfs) y
ligado a 127.0.0.1.
"""

from __future__ import annotations

import os
import socket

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
START = "docker compose -f compose.test.yaml up -d --wait"


def _reachable() -> bool:
    host, port = TEST_HOSTS.split(":")
    try:
        with socket.create_connection((host, int(port)), timeout=0.5):
            return True
    except OSError:
        return False


def _cluster_name() -> str:
    """Nombre del clúster detrás de TEST_HOSTS, sin escribir nada (superusuario o cb_admin)."""
    from cassandra.auth import PlainTextAuthProvider
    from cassandra.cluster import Cluster, NoHostAvailable
    from cassandra.connection import DefaultEndPoint

    host, port = TEST_HOSTS.split(":")
    last: Exception | None = None
    for user, password in (("cb_admin", TEST_ENV["CB_ADMIN_PASSWORD"]), ("cassandra", "cassandra")):
        cluster = Cluster(
            contact_points=[DefaultEndPoint(host, int(port))],
            auth_provider=PlainTextAuthProvider(user, password),
            protocol_version=5,
            connect_timeout=10,
        )
        try:
            session = cluster.connect()
            return session.execute("SELECT cluster_name FROM system.local").one().cluster_name
        except NoHostAvailable as exc:
            last = exc
        finally:
            cluster.shutdown()
    raise RuntimeError(f"no se pudo identificar el clúster de pruebas: {last}")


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
            pytest.skip(f"clúster de pruebas apagado en {TEST_HOSTS}: `{START}`")
        name = _cluster_name()
        require_test_cluster(name)
        from coinbase_pipeline.ops import setup_db

        setup_db()
        yield name
    finally:
        for key, value in saved.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
