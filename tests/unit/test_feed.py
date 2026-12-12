from __future__ import annotations

import asyncio
import contextlib
import itertools
import json
import time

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


# --- Fallos de conexión inyectados en la frontera `connect` ---------------------------------------
# Antes esta prueba dependía de que `ws://127.0.0.1:1` rechazara al instante. Con WSL2 en modo de
# red «mirrored» ese puerto no rechaza: el SYN se pierde y el intento tarda ~6 s en fallar, así que
# la prueba fallaba siempre en esta máquina (Gate 0, 8 de 8 corridas). El rechazo se inyecta ahora
# en la frontera real del transporte (`feed.connect`), y el plazo de apertura se prueba contra un
# servidor TCP local de verdad que acepta y nunca contesta (el mismo síntoma que L14).


def failing_connect(exc_factory, attempts: list[float], on_attempt=None):
    """Sustituto de `websockets.connect` que falla al entrar, como un connect real sin servidor."""

    @contextlib.asynccontextmanager
    async def connect(uri, **kwargs):
        attempts.append(time.monotonic())
        if on_attempt is not None:
            on_attempt(len(attempts))
        raise exc_factory()
        yield  # pragma: no cover - nunca se llega: solo convierte la función en generador

    return connect


@pytest.fixture
def recorded_backoff(monkeypatch):
    """Backoff sin jitter (rng=0.5) cuyos valores entregados quedan registrados."""
    yielded: list[float] = []
    original = feed_module.backoff_delays

    def recording(base, cap):
        for delay in original(base, cap, rng=lambda: 0.5):
            yielded.append(delay)
            yield delay

    monkeypatch.setattr(feed_module, "backoff_delays", recording)
    return yielded


async def test_connection_refused_is_retried_with_exponential_backoff_and_counted(
    monkeypatch, recorded_backoff
):
    attempts: list[float] = []
    feed = CoinbaseFeed(PRODUCTS, uri="ws://example.invalid", backoff_base=0.02, backoff_cap=0.05)

    def stop_on_fifth(n):
        if n == 5:
            feed.stop()

    refused = lambda: ConnectionRefusedError(111, "Connect call failed")  # noqa: E731
    monkeypatch.setattr(feed_module, "connect", failing_connect(refused, attempts, stop_on_fifth))
    frames = await take(feed, 1, deadline_s=5)

    assert frames == []  # stop() termina la iteración sin lanzar
    assert len(attempts) == 5
    assert feed.stats.connections == 0
    assert feed.stats.errors["ConnectionRefusedError"] == 5
    assert feed.stats.last_error.startswith("ConnectionRefusedError")
    # Tras el quinto fallo ya se pidió parar: no hay quinto reintento ni quinta espera.
    assert feed.stats.reconnects == 4
    assert recorded_backoff == [0.02, 0.04, 0.05, 0.05]  # duplica hasta el tope
    gaps = [b - a for a, b in itertools.pairwise(attempts)]
    # Cada intento espera al menos su retardo (1 ms de holgura por la resolución del reloj).
    assert all(gap >= delay - 0.001 for gap, delay in zip(gaps, recorded_backoff, strict=True))


async def test_open_timeout_against_a_server_that_accepts_tcp_but_never_answers():
    # Red real: el TCP se establece, pero el saludo HTTP/WebSocket nunca llega (como un nodo que
    # acepta conexiones y no responde). Debe vencer `open_timeout`, contarse y reintentarse.
    held: list[asyncio.StreamWriter] = []
    third_attempt = asyncio.Event()

    async def silent(reader, writer):
        held.append(writer)
        if len(held) == 3:  # el tercer intento implica que los dos anteriores ya vencieron
            third_attempt.set()

    server = await asyncio.start_server(silent, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    feed = CoinbaseFeed(PRODUCTS, uri=f"ws://127.0.0.1:{port}", open_timeout=0.1, **FAST)
    task = asyncio.create_task(take(feed, 1, deadline_s=10))
    try:
        await asyncio.wait_for(third_attempt.wait(), 5)
        assert feed.stats.errors["TimeoutError"] >= 2
        feed.stop()
        assert await asyncio.wait_for(task, 2) == []
    finally:
        task.cancel()
        for writer in held:
            writer.close()
        server.close()
        await server.wait_closed()
    assert len(held) >= 2  # los intentos sí llegaron por TCP
    assert feed.stats.connections == 0  # ...pero ninguno contó como conexión WebSocket
    assert feed.stats.reconnects >= 2


async def test_stop_during_backoff_returns_without_waiting_the_full_delay(monkeypatch):
    attempts: list[float] = []
    first = asyncio.Event()
    refused = lambda: ConnectionRefusedError(111, "Connect call failed")  # noqa: E731
    monkeypatch.setattr(
        feed_module, "connect", failing_connect(refused, attempts, lambda n: first.set())
    )
    feed = CoinbaseFeed(PRODUCTS, uri="ws://example.invalid", backoff_base=30, backoff_cap=30)
    task = asyncio.create_task(take(feed, 1, deadline_s=60))
    await asyncio.wait_for(first.wait(), 2)
    await asyncio.sleep(0.05)  # deja que el fallo se registre y empiece la espera de ~30 s
    assert feed.stats.reconnects == 1
    started = time.monotonic()
    feed.stop()
    assert await asyncio.wait_for(task, 2) == []
    assert time.monotonic() - started < 1
    assert len(attempts) == 1


async def test_cancelling_a_hung_connect_unwinds_cleanly(monkeypatch):
    entered, released = asyncio.Event(), asyncio.Event()

    @contextlib.asynccontextmanager
    async def hanging_connect(uri, **kwargs):
        entered.set()
        try:
            await asyncio.Event().wait()  # un connect que nunca termina
            yield
        finally:
            released.set()

    monkeypatch.setattr(feed_module, "connect", hanging_connect)
    feed = CoinbaseFeed(PRODUCTS, uri="ws://example.invalid", **FAST)
    task = asyncio.create_task(take(feed, 1, deadline_s=60))
    await asyncio.wait_for(entered.wait(), 2)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert released.is_set()  # el contexto del connect se cerró: nada queda colgado
    # La cancelación es del llamador: no es un error de red ni provoca reintento.
    assert feed.stats.errors == {}
    assert feed.stats.reconnects == 0


# --- Regresiones de la revisión independiente ----------------------------------------------------

HEARTBEAT = FRAMES[-1]  # un heartbeat real


async def test_ack_timeout_counts_from_subscription_not_from_last_silence():
    # Antes: un servidor que mandaba heartbeats sin confirmar nunca vencía el plazo.
    connections = 0

    async def handler(ws):
        nonlocal connections
        connections += 1
        await read_subscribe(ws)
        if connections > 1:
            await ws.send(ACK)
            await ws.wait_closed()
            return
        try:
            while True:
                await ws.send(HEARTBEAT)  # tráfico continuo, jamás un ack
                await asyncio.sleep(0.02)
        except ConnectionClosed:
            return

    async with fake_server(handler) as uri:
        feed = CoinbaseFeed(PRODUCTS, uri=uri, ack_timeout=0.3, **FAST)
        frames = []
        async with asyncio.timeout(10), contextlib.aclosing(feed.frames()) as stream:
            async for frame in stream:
                frames.append(frame)
                if frame.raw == ACK:
                    break
    assert feed.stats.reconnects >= 1
    assert feed.stats.errors["TimeoutError"] >= 1
    assert frames[-1].connection == 2


async def test_binary_frames_are_discarded_and_counted_never_altered():
    async def handler(ws):
        await read_subscribe(ws)
        await ws.send(ACK)
        await ws.send(b"\xff\xfe binario")
        await ws.send(TICKERS[0])
        await ws.wait_closed()

    async with fake_server(handler) as uri:
        feed = CoinbaseFeed(PRODUCTS, uri=uri, **FAST)
        frames = await take(feed, 2)
    assert [f.raw for f in frames] == [ACK, TICKERS[0]]  # el binario ni se entrega ni se «repara»
    assert feed.stats.errors["binary_frame_discarded"] == 1


async def test_malformed_uri_is_fatal_not_retried_forever():
    from websockets.exceptions import InvalidURI

    feed = CoinbaseFeed(PRODUCTS, uri="http://not-a-websocket", **FAST)
    with pytest.raises(InvalidURI):
        await take(feed, 1, deadline_s=2)
    assert feed.stats.reconnects == 0


async def test_a_huge_json_integer_before_the_ack_does_not_kill_the_feed():
    # Antes: load_message dejaba escapar un ValueError y frames() moría.
    async def handler(ws):
        await read_subscribe(ws)
        await ws.send('{"trade_id":' + "9" * 5000 + "}")
        await ws.send(ACK)
        await ws.wait_closed()

    async with fake_server(handler) as uri:
        feed = CoinbaseFeed(PRODUCTS, uri=uri, **FAST)
        frames = await take(feed, 2)
    assert frames[1].raw == ACK


async def test_rejections_must_be_consecutive():
    connections = 0

    async def handler(ws):
        nonlocal connections
        connections += 1
        await read_subscribe(ws)
        if connections in (1, 3):
            await ws.send(json.dumps({"type": "error", "message": "rate limit"}))
            await ws.wait_closed()
        elif connections == 2:
            await ws.close()  # caída de red entre dos rechazos
        else:
            await ws.send(ACK)
            await ws.wait_closed()

    async with fake_server(handler) as uri:
        feed = CoinbaseFeed(PRODUCTS, uri=uri, max_rejections=2, **FAST)
        frames = await take(feed, 1)  # con rechazos acumulados (1+1=2) habría lanzado
    assert frames[0].raw == ACK
