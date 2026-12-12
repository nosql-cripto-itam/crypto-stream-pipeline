"""Ninguna prueba del tablero llega al clúster académico salvo las marcadas `live_readonly`.

Red de seguridad: `CB_CASSANDRA_HOSTS` apunta a un puerto local cerrado antes de cada prueba (el
`.env` no lo pisa: `config.load_dotenv` solo rellena variables ausentes). Las pruebas que necesitan
otro destino (sockets locales que callan, puertos inalcanzables) lo fijan ellas mismas.
"""

from __future__ import annotations

import pytest

CLOSED = "127.0.0.1:9"  # discard: nada escucha ahí en este equipo


@pytest.fixture(autouse=True)
def _never_the_academic_cluster(request, monkeypatch):
    if request.node.get_closest_marker("live_readonly") is None:
        monkeypatch.setenv("CB_CASSANDRA_HOSTS", CLOSED)
