from __future__ import annotations

import os
from datetime import UTC, datetime

import pytest
from hypothesis import given
from hypothesis import strategies as st

from coinbase_pipeline import journal as journal_module
from coinbase_pipeline.journal import Journal, iter_journal


def at(hour: int, minute: int = 0) -> datetime:
    return datetime(2026, 11, 23, hour, minute, 5, 123456, tzinfo=UTC)


def test_round_trip_preserves_raw_bytes_and_provenance(tmp_path):
    # Espacios y orden de claves "raros" a propósito: no se debe reserializar el payload.
    raw = '{"type":"ticker",  "price":"1.50" ,"product_id":"BTC-USD"}'
    with Journal(tmp_path) as journal:
        journal.append(at(3), 2, raw)
    (record,) = iter_journal(sorted(tmp_path.glob("*.ndjson")))
    assert record.raw == raw
    assert record.connection == 2
    assert record.received_at == at(3)


def test_files_rotate_by_utc_hour_of_reception(tmp_path):
    with Journal(tmp_path) as journal:
        journal.append(at(3, 59), 1, "a")
        journal.append(at(4, 0), 1, "b")
        journal.append(at(4, 30), 1, "c")
    assert sorted(p.name for p in tmp_path.glob("*.ndjson")) == [
        "20261123T03.ndjson",
        "20261123T04.ndjson",
    ]
    assert [r.raw for r in iter_journal(sorted(tmp_path.glob("*.ndjson")))] == ["a", "b", "c"]


def test_sync_forces_data_to_disk(tmp_path, monkeypatch):
    calls: list[int] = []
    monkeypatch.setattr(os, "fsync", lambda fd: calls.append(fd))
    journal = Journal(tmp_path)
    journal.sync()  # sin archivo abierto: no hace nada
    assert calls == []
    journal.append(at(1), 1, "x")
    journal.sync()
    assert len(calls) == 1
    # Tras sync() el contenido ya es legible por otro lector sin cerrar el diario.
    assert [r.raw for r in iter_journal(sorted(tmp_path.glob("*.ndjson")))] == ["x"]
    journal.close()


def test_truncated_last_line_after_a_crash_is_reported_not_silent(tmp_path):
    with Journal(tmp_path) as journal:
        journal.append(at(1), 1, "uno")
        journal.append(at(1), 1, "dos")
    path = next(tmp_path.glob("*.ndjson"))
    with path.open("a", encoding="utf-8") as handle:
        handle.write('{"received_at":"2026-11-23T01:00:05.123456+00:00","conn')  # kill -9
    corrupt: list[tuple[str, int]] = []
    records = list(iter_journal([path], on_corrupt=lambda p, n: corrupt.append((p.name, n))))
    assert [r.raw for r in records] == ["uno", "dos"]
    assert corrupt == [(path.name, 3)]


def test_append_after_close_reopens_in_append_mode(tmp_path):
    journal = Journal(tmp_path)
    journal.append(at(1), 1, "a")
    journal.close()
    journal.append(at(1), 1, "b")
    journal.close()
    assert [r.raw for r in iter_journal(sorted(tmp_path.glob("*.ndjson")))] == ["a", "b"]


def test_sync_survives_a_concurrent_rotation(tmp_path, monkeypatch):
    journal = Journal(tmp_path)
    journal.append(at(1), 1, "a")
    handle = journal._file

    def closing_fsync(_fd):
        raise ValueError("I/O operation on closed file")

    monkeypatch.setattr(journal_module.os, "fsync", closing_fsync)
    journal.sync()  # no debe propagar: el hilo principal rotó el archivo
    monkeypatch.undo()
    assert handle is not None
    journal.close()


@given(st.lists(st.text(), min_size=1, max_size=30))
def test_any_text_round_trips_including_newlines_and_unicode(tmp_path_factory, payloads):
    directory = tmp_path_factory.mktemp("j")
    with Journal(directory) as journal:
        for payload in payloads:
            journal.append(at(1), 1, payload)
    got = [r.raw for r in iter_journal(sorted(directory.glob("*.ndjson")))]
    assert got == payloads


# --- Regresiones de la revisión independiente ----------------------------------------------------


def test_append_after_a_crash_truncated_line_does_not_lose_the_next_record(tmp_path):
    # Antes: la línea parcial sin salto de línea se pegaba al siguiente registro y éste se perdía.
    with Journal(tmp_path) as journal:
        journal.append(at(1), 1, "uno")
    path = next(tmp_path.glob("*.ndjson"))
    with path.open("a", encoding="utf-8") as handle:
        handle.write('{"received_at":"2026-11-23T01:00:05+00:00","conn')  # kill -9, sin \n
    with Journal(tmp_path) as journal:  # el colector reinicia en la misma hora
        journal.append(at(1), 2, "dos")
        journal.append(at(1), 2, "tres")
    corrupt: list[int] = []
    got = [r.raw for r in iter_journal([path], on_corrupt=lambda _p, n: corrupt.append(n))]
    assert got == ["uno", "dos", "tres"]
    assert corrupt == [2]  # solo la línea parcial, y reportada


def test_a_file_that_ends_cleanly_does_not_get_a_spurious_blank_line(tmp_path):
    with Journal(tmp_path) as journal:
        journal.append(at(1), 1, "a")
    with Journal(tmp_path) as journal:
        journal.append(at(1), 1, "b")
    corrupt: list[int] = []
    path = next(tmp_path.glob("*.ndjson"))
    list(iter_journal([path], on_corrupt=lambda _p, n: corrupt.append(n)))
    assert corrupt == []
    assert len(path.read_text().splitlines()) == 2


def test_a_multibyte_character_cut_in_half_does_not_abort_the_read(tmp_path):
    with Journal(tmp_path) as journal:
        for raw in ("a", "b", "c"):
            journal.append(at(1), 1, raw)
    path = next(tmp_path.glob("*.ndjson"))
    with path.open("ab") as handle:
        handle.write(b'{"raw":"\xc3')  # «é» cortado tras su primer byte
    corrupt: list[int] = []
    got = [r.raw for r in iter_journal([path], on_corrupt=lambda _p, n: corrupt.append(n))]
    assert got == ["a", "b", "c"]
    assert corrupt == [4]


@pytest.mark.parametrize(
    "line",
    [
        '{"received_at":"2026-11-23T01:00:05+00:00","connection":"x","raw":"r"}',  # conexión texto
        '{"received_at":"2026-11-23T01:00:05+00:00","connection":1,"raw":5}',  # raw no es texto
        '{"received_at":"2026-11-23T01:00:05","connection":1,"raw":"r"}',  # hora sin zona
        '{"received_at":"2026-11-23T01:00:05+00:00","connection":true,"raw":"r"}',  # bool no es int
    ],
)
def test_wrongly_typed_records_are_reported_as_corrupt(tmp_path, line):
    path = tmp_path / "20261123T01.ndjson"
    path.write_text(line + "\n", encoding="utf-8")
    corrupt: list[int] = []
    assert list(iter_journal([path], on_corrupt=lambda _p, n: corrupt.append(n))) == []
    assert corrupt == [1]
