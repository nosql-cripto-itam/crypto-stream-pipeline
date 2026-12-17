"""F04 (revisión de Codex sobre `ac511ce`): un activo con retornos observados pero sin ningún z
calculable sigue en el selector de 5 · Movimientos abruptos.

Spark (`analytics.q3_abrupt`) agrupa `q3_abrupt_by_product.csv` solo sobre los retornos con z: un
activo sin ninguno no tiene fila ahí, aunque sí tiene filas (con z nulo) en
`q3_zscore_series.csv` y retornos en Q1. La corrida mixta se arma copiando la de 1 h del 17 dic y
quitándole a DOGE todos sus z (como si nunca juntara 20 retornos previos); conserva el run_id (el
informe y el resumen del ETL lo citan) y ocupa su lugar en el selector, con otra huella de caché.
Se distinguen: observados (Q1 n_returns), evaluados (con z), no evaluados (observados menos evaluados) y eventos.
"""

from __future__ import annotations

import dataclasses
import shutil
from pathlib import Path

import pytest

pd = pytest.importorskip("pandas")
pytest.importorskip("streamlit")

from dashboard.views import analytics  # noqa: E402

from dashboard import claims, data, preflight, runs  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
APP = str(ROOT / "dashboard" / "app.py")
BASE = "collect-20261217T170221Z"
THIN = "DOGE-USD"


@pytest.fixture
def mixed(tmp_path, monkeypatch) -> runs.RunBundle:
    base = next(b for b in runs.discover(ROOT)[0] if b.run_id == BASE)
    results = tmp_path / "runs" / BASE / "results"
    shutil.copytree(base.results, results)
    z = pd.read_csv(results / "q3_zscore_series.csv")
    z.loc[z["product_id"] == THIN, "z"] = float("nan")
    z.to_csv(results / "q3_zscore_series.csv", index=False)
    by = pd.read_csv(results / "q3_abrupt_by_product.csv")
    by[by["product_id"] != THIN].to_csv(results / "q3_abrupt_by_product.csv", index=False)
    moves = pd.read_csv(results / "q3_abrupt_moves.csv")
    moves = moves[moves["product_id"] != THIN].reset_index(drop=True)
    moves["rank"] = range(1, len(moves) + 1)
    moves.to_csv(results / "q3_abrupt_moves.csv", index=False)
    bundle = dataclasses.replace(
        base, label="Corrida mixta (DOGE sin z)", results=results, digest="mixta"
    )
    monkeypatch.setattr(runs, "discover", lambda root=None: ([bundle], []))
    return bundle


def frames(bundle):
    return (
        data.load_csv("q3_abrupt_by_product.csv", bundle),
        data.load_csv("q1_volatility.csv", bundle),
        data.load_series("q3_zscore_series.csv", bundle),
    )


def test_counts_keep_observed_evaluated_unevaluated_apart(mixed):
    by, q1, z = frames(mixed)
    observed = int(q1.set_index("product_id").loc[THIN, "n_returns"])
    assert observed > 0 and THIN not in set(by["product_id"])
    assert z[(z["product_id"] == THIN)]["log_return"].notna().sum() == observed
    k = claims.abrupt_asset_counts(by, q1, THIN)
    assert k == {
        "scored": 0, "total": observed, "unscored": observed, "exceeded": 0, "max_abs_z": None,
    }  # fmt: skip
    c = claims.q3_counts(by, q1)
    assert c["scored"] == int(by["n_scored"].sum())
    assert c["total"] == int(q1["n_returns"].sum())
    assert c["unscored"] == c["total"] - c["scored"]
    assert c["exceeded"] == int(by["n_abs_z_gt_3"].sum())
    text = claims.abrupt_answer(by, {"threshold": 3.0, "min_obs": 20, "window_rows": 30}, q1)
    assert f"Otros {claims.fmt_int(c['unscored'])} retornos no se evaluaron" in text


def test_counts_still_reject_more_scored_than_observed(mixed):
    by, q1, _ = frames(mixed)
    by = by.copy()
    by.loc[by["product_id"] == "BTC-USD", "n_scored"] = 10**6
    with pytest.raises(data.InvalidSource):
        claims.q3_counts(by, q1)


def test_counts_still_reject_an_asset_missing_from_q1(mixed):
    by, q1, _ = frames(mixed)
    with pytest.raises(data.InvalidSource):
        claims.q3_counts(by, q1[q1["product_id"] != "BTC-USD"])


def _app(state: dict):
    import streamlit as st
    from streamlit.testing.v1 import AppTest

    st.cache_data.clear()
    st.cache_resource.clear()
    at = AppTest.from_file(APP, default_timeout=60)
    at.session_state["forced_recorded"] = True
    at.session_state["cb_run"] = BASE
    at.session_state[analytics.NAV_KEY] = "abrupt"
    for key, value in state.items():
        at.session_state[key] = value
    at.run()
    at.switch_page("views/analytics.py").run()
    assert not at.exception, at.exception
    return at


def test_selector_lists_the_asset_without_z(mixed):
    at = _app({})
    (control,) = [c for c in at.get("button_group") if c.key == "an_z_asset"]
    # AppTest expone las opciones ya formateadas (nombre corto del activo).
    assert sorted(control.options) == ["BTC", "DOGE", "ETH", "SOL", "XRP"]


def test_asset_without_z_shows_observed_and_unevaluated(mixed):
    at = _app({"an_z_asset": THIN})
    text = " ".join(m.value for m in at.markdown)
    _, q1, _ = frames(mixed)
    observed = int(q1.set_index("product_id").loc[THIN, "n_returns"])
    assert "no disponible" not in text and "Traceback" not in text
    assert "observados" in text
    assert claims.fmt_int(observed) in text
    # Sin evaluados, «0 eventos» se leería como «no hubo»: se dice «sin dato».
    assert "sin dato" in text
    assert len(at.get("plotly_chart")) >= 1


def test_preflight_claims_pass_on_mixed_coverage(mixed):
    n, failures = preflight.spark_claims(mixed)
    assert failures == [], failures
    assert n > 0
