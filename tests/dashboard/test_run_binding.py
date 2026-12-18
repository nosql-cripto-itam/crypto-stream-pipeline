"""Cada archivo que el tablero lee de una corrida debe ser de ESA corrida, no solo tener hash.

Copias de los bundles reales en `tmp_path` (los de `runs/` no se tocan), dañadas como lo haría un
reproceso a mano: resultados de Q de otra corrida, la reconciliación de otro diario, extras sin
hash. `build_manifest.py` debe marcarlas «failed» y `runs.discover` debe omitirlas aunque alguien
edite el manifiesto a «ready» y rehaga los hashes.
"""

from __future__ import annotations

import fnmatch
import hashlib
import importlib.util
import json
import shutil
from pathlib import Path

import pytest

pytest.importorskip("pandas")
pytest.importorskip("streamlit")

from dashboard import data, runs

ROOT = Path(__file__).resolve().parents[2]
ONE_HOUR = "collect-20261217T170221Z"
SHORT = "collect-20261217T192618Z"
Q_FILES = ("analytics_meta.json", "bars_10s.csv", "q1_volatility.csv", "q2_correlation.csv",
           "q2_pair_n.csv", "q3_abrupt_by_product.csv", "q3_abrupt_moves.csv",
           "q3_zscore_series.csv", "q4_spread_vs_vol.csv", "q5_crossovers.csv",
           "q5_ma_series.csv")  # fmt: skip


def _module():
    spec = importlib.util.spec_from_file_location("bm", ROOT / "scripts" / "build_manifest.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


build_manifest = _module()


def _copy(root: Path, run_id: str) -> Path:
    out = root / "runs" / run_id
    shutil.copytree(ROOT / "runs" / run_id, out)
    return out


def _rebuild(root: Path, run_id: str, *args: str) -> tuple[int, dict]:
    code = build_manifest.main([run_id, "--root", str(root), *args])
    return code, json.loads((root / "runs" / run_id / "manifest.json").read_text("utf-8"))


def _force_ready(root: Path, run_id: str, drop=lambda rel: False) -> None:
    """Lo que haría alguien a mano: status «ready» y hashes rehechos sobre los archivos dañados."""
    path = root / "runs" / run_id / "manifest.json"
    doc = json.loads(path.read_text(encoding="utf-8"))
    doc["status"] = "ready"
    doc["artifacts"] = {
        rel: hashlib.sha256((root / rel).read_bytes()).hexdigest()
        for rel in doc["artifacts"]
        if not drop(rel)
    }
    path.write_text(json.dumps(doc), encoding="utf-8")


def _skipped(root: Path, run_id: str) -> str:
    bundles, skipped = runs.discover(root)
    assert run_id not in [b.run_id for b in bundles]
    (reason,) = [s for s in skipped if s.startswith(f"{run_id}: ")]
    return reason


def test_real_bundles_still_pass_every_check():
    bundles, skipped = runs.discover()
    known = {"collect-20261123T184518Z", ONE_HOUR, SHORT}
    assert known <= {b.run_id for b in bundles}
    assert not [s for s in skipped if s.split(":")[0] in known]


def test_results_of_another_run_are_rejected(tmp_path):
    out = _copy(tmp_path, ONE_HOUR)
    for name in Q_FILES:  # los del 23 nov, con el etl_summary del 17 dic intacto
        shutil.copy(ROOT / "results" / name, out / "results" / name)
    code, manifest = _rebuild(tmp_path, ONE_HOUR)
    assert code == 1 and manifest["status"] == "failed"
    assert "analytics_meta.json[lake] = 'data/lake'" in manifest["status_detail"]
    _force_ready(tmp_path, ONE_HOUR)
    assert "salió del lago 'data/lake'" in _skipped(tmp_path, ONE_HOUR)


def test_meta_relabelled_to_the_right_lake_is_still_caught_by_its_window(tmp_path):
    out = _copy(tmp_path, ONE_HOUR)
    for name in Q_FILES:
        shutil.copy(ROOT / "results" / name, out / "results" / name)
    meta = out / "results" / "analytics_meta.json"
    doc = json.loads(meta.read_text(encoding="utf-8"))
    doc["lake"] = f"data/runs/{ONE_HOUR}/lake"
    meta.write_text(json.dumps(doc), encoding="utf-8")
    code, manifest = _rebuild(tmp_path, ONE_HOUR)
    assert code == 1 and "caen fuera de la ventana del ETL" in manifest["status_detail"]
    _force_ready(tmp_path, ONE_HOUR)
    assert "caen fuera de la ventana del ETL" in _skipped(tmp_path, ONE_HOUR)


def test_bars_of_another_run_are_rejected(tmp_path):
    out = _copy(tmp_path, SHORT)
    shutil.copy(ROOT / "runs" / ONE_HOUR / "results" / "bars_10s.csv", out / "results")
    code, manifest = _rebuild(tmp_path, SHORT)
    assert code == 1 and "bars_10s.csv no cubre" in manifest["status_detail"]
    _force_ready(tmp_path, SHORT)
    assert "bars_10s.csv no cubre" in _skipped(tmp_path, SHORT)


def test_reconcile_of_another_journal_is_rejected(tmp_path):
    out = _copy(tmp_path, SHORT)
    shutil.copy(ROOT / "runs" / ONE_HOUR / "reconcile.json", out / "reconcile.json")
    code, manifest = _rebuild(tmp_path, SHORT)
    assert code == 1
    assert f"reconcile es del diario data/journal/{ONE_HOUR}" in manifest["status_detail"]
    _force_ready(tmp_path, SHORT)
    assert "reconcile es del diario" in _skipped(tmp_path, SHORT)


@pytest.mark.parametrize(("journal", "found"), [(4000, 4000), (4208, 4207)])
def test_reconcile_counts_must_cover_bronze(journal, found, tmp_path):
    """Bronze con más filas que las encontradas, o diario ≠ Cassandra: no es esta reconciliación."""
    out = _copy(tmp_path, SHORT)
    path = out / "reconcile.json"
    doc = json.loads(path.read_text(encoding="utf-8"))
    doc.update(journal_unique_valid_tickers=journal, found_in_cassandra=found)
    path.write_text(json.dumps(doc), encoding="utf-8")
    code, manifest = _rebuild(tmp_path, SHORT)
    assert code == 1 and "bronze tiene 4208" in manifest["status_detail"]
    _force_ready(tmp_path, SHORT)
    assert "bronze tiene 4208" in _skipped(tmp_path, SHORT)


def test_bronze_below_found_is_accepted(tmp_path):
    """Una fila de esta corrida reescrita después por otra (mismo ticker reenviado al suscribirse)
    deja bronze uno por debajo de lo que la reconciliación encontró por clave: sigue siendo válida."""
    out = _copy(tmp_path, SHORT)
    etl = out / "results" / "etl_summary.json"
    doc = json.loads(etl.read_text(encoding="utf-8"))
    doc["counts"]["bronze"] -= 1
    etl.write_text(json.dumps(doc), encoding="utf-8")
    code, manifest = _rebuild(tmp_path, SHORT)
    assert code == 0 and manifest["status"] == "ready", manifest["status_detail"]
    assert SHORT in [b.run_id for b in runs.discover(tmp_path)[0]]


def test_extras_missing_from_artifacts_are_rejected(tmp_path):
    out = _copy(tmp_path, SHORT)
    with (out / "results" / "x6_drawdown.csv").open("a", encoding="utf-8") as fh:
        fh.write("BTC-USD,1,,,,,-55.0\n")  # sin hash, el tablero lo leería tal cual
    _force_ready(tmp_path, SHORT, drop=lambda rel: Path(rel).name.startswith("x6_"))
    assert f"runs/{SHORT}/results/x6_drawdown.csv no está entre los artifacts" in _skipped(
        tmp_path, SHORT
    )


def test_extras_of_another_run_are_rejected(tmp_path):
    out = _copy(tmp_path, SHORT)
    meta = out / "results" / "analytics_extra_meta.json"
    doc = json.loads(meta.read_text(encoding="utf-8"))
    doc["ingest_run_id"] = ONE_HOUR
    meta.write_text(json.dumps(doc), encoding="utf-8")
    code, manifest = _rebuild(tmp_path, SHORT)
    assert code == 1 and f"[ingest_run_id] = '{ONE_HOUR}'" in manifest["status_detail"]
    _force_ready(tmp_path, SHORT)
    assert f"analizó '{ONE_HOUR}'" in _skipped(tmp_path, SHORT)


def test_extras_without_their_meta_are_failed(tmp_path):
    out = _copy(tmp_path, SHORT)
    (out / "results" / "analytics_extra_meta.json").unlink()
    code, manifest = _rebuild(tmp_path, SHORT)
    assert code == 1 and "analytics_extra_meta.json" in manifest["status_detail"]


def test_extra_glob_of_the_builder_covers_what_the_dashboard_reads():
    names = [*data.EXTRA_CSV_CONTRACT, runs.EXTRA_META]
    for name in names:
        assert any(fnmatch.fnmatch(name, pattern) for pattern in build_manifest.EXTRA_GLOB), name
    assert build_manifest.EXTRA_META == runs.EXTRA_META
