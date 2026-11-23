"""Configuración por variables de entorno, con `.env` (no versionado) como respaldo local."""

from __future__ import annotations

import os
from pathlib import Path

DEFAULT_HOSTS = "127.0.0.1:19041,127.0.0.1:19042,127.0.0.1:19043"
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


def credentials(role: str) -> tuple[str, str]:
    """Usuario y contraseña de un rol (`admin`, `ingest`, `analytics`, `monitor`)."""
    variable = f"CB_{role.upper()}_PASSWORD"
    password = os.environ.get(variable)
    if not password:
        raise SystemExit(f"Falta {variable} (ver .env.example)")
    return f"cb_{role}", password
