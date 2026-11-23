"""Descarga el assembly JAR del Spark Cassandra Connector y lo verifica.

Se usa el assembly (todas las dependencias sombreadas) para no resolver Maven
en tiempo de ejecución dentro del contenedor Spark. La verificación es doble:
SHA-1 publicado por Maven Central (se descarga junto al JAR) y SHA-256 fijado
aquí tras la primera descarga, para detectar un cambio del artefacto aunque el
.sha1 remoto también cambiara.

Uso: ``uv run python scripts/fetch_spark_jars.py`` (deja el JAR en ``jars/``).
"""

from __future__ import annotations

import hashlib
import sys
import urllib.request
from pathlib import Path

GROUP = "com/datastax/spark"
ARTIFACT = "spark-cassandra-connector-assembly_2.12"
VERSION = "3.5.1"
FILENAME = f"{ARTIFACT}-{VERSION}.jar"
URL = f"https://repo1.maven.org/maven2/{GROUP}/{ARTIFACT}/{VERSION}/{FILENAME}"

# Fijado tras la primera descarga verificada contra el .sha1 de Maven (2026-11-23).
PINNED_SHA1 = "8e616a4e7582f520e02ec861225c778c3178c452"
PINNED_SHA256 = "d9ad7f7eec75b256a809b2f7df9b20a5f1d44e2dc5a54082a7f7ead27a8b9ab0"

DEST_DIR = Path(__file__).resolve().parent.parent / "jars"


def _digest(path: Path, algo: str) -> str:
    h = hashlib.new(algo)
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def main() -> int:
    DEST_DIR.mkdir(exist_ok=True)
    dest = DEST_DIR / FILENAME
    if not dest.exists():
        tmp = dest.with_suffix(".part")
        print(f"Descargando {URL}")
        urllib.request.urlretrieve(URL, tmp)
        tmp.rename(dest)

    with urllib.request.urlopen(URL + ".sha1") as resp:
        remote_sha1 = resp.read().decode().split()[0].strip()

    sha1 = _digest(dest, "sha1")
    sha256 = _digest(dest, "sha256")
    print(f"{FILENAME}\n  sha1   {sha1}\n  sha256 {sha256}")

    errors = []
    if sha1 != remote_sha1:
        errors.append(f"SHA-1 no coincide con Maven ({remote_sha1})")
    if sha1 != PINNED_SHA1:
        errors.append(f"SHA-1 no coincide con el fijado ({PINNED_SHA1})")
    if PINNED_SHA256 != "PENDIENTE" and sha256 != PINNED_SHA256:
        errors.append(f"SHA-256 no coincide con el fijado ({PINNED_SHA256})")
    if errors:
        # Un JAR que no verifica no debe quedarse donde spark-submit lo tomaría.
        dest.unlink()
        for e in errors:
            print(f"ERROR: {e}", file=sys.stderr)
        return 1
    print("OK: verificado")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
