from __future__ import annotations

import asyncio
import contextlib
import json

import pytest
from hypothesis import given
from hypothesis import strategies as st
from websockets.exceptions import ConnectionClosed

from coinbase_pipeline import feed as feed_module
from coinbase_pipeline.feed import (
    CoinbaseFeed,
    SubscriptionRejected,
    backoff_delays,
    subscribe_message,
)
from fake_feed import fake_server, read_subscribe
from helpers import real_frames

FRAMES = real_frames()
ACK, TICKERS = FRAMES[0], [f for f in FRAMES if '"type":"ticker"' in f]
PRODUCTS = ["BTC-USD", "ETH-USD"]
FAST = {"backoff_base": 0.01, "backoff_cap": 0.05}


@pytest.fixture(autouse=True)
def fast_polling(monkeypatch):
    monkeypatch.setattr(feed_module, "_POLL_SECONDS", 0.05)


async def take(feed: CoinbaseFeed, count: int, deadline_s: float = 10.0):
    frames = []
    async with asyncio.timeout(deadline_s), contextlib.aclosing(feed.frames()) as stream:
        async for frame in stream:
            frames.append(frame)
            if len(frames) >= count:
                break
    return frames


def test_subscribe_message_matches_the_documented_format():
    assert json.loads(subscribe_message(["BTC-USD"], ["ticker", "heartbeat"])) == {
        "type": "subscribe",
        "product_ids": ["BTC-USD"],
        "channels": ["ticker", "heartbeat"],
    }


def test_backoff_doubles_up_to_the_cap_without_jitter():
    delays = backoff_delays(base=1, cap=30, jitter=0.2, rng=lambda: 0.5)
    assert [next(delays) for _ in range(8)] == [1, 2, 4, 8, 16, 30, 30, 30]


@given(st.lists(st.floats(min_value=0, max_value=1), min_size=1, max_size=50))
def test_backoff_never_exceeds_the_cap_nor_goes_negative(randoms):
    values = iter(randoms)
    delays = backoff_delays(base=0.5, cap=10, jitter=0.3, rng=lambda: next(values))
    assert all(0 <= next(delays) <= 10 for _ in randoms)


async def test_reconnects_after_the_server_closes_and_keeps_frames_in_order():
    subscriptions: list[dict] = []
    connections = 0

    async def handler(ws):
        nonlocal connections
        connections += 1
        subscriptions.append(await read_subscribe(ws))
        await ws.send(ACK)
        if connections == 1:
            for raw in TICKERS[:3]:
                await ws.send(raw)
            await ws.close()
        else:
            for raw in TICKERS[3:5]:
                await ws.send(raw)
            await ws.wait_closed()

    async with fake_server(handler) as uri:
        feed = CoinbaseFeed(PRODUCTS, uri=uri, **FAST)
        frames = await take(feed, 7)

    assert [f.raw for f in frames] == [ACK, *TICKERS[:3], ACK, *TICKERS[3:5]]
    assert [f.connection for f in frames] == [1, 1, 1, 1, 2, 2, 2]
    assert (feed.stats.connections, feed.stats.reconnects) == (2, 1)
    assert feed.stats.errors["ConnectionClosedOK"] == 1
    # Cada conexión nueva vuelve a suscribirse a todo.
    assert subscriptions == [json.loads(subscribe_message(PRODUCTS, ("ticker", "heartbeat")))] * 2
    assert all(f.received_at.tzinfo is not None for f in frames)


async def test_gives_up_after_consecutive_subscription_rejections():
    async def handler(ws):
        await read_subscribe(ws)
        await ws.send(json.dumps({"type": "error", "message": "Failed to subscribe"}))
        await ws.wait_closed()

    async with fake_server(handler) as uri:
        feed = CoinbaseFeed(PRODUCTS, uri=uri, max_rejections=3, **FAST)
        with pytest.raises(SubscriptionRejected):
            await take(feed, 1)
    assert feed.stats.connections == 3
    assert feed.stats.errors["SubscriptionRejected"] == 3


async def test_a_transient_rejection_is_retried_and_the_counter_resets():
    connections = 0

    async def handler(ws):
        nonlocal connections
        connections += 1
        await read_subscribe(ws)
        if connections == 1:
            await ws.send(json.dumps({"type": "error", "message": "rate limit"}))
        else:
            await ws.send(ACK)
            await ws.send(TICKERS[0])
        await ws.wait_closed()

    async with fake_server(handler) as uri:
        feed = CoinbaseFeed(PRODUCTS, uri=uri, max_rejections=3, **FAST)
        frames = await take(feed, 2)
    assert [f.raw for f in frames] == [ACK, TICKERS[0]]
    assert feed._rejections == 0


async def test_a_connection_that_never_acknowledges_is_dropped_and_retried():
    connections = 0

    async def handler(ws):
        nonlocal connections
        connections += 1
        await read_subscribe(ws)
        if connections > 1:
            await ws.send(ACK)
        await ws.wait_closed()

    async with fake_server(handler) as uri:
        feed = CoinbaseFeed(PRODUCTS, uri=uri, ack_timeout=0.2, **FAST)
        frames = await take(feed, 1)
    assert frames[0].connection == 2
    assert feed.stats.errors["TimeoutError"] == 1


async def test_a_silent_connection_is_treated_as_dead():
    connections = 0

    async def handler(ws):
        nonlocal connections
        connections += 1
        await read_subscribe(ws)
        await ws.send(ACK)
        if connections > 1:
            await ws.send(TICKERS[0])
        await ws.wait_closed()  # tras el ack, silencio total (el heartbeat llegaría c/1 s)

    async with fake_server(handler) as uri:
        feed = CoinbaseFeed(PRODUCTS, uri=uri, idle_timeout=0.3, **FAST)
        frames = await take(feed, 3)
    assert [f.connection for f in frames] == [1, 2, 2]
    assert feed.stats.errors["TimeoutError"] == 1


async def test_stop_closes_the_socket_and_ends_iteration_without_reconnecting():
    closed = asyncio.Event()

    async def handler(ws):
        await read_subscribe(ws)
        await ws.send(ACK)
        try:
            await ws.recv()
        except ConnectionClosed:
            closed.set()

    async with fake_server(handler) as uri:
        feed = CoinbaseFeed(PRODUCTS, uri=uri, **FAST)
        seen = []
        async with asyncio.timeout(5), contextlib.aclosing(feed.frames()) as stream:
            async for frame in stream:
                seen.append(frame)
                feed.stop()
        await asyncio.wait_for(closed.wait(), 2)
    assert len(seen) == 1
    assert feed.stats.reconnects == 0


async def test_unreachable_server_is_retried_with_backoff_and_counted():
    feed = CoinbaseFeed(PRODUCTS, uri="ws://127.0.0.1:1", **FAST)
    with contextlib.suppress(TimeoutError):
        async with asyncio.timeout(0.6), contextlib.aclosing(feed.frames()) as stream:
            async for _ in stream:
                pass
    assert feed.stats.connections == 0
    assert feed.stats.reconnects >= 3
    assert feed.stats.errors["ConnectionRefusedError"] >= 3
