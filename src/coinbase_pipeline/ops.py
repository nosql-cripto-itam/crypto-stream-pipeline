"""Administración: bootstrap de seguridad y esquema, replay, reconciliación y export."""

from __future__ import annotations

import asyncio
import json
import logging
import re
import subprocess
import time
from collections import Counter, defaultdict
from collections.abc import Iterator
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

from cassandra import AuthenticationFailed
from cassandra.cluster import NoHostAvailable

from coinbase_pipeline.config import (
    KEYSPACE,
    LOAD_KEYSPACE,
    credentials,
    node_containers,
    replication_factor,
)
from coinbase_pipeline.journal import iter_journal
from coinbase_pipeline.store import (
    connect,
    percentile,
    prepare_insert,
    row_values,
    write_many,
)
from coinbase_pipeline.ticker import InvalidMessage, load_message, parse_ticker

log = logging.getLogger(__name__)
SCHEMA = Path(__file__).resolve().parents[2] / "cql" / "schema.cql"


def schema_statements(keyspace: str = KEYSPACE, rf: int = 3) -> list[str]:
    text = re.sub(r"--[^\n]*", "", SCHEMA.read_text(encoding="utf-8"))
    if keyspace != KEYSPACE:
        text = text.replace(f"{KEYSPACE}.", f"{keyspace}.").replace(
            f"KEYSPACE IF NOT EXISTS {KEYSPACE}", f"KEYSPACE IF NOT EXISTS {keyspace}"
        )
    if rf != 3:  # solo el clúster de pruebas de un nodo (compose.test.yaml)
        text = text.replace("'dc1': 3}", f"'dc1': {rf}}}")
    return [s.strip() for s in text.split(";") if s.strip()]


def _connect_admin(retries: int = 30):
    """Primero como cb_admin; si aún no existe, con el superusuario por defecto (solo bootstrap)."""
    user, password = credentials("admin")
    last: Exception | None = None
    for _ in range(retries):
        for candidate in ((user, password), ("cassandra", "cassandra")):
            try:
                cluster, session = connect(*candidate)
                return cluster, session, candidate[0]
            except (NoHostAvailable, AuthenticationFailed) as exc:
                last = exc
        time.sleep(2)  # el rol por defecto se crea unos segundos después de arrancar
    raise SystemExit(f"No se pudo conectar como admin: {last}")


def setup_db() -> dict[str, Any]:
    """Idempotente: replica system_auth, crea roles, borra `cassandra`, aplica esquema y grants."""
    steps: list[str] = []
    rf, nodes = replication_factor(), node_containers()
    cluster, session, user = _connect_admin()
    session.execute(
        "ALTER KEYSPACE system_auth WITH replication = "
        f"{{'class': 'NetworkTopologyStrategy', 'dc1': {rf}}}"
    )
    steps.append(f"system_auth -> NTS dc1:{rf} (conectado como {user})")
    if user == "cassandra":
        _, admin_password = credentials("admin")
        session.execute(
            "CREATE ROLE IF NOT EXISTS cb_admin WITH PASSWORD = %s AND SUPERUSER = true "
            "AND LOGIN = true",
            (admin_password,),
        )
        cluster.shutdown()
        for node in nodes:  # la réplica del rol nuevo debe estar en todos los nodos antes de usarlo
            _nodetool(node, "repair", "--full", "system_auth")
        steps.append(f"repair --full system_auth en {', '.join(nodes)}")
        cluster, session, user = _connect_admin()
        session.execute("DROP ROLE IF EXISTS cassandra")
        steps.append("cb_admin creado; rol por defecto `cassandra` eliminado")
    for keyspace in (KEYSPACE, LOAD_KEYSPACE):
        for statement in schema_statements(keyspace, rf):
            session.execute(statement)
    steps.append("esquema aplicado en crypto y crypto_load")
    grants = {
        "ingest": [f"GRANT MODIFY ON KEYSPACE {KEYSPACE} TO cb_ingest",
                   f"GRANT MODIFY ON KEYSPACE {LOAD_KEYSPACE} TO cb_ingest"],
        "analytics": [f"GRANT SELECT ON KEYSPACE {KEYSPACE} TO cb_analytics"],
        "monitor": [f"GRANT SELECT ON TABLE {KEYSPACE}.collector_status TO cb_monitor"],
    }  # fmt: skip
    for role, statements in grants.items():
        name, password = credentials(role)
        session.execute(
            f"CREATE ROLE IF NOT EXISTS {name} WITH PASSWORD = %s AND LOGIN = true", (password,)
        )
        for statement in statements:
            session.execute(statement)
        steps.append(f"{name}: {'; '.join(statements)}")
    cluster.shutdown()
    return {"steps": steps}


def _nodetool(node: str, *args: str) -> str:
    result = subprocess.run(
        ["docker", "exec", node, "env", "JVM_OPTS=", "nodetool", *args],
        capture_output=True,
        text=True,
        check=True,
    )
    return result.stdout


def journal_files(directory: Path) -> list[Path]:
    files = sorted(directory.glob("*.ndjson"))
    if not files:
        raise SystemExit(f"No hay diarios *.ndjson en {directory}")
    return files


def journal_tickers(directory: Path, run_id: str) -> Iterator[tuple[Any, ...]]:
    """Filas válidas del diario; el mismo mapeo que usa el colector en vivo."""
    for record in iter_journal(journal_files(directory)):
        try:
            message = load_message(record.raw)
            if message.get("type") != "ticker":
                continue
            ticker = parse_ticker(message)
        except InvalidMessage:
            continue
        yield row_values(ticker, record.raw, record.received_at, record.connection, run_id)


def replay(directory: Path, *, keyspace: str, run_id: str, concurrency: int) -> dict[str, Any]:
    """Reenvía el diario completo. Idempotente: repetirlo no cambia el número de filas."""
    rows = list(journal_tickers(directory, run_id))
    cluster, session = connect(*credentials("ingest"))
    statement = prepare_insert(session, keyspace)
    started = time.perf_counter()
    stats = asyncio.run(write_many(session, statement, rows, concurrency=concurrency))
    elapsed = time.perf_counter() - started
    cluster.shutdown()
    return {
        "journal_dir": str(directory),
        "keyspace": keyspace,
        "rows_from_journal": len(rows),
        "written": stats.written,
        "retried": stats.retried,
        "failed": stats.failed,
        "elapsed_s": round(elapsed, 3),
        "writes_per_second": round(stats.written / elapsed, 1) if elapsed else None,
        "latency_ms": {
            "p50": percentile(stats.latencies_ms, 50),
            "p95": percentile(stats.latencies_ms, 95),
            "p99": percentile(stats.latencies_ms, 99),
        },
        "concurrency": concurrency,
        "consistency": "LOCAL_QUORUM",
        "last_error": stats.last_error,
    }


def reconcile(directory: Path, *, keyspace: str = KEYSPACE) -> dict[str, Any]:
    """Compara los tickers válidos del diario contra las filas en Cassandra, por producto."""
    expected: dict[tuple[str, datetime], set[int]] = defaultdict(set)
    for values in journal_tickers(directory, "reconcile"):
        expected[(values[0], values[1])].add(values[3])
    cluster, session = connect(*credentials("analytics"))
    statement = session.prepare(
        f"SELECT trade_id FROM {keyspace}.ticks_by_product_bucket "
        "WHERE product_id = ? AND bucket_start = ?"
    )
    journal_count: Counter[str] = Counter()
    found: Counter[str] = Counter()
    missing: dict[str, list[int]] = defaultdict(list)
    for (product, bucket), trade_ids in expected.items():
        stored = {row.trade_id for row in session.execute(statement, (product, bucket))}
        journal_count[product] += len(trade_ids)
        found[product] += len(trade_ids & stored)
        missing[product].extend(sorted(trade_ids - stored)[:20])
    cluster.shutdown()
    total_journal, total_found = sum(journal_count.values()), sum(found.values())
    return {
        "journal_dir": str(directory),
        "keyspace": keyspace,
        "consistency": "LOCAL_QUORUM",
        "journal_unique_valid_tickers": total_journal,
        "found_in_cassandra": total_found,
        "missing": total_journal - total_found,
        "by_product": {
            p: {"journal": journal_count[p], "cassandra": found[p]} for p in sorted(journal_count)
        },
        "missing_sample": {p: ids for p, ids in missing.items() if ids},
        "matches": total_journal == total_found,
        "note": "Cuenta pares únicos (product_id, trade_id); un ticker repetido tras reconectar "
        "es la misma fila (idempotencia).",
    }


def export(out: Path, *, keyspace: str = KEYSPACE) -> dict[str, Any]:
    """Respaldo para Spark: vuelca la tabla a NDJSON (decimales como texto, sin redondeo)."""
    cluster, session = connect(*credentials("analytics"))
    partitions = list(
        session.execute(
            f"SELECT DISTINCT product_id, bucket_start FROM {keyspace}.ticks_by_product_bucket"
        )
    )
    out.parent.mkdir(parents=True, exist_ok=True)
    count = 0
    with out.open("w", encoding="utf-8") as handle:
        for part in partitions:
            rows = session.execute(
                f"SELECT * FROM {keyspace}.ticks_by_product_bucket "
                "WHERE product_id = %s AND bucket_start = %s",
                (part.product_id, part.bucket_start),
            )
            for row in rows:
                handle.write(json.dumps(row._asdict(), default=_jsonable) + "\n")
                count += 1
    cluster.shutdown()
    return {"out": str(out), "partitions": len(partitions), "rows": count}


def _jsonable(value: Any) -> Any:
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, datetime):
        # El driver devuelve `timestamp` como datetime ingenuo en UTC.
        return (value if value.tzinfo else value.replace(tzinfo=UTC)).isoformat()
    raise TypeError(type(value))
