"""F03, F04 y F05 con la API que comparten el código anterior (b747007) y el corregido.

    # código anterior, en una copia desechable (git archive b747007 | tar -x -C <dir>):
    CB_CASSANDRA_HOSTS=127.0.0.1:9 .venv/bin/python evidence/review_fixes_20261212/lifecycle_old_vs_new.py <dir>
    # código corregido:
    CB_CASSANDRA_HOSTS=127.0.0.1:9 .venv/bin/python evidence/review_fixes_20261212/lifecycle_old_vs_new.py .

Sin red: el driver se reemplaza por dobles en memoria (CB_CASSANDRA_HOSTS apunta al puerto 9 por
si algo escapara). Las pruebas unitarias nuevas usan `close(wait_s=...)`, que el código anterior no
tiene; aquí solo se usan `session`, `close`, `_note_failure` y `recent_ticks`.
F03: una conexión que termina de abrir DESPUÉS de close(), ¿queda publicada y viva?
F04: una lectura que falla con ConnectionShutdown, ¿espera al shutdown del driver (350 ms)?
F05: dos cubetas con 3 páginas lentas (0.6 s c/u), ¿respeta recent_ticks un plazo total de 2 s?
"""

from __future__ import annotations

import os
import sys
import threading
import time
from pathlib import Path

root = Path(sys.argv[1]).resolve()
sys.path.insert(0, str(root))
os.environ.setdefault("CB_MONITOR_PASSWORD", "solo-pruebas")
os.environ.setdefault("CB_ANALYTICS_PASSWORD", "solo-pruebas")
from dashboard import data, live  # noqa: E402

assert Path(live.__file__).resolve().is_relative_to(root), live.__file__


class ConnectionShutdown(Exception):
    pass


class Row:
    def __init__(self, i):
        self.i = i

    def _asdict(self):
        return {"event_time": "2026-12-12T00:00:00", "trade_id": self.i, "price": 1.0,
                "best_bid": 1.0, "best_ask": 1.0, "ingest_run_id": "r"}  # fmt: skip


class SlowPages:
    """Lo que hace el driver con paginación: cada página llega con su propio plazo completo."""

    def __init__(self, pages=3, per_page=1000, page_s=0.6):
        self.pages, self.per_page, self.page_s = pages, per_page, page_s

    def __iter__(self):
        for p in range(self.pages):
            time.sleep(self.page_s)
            yield from (Row(p * self.per_page + i) for i in range(self.per_page))


class Future:
    """Como el driver: el plazo corre desde el envío, y las dos consultas viajan a la vez."""

    def __init__(self, timeout, slow_s=2.5):
        self.sent, self.timeout, self.slow_s = time.monotonic(), timeout, slow_s

    def result(self):
        # La respuesta completa (sin paginación) tardaría `slow_s`; el driver corta en `timeout`.
        end = self.sent + min(self.timeout, self.slow_s)
        time.sleep(max(0.0, end - time.monotonic()))
        if self.timeout < self.slow_s:
            raise TimeoutError("OperationTimedOut: tiempo de espera agotado")
        return [Row(i) for i in range(3000)]


class Cluster:
    def __init__(self, shutdown_s=0.0):
        self.shutdown_s, self.shutdowns = shutdown_s, 0

    def shutdown(self):
        time.sleep(self.shutdown_s)
        self.shutdowns += 1


class Session:
    def __init__(self, cluster):
        self.cluster = cluster

    def execute(self, query, params=None, timeout=None):  # camino del código anterior
        return SlowPages()

    def execute_async(self, query, params=None, timeout=None):  # camino del corregido
        return Future(timeout)


def client_with(connect):
    client = live.LiveClient()
    client._connect = connect
    return client


def f03():
    gate, cluster = threading.Event(), Cluster()

    def connect(user, password):
        gate.wait(5)
        return cluster, Session(cluster)

    client = client_with(connect)
    try:
        client.session("monitor", wait=0)
    except (live.Connecting, data.SourceMissing):
        pass
    client.close()
    gate.set()
    deadline = time.monotonic() + 3
    while time.monotonic() < deadline and not cluster.shutdowns and "monitor" not in client._sessions:
        time.sleep(0.01)
    time.sleep(0.2)
    published = "monitor" in client._sessions
    print(f"F03 conexión terminada tras close(): publicada={published} shutdown={cluster.shutdowns}")
    return published or cluster.shutdowns == 0


def f04():
    cluster = Cluster(shutdown_s=0.35)
    client = client_with(lambda u, p: (cluster, Session(cluster)))
    client.session("analytics", wait=2)
    started = time.monotonic()
    client._note_failure("analytics", ConnectionShutdown("conexión cerrada"))
    blocked = time.monotonic() - started
    time.sleep(0.5)
    print(f"F04 la lectura fallida esperó {blocked * 1000:.0f} ms (shutdown del driver: 350 ms); "
          f"shutdown hecho={cluster.shutdowns}")  # fmt: skip
    client.close()
    return blocked >= 0.3


def f05():
    cluster = Cluster()
    client = client_with(lambda u, p: (cluster, Session(cluster)))
    client.session("analytics", wait=2)
    started = time.monotonic()
    try:
        frame, _ = client.recent_ticks("BTC-USD")
        outcome = f"{len(frame)} filas"
    except data.SourceMissing as exc:
        outcome = f"SourceMissing: {exc}"
    elapsed = time.monotonic() - started
    print(f"F05 recent_ticks tardó {elapsed:.2f} s (plazo total 2 s) → {outcome}")
    client.close()
    return elapsed > 2.35


if __name__ == "__main__":
    print(f"código: {root}")
    bad = {name: fn() for name, fn in (("F03", f03), ("F04", f04), ("F05", f05))}
    print("RESUMEN", " ".join(f"{k}={'FALLA' if v else 'ok'}" for k, v in bad.items()))
