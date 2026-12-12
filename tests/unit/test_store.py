"""Mapeo de filas, buckets y comportamiento del colector ante cola llena (sin Cassandra)."""

from __future__ import annotations

import asyncio
import json
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

from coinbase_pipeline.collector import Collector
from coinbase_pipeline.journal import Journal
from coinbase_pipeline.store import COLUMNS, bucket_start, row_values
from coinbase_pipeline.ticker import parse_ticker

MSG = {
    "type": "ticker", "sequence": 7, "product_id": "BTC-USD", "price": "61247.57",
    "open_24h": "60000.1", "volume_24h": "1234.56789012", "low_24h": "59000",
    "high_24h": "62000", "volume_30d": "99999.1", "best_bid": "61247.56",
    "best_bid_size": "0.5", "best_ask": "61247.57", "best_ask_size": "0.25", "side": "buy",
    "time": "2026-11-23T18:44:59.999999Z", "trade_id": 1144501541, "last_size": "0.00012",
}  # fmt: skip


def test_bucket_de_15_minutos() -> None:
    moment = datetime(2026, 11, 23, 18, 44, 59, 999999, tzinfo=UTC)
    assert bucket_start(moment) == datetime(2026, 11, 23, 18, 30, tzinfo=UTC)
    assert bucket_start(datetime(2026, 11, 23, 18, 45, tzinfo=UTC)).minute == 45


def test_row_values_preserva_decimales_y_crudo() -> None:
    raw = json.dumps(MSG)
    received = datetime(2026, 11, 23, 18, 45, 0, 50000, tzinfo=UTC)
    row = dict(zip(COLUMNS, row_values(parse_ticker(MSG), raw, received, 3, "run"), strict=True))
    assert row["price"] == Decimal("61247.57") and isinstance(row["price"], Decimal)
    assert row["volume_24h"] == Decimal("1234.56789012")
    assert row["raw_json"] == raw
    assert row["trade_id"] == 1144501541 and row["connection"] == 3
    assert row["event_time_us"] % 1_000_000 == 999999  # microsegundos que `timestamp` perdería


def test_opcional_ausente_queda_null() -> None:
    msg = {k: v for k, v in MSG.items() if k != "volume_30d"}
    row = dict(
        zip(COLUMNS, row_values(parse_ticker(msg), "{}", datetime.now(UTC), 1, "r"), strict=True)
    )
    assert row["volume_30d"] is None


class _FakeFeed:
    products = ("BTC-USD",)


class _FakeSession:
    def prepare(self, _cql: str) -> SimpleNamespace:
        return SimpleNamespace()


def test_cola_llena_cuenta_pendiente_y_el_diario_conserva_todo(tmp_path: Path) -> None:
    async def scenario() -> Collector:
        collector = Collector(
            _FakeSession(),
            _FakeFeed(),
            Journal(tmp_path),
            "run",
            queue_size=1,  # type: ignore[arg-type]
        )
        for trade_id in (1, 2, 3):
            raw = json.dumps({**MSG, "trade_id": trade_id})
            collector.handle_frame(datetime.now(UTC), 1, raw)
        collector.journal.close()
        return collector

    collector = asyncio.run(scenario())
    assert collector.enqueued == 1
    assert collector.overflow == 2 and collector.pending == 2  # nada se descarta en silencio
    lines = (tmp_path).glob("*.ndjson")
    assert sum(len(p.read_text().splitlines()) for p in lines) == 3


def test_schema_replication_factor_is_three_unless_the_test_cluster_asks():
    from coinbase_pipeline.ops import schema_statements

    keyspace = next(s for s in schema_statements() if s.startswith("CREATE KEYSPACE"))
    assert "'dc1': 3}" in keyspace
    one = next(s for s in schema_statements("crypto", rf=1) if s.startswith("CREATE KEYSPACE"))
    assert "'dc1': 1}" in one and "'dc1': 3" not in one


def test_replication_and_node_defaults_are_the_academic_cluster(monkeypatch):
    from coinbase_pipeline import config

    monkeypatch.delenv("CB_REPLICATION_FACTOR", raising=False)
    monkeypatch.delenv("CB_NODE_CONTAINERS", raising=False)
    assert config.replication_factor() == 3
    assert config.node_containers() == ["cb-cassandra-1", "cb-cassandra-2", "cb-cassandra-3"]
