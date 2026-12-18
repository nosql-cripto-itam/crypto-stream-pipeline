"""La revisión previa: detecta evidencia rota, no toca la red sin --vivo y nunca escribe."""

from __future__ import annotations

import json
import re
import shutil
import socket
from pathlib import Path

import pandas as pd
import pytest

pytest.importorskip("pandas")
pytest.importorskip("streamlit")

from dashboard import data, preflight

ROOT = Path(__file__).resolve().parents[2]


def _run(**kw) -> tuple[int, str]:
    lines: list[str] = []
    code = preflight.run(
        port=kw.pop("port", 0), check_live=kw.pop("check_live", False), out=lines.append
    )
    return code, "\n".join(lines)


def test_recorded_mode_is_ready_with_the_versioned_evidence(monkeypatch):
    def no_network(*args, **kwargs):
        raise AssertionError("sin --vivo no se abre ninguna conexión")

    monkeypatch.setattr(socket, "create_connection", no_network)
    code, text = _run()
    assert code == 0 and "FALLA" not in text
    assert "960 pendientes → 0 tras replay" in text and "16 266 tickers" in text
    # En un clon sin data/ el diario y el lago locales son avisos, no fallas.
    assert re.search(r"el modo grabado está listo(, con \d+ aviso\(s\))?$", text)


@pytest.mark.parametrize("target", ["missing", "corrupt", "empty"])
def test_broken_evidence_fails_the_check_and_names_the_source(monkeypatch, tmp_path, target):
    report = tmp_path / "collect.json"
    if target == "corrupt":
        report.write_text("{no es json", encoding="utf-8")
    elif target == "empty":
        report.write_text("", encoding="utf-8")
    monkeypatch.setattr(data, "CAPTURE_REPORT", report)
    code, text = _run()
    assert code == 1
    assert re.search(r"FALLA captura \(colector \+ ETL\) \((falta|inválida)\): .+", text)
    assert "el modo grabado NO está listo" in text


def test_busy_port_is_only_a_warning():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        s.listen()
        code, text = _run(port=s.getsockname()[1])
    assert code == 0 and "ocupado" in text


def test_preflight_source_never_writes():
    source = Path(preflight.__file__).read_text(encoding="utf-8")
    for pattern in (
        r"\bINSERT\b",
        r"\bUPDATE\b",
        r"\bDELETE\b",
        r"write_text",
        r"open\([^)]*['\"]w",
    ):
        assert not re.search(pattern, source), pattern


# --- Contratos de las fuentes (F11): existir y parsear no basta ---------------------------------


def _copy(tmp_path: Path, name: str) -> Path:
    target = tmp_path / name
    shutil.copytree(ROOT / name, target, ignore=shutil.ignore_patterns("*/"))
    return target


def _use_results(monkeypatch, tmp_path) -> Path:
    results = _copy(tmp_path, "results")
    monkeypatch.setattr(data, "RESULTS", results)
    return results


def _use_evidence(monkeypatch, tmp_path) -> Path:
    evidence = _copy(tmp_path, "evidence")
    monkeypatch.setattr(data, "EVIDENCE", evidence)
    monkeypatch.setattr(data, "CAPTURE_REPORT", evidence / data.CAPTURE_REPORT.name)
    return evidence


def test_q1_without_its_columns_fails(monkeypatch, tmp_path):
    """Repro de Codex: un CSV válido sin las columnas que la vista lee pasaba la revisión."""
    results = _use_results(monkeypatch, tmp_path)
    (results / "q1_volatility.csv").write_text("product_id,otra\nBTC-USD,1\n", encoding="utf-8")
    code, text = _run()
    assert code == 1
    assert re.search(
        r"FALLA análisis Q1–Q5 \(inválida\): \S*results/q1_volatility.csv: faltan columnas "
        r"n_returns, std_10s",
        text,
    )
    assert text.endswith("NO está listo (1 fuente(s) obligatoria(s) con FALLA)")


def test_empty_second_fault_log_fails(monkeypatch, tmp_path):
    """Repro de Codex: un registro vacío del experimento 2 pasaba la revisión."""
    evidence = _use_evidence(monkeypatch, tmp_path)
    (evidence / "cassandra_two_nodes_down.txt").write_text("", encoding="utf-8")
    code, text = _run()
    assert code == 1
    assert re.search(
        r"FALLA experimentos de falla \(inválida\): \S*evidence/cassandra_two_nodes_down.txt: "
        r"sin pasos reconocibles",
        text,
    )
    assert "AVISO experimento 2 vs reconciliación" in text  # no se pudo comparar: solo avisa
    assert text.endswith("NO está listo (1 fuente(s) obligatoria(s) con FALLA)")
    # La reconciliación tiene su propia evidencia y sigue OK (F10).
    assert "OK    reconciliación diario vs Cassandra: 960 pendientes → 0 tras replay" in text


def test_fault_log_without_the_stop_step_fails(monkeypatch, tmp_path):
    evidence = _use_evidence(monkeypatch, tmp_path)
    log = evidence / "cassandra_node_down.txt"
    kept = [
        line for line in log.read_text(encoding="utf-8").splitlines() if "docker stop" not in line
    ]
    log.write_text("\n".join(kept) + "\n", encoding="utf-8")
    code, text = _run()
    assert code == 1 and "sin paso «docker stop» con marca de tiempo" in text


def test_missing_mandatory_file_is_reported_as_missing(monkeypatch, tmp_path):
    results = _use_results(monkeypatch, tmp_path)
    (results / "q4_spread_vs_vol.csv").unlink()
    code, text = _run()
    assert code == 1
    assert re.search(
        r"FALLA análisis Q1–Q5 \(falta\): No se encontró \S*results/q4_spread_vs_vol", text
    )


def test_zero_hits_over_the_threshold_is_a_valid_result(monkeypatch, tmp_path):
    """Los datos versionados: 0 de 217 sobre el umbral es un resultado, no falta de datos."""
    _use_results(monkeypatch, tmp_path)
    code, text = _run()
    assert code == 0
    assert "Q3: 0 de 217 evaluados superan |z| > 3 (resultado válido, no falta de datos)" in text


def test_empty_q3_moves_are_valid_only_without_evaluated_returns(monkeypatch, tmp_path):
    """Spark escribe los |z| más altos siempre que evaluó algo: vacío con 217 evaluados es roto;
    vacío con 0 evaluados es legítimo."""
    results = _use_results(monkeypatch, tmp_path)
    moves = results / "q3_abrupt_moves.csv"
    moves.write_text(moves.read_text(encoding="utf-8").splitlines()[0] + "\n", encoding="utf-8")
    code, text = _run()
    assert code == 1 and "q3_abrupt_moves.csv sin filas aunque Q3 evaluó 217" in text
    by = pd.read_csv(results / "q3_abrupt_by_product.csv")
    by["n_scored"], by["n_abs_z_gt_3"] = 0, 0
    by.to_csv(results / "q3_abrupt_by_product.csv", index=False)
    code, text = _run()
    assert code == 0 and "Q3: 0 de 0 evaluados" in text


@pytest.mark.parametrize(
    ("name", "mutate", "expected"),
    [
        ("q1_volatility.csv", lambda f: f.drop(columns="annualized_illustrative"),
         "faltan columnas"),
        ("q5_crossovers.csv", lambda f: f.drop(columns=["sma_up", "sma_down"]), "faltan columnas"),
        ("q5_crossovers.csv", lambda f: f[f["product_id"] != "DOGE-USD"], "sin ['DOGE-USD']"),
        ("bars_10s.csv", lambda f: f.drop(columns="first_trade_id"), "faltan columnas"),
        ("q3_abrupt_by_product.csv", lambda f: f.assign(n_scored=f["n_scored"] + 30),
         "Q3 y Q1 no cuadran"),
    ],
    ids=["q1-anualizada", "q5-columnas", "q5-sin-DOGE", "barras-columna", "q3-mayor-que-q1"],
)  # fmt: skip
def test_contract_covers_what_the_views_read(monkeypatch, tmp_path, name, mutate, expected):
    """Revisión: cada uno de estos daños rompía un panel y la revisión previa daba OK."""
    results = _use_results(monkeypatch, tmp_path)
    frame = pd.read_csv(results / name)
    mutate(frame).to_csv(results / name, index=False)
    code, text = _run()
    assert code == 1 and expected in text and "(inválida)" in text


def test_capture_from_another_run_is_reported_as_invalid_not_missing(monkeypatch, tmp_path):
    evidence = _use_evidence(monkeypatch, tmp_path)
    report = json.loads(data.CAPTURE_REPORT.read_text(encoding="utf-8"))
    report["run_id"] = "collect-otra"
    data.CAPTURE_REPORT.write_text(json.dumps(report), encoding="utf-8")
    assert evidence.exists()
    code, text = _run()
    assert code == 1 and "FALLA captura (colector + ETL) (inválida)" in text


def test_required_rows_cannot_be_empty(monkeypatch, tmp_path):
    results = _use_results(monkeypatch, tmp_path)
    by = results / "q3_abrupt_by_product.csv"
    by.write_text(by.read_text(encoding="utf-8").splitlines()[0] + "\n", encoding="utf-8")
    code, text = _run()
    assert code == 1 and "results/q3_abrupt_by_product.csv: sin filas" in text


def test_optional_local_sources_only_warn(monkeypatch, tmp_path):
    evidence = _use_evidence(monkeypatch, tmp_path)
    rec = json.loads((evidence / "reconcile_capture.json").read_text(encoding="utf-8"))
    rec["journal_dir"] = "data/no-existe"
    (evidence / "reconcile_capture.json").write_text(json.dumps(rec), encoding="utf-8")
    monkeypatch.setattr(data, "LAKE", tmp_path / "sin-lago")
    code, text = _run()
    assert code == 0
    assert "AVISO diario local (opcional): data/no-existe no existe" in text
    assert "AVISO lago local (opcional):" in text
    assert re.search(r"el modo grabado está listo, con [2-9] aviso\(s\)$", text)


def test_unequal_experiment_and_reconciliation_is_a_warning(monkeypatch, tmp_path):
    evidence = _use_evidence(monkeypatch, tmp_path)
    path = evidence / "reconcile_capture_before_replay.json"
    rec = json.loads(path.read_text(encoding="utf-8"))
    product = next(iter(rec["by_product"]))
    rec["by_product"][product]["cassandra"] -= 1
    path.write_text(json.dumps(rec), encoding="utf-8")
    code, text = _run()
    assert code == 0
    assert "AVISO experimento 2 vs reconciliación: el experimento 2 terminó con 960" in text


# --- R07: los metadatos anidados que leen las vistas -------------------------------------------


def _edit_json(path: Path, change) -> None:
    doc = json.loads(path.read_text(encoding="utf-8"))
    change(doc)
    path.write_text(json.dumps(doc), encoding="utf-8")


@pytest.mark.parametrize(
    ("name", "change", "expected"),
    [
        ("analytics_meta.json", lambda d: d["q5"].pop("fast"), "falta q5.fast"),
        ("etl_summary.json", lambda d: d["counts"].pop("gold_bars"), "falta counts.gold_bars"),
        ("analytics_meta.json", lambda d: d["q3"].update(threshold="3"), "q3.threshold = '3'"),
        ("etl_summary.json", lambda d: d["counts"].update(gold_bars=True), "no es entero"),
        ("etl_summary.json", lambda d: d.update(counts=[]), "falta counts.bronze"),
        (
            "etl_summary.json",
            lambda d: d["counts"]["silver_by_product"].pop("DOGE-USD"),
            "counts.silver_by_product sin ['DOGE-USD']",
        ),
        (
            "etl_summary.json",
            lambda d: d["counts"]["silver_by_product"].update({"BTC-USD": "n/a"}),
            "counts.silver_by_product['BTC-USD'] = 'n/a' no es entero",
        ),
        (
            "etl_summary.json",
            lambda d: d["rows_by_ingest_run_in_source"].update(otra=None),
            "rows_by_ingest_run_in_source['otra'] = None no es entero",
        ),
    ],
    ids=[
        "q5-fast",
        "gold-bars",
        "umbral-texto",
        "gold-bars-bool",
        "counts-lista",
        "sin-doge",
        "conteo-texto",
        "corrida-nula",
    ],
)
def test_missing_or_invalid_nested_metadata_fails_preflight(
    monkeypatch, tmp_path, name, change, expected
):
    """Repro de Codex: sin `q5.fast` o sin `counts.gold_bars` la revisión daba OK y el panel caía."""
    results = _use_results(monkeypatch, tmp_path)
    _edit_json(results / name, change)
    code, text = _run()
    assert code == 1 and expected in text and "(inválida)" in text
    assert "el modo grabado NO está listo" in text  # `counts` en lista rompe también la captura


def test_every_contract_path_is_present_in_the_versioned_results():
    for name in data.JSON_CONTRACT:
        data.load_checked_json(name)  # no lanza
