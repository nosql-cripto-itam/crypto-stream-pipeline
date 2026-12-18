"""Las frases con cifras del tablero salen de sus fuentes, y cada igualdad se afirma solo si se cumple."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

pd = pytest.importorskip("pandas")
pytest.importorskip("streamlit")

from dashboard import claims, data  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
RESULTS = ROOT / "results"


def _csv(name: str, index: bool = False):
    frame = pd.read_csv(RESULTS / name)
    return frame.set_index("product_id") if index else frame


def _json(name: str) -> dict:
    return json.loads((RESULTS / name).read_text(encoding="utf-8"))


# --- Contra los resultados versionados: lo que hoy se muestra en la presentación --------------


def test_q2_note_names_the_top_pair_and_the_thin_asset_from_the_csv():
    text = claims.q2_note(_csv("q2_correlation.csv", True), _csv("q2_pair_n.csv", True))
    assert text.startswith("BTC–ETH es el par más correlacionado (0.83, n = 72)")
    assert "Los pares con DOGE usan solo n = 29 barras (frente a 72)" in text
    assert "tiende a subestimar" in text and "aparece el efecto" not in text


def test_q1_note_reads_the_bar_length_and_the_smallest_sample():
    text = claims.q1_note(_csv("q1_volatility.csv"), _json("analytics_meta.json"))
    assert "√(segundos por año / 10)" in text and "DOGE tiene n = 29 retornos" in text


def test_q3_counts_come_from_q1_and_q3_and_match_the_review():
    """F13: 317 retornos en Q1, 217 evaluados en Q3, 100 sin evaluar, 0 sobre el umbral."""
    q1, by = _csv("q1_volatility.csv"), _csv("q3_abrupt_by_product.csv")
    assert claims.q3_counts(by, q1) == {"scored": 217, "total": 317, "unscored": 100, "exceeded": 0}
    # Cada activo pierde exactamente sus retornos sin historia mínima (min_obs = 20).
    meta = _json("analytics_meta.json")["q3"]
    merged = q1.merge(by, on="product_id")
    assert ((merged["n_returns"] - merged["n_scored"]) == meta["min_obs"]).all()


def test_q3_negative_result_is_scoped_to_the_evaluated_sample():
    q1, by, meta = (
        _csv("q1_volatility.csv"),
        _csv("q3_abrupt_by_product.csv"),
        _json("analytics_meta.json")["q3"],
    )
    text = claims.q3_note(by, meta, q1)
    assert text.startswith("Resultado negativo legítimo, acotado a la muestra evaluada.")
    assert "De los 317 retornos de 10 s (Q1), 217 tenían historia suficiente" in text
    assert "(ventana de hasta 30, mínimo 20)" in text
    assert "Los otros 100 no se evaluaron" in text and "ninguno superó |z| > 3" in text
    # Ya no afirma que «ningún retorno» superó el umbral ni que «cada retorno» se evaluó.
    assert "ningún retorno" not in text and "Cada retorno" not in text
    # Sin Q1, solo dice lo evaluado.
    assert claims.q3_note(by, meta).count("217") == 1 and "317" not in claims.q3_note(by, meta)
    k = claims.q3_kpis(by, meta, q1)
    assert (k["events_label"], k["events_value"], k["scored_value"], k["scored_sub"]) == (
        "Eventos |z| > 3",
        "0",
        "217",
        "de 317 · DOGE: 9 (pocos datos)",
    )
    crossed = by.assign(n_abs_z_gt_3=[0, 2, 0, 0, 0])
    assert "; 2 superaron |z| > 3." in claims.q3_note(crossed, meta, q1)
    assert not claims.q3_note(crossed, meta, q1).startswith("Resultado negativo")


def test_q3_axis_always_shows_the_threshold_and_never_clips_a_point():
    assert claims.q3_range(pd.Series([0.5, -1.0]), 3.0) == pytest.approx((-3.6, 3.6))
    low, high = claims.q3_range(pd.Series([0.2, -5.0]), 3.0)
    assert high == -low and high >= 5.0


def test_q4_note_picks_the_tightest_spread_and_labels_the_usd_figure_as_derived():
    q4 = _csv("q4_spread_vs_vol.csv")
    text = claims.q4_note(q4, {"BTC-USD": 61335.19})
    assert text.startswith("BTC tiene el spread más ajustado: mediana 0.0033 bps.")
    assert "aproximación calculada por el tablero" in text and text.endswith("n = 5.")
    swapped = q4.assign(median_bps=q4["median_bps"][::-1].to_numpy())
    assert not claims.q4_note(swapped, {}).startswith("BTC")


def test_analytics_banner_takes_version_date_and_window_from_etl_summary():
    etl = _json("etl_summary.json")
    assert claims.analytics_banner(etl).startswith(
        "Resultados de Spark 3.5.8 sobre la captura del 2026-11-23"
    )
    assert claims.analytics_limit(etl).startswith(
        "Ventana de 12 min 12 s de un solo día (barras de 10 s)"
    )


def test_rows_outside_the_analysis_are_listed_by_run_not_described_from_memory():
    text = claims.outside_rows(_json("etl_summary.json"))
    assert text == (
        "Fuera del análisis: 238 filas de otras corridas "
        "(237 de collect-20261123T184440Z, 1 de test)."
    )


# --- Resiliencia: igualdades condicionadas a los datos -----------------------------------------


def test_reconcile_claims_match_the_versioned_evidence():
    k = claims.reconcile_claims(data.load_reconcile(), 960)
    assert (k["before"], k["after"], k["journal"]) == ("960", "0", "16 266")
    assert k["before_sub"] == "= pendientes al final del experimento 2"
    assert k["after_sub"] == "diario 16 266 = Cassandra 16 266 en los 5 productos"
    assert k["flow"] == "960 pendientes → 0 tras replay"


def test_reconcile_claims_do_not_assert_equalities_that_fail():
    rec = data.load_reconcile()
    broken = rec.assign(cassandra_after=rec["cassandra_after"] - [0, 1, 0, 0, 0])
    k = claims.reconcile_claims(broken, 900)
    assert "=" not in k["after_sub"]
    assert k["before_sub"] == "el experimento 2 terminó con 900 pendientes"


def test_experiment_two_ends_with_exactly_the_pending_that_replay_recovered():
    exp = data.load_experiments()["Experimento 2 · dos nodos caídos"]
    last = next(s for s in reversed(exp.steps) if s.counters)
    assert last.counters["pending"] == int(data.load_reconcile()["missing_before"].sum())


def test_baseline_node_state_is_marked_as_assumed_when_no_nodetool_backs_it():
    for exp in data.load_experiments().values():
        baseline = exp.steps[0]
        assert baseline.kind == "baseline" and not baseline.nodetool
        assert claims.step_basis(baseline.nodetool, baseline.kind).startswith("sin nodetool")
    assert claims.step_basis([("UN", "172.22.0.2")], "healthy") == "nodetool status en este paso"


def test_capture_summary_refuses_to_mix_two_runs(tmp_path, monkeypatch):
    report = json.loads(data.CAPTURE_REPORT.read_text(encoding="utf-8"))
    report["run_id"] = "collect-otra"
    fake = tmp_path / "collect.json"
    fake.write_text(json.dumps(report), encoding="utf-8")
    monkeypatch.setattr(data, "CAPTURE_REPORT", fake)
    with pytest.raises(data.SourceMissing, match="collect-otra"):
        data.load_capture()


def test_capture_gaps_are_per_product():
    cap = data.load_capture()
    assert set(cap.gaps_by_product) == set(data.PRODUCTS)
    assert sum(cap.gaps_by_product.values()) == cap.gaps


@pytest.mark.parametrize(
    ("seconds", "text"), [(720, "12 min"), (731.5, "12 min 12 s"), (45, "45 s"), (0, "0 s")]
)
def test_span_text(seconds, text):
    assert claims.span_text(seconds) == text


# --- Vista de resiliencia: titular y línea de tiempo -------------------------------------------


def test_resilience_headline_follows_the_evidence():
    exps = list(data.load_experiments().values())
    one, two = (claims.fault_summary(e.steps) for e in exps)
    assert (one["down"], one["max_pending"], two["down"], two["end_pending"]) == (1, 0, 2, 960)
    assert round(one["down_s"]) == 70 and round(two["down_s"]) == 41
    text = claims.resilience_headline(one, two, 0, 3, 2)
    assert "sin pendientes" in text and "960 tickers" in text and "(0 faltantes)" in text
    worse = claims.resilience_headline({**one, "max_pending": 5}, two, 3, 3, 2)
    assert "quedaron 5 pendientes" in worse and "faltan 3" in worse


def test_fault_timeline_draws_only_what_the_logs_record():
    from dashboard.views.resilience import fault_timeline_svg

    exps = data.load_experiments()
    svg = fault_timeline_svg(exps, ("960", "0"))
    assert svg.startswith("<svg") and "960 → 0" in svg
    assert "sin registro" in svg  # el hueco entre experimentos no se rellena
    assert "70 s con 1 caído · 0 pendientes" in svg and "41 s con 2 caídos" in svg
    assert svg.count("cb-cassandra-3: detenido") == 2  # una vez por experimento
    assert svg.count("cb-cassandra-1: detenido") == 0
    assert ">675<" in svg and ">960<" in svg
