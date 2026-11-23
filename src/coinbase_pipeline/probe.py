"""Sonda de validez del stream: mide con datos reales si Coinbase cumple los requisitos.

Requisitos del enunciado que evalúa (Etapa 1): eventos reales, al menos 10 atributos distintos por
evento y al menos 1 evento por segundo en promedio. Que la sonda pase NO prueba que el feed no
pierda mensajes: mide la entrega a ESTE cliente. Los huecos de `trade_id` se reportan aparte.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import math
import time
from collections import Counter
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from coinbase_pipeline.continuity import ContinuityTracker
from coinbase_pipeline.feed import URI, CoinbaseFeed, Frame, SubscriptionRejected
from coinbase_pipeline.journal import Journal
from coinbase_pipeline.ticker import InvalidMessage, load_message, parse_heartbeat, parse_ticker

MIN_EVENTS_PER_SECOND = 1.0
MIN_ATTRIBUTES = 10
_KNOWN_TYPES = frozenset({"ticker", "heartbeat", "subscriptions", "error"})
_LIMITS = (
    "Mide la entrega a ESTE cliente en una ventana acotada. El ticker puede agrupar operaciones "
    "en cascada y el feed puede perder mensajes aguas arriba, así que esto no certifica ausencia "
    "de pérdida de extremo a extremo."
)


def _percentile(sorted_values: Sequence[float], q: float) -> float | None:
    """Percentil por rango más cercano; suficiente para latencias y sin dependencias."""
    if not sorted_values:
        return None
    rank = max(1, math.ceil(q / 100 * len(sorted_values)))
    return sorted_values[rank - 1]


class ProbeStats:
    """Acumula las medidas de una ventana. Sin red ni disco: se alimenta con `Frame`s."""

    def __init__(self, products: Sequence[str], started_at: datetime) -> None:
        self.products = frozenset(products)
        self.started_at = started_at
        self.tracker = ContinuityTracker()
        self.by_type: Counter[str] = Counter()
        self.invalid_frames: Counter[str] = Counter()
        self.invalid_ticker_reasons: Counter[str] = Counter()
        self.invalid_heartbeat_reasons: Counter[str] = Counter()
        self.attribute_histogram: Counter[int] = Counter()
        self.valid_by_product: Counter[str] = Counter()
        self.invalid_by_product: Counter[str] = Counter()
        self.server_errors: list[str] = []
        self.subscription_ack: dict[str, Any] | None = None
        self.tickers_received = 0
        self.tickers_valid = 0
        self.extra_fields: Counter[str] = Counter()
        self._latency_ms: list[float] = []
        # (conexión, producto) cuyo primer ticker ya llegó. Ese primero es la ÚLTIMA operación
        # reenviada al suscribirse (en un producto poco activo puede tener segundos de antigüedad),
        # no latencia de red: medido en vivo, DOGE-USD marcó 7.6 s en su primer ticker.
        self._initial_seen: set[tuple[int, str]] = set()
        self.initial_tickers_excluded = 0
        self._seconds_with_ticker: set[int] = set()
        self.first_event_time: datetime | None = None
        self.last_event_time: datetime | None = None
        self.first_received_at: datetime | None = None
        self.last_received_at: datetime | None = None

    def handle(self, frame: Frame) -> None:
        try:
            message = load_message(frame.raw)
        except InvalidMessage as exc:
            self.invalid_frames[exc.reasons[0]] += 1
            return
        kind = str(message.get("type"))
        self.by_type[kind] += 1
        if kind == "ticker":
            self._ticker(message, frame)
        elif kind == "heartbeat":
            try:
                self.tracker.observe_heartbeat(parse_heartbeat(message, products=self.products))
            except InvalidMessage as exc:
                self.invalid_heartbeat_reasons.update(exc.reasons)
        elif kind == "subscriptions":
            self.subscription_ack = self.subscription_ack or message
        elif kind == "error":
            self.server_errors.append(json.dumps(message)[:300])

    def _ticker(self, message: dict[str, Any], frame: Frame) -> None:
        self.tickers_received += 1
        self.attribute_histogram[len(message) - 1] += 1  # sin contar `type`
        if self.first_received_at is None:
            self.first_received_at = frame.received_at
        self.last_received_at = frame.received_at
        try:
            ticker = parse_ticker(message, products=self.products)
        except InvalidMessage as exc:
            self.invalid_ticker_reasons.update(exc.reasons)
            self.invalid_by_product[str(message.get("product_id"))] += 1
            return
        self.tickers_valid += 1
        self.valid_by_product[ticker.product_id] += 1
        self.extra_fields.update(ticker.extra_fields)
        self.tracker.observe_ticker(ticker)
        key = (frame.connection, ticker.product_id)
        if key in self._initial_seen:
            # Incluye el desfase del reloj local respecto de Coinbase (no se corrige aquí).
            self._latency_ms.append((frame.received_at - ticker.event_time).total_seconds() * 1000)
        else:
            self._initial_seen.add(key)
            self.initial_tickers_excluded += 1
        self._seconds_with_ticker.add(int((frame.received_at - self.started_at).total_seconds()))
        if self.first_event_time is None or ticker.event_time < self.first_event_time:
            self.first_event_time = ticker.event_time
        if self.last_event_time is None or ticker.event_time > self.last_event_time:
            self.last_event_time = ticker.event_time

    def ticker_products_missing_from_ack(self) -> list[str]:
        """Productos pedidos que Coinbase NO confirmó en el canal ticker (suscripción parcial)."""
        if self.subscription_ack is None:
            return sorted(self.products)
        acknowledged: set[str] = set()
        for channel in self.subscription_ack.get("channels", []):
            if isinstance(channel, dict) and channel.get("name") == "ticker":
                acknowledged.update(p for p in channel.get("product_ids", []) if isinstance(p, str))
        return sorted(self.products - acknowledged)

    def report(self, elapsed_s: float) -> dict[str, Any]:
        latencies = sorted(self._latency_ms)
        whole_seconds = int(elapsed_s)
        silent_seconds = sum(
            1 for second in range(whole_seconds) if second not in self._seconds_with_ticker
        )
        min_attributes = min(self.attribute_histogram) if self.attribute_histogram else None
        rate = self.tickers_valid / elapsed_s if elapsed_s else 0.0

        def per_second(counter: Counter[str]) -> dict[str, float]:
            # Todos los productos pedidos aparecen, también los que no tuvieron ningún ticker (0.0):
            # un producto ausente del informe se confundiría con uno que ni se pidió.
            return {
                p: round(counter[p] / elapsed_s, 4) for p in sorted(self.products | set(counter))
            }

        verdict = {
            "meets_min_events_per_second": rate >= MIN_EVENTS_PER_SECOND,
            "meets_min_attributes_per_event": (
                min_attributes is not None and min_attributes >= MIN_ATTRIBUTES
            ),
            "no_invalid_tickers": self.tickers_received > 0
            and self.tickers_valid == self.tickers_received,
        }
        verdict["passed"] = all(verdict.values())
        return {
            "messages": {
                "by_type": dict(self.by_type),
                "unexpected_types": sorted(set(self.by_type) - _KNOWN_TYPES),
                "invalid_frames": dict(self.invalid_frames),
                "server_errors": self.server_errors,
                "invalid_heartbeats": dict(self.invalid_heartbeat_reasons),
            },
            "tickers": {
                "received": self.tickers_received,
                "valid": self.tickers_valid,
                "invalid_reasons": dict(self.invalid_ticker_reasons),
                "invalid_by_product": dict(self.invalid_by_product),
                "valid_events_per_second": round(rate, 4),
                "valid_events_per_second_by_product": per_second(self.valid_by_product),
                "products_without_any_valid_ticker": sorted(
                    self.products - set(self.valid_by_product)
                ),
                "seconds_without_any_valid_ticker": silent_seconds,
                "undocumented_fields_seen": dict(self.extra_fields),
            },
            "attributes_per_ticker_excluding_type": {
                "minimum": min_attributes,
                "maximum": max(self.attribute_histogram) if self.attribute_histogram else None,
                "histogram": {str(k): v for k, v in sorted(self.attribute_histogram.items())},
            },
            "timestamps_utc": {
                "first_event_time": _iso(self.first_event_time),
                "last_event_time": _iso(self.last_event_time),
                "first_received_at": _iso(self.first_received_at),
                "last_received_at": _iso(self.last_received_at),
            },
            "latency_receive_minus_event_ms": {
                "samples": len(latencies),
                "initial_tickers_excluded": self.initial_tickers_excluded,
                "p50": _round(_percentile(latencies, 50)),
                "p95": _round(_percentile(latencies, 95)),
                "max": _round(latencies[-1] if latencies else None),
                "note": (
                    "Excluye el primer ticker de cada producto por conexión (reenvío de la última "
                    "operación al suscribirse, no latencia). Incluye el desfase del reloj local; "
                    "no se comparó contra NTP. Una pausa de toda la conexión infla p95/max."
                ),
            },
            "continuity_by_product": self.tracker.summary(),
            "verdict": verdict,
        }


def _iso(moment: datetime | None) -> str | None:
    return moment.isoformat(timespec="microseconds") if moment else None


def _round(value: float | None) -> float | None:
    return None if value is None else round(value, 2)


async def run_probe(
    *,
    products: Sequence[str],
    duration_s: float,
    out_dir: Path,
    uri: str = URI,
    evidence_dir: Path | None = None,
    **feed_options: Any,
) -> dict[str, Any]:
    """Escucha `duration_s` segundos, guarda el diario crudo en `out_dir` y devuelve el informe."""
    _require_empty(out_dir)
    feed = CoinbaseFeed(products, uri=uri, **feed_options)
    started_at = datetime.now(UTC)
    stats = ProbeStats(feed.products, started_at)
    fatal: str | None = None
    t0 = time.monotonic()

    with Journal(out_dir) as journal:
        deadline = asyncio.timeout(duration_s)
        try:
            async with deadline, contextlib.aclosing(feed.frames()) as frames:
                async for frame in frames:
                    journal.append(frame.received_at, frame.connection, frame.raw)
                    stats.handle(frame)
        except TimeoutError:
            if not deadline.expired():
                raise
        except SubscriptionRejected as exc:
            fatal = f"SubscriptionRejected: {exc}"
    elapsed = time.monotonic() - t0

    report: dict[str, Any] = {
        "source": "Coinbase Exchange, WebSocket público, canales ticker + heartbeat",
        "endpoint": uri,
        "started_at_utc": started_at.isoformat(timespec="microseconds"),
        "finished_at_utc": datetime.now(UTC).isoformat(timespec="microseconds"),
        "requested_duration_s": duration_s,
        "observed_duration_s": round(elapsed, 3),
        "requested_products": list(feed.products),
        "subscription": {
            "acknowledged": stats.subscription_ack is not None,
            "ack_message": stats.subscription_ack,
            "ticker_products_missing_from_ack": stats.ticker_products_missing_from_ack(),
        },
        "connection": {
            "connections": feed.stats.connections,
            "reconnects": feed.stats.reconnects,
            "errors": dict(feed.stats.errors),
            "last_error": feed.stats.last_error,
            "fatal": fatal,
        },
        **stats.report(elapsed),
        "journal_dir": str(out_dir),
        "journal_lines": journal.lines_written,
        "limits": _LIMITS,
    }
    _write_reports(report, out_dir, evidence_dir, started_at.strftime("%Y%m%dT%H%M%SZ"))
    return report


# Operaciones de disco únicas y de microsegundos, al inicio y al final de la ventana: se aíslan en
# funciones síncronas en lugar de repartir `to_thread` por el código.
def _require_empty(out_dir: Path) -> None:
    if out_dir.exists() and any(out_dir.iterdir()):
        raise FileExistsError(f"{out_dir} ya contiene una captura; usa otra carpeta.")


def _write_reports(
    report: dict[str, Any], out_dir: Path, evidence_dir: Path | None, stamp: str
) -> None:
    text = json.dumps(report, indent=2, ensure_ascii=False) + "\n"
    (out_dir / "probe_report.json").write_text(text, encoding="utf-8")
    if evidence_dir is not None:
        evidence_dir.mkdir(parents=True, exist_ok=True)
        (evidence_dir / f"probe_{stamp}.json").write_text(text, encoding="utf-8")
