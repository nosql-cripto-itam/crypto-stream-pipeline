#!/usr/bin/env python3
"""Validate the public Coinbase Exchange ticker feed before building the pipeline.

This probe records *actual* received ticker events and measurements. It does not
connect to Cassandra, and it cannot prove the feed itself never drops events.
"""
from __future__ import annotations

import argparse
import asyncio
from collections import Counter
from datetime import datetime, timezone
import json
from pathlib import Path
import sys
import time
from typing import Any

URI = "wss://ws-feed.exchange.coinbase.com"
DEFAULT_PRODUCTS = ("BTC-USD", "ETH-USD", "SOL-USD", "XRP-USD", "DOGE-USD")
# Fields used downstream; the official example contains 17 attributes in total.
CORE_FIELDS = frozenset({
    "type", "sequence", "product_id", "price", "open_24h", "volume_24h",
    "low_24h", "high_24h", "best_bid", "best_ask", "time", "trade_id",
})


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="microseconds")


def validate_ticker(event: dict[str, Any]) -> list[str]:
    """Return problems; do not silently create missing 'source' fields."""
    issues: list[str] = []
    if event.get("type") != "ticker":
        issues.append("not_a_ticker")
    if len(event) < 10:
        issues.append("fewer_than_10_top_level_attributes")
    missing = sorted(CORE_FIELDS.difference(event.keys()))
    if missing:
        issues.append("missing_core_fields:" + ",".join(missing))
    for key in ("price", "volume_24h", "best_bid", "best_ask"):
        if key in event:
            try:
                from decimal import Decimal
                if not Decimal(str(event[key])).is_finite():
                    raise ValueError("non-finite")
            except (ValueError, TypeError, ArithmeticError):
                issues.append(f"invalid_decimal:{key}")
    if "time" in event:
        try:
            datetime.fromisoformat(str(event["time"]).replace("Z", "+00:00"))
        except ValueError:
            issues.append("invalid_time")
    if "product_id" in event and not isinstance(event["product_id"], str):
        issues.append("invalid_product_id")
    return issues


async def probe(*, products: tuple[str, ...], duration: float, out: Path) -> dict[str, Any]:
    try:
        from websockets.asyncio.client import connect
    except ImportError as exc:
        raise RuntimeError("Instala las dependencias: python -m pip install -r requirements.txt") from exc

    out.mkdir(parents=True, exist_ok=True)
    raw_path = out / "ticker_events.ndjson"
    report_path = out / "probe_report.json"
    if raw_path.exists() or report_path.exists():
        raise FileExistsError(f"La carpeta {out} ya contiene una captura. Usa otro --out para preservar la evidencia.")
    count_by_product: Counter[str] = Counter()
    errors: Counter[str] = Counter()
    seen_messages = 0
    ticker_count = 0
    valid_count = 0
    min_field_count: int | None = None
    connections = 0
    reconnects = 0
    started_utc = utc_now()
    start = time.monotonic()
    deadline = start + duration
    next_backoff = 1.0

    with raw_path.open("w", encoding="utf-8") as journal:
        while time.monotonic() < deadline:
            try:
                async with connect(URI, open_timeout=15, ping_interval=20,
                                   ping_timeout=20, max_queue=1024) as ws:
                    connections += 1
                    next_backoff = 1.0
                    await ws.send(json.dumps({
                        "type": "subscribe",
                        "product_ids": list(products),
                        "channels": ["ticker"],
                    }))
                    while time.monotonic() < deadline:
                        seconds_left = deadline - time.monotonic()
                        try:
                            incoming = await asyncio.wait_for(ws.recv(), timeout=min(5.0, seconds_left))
                        except asyncio.TimeoutError:
                            continue
                        seen_messages += 1
                        try:
                            obj = json.loads(incoming)
                        except (json.JSONDecodeError, TypeError):
                            errors["invalid_json"] += 1
                            continue
                        if not isinstance(obj, dict):
                            errors["non_object_message"] += 1
                            continue
                        if obj.get("type") == "error":
                            raise RuntimeError(f"Coinbase rejected the subscription: {obj}")
                        if obj.get("type") != "ticker":
                            continue  # subscription acknowledgements and future message types
                        ticker_count += 1
                        problems = validate_ticker(obj)
                        min_field_count = len(obj) if min_field_count is None else min(min_field_count, len(obj))
                        if problems:
                            errors.update(problems)
                        else:
                            valid_count += 1
                        count_by_product[str(obj.get("product_id", "unknown"))] += 1
                        # Keep *exact* exchange fields in 'event', add capture metadata separately.
                        journal.write(json.dumps({
                            "exchange": "coinbase_exchange",
                            "channel": "ticker",
                            "received_at_utc": utc_now(),
                            "event": obj,
                        }, ensure_ascii=False, separators=(",", ":")) + "\n")
                        journal.flush()  # diagnostic evidence, not a transactional WAL
            except (OSError, TimeoutError, ConnectionError) as exc:
                errors[f"network:{type(exc).__name__}"] += 1
            except Exception as exc:
                # Transport closures can also raise websockets-specific exceptions.
                if type(exc).__name__ in {"ConnectionClosed", "ConnectionClosedError", "ConnectionClosedOK"}:
                    errors[f"network:{type(exc).__name__}"] += 1
                else:
                    errors[f"fatal:{type(exc).__name__}"] += 1
                    break
            if time.monotonic() < deadline:
                reconnects += 1
                await asyncio.sleep(min(next_backoff, deadline - time.monotonic()))
                next_backoff = min(next_backoff * 2, 20)

    elapsed = round(time.monotonic() - start, 3)
    report: dict[str, Any] = {
        "source": "Coinbase Exchange public WebSocket ticker",
        "endpoint": URI,
        "started_at_utc": started_utc,
        "finished_at_utc": utc_now(),
        "target_duration_s": duration,
        "observed_duration_s": elapsed,
        "requested_products": list(products),
        "connections": connections,
        "reconnects": reconnects,
        "messages_received_all_types": seen_messages,
        "ticker_events_received_and_logged": ticker_count,
        "ticker_events_passing_validation": valid_count,
        "observed_ticker_events_per_second": round(ticker_count / elapsed, 3) if elapsed else 0,
        "minimum_ticker_field_count": min_field_count,
        "ticker_events_by_product": dict(count_by_product),
        "validation_and_network_errors": dict(errors),
        "meets_1_event_per_second": ticker_count / elapsed >= 1 if elapsed else False,
        "every_ticker_has_at_least_10_fields": min_field_count is not None and min_field_count >= 10,
        "raw_events_file": raw_path.name,
        "limits": "Measures delivery to THIS client only; ticker feed may drop or batch upstream matches. Does not certify end-to-end losslessness.",
    }
    report_path.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return report


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--seconds", type=float, default=120.0, help="Tiempo de observación (default: 120)")
    ap.add_argument("--products", nargs="+", default=list(DEFAULT_PRODUCTS), help="Pares Coinbase: BTC-USD ETH-USD ...")
    ap.add_argument("--out", type=Path, default=None, help="Carpeta de evidencia; por defecto se crea una nueva por ejecución")
    args = ap.parse_args()
    if args.seconds <= 0 or not args.products:
        ap.error("Se requiere un tiempo positivo y al menos un producto")
    out = args.out or Path("data/probe") / datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    result = asyncio.run(probe(products=tuple(dict.fromkeys(args.products)), duration=args.seconds, out=out))
    print(json.dumps(result, indent=2, ensure_ascii=False))
    return 0 if (result["meets_1_event_per_second"]
                 and result["every_ticker_has_at_least_10_fields"]
                 and result["ticker_events_passing_validation"] == result["ticker_events_received_and_logged"]
                 and not any(k.startswith("fatal:") for k in result["validation_and_network_errors"])) else 2


if __name__ == "__main__":
    sys.exit(main())
