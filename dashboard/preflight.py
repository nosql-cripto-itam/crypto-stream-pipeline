"""Revisión previa a la demo: `bash scripts/dashboard.sh revisar`. Solo lee; nunca escribe.

1. Modo grabado: cada fuente versionada que el tablero usa carga y es coherente.
2. Puerto del tablero libre en 127.0.0.1.
3. Opcional (con --vivo): sondeo TCP y una observación de solo lectura (cb_monitor y
   cb_analytics) con el presupuesto normal del tablero; informa qué modo mostraría.

Termina con 0 si el modo grabado funciona: lo vivo solo genera avisos, porque el respaldo de la
presentación es el modo grabado.
"""

from __future__ import annotations

import argparse
import socket
import sys
import time
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from dashboard import claims, data  # noqa: E402

OK, WARN, FAIL = "OK   ", "AVISO", "FALLA"


def recorded_checks() -> list[tuple[str, Callable[[], str]]]:
    """Cada comprobación devuelve un resumen corto o lanza una excepción con el motivo."""

    def capture() -> str:
        cap = data.load_capture()
        return f"{cap.run_id}: {claims.fmt_int(cap.valid_tickers)} tickers, {cap.start:%Y-%m-%d}"

    def bars() -> str:
        b = data.load_bars()
        missing = set(data.PRODUCTS) - set(b["product_id"])
        if missing:
            raise data.SourceMissing(f"bars_10s.csv sin {sorted(missing)}")
        return f"{len(b)} barras de {b['product_id'].nunique()} activos"

    def analytics() -> str:
        names = [
            "q1_volatility.csv", "q2_correlation.csv", "q2_pair_n.csv",
            "q3_abrupt_by_product.csv", "q3_abrupt_moves.csv", "q4_spread_vs_vol.csv",
            "q5_crossovers.csv",
        ]  # fmt: skip
        for name in names:
            data.load_csv(name)
        for name in ("q3_zscore_series.csv", "q5_ma_series.csv"):
            data.load_series(name)
        data.load_json(data.RESULTS / "analytics_meta.json")
        return f"{len(names) + 3} archivos de results/"

    def experiments() -> str:
        exps = data.load_experiments()
        rec = data.load_reconcile()
        k = claims.reconcile_claims(rec, None)
        steps = sum(len(e.steps) for e in exps.values())
        return f"{len(exps)} experimentos ({steps} pasos); reconcile {k['flow']}"

    def trace() -> str:
        sec = data.parse_trace_md()
        metrics = data.trace_metrics(sec)
        return f"docs/TRACE.md: {len(sec)} secciones, σ BTC {metrics['std_10s'] * 1e4:.3f} bps"

    return [
        ("captura (colector + ETL)", capture),
        ("barras gold", bars),
        ("análisis Q1–Q5", analytics),
        ("experimentos y reconciliación", experiments),
        ("traza verificada", trace),
    ]


def port_free(port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            s.bind(("127.0.0.1", port))
        except OSError:
            return False
    return True


def run(*, port: int, check_live: bool, out=print) -> int:
    failed = False
    out("Modo grabado (evidencia versionada):")
    for name, check in recorded_checks():
        try:
            out(f"  {OK} {name}: {check()}")
        except Exception as exc:
            failed = True
            out(f"  {FAIL} {name}: {data.describe_error(exc)}")
    out("Servidor:")
    if port_free(port):
        out(f"  {OK} 127.0.0.1:{port} libre")
    else:
        out(f"  {WARN} 127.0.0.1:{port} ocupado (¿ya hay un tablero corriendo?)")
    if check_live:
        out("En vivo (solo lectura):")
        _live(out)
    out(
        "Resultado: "
        + ("el modo grabado NO está listo" if failed else "el modo grabado está listo")
    )
    return 1 if failed else 0


def _live(out) -> None:
    from dashboard import live

    probe = live.probe_nodes()
    for p in probe:
        state = f"TCP {p.latency_ms:.1f} ms" if p.reachable else "sin respuesta TCP"
        out(f"  {OK if p.reachable else WARN} {p.name} ({p.port}): {state}")
    if not any(p.reachable for p in probe):
        out(f"  {WARN} {live.no_cql_text()}: el tablero mostrará GRABADO")
        return
    client = live.LiveClient()
    try:
        # Primera observación: abre las sesiones (hasta ~3 s). El driver abre los pools por nodo
        # en segundo plano (~0.5 s medido), así que la segunda espera 1 s, como el ciclo de 5 s.
        client.observe(probe, budget_s=4.0, connect_wait_s=3.0)
        time.sleep(1.0)
        snap = client.observe(probe)
    finally:
        client.close()
    mode = live.snapshot_mode(snap, datetime.now(UTC), forced=False)
    for n in snap.nodes:
        why = ""
        if n.verdict != "cql":
            why = f" ({n.query_error or f'{n.pool} conexión(es) en el pool, sin lectura'})"
        out(f"  {OK if n.verdict == 'cql' else WARN} {n.name}: {live.NODE_TEXT[n.verdict]}{why}")
    tag = OK if mode.kind is data.ModeKind.LIVE else WARN
    out(f"  {tag} modo que mostraría: {mode.label} ({mode.detail}); ciclo {snap.elapsed_ms:.0f} ms")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "--vivo", action="store_true", help="también revisa Cassandra (solo lectura)"
    )
    parser.add_argument("--port", type=int, default=8501)
    args = parser.parse_args(argv)
    return run(port=args.port, check_live=args.vivo)


if __name__ == "__main__":
    raise SystemExit(main())
