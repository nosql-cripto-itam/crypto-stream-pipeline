"""Refrescos repetidos con el driver real contra el clúster DESECHABLE (solo lectura).

    env -u PYTHONPATH uv run --locked --group dashboard python \
        evidence/review_fixes_20261212/stress_disposable.py 200

Verifica la identidad (`cb-test-cluster`) antes de nada. N ciclos: `observe` + `recent_ticks`; cada
10 ciclos un `reset()` (lo que hace una falla ConnectionShutdown: retirar y reabrir en segundo
plano). Mide duraciones (reloj monotónico de esta VM; ver wsl_clock_out.txt), hilos vivos y
tareas de cierre pendientes; al final `close(wait_s=5)` debe devolver True y los hilos volver a
la línea base.
"""

from __future__ import annotations

import os
import statistics
import sys
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "tests"), str(ROOT / "src"), str(ROOT)]

from integration.conftest import TEST_ENV, require_test_cluster, wait_for_identity  # noqa: E402

os.environ.update(TEST_ENV)
from coinbase_pipeline import config  # noqa: E402
from dashboard import data, live  # noqa: E402


def pct(values, q):
    values = sorted(values)
    return values[min(len(values) - 1, round(q * (len(values) - 1)))]


def main(cycles: int) -> None:
    require_test_cluster(wait_for_identity(timeout_s=30))
    assert config.hosts() == [("127.0.0.1", 19141)], config.hosts()
    base = threading.active_count()
    client = live.LiveClient()  # carga .env sin pisar lo ya definido: los hosts siguen siendo 19141
    assert config.hosts() == [("127.0.0.1", 19141)], config.hosts()
    obs_t, tick_t, threads, outcomes, failed = [], [], [], {}, []
    for i in range(cycles):
        t = time.monotonic()
        snap = client.observe(live.probe_nodes())
        obs_t.append(time.monotonic() - t)
        state = "conectando" if snap.connecting else ("ok" if snap.observation_ok else "falla")
        t = time.monotonic()
        try:
            frame, _ = client.recent_ticks("BTC-USD")
            tick = "filas" if len(frame) else "0 filas"
        except data.SourceMissing as exc:
            tick = f"sin ticks: {str(exc)[:40]}"
        tick_t.append(time.monotonic() - t)
        if state != "ok":
            failed.append(i)
        key = f"{state} / {tick}"
        outcomes[key] = outcomes.get(key, 0) + 1
        if i % 10 == 9:
            client.reset()
        threads.append(threading.active_count())
        time.sleep(0.05)
    closed = client.close(wait_s=5)
    time.sleep(0.5)
    print(f"ciclos: {cycles} (reset cada 10)")
    print(
        "observe s: p50 %.3f · p95 %.3f · máx %.3f"
        % (pct(obs_t, 0.5), pct(obs_t, 0.95), max(obs_t))
    )
    print(
        "recent_ticks s: p50 %.3f · p95 %.3f · máx %.3f"
        % (pct(tick_t, 0.5), pct(tick_t, 0.95), max(tick_t))
    )
    print(f"hilos: base {base} · máx durante {max(threads)} · mediana {statistics.median(threads):.0f} · "
          f"tras close {threading.active_count()}")  # fmt: skip
    print(f"close(wait_s=5) → {closed}")
    for k, v in sorted(outcomes.items(), key=lambda kv: -kv[1]):
        print(f"  {v:4d} × {k}")
    print(f"ciclos sin observación correcta: {failed or 'ninguno'}")


if __name__ == "__main__":
    main(int(sys.argv[1]) if len(sys.argv) > 1 else 200)
