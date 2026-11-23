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

# Ventana de ids recientes para reconocer un duplicado exacto.
_RECENT_WINDOW = 10_000
# Un hueco mayor (p. ej. tras una desconexión larga) solo se cuenta, no se enumera, para que la
# memoria quede acotada; sus ids tardíos ya no se pueden emparejar.
_MAX_ENUMERATED_GAP = 10_000
_MAX_TRACKED_MISSING = 200_000


class Observation(Enum):
    FIRST = "first"
    IN_ORDER = "in_order"
    GAP = "gap"  # avanzó dejando ids sin ver
    LATE = "late"  # llegó tarde y rellenó un hueco ya contado
    DUPLICATE = "duplicate"  # id ya visto (dentro de la ventana reciente)
    OUT_OF_ORDER = (
        "out_of_order"  # id anterior que no es un hueco rastreado ni un duplicado reciente
    )


@dataclass
class _Product:
    received: int = 0
    first_trade_id: int | None = None
    last_trade_id: int | None = None
    gaps: int = 0
    missing_gross: int = 0
    late_arrivals: int = 0
    duplicates: int = 0
    unmatched_old: int = 0
    unenumerated_missing: int = 0
    missing: set[int] = field(default_factory=set)
    recent: deque[int] = field(default_factory=deque)
    recent_set: set[int] = field(default_factory=set)
    heartbeat_pending_id: int | None = None
    heartbeat_counted_id: int | None = None
    heartbeat_ahead_events: int = 0

    def remember(self, trade_id: int) -> None:
        if len(self.recent) >= _RECENT_WINDOW:
            self.recent_set.discard(self.recent.popleft())
        self.recent.append(trade_id)
        self.recent_set.add(trade_id)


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
            state.remember(trade_id)
            return Observation.FIRST

        if trade_id > state.last_trade_id:
            skipped = trade_id - state.last_trade_id - 1
            if skipped:
                state.gaps += 1
                state.missing_gross += skipped
                if (
                    skipped <= _MAX_ENUMERATED_GAP
                    and len(state.missing) + skipped <= _MAX_TRACKED_MISSING
                ):
                    state.missing.update(range(state.last_trade_id + 1, trade_id))
                else:
                    state.unenumerated_missing += skipped
            state.last_trade_id = trade_id
            state.remember(trade_id)
            return Observation.GAP if skipped else Observation.IN_ORDER

        if trade_id in state.missing:
            state.missing.remove(trade_id)
            state.late_arrivals += 1
            state.remember(trade_id)
            return Observation.LATE
        if trade_id in state.recent_set:
            state.duplicates += 1
            return Observation.DUPLICATE
        state.unmatched_old += 1
        return Observation.OUT_OF_ORDER

    def observe_heartbeat(self, heartbeat: Heartbeat) -> None:
        """Cuenta un hueco cuando un id anunciado por un heartbeat sigue sin llegar ≥1 s después.

        El heartbeat sale cada segundo y el ticker llega ~0.1 s tarde, así que que un heartbeat vaya
        por delante es normal. Solo se cuenta si, en el heartbeat SIGUIENTE, el último ticker visto
        sigue por debajo del id que el anterior anunciaba (cada id pendiente se cuenta una vez).
        """
        state = self._state(heartbeat.product_id)
        last = state.last_trade_id
        if last is None:
            return
        pending = state.heartbeat_pending_id
        if pending is not None and last < pending and state.heartbeat_counted_id != pending:
            state.heartbeat_ahead_events += 1
            state.heartbeat_counted_id = pending
        state.heartbeat_pending_id = (
            heartbeat.last_trade_id if heartbeat.last_trade_id > last else None
        )

    def summary(self) -> dict[str, dict[str, int | None]]:
        """Contadores por producto; `missing_ids_net` es lo que sigue sin llegar."""
        result: dict[str, dict[str, int | None]] = {}
        for product_id, state in sorted(self._products.items()):
            result[product_id] = {
                "tickers_received": state.received,
                "first_trade_id": state.first_trade_id,
                "last_trade_id": state.last_trade_id,
                "gaps": state.gaps,
                "missing_ids_gross": state.missing_gross,
                "late_arrivals": state.late_arrivals,
                "missing_ids_net": len(state.missing) + state.unenumerated_missing,
                "duplicates": state.duplicates,
                "out_of_order_unmatched": state.unmatched_old,
                "heartbeat_ahead_events": state.heartbeat_ahead_events,
            }
        return result
