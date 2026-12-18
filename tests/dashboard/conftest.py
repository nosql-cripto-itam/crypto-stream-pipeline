"""Ninguna prueba del tablero llega al clúster académico salvo las marcadas `live_readonly`.

La barrera de verdad está en `tests/conftest.py` (R08): bloquea `Cluster.connect` en toda prueba
que no sea `real_driver`, `live_readonly` o `integration`, y hace fallar la que lo intente. Esto de
aquí es solo una segunda capa, no el aislamiento: `CB_CASSANDRA_HOSTS` apunta a un puerto local
cerrado antes de cada prueba (el `.env` no lo pisa: `config.load_dotenv` solo rellena variables
ausentes), así que ni el sondeo TCP sale del equipo. Las pruebas que necesitan otro destino
(sockets locales que callan) lo fijan ellas mismas.
"""

from __future__ import annotations

import pytest

CLOSED = "127.0.0.1:9"  # discard: nada escucha ahí en este equipo


@pytest.fixture(autouse=True)
def _never_the_academic_cluster(request, monkeypatch):
    if request.node.get_closest_marker("live_readonly") is None:
        monkeypatch.setenv("CB_CASSANDRA_HOSTS", CLOSED)


@pytest.fixture
def approved_destination(monkeypatch):
    """La validación de destino de la grabación (F03) da por bueno el clúster del proyecto, SIN
    cambiar CB_CASSANDRA_HOSTS: el entorno sigue en el puerto cerrado, así que si algo se saliera
    de los dobles tampoco llegaría a los puertos 19041 a 19043."""
    from coinbase_pipeline import config

    approved = ",".join(config.RECORDING_HOSTS)
    monkeypatch.setattr(config, "recording_hosts", lambda: approved)
    return approved


@pytest.fixture
def network_spy(monkeypatch):
    """Registra cada intento de conexión (TCP o del driver) y lo rechaza SIN llamar al real.

    Cubre `socket.create_connection` (sondeo TCP), `socket.socket.connect`/`connect_ex` (cualquier
    otro socket, también los del reactor del driver) y `Cluster.connect` (apertura de sesión, con
    sus puntos de contacto). Nada sale del proceso: sirve para probar destinos prohibidos (p. ej.
    127.0.0.1:9042, el clúster del curso) sin contactarlos. Devuelve la lista de `(host, puerto)`.
    """
    import errno
    import socket

    attempts: list[tuple[str, int | None]] = []

    def where(address) -> tuple[str, int | None]:
        if isinstance(address, tuple) and len(address) >= 2:
            return str(address[0]), int(address[1])
        return str(address), None

    def create_connection(address, *args, **kwargs):
        attempts.append(where(address))
        raise ConnectionRefusedError(errno.ECONNREFUSED, "rechazado por network_spy")

    def connect(self, address):
        attempts.append(where(address))
        raise ConnectionRefusedError(errno.ECONNREFUSED, "rechazado por network_spy")

    def connect_ex(self, address):
        attempts.append(where(address))
        return errno.ECONNREFUSED

    monkeypatch.setattr(socket, "create_connection", create_connection)
    monkeypatch.setattr(socket.socket, "connect", connect)
    monkeypatch.setattr(socket.socket, "connect_ex", connect_ex)
    try:
        from cassandra.cluster import Cluster
    except ImportError:  # sin driver no hay sesiones que espiar
        return attempts

    def cluster_connect(self, *args, **kwargs):
        for point in self.contact_points:
            attempts.append(
                (str(getattr(point, "address", point)), getattr(point, "port", self.port))
            )
        raise ConnectionRefusedError(errno.ECONNREFUSED, "rechazado por network_spy")

    monkeypatch.setattr(Cluster, "connect", cluster_connect)
    return attempts
