"""Revisión previa a la demo: `bash scripts/dashboard.sh revisar`. Solo lee; nunca escribe.

1. Modo grabado: cada fuente versionada que el tablero usa cumple su contrato (el mismo que aplican
   las vistas: columnas, filas, pasos de los experimentos, claves de la reconciliación) y produce
   las frases con cifras que la demo dice (`claims`).
2. Corridas de `runs/`: qué manifiestos acepta el selector del tablero (y por qué omite los
   demás) y, por cada corrida nueva, las mismas comprobaciones de fuentes (solo avisos).
3. Puerto del tablero libre en 127.0.0.1.
4. Opcional (con --vivo): sondeo TCP y una observación de solo lectura (cb_monitor y
   cb_analytics) con el presupuesto normal del tablero; informa qué modo mostraría.

Veredicto: FALLA (sale con 1) si falta una fuente obligatoria o no cumple su contrato. AVISO no
impide la demo: fuentes opcionales (el diario y el lago locales no se versionan), una igualdad
entre fuentes que no se cumple, o lo vivo. Un resultado analítico vacío pero válido (p. ej. Q3 con
cero retornos sobre el umbral) es OK y se dice como resultado.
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

from dashboard import claims, data, runs  # noqa: E402

OK, WARN, FAIL = "OK   ", "AVISO", "FALLA"


class Notice(Exception):
    """La fuente cargó, pero hay algo que el presentador debe saber (no impide la demo)."""


def _meta(bundle=None) -> dict:
    return data.load_checked_json("analytics_meta.json", bundle)


def recorded_checks(bundle=None) -> list[tuple[str, Callable[[], str], bool]]:
    """(nombre, comprobación, obligatoria). La comprobación devuelve un resumen o lanza el motivo.

    Con `bundle` (una corrida de `runs/`), las mismas comprobaciones sobre los archivos de esa
    corrida; sin él, la evidencia histórica de siempre.
    """
    paths = data.resolve(bundle)
    res = data.rel(paths.results)

    def capture() -> str:
        cap = data.load_capture(bundle)
        claims.market_answer(cap)
        claims.asset_share(cap)  # el riel de Mercado
        return f"{cap.run_id}: {claims.fmt_int(cap.valid_tickers)} tickers, {cap.start:%Y-%m-%d}"

    def etl() -> str:
        summary = data.load_checked_json("etl_summary.json", bundle)
        counts = summary["counts"]
        # Lo que la vista Capas y la tarjeta de cada activo leen DENTRO de esos dos mapeos: un
        # conteo por cada activo y conteos enteros por corrida (el contrato solo ve el mapeo).
        by = counts["silver_by_product"]
        if missing := [p for p in data.PRODUCTS if p not in by]:
            raise data.InvalidSource(
                f"{res}/etl_summary.json: counts.silver_by_product sin {missing}"
            )
        for path, mapping in (
            ("counts.silver_by_product", {p: by[p] for p in data.PRODUCTS}),
            ("rows_by_ingest_run_in_source", summary["rows_by_ingest_run_in_source"]),
        ):
            for key, value in mapping.items():
                if isinstance(value, bool) or not isinstance(value, int):
                    raise data.InvalidSource(
                        f"{res}/etl_summary.json: {path}[{key!r}] = {value!r} no es entero"
                    )
        claims.outside_rows(summary)  # la misma frase que muestra la vista
        claims.layer_cards(summary)  # diagrama de capas: la resta debe cuadrar con otras corridas
        claims.spark_answer(summary)
        return (
            f"bronze {claims.fmt_int(counts['bronze'])} → silver {claims.fmt_int(counts['silver'])}"
            f" → {counts['gold_bars']} barras gold (Spark {summary['spark_version']})"
        )

    def bars() -> str:
        b = data.load_bars(bundle)
        missing = set(data.PRODUCTS) - set(b["product_id"])
        if missing:
            raise data.InvalidSource(f"{res}/bars_10s.csv sin {sorted(missing)}")
        return f"{len(b)} barras de {b['product_id'].nunique()} activos"

    def analytics() -> str:
        meta = _meta(bundle)
        frames = {
            name: data.load_csv(name, bundle) for name in data.CSV_CONTRACT if name.startswith("q")
        }
        for name in ("q3_zscore_series.csv", "q5_ma_series.csv"):
            data.load_series(name, bundle)
        # Las mismas frases que muestra la vista de analítica: si una fuente no las sostiene, falla.
        claims.q1_note(frames["q1_volatility.csv"], meta)
        claims.q2_note(
            frames["q2_correlation.csv"].set_index("product_id"),
            frames["q2_pair_n.csv"].set_index("product_id"),
        )
        per_product = ("q1_volatility.csv", "q2_correlation.csv", "q2_pair_n.csv",
                       "q3_abrupt_by_product.csv", "q4_spread_vs_vol.csv", "q5_crossovers.csv")  # fmt: skip
        for name in per_product:
            missing = set(data.PRODUCTS) - set(frames[name]["product_id"])
            if missing:
                raise data.InvalidSource(f"{res}/{name} sin {sorted(missing)}")
        q3 = claims.q3_counts(frames["q3_abrupt_by_product.csv"], frames["q1_volatility.csv"])
        if q3["scored"] and frames["q3_abrupt_moves.csv"].empty:
            # Spark escribe los |z| más altos siempre que evaluó algo: vacío aquí es un archivo roto.
            raise data.InvalidSource(
                f"{res}/q3_abrupt_moves.csv sin filas aunque Q3 evaluó {q3['scored']} retornos"
            )
        claims.q3_note(frames["q3_abrupt_by_product.csv"], meta["q3"], frames["q1_volatility.csv"])
        claims.q4_note(frames["q4_spread_vs_vol.csv"], {})
        claims.q3_scope(frames["q3_abrupt_by_product.csv"], meta["q3"], frames["q1_volatility.csv"])
        verdict = (
            f"Q3: 0 de {q3['scored']} evaluados superan |z| > {meta['q3']['threshold']:g} "
            "(resultado válido, no falta de datos)"
            if q3["exceeded"] == 0
            else f"Q3: {q3['exceeded']} de {q3['scored']} evaluados superan el umbral"
        )
        return f"{len(frames) + 1} archivos de {res}/ con su contrato; {verdict}"

    def experiments() -> str:
        exps = data.load_experiments()  # valida pasos stop/start con hora y contadores
        one, two = (claims.fault_summary(e.steps) for e in exps.values())
        if one["down"] != 1 or two["down"] != 2:
            raise data.InvalidSource(
                f"nodos caídos {one['down']} y {two['down']}; el guion espera 1 y 2"
            )
        steps = sum(len(e.steps) for e in exps.values())
        claims.scenario_cards(list(exps.values()))  # los tres escenarios de la página
        return (
            f"{len(exps)} experimentos ({steps} pasos): 1 nodo caído, {one['max_pending']} "
            f"pendientes; 2 nodos caídos, {two['end_pending']} pendientes al final"
        )

    def reconcile() -> str:
        rec = data.load_reconcile()
        k = claims.reconcile_claims(rec, None)
        missing = set(data.PRODUCTS) - set(rec["product_id"])
        if missing:
            raise data.InvalidSource(f"reconciliación sin {sorted(missing)}")
        return f"{k['flow']} en {len(rec)} productos"

    def coherence() -> str:
        rec = data.load_reconcile()
        two = claims.fault_summary(
            data.load_experiments()["Experimento 2 · dos nodos caídos"].steps
        )
        before = int(rec["missing_before"].sum())
        if two["end_pending"] != before:
            raise Notice(
                f"el experimento 2 terminó con {two['end_pending']} pendientes y la reconciliación "
                f"cuenta {before} faltantes: la vista lo dirá así, sin igualarlos"
            )
        return (
            f"{before} pendientes al final del experimento 2 = {before} faltantes antes del replay"
        )

    def trace() -> str:
        sec = data.parse_trace_md(bundle=bundle)
        metrics = data.trace_metrics(sec)
        # El recorrido y la respuesta de la página salen de las mismas secciones.
        claims.trace_stations(sec, data.load_checked_json("etl_summary.json", bundle))
        claims.trace_answer(sec)
        shown = data.rel(paths.trace_md) if paths.trace_md is not None else "TRACE.md"
        return f"{shown}: {len(sec)} secciones, σ BTC {metrics['std_10s'] * 1e4:.3f} bps"

    def journal() -> str:
        directory = data.journal_dir(bundle)
        files = sorted(directory.glob("*.ndjson")) if directory.is_dir() else []
        if not files:
            raise data.SourceMissing(
                f"{data.rel(directory)} no existe (no se versiona): el explorador de trazas "
                "mostrará la etapa del diario como no disponible"
            )
        return f"{len(files)} archivo(s) en {data.rel(directory)}"

    def lake() -> str:
        if not (paths.lake / "silver").is_dir():
            raise data.SourceMissing(
                f"{data.rel(paths.lake)}/silver no existe (no se versiona): la etapa silver del "
                "explorador quedará como no disponible"
            )
        return f"{data.rel(paths.lake)}/silver presente"

    if bundle is not None:
        # Una corrida de runs/: lo que leen Mercado, Spark y Trazabilidad. Los experimentos de
        # falla y su reconciliación son evidencia histórica fija y ya se revisan arriba. Nada es
        # obligatorio: la evidencia versionada de siempre basta para la demo; un problema aquí
        # se avisa con el nombre de la corrida.
        tag = f" · {bundle.run_id}"
        return [
            (f"captura (colector + ETL){tag}", capture, False),
            (f"resumen del ETL{tag}", etl, False),
            (f"barras gold{tag}", bars, False),
            (f"análisis Q1–Q5{tag}", analytics, False),
            (f"traza verificada{tag}", trace, False),
            (f"diario local (opcional){tag}", journal, False),
            (f"lago local (opcional){tag}", lake, False),
        ]
    return [
        ("captura (colector + ETL)", capture, True),
        ("resumen del ETL", etl, True),
        ("barras gold", bars, True),
        ("análisis Q1–Q5", analytics, True),
        ("experimentos de falla", experiments, True),
        ("reconciliación diario vs Cassandra", reconcile, True),
        ("experimento 2 vs reconciliación", coherence, False),  # comparación: solo avisa
        ("traza verificada", trace, True),
        ("diario local (opcional)", journal, False),
        ("lago local (opcional)", lake, False),
    ]


def port_free(port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            s.bind(("127.0.0.1", port))
        except OSError:
            return False
    return True


def run_checks() -> list[tuple[str, Callable[[], str], bool]]:
    """Manifiestos de `runs/` y, por cada corrida válida que no sea la histórica, sus fuentes."""
    try:
        bundles, skipped = runs.discover()
    except Exception as exc:  # nunca debería pasar (discover atrapa lo suyo): se avisa y se sigue
        error = exc

        def broken() -> str:
            raise error

        return [("corridas grabadas (runs/*/manifest.json)", broken, False)]

    def manifests() -> str:
        names = ", ".join(f"{b.run_id}{' (por omisión)' if b.default else ''}" for b in bundles)
        if skipped:
            raise Notice(
                f"{len(skipped)} manifiesto(s) omitido(s) en el selector: {'; '.join(skipped)}"
                + (f"; válidas: {names}" if names else "")
            )
        return f"{len(bundles)} corrida(s) para el selector: {names}"

    checks = [("corridas grabadas (runs/*/manifest.json)", manifests, False)]
    for bundle in bundles:
        if not runs.is_historic(bundle):  # la histórica ya se revisó arriba: no se cuenta dos veces
            checks.extend(recorded_checks(bundle))
    return checks


def _run_all(out, checks) -> tuple[int, int]:
    failed, warnings = 0, 0
    for name, check, mandatory in checks:
        try:
            out(f"  {OK} {name}: {check()}")
        except Notice as exc:
            warnings += 1
            out(f"  {WARN} {name}: {exc}")
        except Exception as exc:
            if not mandatory:
                warnings += 1
                out(f"  {WARN} {name}: {data.describe_error(exc)}")
                continue
            failed += 1
            kind = "inválida" if isinstance(exc, data.InvalidSource) else "falta"
            if not isinstance(exc, data.SourceMissing):
                kind = "no se pudo leer"
            out(f"  {FAIL} {name} ({kind}): {data.describe_error(exc)}")
    return failed, warnings


def run(*, port: int, check_live: bool, out=print) -> int:
    out("Modo grabado (evidencia versionada):")
    failed, warnings = _run_all(out, recorded_checks())
    out("Corridas del selector (runs/):")
    more_failed, more_warnings = _run_all(out, run_checks())
    failed, warnings = failed + more_failed, warnings + more_warnings
    out("Servidor:")
    if port_free(port):
        out(f"  {OK} 127.0.0.1:{port} libre")
    else:
        warnings += 1
        out(f"  {WARN} 127.0.0.1:{port} ocupado (¿ya hay un tablero corriendo?)")
    if check_live:
        out("En vivo (solo lectura):")
        _live(out)
    if failed:
        verdict = f"el modo grabado NO está listo ({failed} fuente(s) obligatoria(s) con FALLA)"
    elif warnings:
        verdict = f"el modo grabado está listo, con {warnings} aviso(s)"
    else:
        verdict = "el modo grabado está listo"
    out("Resultado: " + verdict)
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
