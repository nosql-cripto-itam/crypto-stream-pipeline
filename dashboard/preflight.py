"""Revisión previa a la demo: `bash scripts/dashboard.sh revisar`. Solo lee; nunca escribe.

1. Modo grabado: cada fuente versionada que el tablero usa cumple su contrato (el mismo que aplican
   las vistas: columnas, filas, pasos de los experimentos, claves de la reconciliación) y produce
   las frases con cifras que la demo dice (`claims`).
2. Corridas de `runs/`: qué manifiestos acepta el selector del tablero (y por qué omite los
   demás) y, por cada corrida nueva, las mismas comprobaciones de fuentes (solo avisos). Para
   CADA corrida válida (también la histórica): las conclusiones de la página de Spark por
   preguntas (`claims`, una línea por corrida) y los análisis adicionales x1–x6 (presentes, con
   su contrato, y x4 a 10 s igual a Q2). Si `CB_DASHBOARD_RUN` está puesta, si es una corrida
   válida.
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
import os
import re
import socket
import sys
import time
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import pandas as pd  # noqa: E402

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
            if name == "q3_abrupt_by_product.csv" and frames[name].empty:
                continue  # sin filas solo se acepta si Q3 no evaluó nada (`data.nothing_scored`)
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
        if q3["scored"] == 0:
            # Captura corta: ningún retorno con historia suficiente. La vista dice «insuficiente».
            verdict = (
                f"Q3: 0 de 0 evaluados (ninguno con {meta['q3']['min_obs']} retornos previos): "
                "datos insuficientes, no un archivo roto"
            )
        elif q3["exceeded"] == 0:
            verdict = (
                f"Q3: 0 de {q3['scored']} evaluados superan |z| > {meta['q3']['threshold']:g} "
                "(resultado válido, no falta de datos)"
            )
        else:
            verdict = f"Q3: {q3['exceeded']} de {q3['scored']} evaluados superan el umbral"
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
        claims.trace_stations(
            sec, data.load_checked_json("etl_summary.json", bundle), journal_optional=True
        )
        claims.trace_answer(sec)
        shown = data.rel(paths.trace_md) if paths.trace_md is not None else "TRACE.md"
        summary = f"{shown}: {len(sec)} secciones, σ BTC {metrics['std_10s'] * 1e4:.3f} bps"
        if 0 not in sec:
            # La vista la muestra igual, con la estación «Diario» marcada como ausente.
            raise Notice(f"{summary}; sin la sección 0 (línea del diario): «Diario» sale ausente")
        return summary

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


# --- Página de Spark por preguntas y análisis adicionales (x1–x6), por corrida -------------------

X4_TOLERANCE = 1e-9  # x4 a 10 s reproduce Q2 «salvo redondeo» (medido: ≤ 1.2e-15)
_NAN_WORD = re.compile(r"\bnan\b", re.IGNORECASE)


def _extra_frames(bundle) -> dict[str, pd.DataFrame]:
    """Los seis CSV de `analytics_extra.py` validados contra su contrato (lanza si falta uno)."""
    return {name: data.load_extra_csv(name, bundle) for name in data.EXTRA_CSV_CONTRACT}


def spark_claims(bundle) -> tuple[int, list[str]]:
    """(frases armadas, fallas) de las conclusiones que dice la página de Spark para `bundle`.

    Cada frase se arma aislada: una fuente rota (p. ej. un CSV vacío) no oculta a las demás. Una
    frase vacía o con «nan» también cuenta como falla. Sin extras (x1–x6), las frases que los
    necesitan se cuentan como fallas con ese motivo.
    """
    built, failures = 0, []

    def attempt(label: str, make: Callable[[], object]) -> object:
        nonlocal built
        try:
            value = make()
        except Exception as exc:
            failures.append(f"{label} ({data.describe_error(exc)})")
            return None
        texts = value if isinstance(value, list) else [value]
        for text in texts:
            if not isinstance(text, str):
                continue
            if not text.strip() or _NAN_WORD.search(text):
                failures.append(f"{label} (frase vacía o con nan: {text[:60]!r})")
                return None
        built += 1
        return value

    def load(label: str, make: Callable[[], object]) -> object:
        try:
            return make()
        except Exception as exc:
            failures.append(f"{label} ({data.describe_error(exc)})")
            return None

    etl = load("etl_summary.json", lambda: data.load_checked_json("etl_summary.json", bundle))
    meta = load("analytics_meta.json", lambda: _meta(bundle))
    q = {
        name: load(name, lambda name=name: data.load_csv(name, bundle))
        for name in ("q1_volatility.csv", "q2_correlation.csv", "q2_pair_n.csv",
                     "q3_abrupt_by_product.csv", "q4_spread_vs_vol.csv", "q5_crossovers.csv")
    }  # fmt: skip
    x = {}
    if data.resolve(bundle).extra is None:
        failures.append("x1–x6 (la corrida no trae análisis adicionales)")
    else:
        x = {
            name: load(name, lambda name=name: data.load_extra_csv(name, bundle))
            for name in data.EXTRA_CSV_CONTRACT
        }
    q1, by = q["q1_volatility.csv"], q["q3_abrupt_by_product.csv"]
    corr, pair_n = q["q2_correlation.csv"], q["q2_pair_n.csv"]
    x1, x2, x3 = (
        x.get("x1_normalized.csv"),
        x.get("x2_rolling_corr.csv"),
        x.get("x3_rolling_vol.csv"),
    )
    x4, x5, x6 = (
        x.get("x4_corr_by_freq.csv"),
        x.get("x5_activity_vs_vol.csv"),
        x.get("x6_drawdown.csv"),
    )

    if etl is not None:
        attempt("scope_line", lambda: claims.scope_line(etl, getattr(bundle, "label", "")))
        attempt("spark_questions_answer", lambda: claims.spark_questions_answer(etl))
    if corr is not None and pair_n is not None:
        c, n = corr.set_index("product_id"), pair_n.set_index("product_id")
        bar_s = int(meta["bar_seconds"]) if meta else 10
        attempt("corr_answer", lambda: claims.corr_answer(c, n, x4, bar_s=bar_s))
    if x4 is not None:
        for freq in sorted(int(f) for f in x4["freq_s"].unique()):
            attempt(f"freq_answer {freq} s", lambda freq=freq: claims.freq_answer(x4, freq))
    if x2 is not None:
        for a, b in dict.fromkeys(zip(x2["product_a"], x2["product_b"], strict=True)):
            sub = x2[(x2["product_a"] == a) & (x2["product_b"] == b)]
            attempt(
                f"rolling_corr_answer {claims.pair_label(a, b)}",
                lambda sub=sub, a=a, b=b: claims.rolling_corr_answer(sub, a, b),
            )
    if q1 is not None:
        attempt("vol_answer", lambda: claims.vol_answer(q1))
    if x3 is not None:
        attempt("rolling_gap_lines (x3)", lambda: claims.rolling_gap_lines(x3, "std_10s"))
    if x5 is not None:
        attempt("activity_answer", lambda: claims.activity_answer(x5))
    if x1 is not None:
        attempt("perf_answer", lambda: claims.perf_answer(x1, x6))
    if q["q4_spread_vs_vol.csv"] is not None:
        attempt("liquidity_answer", lambda: claims.liquidity_answer(q["q4_spread_vs_vol.csv"]))
    if by is not None and meta is not None:
        attempt("abrupt_answer", lambda: claims.abrupt_answer(by, meta["q3"], q1))
        for product in data.PRODUCTS:
            attempt(
                f"abrupt_asset_counts {claims.short(product)}",
                lambda product=product: str(claims.abrupt_asset_counts(by, q1, product)),
            )
    cross = q["q5_crossovers.csv"]
    if cross is not None and meta is not None:
        for product in [p for p in data.PRODUCTS if p in set(cross["product_id"])]:
            for kind in ("SMA", "EMA"):
                attempt(
                    f"trend_answer {claims.short(product)} {kind}",
                    lambda product=product, kind=kind: claims.trend_answer(
                        cross, meta["q5"], product, kind
                    ),
                )
    return built, failures


def spark_claims_check(bundle) -> str:
    built, failures = spark_claims(bundle)
    total = built + len(failures)
    if failures:
        raise Notice(f"{built} de {total} frases; fallan: {'; '.join(failures)}")
    return f"{built} frases de la página de Spark (Q1–Q5, x1–x6, capas)"


def extras_check(bundle) -> str:
    """x1–x6 + `analytics_extra_meta.json`: presentes, con su contrato, de esta corrida, y x4 a
    10 s igual a Q2 (ρ con tolerancia `X4_TOLERANCE` y el mismo n por par)."""
    paths = data.resolve(bundle)
    if paths.extra is None:
        raise Notice("la corrida no trae los análisis adicionales (x1–x6): Spark los omite")
    frames = _extra_frames(bundle)
    meta = data.load_extra_json(bundle=bundle)
    missing = [k for k in ("bar_seconds", "roll_bars", "roll_min_obs", "freqs", "gold_window",
                           "spark_version", "ingest_run_id") if k not in meta]  # fmt: skip
    if missing:
        raise data.InvalidSource(f"analytics_extra_meta.json: faltan {', '.join(missing)}")
    run_id = getattr(bundle, "run_id", None)
    if run_id is not None and meta["ingest_run_id"] != run_id:
        raise data.InvalidSource(
            f"analytics_extra_meta.json es de {meta['ingest_run_id']}, no de {run_id}"
        )
    x4 = frames["x4_corr_by_freq.csv"]
    freqs = sorted(int(f) for f in x4["freq_s"].unique())
    if freqs != sorted(int(f) for f in meta["freqs"]):
        raise Notice(f"x4 trae frecuencias {freqs} y su meta dice {meta['freqs']}")
    corr = data.load_csv("q2_correlation.csv", bundle).set_index("product_id")
    pair_n = data.load_csv("q2_pair_n.csv", bundle).set_index("product_id")
    at10 = x4[x4["freq_s"] == 10]
    if at10.empty:
        raise Notice("x4 no trae la frecuencia de 10 s: no se puede comparar con Q2")
    bad, worst = [], 0.0
    for r in at10.itertuples(index=False):
        a, b = str(r.product_a), str(r.product_b)
        q2, n = corr.loc[a, b], pair_n.loc[a, b]
        if pd.isna(r.corr) or pd.isna(q2):
            same = pd.isna(r.corr) and pd.isna(q2)  # nulo en un solo lado es diferencia
        else:
            diff = abs(float(r.corr) - float(q2))
            worst = max(worst, diff)
            same = diff <= X4_TOLERANCE
        if not same or pd.isna(r.n_obs) or pd.isna(n) or int(r.n_obs) != int(n):
            bad.append(f"{claims.pair_label(a, b)} (x4 {r.corr} n={r.n_obs}; Q2 {q2} n={n})")
    if bad:
        raise Notice(f"x4 a 10 s no reproduce Q2 en {len(bad)} par(es): {'; '.join(bad)}")
    return (
        f"6 CSV + meta en {data.rel(paths.extra)}; x4 a 10 s = Q2 en {len(at10)} pares "
        f"(máx |Δρ| {worst:.1e}, mismo n)"
    )


def per_run_checks(bundles) -> list[tuple[str, Callable[[], str], bool]]:
    """Conclusiones de Spark y extras de cada corrida válida (también la histórica): solo avisos."""
    checks = []
    for bundle in bundles:
        tag = f" · {bundle.run_id}"
        checks.append(
            (f"conclusiones de Spark{tag}", lambda b=bundle: spark_claims_check(b), False)
        )
        checks.append((f"análisis adicionales x1–x6{tag}", lambda b=bundle: extras_check(b), False))
    return checks


def preselect_check(bundles) -> list[tuple[str, Callable[[], str], bool]]:
    """`CB_DASHBOARD_RUN` (o `dashboard.sh --corrida`): si está puesta, ¿es una corrida válida?"""
    # De `runs` y no de `runtime`: importar `runtime` arrastra las cachés de Streamlit.
    wanted = os.environ.get(runs.RUN_ENV, "").strip()
    if not wanted:
        return []

    def check() -> str:
        if any(b.run_id == wanted for b in bundles):
            return f"{wanted}: cada sesión nueva abrirá en esa corrida"
        raise Notice(f"{wanted} no está entre las corridas válidas: se abrirá la de por omisión")

    return [(f"corrida preseleccionada ({runs.RUN_ENV})", check, False)]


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
    checks.extend(preselect_check(bundles))
    for bundle in bundles:
        if not runs.is_historic(bundle):  # la histórica ya se revisó arriba: no se cuenta dos veces
            checks.extend(recorded_checks(bundle))
    checks.extend(per_run_checks(bundles))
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
