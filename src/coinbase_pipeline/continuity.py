"""Diagnóstico de continuidad por producto a partir de `trade_id` y del heartbeat.

Esto MIDE huecos; no atribuye causa. Un salto de `trade_id` puede venir de:
- el propio feed (Coinbase agrupa operaciones en cascada en el ticker, o pierde mensajes),
- la red o el cliente (frames que no llegaron), o
- una reconexión (lo ocurrido mientras no había conexión).
Por eso el colector reporta huecos de origen aparte de las fallas de persistencia local.

La `sequence` de los mensajes NO sirve para esto: es el contador del feed del producto (compartido
con otros canales) y avanza entre dos tickers consecutivos aunque no falte nada.
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field
from enum import Enum

from coinbase_pipeline.ticker import Heartbeat, Ticker

# Ventana de ids recientes para distinguir un duplicado exacto de un mensaje fuera de orden.
_RECENT_WINDOW = 10_000
# Heartbeats consecutivos que deben ir por delante del último ticker para contarlo como hueco.
# El heartbeat sale cada segundo y el ticker llega ~0.1 s tarde, así que 1 adelanto aislado es
# normal; 2 seguidos (≥1 s sin resolverse) indican que falta un ticker.
_HEARTBEAT_AHEAD_STREAK = 2


class Observation(Enum):
    FIRST = "first"
    IN_ORDER = "in_order"
    GAP = "gap"
    DUPLICATE = "duplicate"
    OUT_OF_ORDER = "out_of_order"


@dataclass
class _Product:
    received: int = 0
    first_trade_id: int | None = None
    last_trade_id: int | None = None
    gaps: int = 0
    missing_ids: int = 0
    duplicates: int = 0
    out_of_order: int = 0
    heartbeat_ahead_streak: int = 0
    heartbeat_ahead_events: int = 0
    recent: deque[int] = field(default_factory=lambda: deque(maxlen=_RECENT_WINDOW))


class ContinuityTracker:
    def __init__(self) -> None:
        self._products: dict[str, _Product] = {}

    def _state(self, product_id: str) -> _Product:
        return self._products.setdefault(product_id, _Product())

    def observe_ticker(self, ticker: Ticker) -> Observation:
        state = self._state(ticker.product_id)
        state.received += 1
        trade_id = ticker.trade_id

        if state.last_trade_id is None:
            state.first_trade_id = state.last_trade_id = trade_id
            state.recent.append(trade_id)
            return Observation.FIRST

        if trade_id > state.last_trade_id:
            skipped = trade_id - state.last_trade_id - 1
            state.last_trade_id = trade_id
            state.recent.append(trade_id)
            if skipped:
                state.gaps += 1
                state.missing_ids += skipped
                return Observation.GAP
            return Observation.IN_ORDER

        if trade_id in state.recent:
            state.duplicates += 1
            return Observation.DUPLICATE
        state.out_of_order += 1
        return Observation.OUT_OF_ORDER

    def observe_heartbeat(self, heartbeat: Heartbeat) -> None:
        state = self._state(heartbeat.product_id)
        if state.last_trade_id is None:
            return
        if heartbeat.last_trade_id > state.last_trade_id:
            state.heartbeat_ahead_streak += 1
            if state.heartbeat_ahead_streak == _HEARTBEAT_AHEAD_STREAK:
                state.heartbeat_ahead_events += 1
        else:
            state.heartbeat_ahead_streak = 0

    def summary(self) -> dict[str, dict[str, int | None]]:
        """Contadores por producto. `missing_ids_net` descuenta los ids que llegaron tarde."""
        result: dict[str, dict[str, int | None]] = {}
        for product_id, state in sorted(self._products.items()):
            result[product_id] = {
                "tickers_received": state.received,
                "first_trade_id": state.first_trade_id,
                "last_trade_id": state.last_trade_id,
                "gaps": state.gaps,
                "missing_ids_gross": state.missing_ids,
                "out_of_order": state.out_of_order,
                # Estimación: un fuera de orden suele rellenar un hueco ya contado.
                "missing_ids_net": max(0, state.missing_ids - state.out_of_order),
                "duplicates": state.duplicates,
                "heartbeat_ahead_events": state.heartbeat_ahead_events,
            }
        return result
