"""Transporte del feed público de Coinbase Exchange: conexión, suscripción y reconexión.

Solo entrega frames de texto tal como llegaron, con su hora de recepción. No interpreta mensajes
de mercado: eso es de `ticker.py`. Así el colector y el probe comparten un único transporte.

Consumir con `contextlib.aclosing(feed.frames())` (o cancelando la tarea) para que el WebSocket se
cierre limpiamente si se abandona la iteración.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import random
import time
from collections import Counter
from collections.abc import AsyncIterator, Callable, Iterator, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime

from websockets.asyncio.client import connect
from websockets.exceptions import InvalidURI, WebSocketException

from coinbase_pipeline.ticker import InvalidMessage, load_message

log = logging.getLogger(__name__)

URI = "wss://ws-feed.exchange.coinbase.com"
DEFAULT_PRODUCTS = ("BTC-USD", "ETH-USD", "SOL-USD", "XRP-USD", "DOGE-USD")
DEFAULT_CHANNELS = ("ticker", "heartbeat")
# Cada cuántos segundos se despierta el bucle de lectura para revisar parada y silencio.
_POLL_SECONDS = 1.0


@dataclass(frozen=True, slots=True)
class Frame:
    raw: str
    received_at: datetime  # UTC
    connection: int  # número de conexión (1, 2, ...) dentro de esta ejecución


@dataclass
class FeedStats:
    connections: int = 0
    reconnects: int = 0
    frames: int = 0
    # Nombre de la excepción → cuántas veces. Solo para reportar; el control de flujo usa tipos.
    errors: Counter[str] = field(default_factory=Counter)
    last_error: str | None = None


class SubscriptionRejected(RuntimeError):
    """Coinbase respondió `error` a la suscripción varias veces seguidas."""


def subscribe_message(products: Sequence[str], channels: Sequence[str]) -> str:
    return json.dumps(
        {"type": "subscribe", "product_ids": list(products), "channels": list(channels)}
    )


def backoff_delays(
    base: float = 1.0,
    cap: float = 30.0,
    jitter: float = 0.2,
    rng: Callable[[], float] = random.random,
) -> Iterator[float]:
    """Esperas exponenciales acotadas por `cap`, con ±`jitter` para no sincronizar reconexiones."""
    delay = base
    while True:
        yield min(cap, delay * (1 + (rng() * 2 - 1) * jitter))
        delay = min(delay * 2, cap)


class CoinbaseFeed:
    def __init__(
        self,
        products: Sequence[str],
        *,
        uri: str = URI,
        channels: Sequence[str] = DEFAULT_CHANNELS,
        idle_timeout: float = 15.0,
        ack_timeout: float = 10.0,
        open_timeout: float = 15.0,
        max_queue: int = 4096,
        max_size: int = 8 * 1024 * 1024,
        backoff_base: float = 1.0,
        backoff_cap: float = 30.0,
        stable_after: float = 10.0,
        max_rejections: int = 5,
    ) -> None:
        self.products = tuple(dict.fromkeys(products))
        self.stats = FeedStats()
        self._uri = uri
        self._channels = tuple(channels)
        self._idle_timeout = idle_timeout
        self._ack_timeout = ack_timeout
        self._open_timeout = open_timeout
        # Coinbase desconecta a quien lee lento (ErrSlowConsume); un búfer de recepción grande
        # absorbe ráfagas mientras el consumidor escribe en disco.
        self._max_queue = max_queue
        self._max_size = max_size
        self._backoff = (backoff_base, backoff_cap)
        self._stable_after = stable_after
        self._max_rejections = max_rejections
        self._rejections = 0
        self._acked_at: float | None = None
        self._stop = asyncio.Event()

    def stop(self) -> None:
        """Pide terminar: el generador cierra el WebSocket y deja de reconectar.

        Contrato: lo ya entregado con `yield` está en manos del consumidor; lo que siguiera sin leer
        en el búfer del socket al cerrar NO se entrega. No es pérdida silenciosa de datos
        «recibidos» (recibido = entregado) y el hueco de `trade_id` de un apagado se mide al
        reiniciar.
        """
        self._stop.set()

    async def frames(self) -> AsyncIterator[Frame]:
        delays = backoff_delays(*self._backoff)
        while not self._stop.is_set():
            self._acked_at = None
            try:
                # aclosing: si el consumidor abandona la iteración, el WebSocket se cierra aquí
                # y no cuando el recolector de basura decida finalizar el generador interno.
                async with contextlib.aclosing(self._session()) as session:
                    async for frame in session:
                        yield frame
            except SubscriptionRejected as exc:
                self._record(exc)
                if self._rejections >= self._max_rejections:
                    raise
            except InvalidURI:
                raise  # un URI mal formado nunca se arregla reintentando
            except (WebSocketException, OSError, TimeoutError) as exc:
                self._record(exc)
                self._rejections = 0  # los rechazos deben ser CONSECUTIVOS
            if self._stop.is_set():
                return
            # «Estable» se mide desde la confirmación, no desde el intento de conexión: un connect
            # que tarda 15 s en fallar no debe reiniciar el backoff.
            acked_at = self._acked_at
            if acked_at is not None and time.monotonic() - acked_at >= self._stable_after:
                delays = backoff_delays(*self._backoff)
            self.stats.reconnects += 1
            delay = next(delays)
            log.warning("feed desconectado; reintento en %.1f s (%s)", delay, self.stats.last_error)
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(self._stop.wait(), delay)

    def _record(self, exc: BaseException) -> None:
        self.stats.errors[type(exc).__name__] += 1
        self.stats.last_error = f"{type(exc).__name__}: {exc}"

    async def _session(self) -> AsyncIterator[Frame]:
        async with connect(
            self._uri,
            open_timeout=self._open_timeout,
            max_queue=self._max_queue,
            max_size=self._max_size,
            ping_interval=20,
            ping_timeout=20,
        ) as ws:
            self.stats.connections += 1
            connection = self.stats.connections
            await ws.send(subscribe_message(self.products, self._channels))
            acked = False
            subscribed_at = last_rx = time.monotonic()
            while not self._stop.is_set():
                try:
                    async with asyncio.timeout(_POLL_SECONDS):
                        message = await ws.recv()
                except TimeoutError:
                    now = time.monotonic()
                    silence = now - last_rx
                    if not acked and now - subscribed_at > self._ack_timeout:
                        raise TimeoutError("sin confirmación de suscripción") from None
                    if silence > self._idle_timeout:
                        # El heartbeat llega cada segundo: tanto silencio es un enlace muerto.
                        raise TimeoutError("conexión sin tráfico") from None
                    continue
                last_rx = time.monotonic()
                if isinstance(message, bytes):
                    # Coinbase envía texto. Decodificar con reemplazo alteraría el payload crudo,
                    # así que el frame se descarta y se cuenta (visible, no silencioso).
                    self.stats.errors["binary_frame_discarded"] += 1
                    continue
                if not acked:
                    if last_rx - subscribed_at > self._ack_timeout:
                        raise TimeoutError("sin confirmación de suscripción")
                    acked = self._check_ack(message)
                    if acked:
                        self._acked_at = time.monotonic()

                self.stats.frames += 1
                yield Frame(message, datetime.now(UTC), connection)

    def _check_ack(self, raw: str) -> bool:
        """True al recibir la confirmación; lanza si Coinbase rechaza la suscripción."""
        try:
            kind = load_message(raw).get("type")
        except InvalidMessage:
            return False
        if kind == "error":
            self._rejections += 1
            raise SubscriptionRejected(raw[:300])
        if kind == "subscriptions":
            self._rejections = 0
            log.info("suscripción confirmada: %s", raw[:300])
            return True
        return False
