"""Escritor sintético SOLO para el clúster desechable: procedencia mezclada para el navegador.

    env -u PYTHONPATH uv run --locked python evidence/review_fixes_20261212/seed_disposable.py 120

Antes de escribir nada verifica la identidad (`cluster_name = cb-test-cluster`, misma barrera que
las pruebas de integración) y sale con 3 si no coincide. Cada segundo, durante N segundos:
- `collector_status`: la corrida `seed-A` publica estado (estado reciente);
- BTC-USD: un tick de `seed-A`; ETH-USD: uno de `seed-B` (sin estado); SOL-USD: uno sin corrida.
Precios ficticios y trade_id altos; nada de esto toca el clúster académico.
"""

from __future__ import annotations

import json
import os
import sys
import time
from datetime import UTC, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "tests"), str(ROOT / "src"), str(ROOT)]

from integration.conftest import TEST_ENV, require_test_cluster, wait_for_identity  # noqa: E402

os.environ.update(TEST_ENV)  # antes de importar config: nunca se lee .env
from coinbase_pipeline import config  # noqa: E402
from coinbase_pipeline.store import COLUMNS, connect, prepare_insert, row_values  # noqa: E402
from coinbase_pipeline.ticker import parse_ticker  # noqa: E402

PRICES = {"BTC-USD": 50000.0, "ETH-USD": 3000.0, "SOL-USD": 100.0}
RUNS = {"BTC-USD": "seed-A", "ETH-USD": "seed-B", "SOL-USD": None}


def main(seconds: float) -> None:
    require_test_cluster(wait_for_identity(timeout_s=30))
    assert config.hosts() == [("127.0.0.1", 19141)], config.hosts()
    cluster, session = connect(*config.credentials("ingest"))
    insert = prepare_insert(session)
    status = session.prepare(
        "INSERT INTO crypto.collector_status (collector_id, run_id, updated_at, received, valid, "
        "rejected, written, pending, queue_depth, reconnects) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)"
    )
    trade, n, end = 9_000_000_000, 0, time.monotonic() + seconds
    try:
        while time.monotonic() < end:
            now = datetime.now(UTC)
            n += 1
            session.execute(status, ("seed", "seed-A", now, n, n, 0, n, 0, 0, 0))
            for product, price in PRICES.items():
                trade += 1
                msg = {
                    "type": "ticker", "sequence": trade, "product_id": product,
                    "price": f"{price + n % 7:.2f}", "open_24h": "1", "volume_24h": "1",
                    "low_24h": "1", "high_24h": "1", "volume_30d": "1", "best_bid": "1",
                    "best_bid_size": "1", "best_ask": "1", "best_ask_size": "1", "side": "buy",
                    "time": now.isoformat(), "trade_id": trade, "last_size": "0.1",
                }  # fmt: skip
                values = row_values(parse_ticker(msg), json.dumps(msg), now, 0, RUNS[product] or "")
                if RUNS[product] is None:  # ingest_run_id nulo: el tablero no debe suponer corrida
                    values = tuple(
                        None if c == "ingest_run_id" else v
                        for c, v in zip(COLUMNS, values, strict=True)
                    )
                session.execute(insert, values)
            time.sleep(1.0)
    finally:
        cluster.shutdown()
    print(f"{n} ciclos escritos en cb-test-cluster")


if __name__ == "__main__":
    main(float(sys.argv[1]) if len(sys.argv) > 1 else 60)
