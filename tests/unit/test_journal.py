from __future__ import annotations

import os
from datetime import UTC, datetime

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
