"""Revisión previa por corrida (conclusiones de Spark y extras x1 a x6) y corridas cortas o parciales.

Solo lee `runs/` (o copias en `tmp_path`): no toca la red ni escribe en el repositorio.
"""

from __future__ import annotations

import shutil
import socket
from pathlib import Path

import pandas as pd
import pytest

pytest.importorskip("streamlit")

from dashboard import claims, data, preflight, runs

ROOT = Path(__file__).resolve().parents[2]
ONE_HOUR = "collect-20261217T170221Z"
SHORT = "collect-20261217T192618Z"


def _bundles() -> list[runs.RunBundle]:
    return runs.discover()[0]


def _bundle(run_id: str) -> runs.RunBundle:
    found = [b for b in _bundles() if b.run_id == run_id]
    if not found:
        pytest.skip(f"{run_id} no está entre las corridas válidas")
    return found[0]


def _run() -> tuple[int, str]:
    lines: list[str] = []
    code = preflight.run(port=0, check_live=False, out=lines.append)
    return code, "\n".join(lines)


# --- Revisión previa ---------------------------------------------------------------------------


def test_every_valid_run_gets_spark_claims_and_extras_lines(monkeypatch):
    monkeypatch.setattr(
        socket, "create_connection", lambda *a, **k: pytest.fail("sin --vivo no hay red")
    )
    code, text = _run()
    assert code == 0 and "FALLA" not in text
    for bundle in _bundles():
        assert f"OK    conclusiones de Spark · {bundle.run_id}: " in text
        assert f"OK    análisis adicionales x1–x6 · {bundle.run_id}: " in text
        assert "x4 a 10 s = Q2 en 10 pares" in text
    # La corrida de 2 min no tiene traza: aviso, no falla.
    assert f"AVISO traza verificada · {SHORT}: " in text


@pytest.mark.parametrize("run_id", [b.run_id for b in runs.discover()[0]])
def test_spark_claims_build_every_sentence_for_each_run(run_id):
    built, failures = preflight.spark_claims(_bundle(run_id))
    assert failures == []
    # 2 de la página + Q2 + 3 frecuencias + 10 pares + vol + huecos + actividad + rendimiento +
    # liquidez + abruptos + 5 activos + 5 activos por SMA y EMA
    assert built == 2 + 1 + 3 + 10 + 1 + 1 + 1 + 1 + 1 + 1 + 5 + 10


def test_short_run_claims_say_insufficient_instead_of_inventing():
    bundle = _bundle(SHORT)
    by = data.load_csv("q3_abrupt_by_product.csv", bundle)
    q1 = data.load_csv("q1_volatility.csv", bundle)
    meta = data.load_checked_json("analytics_meta.json", bundle)
    assert by.empty  # Spark no evaluó ningún retorno en 2 min
    assert claims.abrupt_answer(by, meta["q3"], q1).startswith("Insuficiente en esta ventana")
    corr = data.load_csv("q2_correlation.csv", bundle).set_index("product_id")
    pair_n = data.load_csv("q2_pair_n.csv", bundle).set_index("product_id")
    assert claims.corr_answer(corr, pair_n).startswith("Datos insuficientes")
    k = claims.abrupt_asset_counts(by, q1, "BTC-USD")
    assert k["scored"] == 0 and k["max_abs_z"] is None
    assert k["unscored"] == int(q1.set_index("product_id").loc["BTC-USD", "n_returns"])


def _copy_extra(tmp_path: Path, run_id: str) -> runs.RunBundle:
    """La corrida con sus resultados copiados a `tmp_path` (resultados y extras en la copia)."""
    import dataclasses

    bundle = _bundle(run_id)
    results = tmp_path / "results"
    shutil.copytree(bundle.results, results)
    extra = results if bundle.extra == bundle.results else tmp_path / "extra"
    if extra != results:
        shutil.copytree(bundle.extra, extra)
    return dataclasses.replace(bundle, results=results, extra=extra)


def test_x4_that_does_not_reproduce_q2_is_a_notice(tmp_path):
    bundle = _copy_extra(tmp_path, ONE_HOUR)
    path = bundle.extra / "x4_corr_by_freq.csv"
    x4 = pd.read_csv(path)
    first = x4.index[x4["freq_s"] == 10][0]
    x4.loc[first, "corr"] += 1e-6  # por encima de la tolerancia de 1e-9
    x4.to_csv(path, index=False)
    with pytest.raises(preflight.Notice, match=r"x4 a 10 s no reproduce Q2 en 1 par\(es\)"):
        preflight.extras_check(bundle)


def test_x4_null_on_one_side_only_is_a_difference(tmp_path):
    bundle = _copy_extra(tmp_path, ONE_HOUR)
    path = bundle.extra / "x4_corr_by_freq.csv"
    x4 = pd.read_csv(path)
    x4.loc[x4.index[x4["freq_s"] == 10][0], "corr"] = float("nan")
    x4.to_csv(path, index=False)
    with pytest.raises(preflight.Notice, match="no reproduce Q2"):
        preflight.extras_check(bundle)


@pytest.mark.parametrize("name", [*data.EXTRA_CSV_CONTRACT, "analytics_extra_meta.json"])
def test_missing_extra_file_is_reported(tmp_path, name):
    bundle = _copy_extra(tmp_path, ONE_HOUR)
    (bundle.extra / name).unlink()
    with pytest.raises(data.SourceMissing, match=name):
        preflight.extras_check(bundle)
    # Y la línea de conclusiones dice qué frases no se pudieron armar, sin ocultar las demás.
    if name != "analytics_extra_meta.json":
        built, failures = preflight.spark_claims(bundle)
        assert built > 0 and any(name in f for f in failures)


def test_extra_column_contract_is_checked(tmp_path):
    bundle = _copy_extra(tmp_path, ONE_HOUR)
    path = bundle.extra / "x5_activity_vs_vol.csv"
    pd.read_csv(path).drop(columns=["corr_ticks_absret"]).to_csv(path, index=False)
    with pytest.raises(data.InvalidSource, match="faltan columnas corr_ticks_absret"):
        preflight.extras_check(bundle)


def test_extra_meta_from_another_run_is_invalid(tmp_path):
    import json

    bundle = _copy_extra(tmp_path, ONE_HOUR)
    path = bundle.extra / "analytics_extra_meta.json"
    meta = json.loads(path.read_text(encoding="utf-8"))
    meta["ingest_run_id"] = "collect-20000101T000000Z"
    path.write_text(json.dumps(meta), encoding="utf-8")
    with pytest.raises(data.InvalidSource, match="no de collect-20261217T170221Z"):
        preflight.extras_check(bundle)


def test_broken_q3_in_a_run_does_not_hide_the_other_claims(tmp_path):
    bundle = _copy_extra(tmp_path, ONE_HOUR)
    by = bundle.results / "q3_abrupt_by_product.csv"
    by.write_text(by.read_text(encoding="utf-8").splitlines()[0] + "\n", encoding="utf-8")
    built, failures = preflight.spark_claims(bundle)
    assert failures and all("q3_abrupt_by_product.csv" in f for f in failures)
    assert built >= 25  # Q1, Q2, Q4, Q5 y x1 a x6 se siguen armando


def test_preselected_run_is_checked_only_when_set(monkeypatch):
    from dashboard import runtime

    monkeypatch.delenv(runtime.RUN_ENV, raising=False)
    assert preflight.preselect_check(_bundles()) == []
    monkeypatch.setenv(runtime.RUN_ENV, ONE_HOUR)
    ((name, check, mandatory),) = preflight.preselect_check(_bundles())
    assert "CB_DASHBOARD_RUN" in name and not mandatory and ONE_HOUR in check()
    monkeypatch.setenv(runtime.RUN_ENV, "collect-20990101T000000Z")
    ((_, check, _),) = preflight.preselect_check(_bundles())
    with pytest.raises(preflight.Notice, match="no está entre las corridas válidas"):
        check()


# --- Q3 vacío: resultado solo si no se evaluó nada -----------------------------------------------


def test_empty_q3_by_product_is_valid_only_without_any_z(tmp_path):
    bundle = _copy_extra(tmp_path, SHORT)
    assert data.nothing_scored(bundle.results)
    assert data.load_csv("q3_abrupt_by_product.csv", bundle).empty
    # Con un solo z en la serie, el mismo archivo vacío es inválido.
    path = bundle.results / "q3_zscore_series.csv"
    z = pd.read_csv(path)
    z.loc[z.index[-1], "z"] = 0.5
    z.to_csv(path, index=False)
    assert not data.nothing_scored(bundle.results)
    with pytest.raises(data.InvalidSource, match="sin filas"):
        data.load_csv("q3_abrupt_by_product.csv", bundle)


# --- Traza sin la sección 0 (captura de 1 h) ---------------------------------------------------


def test_trace_without_journal_section_marks_the_station_absent():
    bundle = _bundle(ONE_HOUR)
    sec = data.parse_trace_md(bundle=bundle)
    etl = data.load_checked_json("etl_summary.json", bundle)
    assert 0 not in sec
    with pytest.raises(data.InvalidSource, match="sección 0"):
        claims.trace_stations(sec, etl)  # por omisión sigue siendo obligatoria
    stations = {s["key"]: s for s in claims.trace_stations(sec, etl, journal_optional=True)}
    assert stations["journal"]["value"] == claims.JOURNAL_ABSENT
    assert len(stations) == 6 and stations["coinbase"]["value"].startswith('"')
    partial = {k: v for k, v in sec.items() if k != 2}
    with pytest.raises(data.InvalidSource, match="sección 2"):
        claims.trace_stations(partial, etl, journal_optional=True)


def _trace_app(run_id: str, stage: str | None = None):
    import streamlit as st
    from streamlit.testing.v1 import AppTest

    st.cache_data.clear()
    at = AppTest.from_file(str(ROOT / "dashboard" / "app.py"), default_timeout=60)
    at.session_state["forced_recorded"] = True
    at.session_state["cb_run"] = run_id
    if stage:
        at.session_state["trace_stage"] = stage
    at.run()
    at.switch_page("views/trace.py").run()
    assert not at.exception
    return " ".join(m.value for m in at.markdown)


@pytest.mark.parametrize("stage", [None, "Diario", "Interpretación"])
def test_one_hour_trace_page_renders_without_the_journal_section(stage):
    text = _trace_app(ONE_HOUR, stage)
    assert "no disponible:" not in text and "Traceback" not in text
    assert claims.JOURNAL_ABSENT in text  # la estación del riel
    if stage == "Diario":
        assert "no incluye la sección 0" in text
    if stage == "Interpretación":
        assert "está en el diario y en Cassandra carácter por carácter" not in text
        assert "esta traza no incluye la línea del diario" in text


def test_short_run_trace_page_shows_the_neutral_notice():
    text = _trace_app(SHORT)
    assert "no disponible:" not in text  # no es la caja de un panel caído
    assert f"La corrida {SHORT} no tiene traza verificada (TRACE.md" in text
    assert "cc-none" in text
