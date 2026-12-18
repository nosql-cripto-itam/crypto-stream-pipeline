"""Corridas del selector: manifiestos válidos e inválidos, aislamiento de caché y el diario grande.

Todo es local (archivos en `tmp_path` y la evidencia versionada); nada toca Cassandra ni Docker.
"""

from __future__ import annotations

import importlib.util
import json
import shutil
import time
from pathlib import Path

import pytest

pd = pytest.importorskip("pandas")
pytest.importorskip("streamlit")

from dashboard import data, runs, runtime  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
APP = str(ROOT / "dashboard" / "app.py")
ORIGINAL = "collect-20261123T184518Z"
NEW = "collect-20261217T170221Z"


def _build_manifest_module():
    spec = importlib.util.spec_from_file_location(
        "build_manifest", ROOT / "scripts" / "build_manifest.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


build_manifest = _build_manifest_module()


def _edit_json(path: Path, change) -> None:
    doc = json.loads(path.read_text(encoding="utf-8"))
    change(doc)
    path.write_text(json.dumps(doc), encoding="utf-8")


def _fake_run(root: Path, run_id: str = NEW, *, trace: bool = False, extra: bool = False) -> Path:
    """Un bundle sintético en `root/runs/<run_id>/` hecho con la evidencia versionada re-etiquetada."""
    out = root / "runs" / run_id
    results = out / "results"
    shutil.copytree(ROOT / "results", results)

    def relabel(doc: dict) -> None:
        doc["ingest_run_id"] = run_id
        rows = doc["rows_by_ingest_run_in_source"]
        rows[run_id] = rows.pop(ORIGINAL)

    _edit_json(results / "etl_summary.json", relabel)
    report = out / "collect_report.json"
    shutil.copy(data.CAPTURE_REPORT, report)
    _edit_json(report, lambda d: d.update(run_id=run_id))
    shutil.copy(data.HISTORIC_RECONCILE, out / "reconcile.json")
    # La reconciliación debe ser la del diario de esta corrida (el de `paths.journal`).
    _edit_json(out / "reconcile.json", lambda d: d.update(journal_dir=f"data/journal/{run_id}"))
    if trace:
        shutil.copy(data.TRACE_MD, out / "TRACE.md")
    if extra:
        (results / "x1_normalized.csv").write_text("product_id,bar_start\n", encoding="utf-8")
        meta = {"ingest_run_id": run_id, "lake": "data/lake"}  # el lago del etl_summary copiado
        (results / "analytics_extra_meta.json").write_text(json.dumps(meta), encoding="utf-8")
    return out


def _manifest(root: Path, run_id: str = NEW, *extra_args: str) -> int:
    return build_manifest.main(
        [run_id, "--root", str(root), "--label", f"Corrida {run_id}", *extra_args]
    )


def _discover(root: Path) -> tuple[list[runs.RunBundle], list[str]]:
    return runs.discover(root)


# --- Manifiestos ---------------------------------------------------------------------------------


def test_valid_manifest_becomes_a_bundle(tmp_path):
    _fake_run(tmp_path, trace=True, extra=True)
    assert _manifest(tmp_path, NEW, "--default") == 0
    manifest = json.loads((tmp_path / "runs" / NEW / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["status"] == "ready" and manifest["schema"] == 1
    assert manifest["paths"]["extra"] == f"runs/{NEW}/results"
    assert manifest["counts"] == {
        "journal_lines": 19862, "valid_tickers": 16266, "silver_rows": 16266, "gold_bars": 366,
    }  # fmt: skip
    assert manifest["reconcile"] == {"matches": True, "missing": 0, "found_in_cassandra": 16266}
    assert not list((tmp_path / "runs" / NEW).glob(".*tmp"))  # escritura atómica: sin restos
    bundles, skipped = _discover(tmp_path)
    assert skipped == [] and [b.run_id for b in bundles] == [NEW]
    (bundle,) = bundles
    assert bundle.default and bundle.label == f"Corrida {NEW}"
    assert bundle.results == tmp_path / "runs" / NEW / "results"
    assert bundle.trace_md == tmp_path / "runs" / NEW / "TRACE.md"
    assert bundle.key.startswith(NEW + "@") and len(bundle.key) > len(NEW) + 8
    assert bundle.window_start.isoformat() == "2026-11-23T18:45:07.220176+00:00"
    assert not runs.is_historic(bundle)
    # Los loaders leen la corrida, no las rutas históricas.
    assert data.load_capture(bundle).run_id == NEW
    assert data.journal_dir(bundle) == tmp_path / "data" / "journal" / NEW


def test_altered_hash_is_skipped_with_a_reason(tmp_path):
    out = _fake_run(tmp_path)
    assert _manifest(tmp_path) == 0
    with (out / "results" / "q1_volatility.csv").open("a", encoding="utf-8") as fh:
        fh.write("\n")
    bundles, skipped = _discover(tmp_path)
    assert bundles == []
    assert len(skipped) == 1 and skipped[0].startswith(f"{NEW}: ")
    assert f"runs/{NEW}/results/q1_volatility.csv cambió después de generar" in skipped[0]


def test_mixed_run_ids_are_rejected_by_the_builder_and_by_discover(tmp_path):
    out = _fake_run(tmp_path)
    _edit_json(out / "collect_report.json", lambda d: d.update(run_id=ORIGINAL))
    assert _manifest(tmp_path) == 1  # el script marca failed y sale con 1
    manifest = json.loads((out / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["status"] == "failed" and "corridas mezcladas" in manifest["status_detail"]
    bundles, skipped = _discover(tmp_path)
    assert bundles == [] and "status 'failed'" in skipped[0]
    # Aunque alguien edite el manifiesto a «ready» (y rehaga el hash), discover vuelve a comprobar.
    _edit_json(out / "manifest.json", lambda d: d.update(status="ready"))
    bundles, skipped = _discover(tmp_path)
    assert bundles == [] and "corridas mezcladas" in skipped[0]


def test_processing_status_is_skipped(tmp_path):
    out = _fake_run(tmp_path)
    assert _manifest(tmp_path) == 0
    _edit_json(
        out / "manifest.json", lambda d: d.update(status="processing", status_detail="Spark")
    )
    bundles, skipped = _discover(tmp_path)
    assert bundles == [] and skipped == [f"{NEW}: status 'processing' (no está lista): Spark"]


def test_unreconciled_run_is_failed(tmp_path):
    out = _fake_run(tmp_path)
    _edit_json(out / "reconcile.json", lambda d: d.update(matches=False, missing=3))
    assert _manifest(tmp_path) == 1
    manifest = json.loads((out / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["status"] == "failed" and "faltan 3" in manifest["status_detail"]


def test_missing_required_result_is_failed(tmp_path):
    out = _fake_run(tmp_path)
    (out / "results" / "q4_spread_vs_vol.csv").unlink()
    assert _manifest(tmp_path) == 1
    manifest = json.loads((out / "manifest.json").read_text(encoding="utf-8"))
    assert f"falta runs/{NEW}/results/q4_spread_vs_vol.csv" in manifest["status_detail"]


def test_paths_outside_the_repository_are_rejected(tmp_path):
    out = _fake_run(tmp_path)
    assert _manifest(tmp_path) == 0
    _edit_json(out / "manifest.json", lambda d: d["paths"].update(results="../../etc"))
    bundles, skipped = _discover(tmp_path)
    assert bundles == [] and "sale del repositorio" in skipped[0]


def test_broken_manifest_never_raises(tmp_path):
    (tmp_path / "runs" / NEW).mkdir(parents=True)
    (tmp_path / "runs" / NEW / "manifest.json").write_text("{no es json", encoding="utf-8")
    bundles, skipped = _discover(tmp_path)
    assert bundles == [] and "manifest.json ilegible" in skipped[0]


def test_without_manifests_the_repository_falls_back_to_historic_paths(tmp_path, monkeypatch):
    assert _discover(tmp_path) == ([], [])  # otra raíz: lista vacía, el que llama decide
    monkeypatch.setattr(runs, "ROOT", tmp_path)  # la raíz del repositorio, sin runs/
    bundles, skipped = runs.discover(tmp_path)
    assert bundles == [runs.DEFAULT_BUNDLE] and skipped == []
    # El tablero, con discover vacío, también cae a las rutas históricas.
    monkeypatch.setattr(runs, "discover", lambda root=None: ([], ["x: roto"]))
    runtime._discover.clear()
    try:
        choices, why = runtime.run_choices()
        assert choices == [runs.DEFAULT_BUNDLE] and why == ["x: roto"]
        assert runtime.bundle(store={}) is runs.DEFAULT_BUNDLE
    finally:
        runtime._discover.clear()


def test_the_original_run_builds_its_bundle():
    """El manifiesto versionado de la corrida original apunta a las rutas históricas, sin moverlas."""
    bundles, skipped = runs.discover(ROOT)
    original = next(b for b in bundles if b.run_id == ORIGINAL)
    assert original.default and original.label == "Captura de 12 min · 23 nov 2026"
    assert runs.is_historic(original)
    assert original.results == data.RESULTS and original.trace_md == data.TRACE_MD
    assert original.capture_report == data.CAPTURE_REPORT
    assert original.counts["valid_tickers"] == 16266 and original.counts["gold_bars"] == 366
    paths = data.resolve(original)
    assert paths.results == data.RESULTS and paths.journal is None  # sigue a reconcile_capture.json
    assert data.load_capture(original).run_id == ORIGINAL
    assert data.journal_dir(original) == data.journal_dir()
    assert not any(s.startswith(ORIGINAL) for s in skipped)


def test_historic_bundle_follows_the_current_module_paths(monkeypatch, tmp_path):
    """Las pruebas que sustituyen data.RESULTS siguen gobernando lo que lee la corrida original."""
    original = next(b for b in runs.discover(ROOT)[0] if b.run_id == ORIGINAL)
    monkeypatch.setattr(data, "RESULTS", tmp_path)
    with pytest.raises(data.SourceMissing, match="No se encontró"):
        data.load_bars(original)


def test_trace_of_a_run_without_trace_is_missing_not_historic(tmp_path):
    _fake_run(tmp_path)
    assert _manifest(tmp_path) == 0
    (bundle,) = _discover(tmp_path)[0]
    assert bundle.trace_md is None
    with pytest.raises(data.SourceMissing, match="no tiene traza verificada"):
        data.parse_trace_md(bundle=bundle)
    with pytest.raises(data.SourceMissing, match="no tiene traza verificada"):
        runtime.trace_sections(bundle)


# --- Aislamiento de caché ------------------------------------------------------------------------


def test_cached_frames_never_cross_bundles(tmp_path):
    """Dos corridas con resultados distintos: cada accesor cacheado devuelve los de la suya."""
    a_root, b_root = tmp_path / "a", tmp_path / "b"
    _fake_run(a_root)
    out_b = _fake_run(b_root)
    bars = pd.read_csv(out_b / "results" / "bars_10s.csv")
    bars["n_ticks"] = bars["n_ticks"] * 2
    bars.to_csv(out_b / "results" / "bars_10s.csv", index=False)
    _edit_json(out_b / "results" / "etl_summary.json", lambda d: d.update(spark_version="9.9.9"))
    assert _manifest(a_root) == 0 and _manifest(b_root) == 0
    (a,) = _discover(a_root)[0]
    (b,) = _discover(b_root)[0]
    assert a.run_id == b.run_id and a.key != b.key  # misma corrida, artefactos distintos
    runtime._bars.clear()
    runtime._result_json.clear()
    try:
        ticks_a = runtime.bars(a)["n_ticks"].sum()
        ticks_b = runtime.bars(b)["n_ticks"].sum()
        assert ticks_b == 2 * ticks_a
        assert runtime.bars(a)["n_ticks"].sum() == ticks_a  # la segunda lectura no se cruzó
        assert runtime.etl_summary(a)["spark_version"] == "3.5.8"
        assert runtime.etl_summary(b)["spark_version"] == "9.9.9"
        assert runtime.bars()["n_ticks"].sum() == data.load_bars()["n_ticks"].sum()
    finally:
        runtime._bars.clear()
        runtime._result_json.clear()


def test_selecting_a_run_drops_run_scoped_session_state():
    store = {"tr_tid": 1, "tr_last": ("BTC-USD", 1), "otra": 1}
    runtime.select_run(NEW, store)
    assert store == {"cb_run": NEW, "otra": 1}
    store["tr_tid"] = 5
    runtime.select_run(NEW, store)  # misma corrida: no se toca nada
    assert store["tr_tid"] == 5


# --- Diario grande -------------------------------------------------------------------------------

_TICK = (
    '{{"received_at":"2026-12-17T17:00:00.000001+00:00","connection":1,"raw":"{{\\"type\\":'
    '\\"ticker\\",\\"sequence\\":{seq},\\"product_id\\":\\"{product}\\",\\"price\\":\\"1.5\\",'
    '\\"best_bid\\":\\"1.4\\",\\"best_ask\\":\\"1.6\\",\\"side\\":\\"buy\\",'
    '\\"time\\":\\"2026-12-17T17:00:00.000000Z\\",\\"trade_id\\":{trade},\\"last_size\\":\\"1\\"}}"}}\n'
)
_HEARTBEAT = (
    '{"received_at":"2026-12-17T17:00:00.000001+00:00","connection":1,"raw":"{\\"type\\":'
    '\\"heartbeat\\",\\"last_trade_id\\":1,\\"product_id\\":\\"BTC-USD\\",\\"sequence\\":1}"}\n'
)


def _naive_index(directory: Path) -> dict:
    """La implementación anterior (dos json.loads por línea), como referencia de equivalencia."""
    out = {}
    for path in sorted(directory.glob("*.ndjson")):
        with path.open(encoding="utf-8") as fh:
            for number, line in enumerate(fh, start=1):
                try:
                    record = json.loads(line)
                    message = json.loads(record["raw"])
                except (ValueError, KeyError, TypeError):
                    continue
                if message.get("type") != "ticker" or "trade_id" not in message:
                    continue
                out.setdefault(
                    (message.get("product_id"), int(message["trade_id"])),
                    data.JournalHit(
                        data.rel(path), number, record.get("received_at", ""),
                        record.get("connection", 0), record["raw"],
                    ),
                )  # fmt: skip
    return out


def test_journal_index_matches_the_previous_builder_on_edge_cases(tmp_path):
    spaced = json.dumps(
        {
            "received_at": "x",
            "connection": 2,
            "raw": json.dumps({"type": "ticker", "product_id": "ETH-USD", "trade_id": "77"}),
        }
    )  # con espacios y trade_id como texto: cae a la lectura completa
    lines = [
        _TICK.format(seq=1, product="BTC-USD", trade=10),
        _HEARTBEAT,
        "{basura\n",
        _TICK.format(seq=2, product="BTC-USD", trade=10).replace('connection":1', 'connection":2'),
        spaced + "\n",
        _TICK.format(seq=3, product="SOL-USD", trade=10).rstrip("\n"),  # última, sin salto
    ]
    (tmp_path / "a.ndjson").write_text("".join(lines), encoding="utf-8")
    (tmp_path / "b.ndjson").write_text(
        _TICK.format(seq=4, product="BTC-USD", trade=10) + '{"raw": "{\\"type\\": \\"tick',
        encoding="utf-8",
    )
    old, new = _naive_index(tmp_path), data.build_journal_index(tmp_path)
    assert set(old) == set(new) == {("BTC-USD", 10), ("ETH-USD", 77), ("SOL-USD", 10)}
    assert all(old[k] == new[k] for k in old)
    assert new[("BTC-USD", 10)].connection == 1 and new[("BTC-USD", 10)].line == 1  # la primera
    assert new.get(("BTC-USD", 11)) is None and ("ETH-USD", 77) in new and len(new) == 3


def test_journal_index_scales_to_180k_ticks(tmp_path):
    """Medición: 180 000 tickers + 36 000 latidos en 2 archivos (~90 MB).

    Antes (dos `json.loads` por línea): 16.3 s en este equipo; con el recorrido de bytes,
    0.9 a 1.1 s, y 0.07 s contra 1.09 s en el diario real de la captura original (16 266 tickers,
    mismas claves y mismas líneas). Se exige ≤3 s (mejor de dos intentos, por si el equipo está
    ocupado con una captura).
    """
    products = data.PRODUCTS
    n = 180_000
    for part in range(2):
        chunk = []
        for i in range(part * n // 2, (part + 1) * n // 2):
            chunk.append(_TICK.format(seq=i, product=products[i % 5], trade=10_000_000 + i))
            if i % 5 == 0:
                chunk.append(_HEARTBEAT)
        (tmp_path / f"20261217T1{7 + part}.ndjson").write_text("".join(chunk), encoding="utf-8")
    best = float("inf")
    for _ in range(2):
        start = time.perf_counter()
        index = data.build_journal_index(tmp_path)
        best = min(best, time.perf_counter() - start)
        if best <= 3.0:
            break
    assert len(index) == n
    hit = index[("DOGE-USD", 10_000_000 + 179_999)]
    assert json.loads(hit.raw)["trade_id"] == 10_000_000 + 179_999
    assert best <= 3.0, f"índice de 180 k tickers en {best:.2f} s"


# --- La aplicación con dos corridas (AppTest, sin red) ------------------------------------------


def _two_runs(tmp_path, monkeypatch) -> runs.RunBundle:
    _fake_run(tmp_path)
    assert _manifest(tmp_path) == 0
    (new,) = _discover(tmp_path)[0]
    original = next(b for b in runs.discover(ROOT)[0] if b.run_id == ORIGINAL)
    monkeypatch.setattr(runs, "discover", lambda root=None: ([original, new], []))
    return new


def _app(page: str, run_id: str | None):
    import streamlit as st
    from streamlit.testing.v1 import AppTest

    st.cache_data.clear()
    st.cache_resource.clear()
    at = AppTest.from_file(APP, default_timeout=60)
    at.session_state["forced_recorded"] = True
    if run_id is not None:
        at.session_state["cb_run"] = run_id
    at.run()
    if page != "views/market.py":
        at.switch_page(page).run()
    return at


def _header(at) -> str:
    return next(m.value for m in at.markdown if '<div class="cc-top">' in m.value)


@pytest.mark.parametrize("page", ["views/market.py", "views/analytics.py", "views/trace.py"])
def test_run_pages_show_the_selected_run(page, tmp_path, monkeypatch):
    new = _two_runs(tmp_path, monkeypatch)
    at = _app(page, new.run_id)
    assert not at.exception
    header = _header(at)
    assert f"· {NEW}" in header and ORIGINAL not in header
    assert "2026-11-23 18:45–18:57 UTC" in header  # la ventana sale de los datos de la corrida
    text = " ".join(m.value for m in at.markdown)
    if page == "views/trace.py":
        # Sin TRACE.md propio, la traza verificada falta: no se muestra la de la otra corrida.
        assert "no tiene traza verificada" in text
    else:
        assert f"runs/{NEW}/results/" in text  # las fuentes citan la corrida, no results/
        assert "no disponible" not in text
    selector = at.selectbox(key="_cb_run_select")
    assert selector.value == NEW and selector.options == [
        "Captura de 12 min · 23 nov 2026",
        f"Corrida {NEW}",
    ]


def test_resilience_stays_on_the_historic_experiment(tmp_path, monkeypatch):
    new = _two_runs(tmp_path, monkeypatch)
    at = _app("views/resilience.py", new.run_id)
    assert not at.exception
    header = _header(at)
    assert "Evidencia del experimento histórico" in header and ORIGINAL in header
    assert NEW not in " ".join(m.value for m in at.markdown)
    assert not at.get("selectbox")  # Resiliencia no ofrece selector: su evidencia es fija


def test_switching_runs_in_the_selector_updates_the_page(tmp_path, monkeypatch):
    _two_runs(tmp_path, monkeypatch)
    at = _app("views/market.py", None)
    assert not at.exception and f"· {ORIGINAL}" in _header(at)  # por omisión, la original
    at.selectbox(key="_cb_run_select").set_value(NEW).run()
    assert not at.exception
    assert f"· {NEW}" in _header(at) and at.session_state["cb_run"] == NEW


# --- Correcciones de la revisión (reproceso, diario roto, validación cruzada) -------------------


def test_required_results_are_the_same_in_the_builder_and_the_dashboard():
    assert runs.REQUIRED_RESULTS == build_manifest.REQUIRED_RESULTS


def test_manifest_that_omits_a_result_the_dashboard_reads_is_rejected(tmp_path):
    """Un manifiesto hecho por otra herramienta que no lista un CSV que se lee no es «ready»."""
    out = _fake_run(tmp_path)
    assert _manifest(tmp_path) == 0
    _edit_json(
        out / "manifest.json",
        lambda d: d["artifacts"].pop(f"runs/{NEW}/results/q1_volatility.csv"),
    )
    bundles, skipped = _discover(tmp_path)
    assert bundles == []
    assert f"runs/{NEW}/results/q1_volatility.csv no está entre los artifacts" in skipped[0]


@pytest.mark.parametrize(
    ("file", "field"),
    [("results/etl_summary.json", "ingest_run_id"), ("collect_report.json", "run_id")],
)
def test_builder_treats_a_missing_run_id_as_a_mismatch(tmp_path, file, field):
    """Antes, sin el campo, el script escribía «ready» y el tablero rechazaba el manifiesto."""
    out = _fake_run(tmp_path)
    _edit_json(out / file, lambda d: d.pop(field))
    assert _manifest(tmp_path) == 1
    manifest = json.loads((out / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["status"] == "failed"
    assert f"[{field}] = None, no {NEW} (corridas mezcladas)" in manifest["status_detail"]
    assert _discover(tmp_path)[0] == []


def test_processing_marker_withdraws_a_ready_run_until_the_final_manifest(tmp_path):
    """Lo que hace `process_run.sh` al reprocesar: «processing» antes de reescribir nada."""
    out = _fake_run(tmp_path)
    assert _manifest(tmp_path) == 0 and len(_discover(tmp_path)[0]) == 1
    assert _manifest(tmp_path, NEW, "--processing", "reprocesando (prueba)") == 0
    manifest = json.loads((out / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["status"] == "processing" and "artifacts" not in manifest
    assert not list(out.glob(".*tmp"))
    # Ya retirada: lo que Spark reescriba ahora no se lee como si fuera de la corrida lista.
    (out / "results" / "q1_volatility.csv").write_text("", encoding="utf-8")
    bundles, skipped = _discover(tmp_path)
    assert bundles == [] and skipped == [
        f"{NEW}: status 'processing' (no está lista): reprocesando (prueba)"
    ]
    shutil.copy(ROOT / "results" / "q1_volatility.csv", out / "results" / "q1_volatility.csv")
    assert _manifest(tmp_path) == 0 and len(_discover(tmp_path)[0]) == 1
    with pytest.raises(SystemExit):
        _manifest(tmp_path, "no-es-un-run-id", "--processing", "x")


def test_process_run_marks_the_run_processing_before_touching_hashed_files():
    """El orden del script (no se puede ejecutar aquí: usa Docker y Cassandra)."""
    text = (ROOT / "scripts" / "process_run.sh").read_text(encoding="utf-8")
    marker = text.index('build_manifest.py "$RUN" --processing')
    assert marker < text.index("uv run cb reconcile")
    assert marker < text.index("spark spark_jobs/etl.py")
    assert marker > text.index("pgrep -af")  # después de comprobar que no hay colector vivo


def _torn(record: str, keep: int) -> str:
    """Los primeros `keep` caracteres de un registro: un colector que murió a media línea."""
    return record.rstrip("\n")[:keep]


@pytest.mark.parametrize(
    "prefix_end",
    [
        '\\"trade_id\\":10',  # el caso de la revisión: el prefijo trae su propio trade_id
        '\\"time\\"',  # roto antes de trade_id: quedaría la clave fantasma (BTC-USD, 99)
        '\\"sequence\\"',  # roto antes de product_id: las regex tomarían el del registro pegado
        '"connection"',  # roto antes de raw
        '"rece',  # menos que la clave received_at
    ],
)
@pytest.mark.parametrize("joiner", ["", "\n"], ids=["pegada", "con-salto"])
def test_journal_index_ignores_a_torn_line_like_the_previous_builder(tmp_path, prefix_end, joiner):
    victim = _TICK.format(seq=1, product="BTC-USD", trade=10)
    glued = _TICK.format(seq=2, product="BTC-USD", trade=99).replace(
        'connection":1', 'connection":2'
    )
    later = _TICK.format(seq=3, product="BTC-USD", trade=10).replace(
        'connection":1', 'connection":3'
    )
    keep = victim.index(prefix_end) + len(prefix_end)
    # Pegada: el prefijo roto y un registro completo en la misma línea física. Con salto: el
    # prefijo roto queda solo en su línea (la línea 2 es entonces el registro completo de 99).
    torn = _torn(victim, keep) + (joiner + glued if joiner else glued)
    (tmp_path / "a.ndjson").write_text(torn + later, encoding="utf-8")
    old, new = _naive_index(tmp_path), data.build_journal_index(tmp_path)
    expected = {("BTC-USD", 10)} | ({("BTC-USD", 99)} if joiner else set())
    assert set(old) == set(new) == expected  # la línea rota se descarta entera
    assert all(old[k] == new[k] for k in old)
    assert new[("BTC-USD", 10)].connection == 3
    assert new[("BTC-USD", 10)].line == (3 if joiner else 2)
    if not joiner:
        assert ("BTC-USD", 99) not in new and new.get(("BTC-USD", 99)) is None
    for key in new:  # ninguna clave fantasma: toda clave del índice se puede leer
        assert new[key].raw


def test_pinned_run_holds_for_the_whole_render():
    """Una ejecución resuelve la corrida una vez; si el descubrimiento cambia a media página, las
    lecturas siguientes siguen en la misma corrida y el fragmento detecta que quedó vieja."""
    a = runs.DEFAULT_BUNDLE
    b = runs.RunBundle(
        run_id=NEW, label="nueva", results=ROOT / "runs" / NEW / "results", trace_md=None,
        capture_report=ROOT / "x.json", reconcile=ROOT / "y.json", journal=ROOT, lake=ROOT,
        extra=None, window_start=None, window_end=None, digest="abc",
    )  # fmt: skip
    choices = {"now": ([a, b], [])}
    store = {"cb_run": NEW}
    original = runtime.run_choices
    runtime.run_choices = lambda: choices["now"]
    try:
        assert runtime.pin_bundle(store) is b and runtime.bundle(store) is b
        choices["now"] = ([a], [f"{NEW}: status 'processing' (no está lista): Spark"])
        assert runtime.bundle(store) is b  # misma ejecución: no se mezcla con la otra corrida
        assert not runtime.pin_is_current(store)
        store["tr_tid"], store["tr_last"] = 7, ("BTC-USD", 7)
        assert runtime.pin_bundle(store) is a  # la siguiente ejecución completa
        assert store["cb_run"] == a.run_id and "tr_tid" not in store and "tr_last" not in store
        assert store[runtime.DROPPED_KEY] == (
            NEW, "status 'processing' (no está lista): Spark", a.run_id,
        )  # fmt: skip
        assert runtime.pin_is_current(store)
        runtime.select_run(NEW, store)  # el selector suelta la corrida fijada
        assert runtime.PIN_KEY not in store
    finally:
        runtime.run_choices = original


def test_a_selected_run_that_becomes_invalid_falls_back_visibly(tmp_path, monkeypatch):
    new = _two_runs(tmp_path, monkeypatch)
    original = runs.discover()[0][0]
    at = _app("views/market.py", new.run_id)
    assert not at.exception and f"· {NEW}" in _header(at)
    at.session_state["tr_tid"], at.session_state["tr_last"] = 5, ("BTC-USD", 5)
    # process_run.sh la marcó «processing» para reprocesarla.
    monkeypatch.setattr(
        runs,
        "discover",
        lambda root=None: ([original], [f"{NEW}: status 'processing' (no está lista): Spark"]),
    )
    runtime._discover.clear()
    at.run()
    assert not at.exception
    assert f"· {ORIGINAL}" in _header(at) and at.session_state["cb_run"] == ORIGINAL
    assert "tr_tid" not in at.session_state and "tr_last" not in at.session_state
    text = " ".join(m.value for m in at.markdown)
    assert f"La corrida <code>{NEW}</code> ya no está disponible" in text
    assert "status &#x27;processing&#x27;" in text or "status 'processing'" in text
    runtime._discover.clear()
