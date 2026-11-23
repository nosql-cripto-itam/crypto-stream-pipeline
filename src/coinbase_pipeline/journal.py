"""Diario NDJSON de frames crudos con procedencia, compartido por el probe y el colector.

Cada línea es un objeto JSON con la procedencia (`received_at`, `connection`) y, en `raw`, el
texto EXACTO que envió Coinbase. Se guarda como cadena y no como objeto anidado para que ni el
orden de claves ni el formato numérico cambien al reserializar: lo que se lee es lo recibido.

Es el registro de lo «recibido»: la escritura a Cassandra se reconcilia contra este diario.
Un `kill -9` pierde como máximo lo no sincronizado (ver `Journal.sync`).
"""

from __future__ import annotations

import json
import os
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import IO


@dataclass(frozen=True, slots=True)
class JournalRecord:
    received_at: datetime
    connection: int
    raw: str


def _ends_without_newline(path: Path) -> bool:
    try:
        with path.open("rb") as handle:
            handle.seek(0, os.SEEK_END)
            if handle.tell() == 0:
                return False
            handle.seek(-1, os.SEEK_END)
            return handle.read(1) != b"\n"
    except FileNotFoundError:
        return False


def _stamp(moment: datetime) -> str:
    return moment.astimezone(UTC).strftime("%Y%m%dT%H")


class Journal:
    """Escritura anexada; un archivo por hora UTC de recepción (`AAAAMMDDTHH.ndjson`)."""

    def __init__(self, directory: Path) -> None:
        self._dir = directory
        self._dir.mkdir(parents=True, exist_ok=True)
        self._stamp: str | None = None
        self._file: IO[str] | None = None
        self.lines_written = 0

    def append(self, received_at: datetime, connection: int, raw: str) -> None:
        stamp = _stamp(received_at)
        if stamp != self._stamp:
            self._rotate(stamp)
        line = json.dumps(
            {
                "received_at": received_at.astimezone(UTC).isoformat(timespec="microseconds"),
                "connection": connection,
                "raw": raw,
            },
            ensure_ascii=False,
            separators=(",", ":"),
        )
        assert self._file is not None
        # Una sola llamada a write(): la línea queda completa o ausente en el búfer, de modo que
        # un flush concurrente desde `sync()` en otro hilo nunca parte una línea por la mitad.
        self._file.write(line + "\n")
        self.lines_written += 1

    def _rotate(self, stamp: str) -> None:
        self.close()
        path = self._dir / f"{stamp}.ndjson"
        # Tras un `kill -9` el archivo puede terminar en una línea parcial sin salto de línea. Si
        # se anexara directamente, el siguiente registro válido quedaría pegado a esa basura y se
        # perdería. Se cierra la línea parcial (queda corrupta y visible para `iter_journal`).
        dangling = _ends_without_newline(path)
        self._file = path.open("a", encoding="utf-8", newline="\n")
        if dangling:
            self._file.write("\n")
        self._stamp = stamp

    def sync(self) -> None:
        """Vacía el búfer y fuerza el disco; pensado para ~1 vez por segundo vía to_thread."""
        file = self._file
        if file is None:
            return
        try:
            file.flush()
            os.fsync(file.fileno())
        except ValueError:
            # El hilo principal rotó el archivo entre medias; `close()` ya hizo su propio sync.
            return

    def close(self) -> None:
        if self._file is not None:
            self.sync()
            self._file.close()
            self._file = None
            self._stamp = None

    def __enter__(self) -> Journal:
        return self

    def __exit__(self, *_exc: object) -> None:
        self.close()


def iter_journal(
    paths: Iterable[Path], *, on_corrupt: Callable[[Path, int], None] | None = None
) -> Iterator[JournalRecord]:
    """Lee diarios en orden. Una línea ilegible no aborta la lectura pero tampoco pasa en silencio.

    Tras un `kill -9` es normal que la última línea esté truncada; `on_corrupt(ruta, n_línea)` deja
    que quien reconcilia la cuente y la reporte.
    """
    for path in paths:
        # errors="replace": un carácter multibyte cortado a la mitad por un crash no debe abortar la
        # lectura; esa línea simplemente fallará el JSON y se reportará como corrupta.
        with path.open(encoding="utf-8", errors="replace") as handle:
            for number, line in enumerate(handle, start=1):
                record = _parse(line)
                if record is None:
                    if on_corrupt is not None:
                        on_corrupt(path, number)
                    continue
                yield record


def _parse(line: str) -> JournalRecord | None:
    try:
        obj = json.loads(line)
        received_at = datetime.fromisoformat(obj["received_at"])
        connection, raw = obj["connection"], obj["raw"]
    except (ValueError, KeyError, TypeError):
        return None
    # Tipos estrictos: un diario dañado no debe colar valores que rompan la reconciliación.
    if received_at.tzinfo is None or type(connection) is not int or not isinstance(raw, str):
        return None
    return JournalRecord(received_at, connection, raw)
