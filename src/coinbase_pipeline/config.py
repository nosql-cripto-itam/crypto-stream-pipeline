"""Configuración por variables de entorno, con `.env` (no versionado) como respaldo local."""

from __future__ import annotations

import os
from pathlib import Path

DEFAULT_HOSTS = "127.0.0.1:19041,127.0.0.1:19042,127.0.0.1:19043"
DEFAULT_NODE_CONTAINERS = "cb-cassandra-1,cb-cassandra-2,cb-cassandra-3"
KEYSPACE = "crypto"
LOAD_KEYSPACE = "crypto_load"


def load_dotenv(path: Path = Path(".env")) -> None:
    """Carga `CLAVE=valor` sin pisar variables ya definidas; sin dependencia externa."""
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip().strip("'\""))


def hosts() -> list[tuple[str, int]]:
    """Puntos de contacto `host:puerto`; cada nodo usa un puerto CQL distinto en 127.0.0.1."""
    out = []
    for item in os.environ.get("CB_CASSANDRA_HOSTS", DEFAULT_HOSTS).split(","):
        host, _, port = item.strip().rpartition(":")
        out.append((host, int(port)))
    return out


# Los únicos destinos en los que puede escribir una grabación lanzada desde el tablero: los 3 nodos
# de compose.yaml. Se comparan como texto literal: `localhost` puede resolver a otra cosa (::1) y
# el clúster del curso (puertos 9041 a 9043) también escucha en 127.0.0.1.
RECORDING_HOSTS = ("127.0.0.1:19041", "127.0.0.1:19042", "127.0.0.1:19043")


def recording_hosts() -> str:
    """`CB_CASSANDRA_HOSTS` efectivo (o el de por omisión), validado para una grabación.

    Devuelve el valor normalizado (sin espacios) que debe usar el colector; ValueError si alguna
    entrada no es uno de `RECORDING_HOSTS` o si la lista está vacía o mal formada.
    """
    raw = os.environ.get("CB_CASSANDRA_HOSTS", DEFAULT_HOSTS)
    items = [item.strip() for item in raw.split(",")]
    bad = [item for item in items if item not in RECORDING_HOSTS]
    if bad or not items:
        shown = ", ".join(repr(item) for item in bad) or "(vacío)"
        raise ValueError(
            f"CB_CASSANDRA_HOSTS no aprobado para grabar: {shown}; solo se permite "
            f"{', '.join(RECORDING_HOSTS)} (el clúster de este proyecto)"
        )
    return ",".join(items)


def credentials(role: str) -> tuple[str, str]:
    """Usuario y contraseña de un rol (`admin`, `ingest`, `analytics`, `monitor`)."""
    variable = f"CB_{role.upper()}_PASSWORD"
    password = os.environ.get(variable)
    if not password:
        raise SystemExit(f"Falta {variable} (ver .env.example)")
    return f"cb_{role}", password


def replication_factor() -> int:
    """RF de `system_auth` y de los keyspaces del proyecto en dc1 (3 en el clúster propio).

    Solo el clúster de pruebas aislado (un nodo, `compose.test.yaml`) usa otro valor.
    """
    value = int(os.environ.get("CB_REPLICATION_FACTOR", "3"))
    if value < 1:
        raise ValueError("CB_REPLICATION_FACTOR debe ser ≥ 1")
    return value


def node_containers() -> list[str]:
    """Contenedores donde `setup-db` ejecuta `nodetool repair` durante el bootstrap."""
    raw = os.environ.get("CB_NODE_CONTAINERS", DEFAULT_NODE_CONTAINERS)
    return [name.strip() for name in raw.split(",") if name.strip()]
