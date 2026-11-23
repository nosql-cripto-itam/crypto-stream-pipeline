"""Acceso a Cassandra: conexión, mapeo de filas, escritura asíncrona idempotente y lecturas.

Toda escritura de ticks es un INSERT preparado e idempotente a LOCAL_QUORUM: reenviar el mismo
evento (replay, ticker repetido tras reconectar) reescribe la misma fila con los mismos valores.
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

from cassandra import ConsistencyLevel
from cassandra.auth import PlainTextAuthProvider
from cassandra.cluster import EXEC_PROFILE_DEFAULT, Cluster, ExecutionProfile, Session
from cassandra.connection import DefaultEndPoint
from cassandra.policies import DCAwareRoundRobinPolicy, TokenAwarePolicy

from coinbase_pipeline.config import KEYSPACE, hosts
from coinbase_pipeline.ticker import Ticker

BUCKET = timedelta(minutes=15)
_EPOCH = datetime(1970, 1, 1, tzinfo=UTC)

COLUMNS = (
    "product_id", "bucket_start", "event_time", "trade_id", "event_time_us", "sequence",
    "price", "best_bid", "best_ask", "best_bid_size", "best_ask_size", "last_size", "side",
    "open_24h", "volume_24h", "low_24h", "high_24h", "volume_30d",
    "raw_json", "received_at", "connection", "ingest_run_id",
)  # fmt: skip


def bucket_start(moment: datetime) -> datetime:
    """Inicio del bucket de 15 min (UTC) que contiene `moment`."""
    offset = (moment - _EPOCH) // BUCKET
    return _EPOCH + offset * BUCKET


def row_values(
    ticker: Ticker, raw: str, received_at: datetime, connection: int, run_id: str
) -> tuple[Any, ...]:
    """Fila en el orden de `COLUMNS`. Los opcionales ausentes quedan en NULL, nunca en cero."""
    return (
        ticker.product_id, bucket_start(ticker.event_time), ticker.event_time, ticker.trade_id,
        ticker.event_time_us, ticker.sequence,
        ticker.price, ticker.best_bid, ticker.best_ask, ticker.best_bid_size, ticker.best_ask_size,
        ticker.last_size, ticker.side,
        ticker.open_24h, ticker.volume_24h, ticker.low_24h, ticker.high_24h, ticker.volume_30d,
        raw, received_at, connection, run_id,
    )  # fmt: skip


def connect(user: str, password: str, *, timeout: float = 15.0) -> tuple[Cluster, Session]:
    """Conecta al clúster propio. Token-aware sobre dc1: cada escritura va a una réplica."""
    profile = ExecutionProfile(
        load_balancing_policy=TokenAwarePolicy(DCAwareRoundRobinPolicy(local_dc="dc1")),
        consistency_level=ConsistencyLevel.LOCAL_QUORUM,
        request_timeout=timeout,
    )
    cluster = Cluster(
        contact_points=[DefaultEndPoint(h, p) for h, p in hosts()],
        auth_provider=PlainTextAuthProvider(user, password),
        execution_profiles={EXEC_PROFILE_DEFAULT: profile},
        connect_timeout=timeout,
        protocol_version=5,
    )
    return cluster, cluster.connect()


def _insert_cql(keyspace: str) -> str:
    marks = ", ".join("?" for _ in COLUMNS)
    return f"INSERT INTO {keyspace}.ticks_by_product_bucket ({', '.join(COLUMNS)}) VALUES ({marks})"


def prepare_insert(session: Session, keyspace: str = KEYSPACE):
    statement = session.prepare(_insert_cql(keyspace))
    statement.consistency_level = ConsistencyLevel.LOCAL_QUORUM
    statement.is_idempotent = True
    return statement


async def execute(session: Session, statement: Any, values: Sequence[Any] | None = None) -> Any:
    """Puente entre `ResponseFuture` (hilos del driver) y asyncio."""
    loop = asyncio.get_running_loop()
    future: asyncio.Future[Any] = loop.create_future()

    def _done(result: Any) -> None:
        loop.call_soon_threadsafe(_settle, future, result, None)

    def _fail(exc: BaseException) -> None:
        loop.call_soon_threadsafe(_settle, future, None, exc)

    session.execute_async(statement, values).add_callbacks(_done, _fail)
    return await future


def _settle(future: asyncio.Future[Any], result: Any, exc: BaseException | None) -> None:
    if future.done():
        return
    if exc is not None:
        future.set_exception(exc)
    else:
        future.set_result(result)


@dataclass
class WriteStats:
    attempted: int = 0
    written: int = 0
    retried: int = 0
    failed: int = 0
    latencies_ms: list[float] = field(default_factory=list)
    last_error: str | None = None


async def write_with_retry(
    session: Session,
    statement: Any,
    values: Sequence[Any],
    stats: WriteStats,
    *,
    attempts: int = 4,
    base_delay: float = 0.25,
) -> bool:
    """Una sola capa de reintento con espera exponencial. Devuelve False si se agotó."""
    stats.attempted += 1
    for attempt in range(attempts):
        started = time.perf_counter()
        try:
            await execute(session, statement, values)
        except Exception as exc:  # el driver lanza varias jerarquías; todas cuentan como fallo
            stats.last_error = f"{type(exc).__name__}: {exc}"[:300]
            if attempt + 1 < attempts:
                stats.retried += 1
                await asyncio.sleep(base_delay * 2**attempt)
            continue
        stats.latencies_ms.append((time.perf_counter() - started) * 1000)
        stats.written += 1
        return True
    stats.failed += 1
    return False


async def write_many(
    session: Session, statement: Any, rows: Iterable[Sequence[Any]], *, concurrency: int = 64
) -> WriteStats:
    """Escritura concurrente acotada (usada por replay y por la prueba de carga)."""
    stats = WriteStats()
    gate = asyncio.Semaphore(concurrency)

    async def one(values: Sequence[Any]) -> None:
        async with gate:
            await write_with_retry(session, statement, values, stats)

    async with asyncio.TaskGroup() as group:
        for values in rows:
            await gate.acquire()  # no crear miles de tareas de golpe
            gate.release()
            group.create_task(one(values))
    return stats


def percentile(values: Sequence[float], q: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    index = max(0, min(len(ordered) - 1, round(q / 100 * len(ordered)) - 1))
    return round(ordered[index], 3)


def latest_price(
    session: Session, product_id: str, *, now: datetime | None = None, consistency: Any = None
) -> dict[str, Any] | None:
    """Último tick de un producto con a lo sumo dos lecturas puntuales (bucket actual, anterior)."""
    statement = _latest_statement(session, consistency)
    current = bucket_start(now or datetime.now(UTC))
    for bucket in (current, current - BUCKET):
        row = session.execute(statement, (product_id, bucket)).one()
        if row is not None:
            return dict(row._asdict(), bucket_start=bucket)
    return None


_PREPARED: dict[tuple[int, Any], Any] = {}


def _latest_statement(session: Session, consistency: Any) -> Any:
    """Prepara una sola vez por sesión y nivel: medir latencia no debe incluir el `prepare`."""
    key = (id(session), consistency)
    if key not in _PREPARED:
        statement = session.prepare(
            f"SELECT product_id, event_time, trade_id, price, best_bid, best_ask, received_at "
            f"FROM {KEYSPACE}.ticks_by_product_bucket "
            "WHERE product_id = ? AND bucket_start = ? LIMIT 1"
        )
        if consistency is not None:
            statement.consistency_level = consistency
        _PREPARED[key] = statement
    return _PREPARED[key]
