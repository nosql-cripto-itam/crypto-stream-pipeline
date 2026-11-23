"""Contrato: el esquema documentado debe coincidir con los frames reales capturados."""

from __future__ import annotations

import json
from collections import defaultdict

from coinbase_pipeline.ticker import DOCUMENTED_FIELDS
from helpers import real_frames, real_tickers

DECIMAL_FIELDS = {
    "price", "open_24h", "volume_24h", "low_24h", "high_24h", "volume_30d",
    "best_bid", "best_bid_size", "best_ask", "best_ask_size", "last_size",
}  # fmt: skip


def test_every_real_ticker_has_exactly_the_documented_17_fields():
    tickers = real_tickers()
    assert len(tickers) == 50
    assert all(set(t) == DOCUMENTED_FIELDS for t in tickers)


def test_real_field_types_match_what_the_parser_assumes():
    for ticker in real_tickers():
        assert all(isinstance(ticker[f], str) for f in DECIMAL_FIELDS)
        # Enteros JSON, no cadenas: si Coinbase cambiara esto, el parser debe enterarse aquí.
        assert type(ticker["trade_id"]) is int
        assert type(ticker["sequence"]) is int
        assert ticker["side"] in {"buy", "sell"}
        assert ticker["time"].endswith("Z")


def test_trade_ids_are_consecutive_per_product_in_the_capture():
    ids = defaultdict(list)
    for ticker in real_tickers():
        ids[ticker["product_id"]].append(ticker["trade_id"])
    assert set(ids) == {"BTC-USD", "ETH-USD", "SOL-USD", "XRP-USD", "DOGE-USD"}
    for product, values in ids.items():
        assert values == list(range(values[0], values[0] + len(values))), product


def test_heartbeat_and_subscription_shapes():
    messages = [json.loads(f) for f in real_frames()]
    heartbeats = [m for m in messages if m["type"] == "heartbeat"]
    assert len(heartbeats) == 3
    assert all(
        set(h) == {"type", "last_trade_id", "product_id", "sequence", "time"} for h in heartbeats
    )
    ack = next(m for m in messages if m["type"] == "subscriptions")
    assert {c["name"] for c in ack["channels"]} == {"ticker", "heartbeat"}
