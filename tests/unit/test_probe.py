from __future__ import annotations

import asyncio
import json
from datetime import UTC, datetime, timedelta

import pytest

from coinbase_pipeline.feed import Frame
from coinbase_pipeline.journal import iter_journal
from coinbase_pipeline.probe import ProbeStats, run_probe
from fake_feed import fake_server, read_subscribe
from helpers import real_frames

START = datetime(2026, 11, 23, 16, 16, 0, tzinfo=UTC)
PRODUCTS = ["BTC-USD", "ETH-USD", "SOL-USD", "XRP-USD", "DOGE-USD"]


def frames_from(raws: list[str], *, spacing_ms: int = 100) -> list[Frame]:
    return [Frame(r, START + timedelta(milliseconds=i * spacing_ms), 1) for i, r in enumerate(raws)]


def stats_for(raws: list[str]) -> ProbeStats:
    stats = ProbeStats(PRODUCTS, START)
    for frame in frames_from(raws):
        stats.handle(frame)
    return stats


def test_real_capture_meets_the_stage_1_requirements():
    report = stats_for(real_frames()).report(elapsed_s=20)
    assert report["messages"]["by_type"] == {"subscriptions": 1, "ticker": 50, "heartbeat": 3}
    assert report["messages"]["unexpected_types"] == []
    assert report["tickers"]["received"] == report["tickers"]["valid"] == 50
    assert report["tickers"]["valid_events_per_second"] == 2.5
    assert report["tickers"]["valid_events_per_second_by_product"]["BTC-USD"] == 0.5
    assert report["attributes_per_ticker_excluding_type"]["minimum"] == 16
    assert report["verdict"] == {
        "meets_min_events_per_second": True,
        "meets_min_attributes_per_event": True,
        "no_invalid_tickers": True,
        "passed": True,
    }
    assert all(c["gaps"] == 0 for c in report["continuity_by_product"].values())
    latency = report["latency_receive_minus_event_ms"]
    # 50 tickers, de los cuales 5 son el primero de cada producto (reenvío inicial) y se excluyen.
    assert (latency["samples"], latency["initial_tickers_excluded"]) == (45, 5)


def test_too_slow_a_stream_fails_the_rate_criterion():
    report = stats_for(real_frames()).report(elapsed_s=100)  # 50 / 100 s = 0.5 ev/s
    assert report["verdict"]["meets_min_events_per_second"] is False
    assert report["verdict"]["passed"] is False


def test_invalid_ticker_is_counted_with_its_reason_and_fails_the_verdict():
    raws = real_frames()
    broken = json.loads(raws[1])
    del broken["price"]
    stats = stats_for([*raws, json.dumps(broken)])
    report = stats.report(elapsed_s=20)
    assert report["tickers"]["received"] == 51
    assert report["tickers"]["valid"] == 50
    assert report["tickers"]["invalid_reasons"] == {"missing:price": 1}
    assert report["tickers"]["invalid_by_product"] == {broken["product_id"]: 1}
    assert report["attributes_per_ticker_excluding_type"]["histogram"] == {"15": 1, "16": 50}
    assert report["verdict"]["no_invalid_tickers"] is False


def test_fewer_than_10_attributes_fails_even_with_enough_rate():
    stats = ProbeStats(PRODUCTS, START)
    for frame in frames_from(real_frames()):
        stats.handle(frame)
    thin = {"type": "ticker", **{f"f{i}": "1" for i in range(9)}}  # 9 atributos + type
    stats.handle(Frame(json.dumps(thin), START, 1))
    report = stats.report(elapsed_s=20)
    assert report["attributes_per_ticker_excluding_type"]["minimum"] == 9
    assert report["verdict"]["meets_min_attributes_per_event"] is False


def test_unexpected_types_invalid_json_and_server_errors_are_surfaced():
    stats = stats_for(
        ['{"type":"snapshot","x":1}', "{no", "[1]", '{"type":"error","message":"boom"}']
    )
    report = stats.report(elapsed_s=1)
    assert report["messages"]["unexpected_types"] == ["snapshot"]
    assert report["messages"]["invalid_frames"] == {"invalid_json": 1, "not_an_object": 1}
    assert len(report["messages"]["server_errors"]) == 1


def test_a_ticker_for_an_unsubscribed_product_is_invalid():
    stranger = json.loads(real_frames()[1]) | {"product_id": "ADA-USD"}
    report = stats_for([json.dumps(stranger)]).report(elapsed_s=1)
    assert report["tickers"]["invalid_reasons"] == {"unexpected_product:ADA-USD": 1}


async def serve_fixture_then_idle(ws):
    await read_subscribe(ws)
    for raw in real_frames():
        await ws.send(raw)
    await ws.wait_closed()


async def test_run_probe_end_to_end_preserves_every_raw_frame(tmp_path):
    out, evidence = tmp_path / "capture", tmp_path / "evidence"
    async with fake_server(serve_fixture_then_idle) as uri:
        report = await run_probe(
            products=PRODUCTS, duration_s=1.0, out_dir=out, uri=uri, evidence_dir=evidence
        )
    assert report["subscription"]["acknowledged"] is True
    assert report["connection"] == {
        "connections": 1, "reconnects": 0, "errors": {}, "last_error": None, "fatal": None,
    }  # fmt: skip
    assert report["tickers"]["valid"] == 50
    assert report["journal_lines"] == 54
    # Lo que se guardó es, byte a byte, lo que envió el servidor.
    journaled = [r.raw for r in iter_journal(sorted(out.glob("*.ndjson")))]
    assert journaled == real_frames()
    assert json.loads((out / "probe_report.json").read_text()) == report
    (copy,) = evidence.glob("probe_*.json")
    assert json.loads(copy.read_text()) == report


async def test_run_probe_refuses_to_overwrite_an_existing_capture(tmp_path):
    (tmp_path / "x.ndjson").write_text("{}\n")
    with pytest.raises(FileExistsError):
        await asyncio.wait_for(
            run_probe(products=PRODUCTS, duration_s=1, out_dir=tmp_path, uri="ws://127.0.0.1:1"), 2
        )


# --- Regresiones de la revisión independiente ----------------------------------------------------


def test_products_that_never_ticked_are_reported_as_zero_not_omitted():
    report = stats_for([f for f in real_frames() if '"BTC-USD"' in f]).report(elapsed_s=10)
    by_product = report["tickers"]["valid_events_per_second_by_product"]
    assert by_product["BTC-USD"] == 1.0
    assert by_product["DOGE-USD"] == 0.0
    assert report["tickers"]["products_without_any_valid_ticker"] == [
        "DOGE-USD", "ETH-USD", "SOL-USD", "XRP-USD",
    ]  # fmt: skip


def test_a_partial_subscription_is_detected_from_the_ack():
    stats = ProbeStats(PRODUCTS, START)
    ack = json.loads(real_frames()[0])
    ack["channels"][1]["product_ids"] = ["BTC-USD", "ETH-USD"]  # el canal ticker, parcial
    stats.handle(Frame(json.dumps(ack), START, 1))
    assert stats.ticker_products_missing_from_ack() == ["DOGE-USD", "SOL-USD", "XRP-USD"]
    assert ProbeStats(PRODUCTS, START).ticker_products_missing_from_ack() == sorted(PRODUCTS)


async def test_an_empty_stream_cannot_pass(tmp_path):
    async def only_ack(ws):
        await read_subscribe(ws)
        await ws.send(real_frames()[0])
        await ws.wait_closed()

    async with fake_server(only_ack) as uri:
        report = await run_probe(products=PRODUCTS, duration_s=0.5, out_dir=tmp_path / "c", uri=uri)
    assert report["subscription"]["acknowledged"] is True
    assert report["tickers"]["received"] == 0
    assert report["verdict"]["passed"] is False


async def test_a_rejected_subscription_ends_the_probe_with_a_fatal_report(tmp_path):
    async def always_reject(ws):
        await read_subscribe(ws)
        await ws.send(json.dumps({"type": "error", "message": "bad product"}))
        await ws.wait_closed()

    async with fake_server(always_reject) as uri:
        report = await run_probe(
            products=PRODUCTS,
            duration_s=5,
            out_dir=tmp_path / "c",
            uri=uri,
            max_rejections=2,
            backoff_base=0.01,
            backoff_cap=0.02,
        )
    assert report["connection"]["fatal"].startswith("SubscriptionRejected")
    assert report["verdict"]["passed"] is False
    assert (tmp_path / "c" / "probe_report.json").exists()  # el informe se escribe igual


@pytest.mark.parametrize("seconds", ["nan", "inf", "0", "-3"])
def test_cli_rejects_non_positive_or_non_finite_durations(seconds):
    from coinbase_pipeline.cli import main

    with pytest.raises(SystemExit) as info:
        main(["probe", "--seconds", seconds])
    assert info.value.code == 2


def test_the_first_ticker_per_product_and_connection_is_not_counted_as_latency():
    # Medido en vivo: el primer ticker tras suscribirse reenvía la última operación (DOGE: 7.6 s).
    template = json.loads(real_frames()[1])
    stats = ProbeStats(PRODUCTS, START)

    def feed(trade_id: int, connection: int, delay_ms: int) -> None:
        event = START + timedelta(seconds=1)
        message = {
            **template,
            "trade_id": trade_id,
            "time": event.isoformat().replace("+00:00", "Z"),
        }
        received = event + timedelta(milliseconds=delay_ms)
        stats.handle(Frame(json.dumps(message), received, connection))

    feed(1, 1, 7600)  # inicial de la conexión 1: se excluye
    feed(2, 1, 100)
    feed(3, 1, 120)
    feed(4, 2, 5000)  # inicial de la conexión 2 (tras reconectar): también se excluye
    feed(5, 2, 110)
    latency = stats.report(elapsed_s=10)["latency_receive_minus_event_ms"]
    assert latency["initial_tickers_excluded"] == 2
    assert latency["samples"] == 3
    assert latency["max"] == 120.0
    assert stats.report(elapsed_s=10)["tickers"]["valid"] == 5  # siguen contando como eventos
