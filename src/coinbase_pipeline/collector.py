"""Colector: Coinbase → diario durable → cola acotada → escritores asíncronos a Cassandra.

Orden deliberado: cada frame se anexa primero al diario (lo «recibido») y solo después se encola.
El lector nunca espera a la base de datos: Coinbase desconecta a quien consume lento. Si la cola
se llena o una escritura agota sus reintentos, el tick queda «pendiente» (contado, nunca
descartado en silencio) y `cb replay` lo recupera desde el diario de forma idempotente.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import time
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from coinbase_pipeline.feed import CoinbaseFeed
from coinbase_pipeline.journal import Journal
from coinbase_pipeline.probe import ProbeStats
from coinbase_pipeline.store import (
    WriteStats,
    percentile,
    prepare_insert,
    row_values,
    write_with_retry,
)
from coinbase_pipeline.ticker import InvalidMessage, load_message, parse_ticker

log = logging.getLogger(__name__)
_STATUS_EVERY_S = 5.0


class Collector:
    def __init__(
        self,
        session: Any,
        feed: CoinbaseFeed,
        journal: Journal,
        run_id: str,
        *,
        queue_size: int = 10_000,
        writers: int = 32,
        collector_id: str = "collector-1",
    ) -> None:
        self.session = session
        self.feed = feed
        self.journal = journal
        self.run_id = run_id
        self.collector_id = collector_id
        self.queue: asyncio.Queue[tuple[Any, ...]] = asyncio.Queue(maxsize=queue_size)
        self.writers = writers
        self.insert = prepare_insert(session)
        self.stats = ProbeStats(feed.products, datetime.now(UTC))
        self.writes = WriteStats()
        self.enqueued = 0
        self.overflow = 0  # pendientes por cola llena
        self.max_queue_depth = 0

    @property
    def pending(self) -> int:
        return self.overflow + self.writes.failed

    def handle_frame(self, received_at: datetime, connection: int, raw: str) -> None:
        """Diario primero; luego validación y encolado sin bloquear."""
        self.journal.append(received_at, connection, raw)
        try:
            message = load_message(raw)
            if message.get("type") != "ticker":
                return
            ticker = parse_ticker(message, products=self.feed.products)
        except InvalidMessage:
            return  # ProbeStats ya contó el motivo; el crudo sigue en el diario
        values = row_values(ticker, raw, received_at, connection, self.run_id)
        try:
            self.queue.put_nowait(values)
        except asyncio.QueueFull:
            self.overflow += 1
            return
        self.enqueued += 1
        self.max_queue_depth = max(self.max_queue_depth, self.queue.qsize())

    async def _writer(self) -> None:
        while True:
            values = await self.queue.get()
            try:
                await write_with_retry(self.session, self.insert, values, self.writes)
            finally:
                self.queue.task_done()

    async def _sync_journal(self) -> None:
        while True:
            await asyncio.sleep(1.0)
            await asyncio.to_thread(self.journal.sync)

    def status_values(self) -> tuple[Any, ...]:
        return (
            self.collector_id, self.run_id, datetime.now(UTC),
            self.stats.tickers_received, self.stats.tickers_valid,
            self.stats.tickers_received - self.stats.tickers_valid,
            self.writes.written, self.pending, self.queue.qsize(), self.feed.stats.reconnects,
        )  # fmt: skip

    async def _status(self) -> None:
        statement = self.session.prepare(
            "INSERT INTO crypto.collector_status (collector_id, run_id, updated_at, received, "
            "valid, rejected, written, pending, queue_depth, reconnects) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)"
        )
        while True:
            await asyncio.sleep(_STATUS_EVERY_S)
            with contextlib.suppress(Exception):  # el estado es informativo: no debe tumbar nada
                await asyncio.to_thread(self.session.execute, statement, self.status_values())
            log.info(
                "recibidos=%d válidos=%d escritos=%d pendientes=%d cola=%d reintentos=%d",
                self.stats.tickers_received, self.stats.tickers_valid, self.writes.written,
                self.pending, self.queue.qsize(), self.writes.retried,
            )  # fmt: skip

    async def run(self, duration_s: float, *, drain_timeout: float = 60.0) -> dict[str, Any]:
        t0 = time.monotonic()
        helpers = [asyncio.create_task(self._writer()) for _ in range(self.writers)]
        helpers += [asyncio.create_task(self._sync_journal()), asyncio.create_task(self._status())]
        deadline = asyncio.timeout(duration_s)
        try:
            async with deadline, contextlib.aclosing(self.feed.frames()) as frames:
                async for frame in frames:
                    self.stats.handle(frame)
                    self.handle_frame(frame.received_at, frame.connection, frame.raw)
        except TimeoutError:
            if not deadline.expired():
                raise
        finally:
            self.feed.stop()
        elapsed = time.monotonic() - t0
        # Vaciar la cola: lo que no alcance a escribirse queda pendiente y se reporta.
        try:
            async with asyncio.timeout(drain_timeout):
                await self.queue.join()
        except TimeoutError:
            log.warning("la cola no se vació en %.0f s", drain_timeout)
        undrained = self.queue.qsize()
        for task in helpers:
            task.cancel()
        await asyncio.gather(*helpers, return_exceptions=True)
        self.journal.close()
        with contextlib.suppress(Exception):
            self.session.execute(
                "INSERT INTO crypto.collector_status (collector_id, run_id, updated_at, received, "
                "valid, rejected, written, pending, queue_depth, reconnects) "
                "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
                self.status_values(),
            )
        probe_report = self.stats.report(elapsed)
        lat = self.writes.latencies_ms
        return {
            "run_id": self.run_id,
            "observed_duration_s": round(elapsed, 3),
            "connection": {
                "connections": self.feed.stats.connections,
                "reconnects": self.feed.stats.reconnects,
                "errors": dict(self.feed.stats.errors),
            },
            "journal_lines": self.journal.lines_written,
            "ingestion": {
                "valid_tickers": self.stats.tickers_valid,
                "enqueued": self.enqueued,
                "written_ok": self.writes.written,
                "write_retries": self.writes.retried,
                "write_failed_after_retries": self.writes.failed,
                "queue_overflow_pending": self.overflow,
                "undrained_at_shutdown": undrained,
                "pending_total_for_replay": self.pending + undrained,
                "max_queue_depth": self.max_queue_depth,
                "write_latency_ms": {
                    "p50": percentile(lat, 50),
                    "p95": percentile(lat, 95),
                    "p99": percentile(lat, 99),
                },
                "valid_written_per_second": round(self.writes.written / elapsed, 3)
                if elapsed
                else None,
                "last_write_error": self.writes.last_error,
                "consistency": "LOCAL_QUORUM",
            },
            "stream": {
                "tickers": probe_report["tickers"],
                "continuity_by_product": probe_report["continuity_by_product"],
                "attributes_per_ticker_excluding_type": probe_report[
                    "attributes_per_ticker_excluding_type"
                ],
                "timestamps_utc": probe_report["timestamps_utc"],
            },
        }


async def run_collector(
    session: Any,
    *,
    products: Sequence[str],
    duration_s: float,
    journal_dir: Path,
    run_id: str,
    queue_size: int = 10_000,
) -> dict[str, Any]:
    if journal_dir.exists() and any(journal_dir.iterdir()):  # noqa: ASYNC240 (una vez, al inicio)
        raise FileExistsError(f"{journal_dir} ya contiene una captura; usa otra carpeta.")
    feed = CoinbaseFeed(products)
    journal = Journal(journal_dir)
    collector = Collector(session, feed, journal, run_id, queue_size=queue_size)
    report = await collector.run(duration_s)
    report["journal_dir"] = str(journal_dir)
    report["products"] = list(feed.products)
    (journal_dir / "collect_report.json").write_text(
        json.dumps(report, indent=2, ensure_ascii=False, default=str) + "\n", encoding="utf-8"
    )
    return report
