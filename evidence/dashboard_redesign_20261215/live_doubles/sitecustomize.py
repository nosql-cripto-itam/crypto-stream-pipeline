"""Dobles del cliente vivo para capturar EN VIVO, CONECTADO y GRABADO sin forzar, sin Cassandra.

Se carga solo con `PYTHONPATH=<esta carpeta>:<raíz del repo>` al arrancar Streamlit (ver
`live_shots.py`). Reemplaza `runtime.live_snapshot` y `runtime.recent_ticks` por fotos inventadas
con la misma forma que usan las pruebas (`tests/dashboard/test_dashboard.py::_live_snap`) y deja
`runtime.live_client` fallando, para que nada llegue a un driver real. Las capturas que salen de
aquí prueban el diseño de esos modos, no datos: los precios y ticks son dobles.
"""

import math
import os
from datetime import UTC, datetime, timedelta

SCENARIO = os.environ.get("CB_DOUBLES_SCENARIO")

if SCENARIO:
    import pandas as pd

    from dashboard import data, live, runtime

    PRICES = {"BTC-USD": 61300.0, "ETH-USD": 1738.4, "SOL-USD": 73.2, "XRP-USD": 0.9501, "DOGE-USD": 0.0571}

    def _probe(up: bool) -> list:
        return [live.NodeProbe(n, "127.0.0.1", 19041 + i, up, 0.3 if up else None) for i, n in enumerate(data.NODES)]

    def snapshot() -> live.LiveSnapshot:
        now = datetime.now(UTC)
        if SCENARIO == "grabado":  # Cassandra no responde: ningún puerto acepta TCP
            return live.LiveSnapshot(fetched_at=now, probe=_probe(False), status_error="ningún nodo acepta TCP (doble)")
        age = 120 if SCENARIO == "conectado" else 2  # conectado: el último tick de la corrida es viejo
        latest = {
            p: {"event_time": now - timedelta(seconds=age + i), "price": PRICES[p], "ingest_run_id": "collect-DOBLE"}
            for i, p in enumerate(data.PRODUCTS)
        }
        probe = _probe(True)
        return live.LiveSnapshot(
            fetched_at=now, probe=probe,
            status={"collectors": [{"run_id": "collect-DOBLE", "updated_at": now - timedelta(seconds=2),
                                    "received": 1200, "written": 1200, "pending": 0}],
                    "release_version": "5.0.9", "data_center": "dc1"},
            status_at=now, latest=latest, latest_at=now,
            quorum=live.QuorumRead(True, "lectura de collector_status a LOCAL_QUORUM (doble)", "puerto 19041", now),
            nodes=[live.NodeCheck(p.name, p.port, True, 0.3, 1, 3.0) for p in probe],
        )

    def recent(product: str):
        now = datetime.now(UTC)
        base = PRICES[product]
        rows = [
            {"event_time": now - timedelta(seconds=900 - 6 * k),
             "price": base * (1 + 0.0008 * math.sin(k / 9) + 0.0003 * math.sin(k / 2.3)),
             "ingest_run_id": "collect-DOBLE"}
            for k in range(150)
        ]
        return pd.DataFrame(rows), False

    def no_client():
        raise RuntimeError("live_doubles: no hay cliente real en este arnés")

    runtime.live_snapshot = snapshot
    runtime.recent_ticks = recent
    runtime.live_client = no_client
