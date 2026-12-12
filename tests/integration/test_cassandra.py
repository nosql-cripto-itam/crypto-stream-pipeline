"""Pruebas que ESCRIBEN y prueban permisos, solo contra el clúster desechable de pruebas.

`uv run python scripts/disposable_cluster.py up`, luego `... disposable_cluster.py test`.
`conftest.py` fija el entorno, verifica `cluster_name` y aplica `setup_db` antes de empezar.
"""

from __future__ import annotations

import json
import time
from datetime import UTC, datetime
from decimal import Decimal

import pytest
from cassandra import Unauthorized
from cassandra.cluster import NoHostAvailable

from coinbase_pipeline import config
from coinbase_pipeline.store import connect, latest_price, prepare_insert, row_values
from coinbase_pipeline.ticker import parse_ticker

pytestmark = pytest.mark.integration
TEST_PRODUCT = "ZZTEST-USD"  # producto ficticio: nunca se mezcla con datos reales de Coinbase


def _session(role: str):
    # Segunda barrera, además de la identidad verificada en conftest: nunca otro destino.
    assert config.hosts() == [("127.0.0.1", 19141)], config.hosts()
    return connect(*config.credentials(role))


def _ticker(trade_id: int, price: str):
    msg = {
        "type": "ticker", "sequence": trade_id * 10, "product_id": TEST_PRODUCT, "price": price,
        "open_24h": "1.0", "volume_24h": "123.456789012345678", "low_24h": "0.5",
        "high_24h": "9.0", "volume_30d": "999.1", "best_bid": price, "best_bid_size": "0.1",
        "best_ask": price, "best_ask_size": "0.2", "side": "buy",
        "time": datetime.now(UTC).isoformat(), "trade_id": trade_id, "last_size": "0.00000001",
    }  # fmt: skip
    return parse_ticker(msg), json.dumps(msg)


def _rows(session, bucket):
    return list(
        session.execute(
            "SELECT trade_id, price, volume_24h, raw_json FROM crypto.ticks_by_product_bucket "
            "WHERE product_id = %s AND bucket_start = %s",
            (TEST_PRODUCT, bucket),
        )
    )


def test_roundtrip_preserva_decimales_y_es_idempotente() -> None:
    cluster, ingest = _session("ingest")
    a_cluster, analytics = _session("analytics")
    try:
        insert = prepare_insert(ingest)
        # trade_id único por ejecución: corridas previas en el mismo bucket son OTROS eventos.
        trade_id = time.time_ns() // 1000
        ticker, raw = _ticker(trade_id, "12345.678901234567")
        values = row_values(ticker, raw, datetime.now(UTC), 1, "test")
        for _ in range(3):  # el mismo evento tres veces = una sola fila
            ingest.execute(insert, values)
        rows = [r for r in _rows(analytics, values[1]) if r.trade_id == trade_id]
        assert len(rows) == 1
        assert rows[0].price == Decimal("12345.678901234567")
        assert rows[0].volume_24h == Decimal("123.456789012345678")
        assert rows[0].raw_json == raw
        latest = latest_price(analytics, TEST_PRODUCT)
        assert latest is not None and latest["trade_id"] == trade_id
    finally:
        cluster.shutdown()
        a_cluster.shutdown()


def test_analytics_no_puede_escribir_ni_borrar() -> None:
    cluster, session = _session("analytics")
    try:
        with pytest.raises(Unauthorized):
            session.execute("INSERT INTO crypto.collector_status (collector_id) VALUES ('intruso')")
        with pytest.raises(Unauthorized):
            session.execute("DROP TABLE crypto.ticks_by_product_bucket")
    finally:
        cluster.shutdown()


def test_monitor_solo_lee_collector_status() -> None:
    cluster, session = _session("monitor")
    try:
        session.execute("SELECT * FROM crypto.collector_status LIMIT 1")
        with pytest.raises(Unauthorized):
            session.execute("SELECT * FROM crypto.ticks_by_product_bucket LIMIT 1")
    finally:
        cluster.shutdown()


def test_ingest_no_puede_leer_ticks() -> None:
    cluster, session = _session("ingest")
    try:
        with pytest.raises(Unauthorized):
            session.execute("SELECT * FROM crypto.ticks_by_product_bucket LIMIT 1")
    finally:
        cluster.shutdown()


def test_sin_credenciales_o_superusuario_por_defecto_rechazado() -> None:
    with pytest.raises(NoHostAvailable):
        connect("cassandra", "cassandra", timeout=5)
    with pytest.raises(NoHostAvailable):
        connect("cb_analytics", "contraseña-incorrecta", timeout=5)
