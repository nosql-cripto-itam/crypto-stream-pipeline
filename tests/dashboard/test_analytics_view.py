"""Vista 03 · Spark por pregunta: cada pregunta se dibuja con cada corrida, sin red y sin inventar.

AppTest (sin navegador) con la corrida y la pregunta fijadas en session_state, como lo haría el
selector; las figuras se comprueban contra el texto de los CSV (concordancia numérica). Nada toca
Cassandra: el modo grabado va forzado.
"""

from __future__ import annotations

import dataclasses
import html
import json
import re
import shutil
from pathlib import Path

import pytest

pd = pytest.importorskip("pandas")
pytest.importorskip("streamlit")

from dashboard.views import analytics  # noqa: E402

from dashboard import claims, data, runs  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
APP = str(ROOT / "dashboard" / "app.py")
ORIGINAL = "collect-20261123T184518Z"
NEW = "collect-20261217T170221Z"
SYNTH = "collect-20260101T000000Z"

# (pregunta, estado extra de los controles)
VIEWS = [
    ("corr", {}),
    ("corr", {"an_corr_mode": "freq"}),
    ("corr", {"an_corr_mode": "roll"}),
    ("vol", {}),
    ("perf", {}),
    ("liq", {}),
    ("abrupt", {}),
    ("trend", {}),
    ("trend", {"an_ma_kind": "EMA"}),
    ("layers", {}),
]


def _ready() -> list[runs.RunBundle]:
    return runs.discover(ROOT)[0]


def _ids() -> list[str]:
    return [b.run_id for b in _ready()]


def _app(run_id: str | None, question: str, state: dict | None = None):
    import streamlit as st
    from streamlit.testing.v1 import AppTest

    st.cache_data.clear()
    st.cache_resource.clear()
    at = AppTest.from_file(APP, default_timeout=60)
    at.session_state["forced_recorded"] = True
    if run_id is not None:
        at.session_state["cb_run"] = run_id
    at.session_state[analytics.NAV_KEY] = question
    for key, value in (state or {}).items():
        at.session_state[key] = value
    at.run()
    at.switch_page("views/analytics.py").run()
    return at


def _text(at) -> str:
    return " ".join(m.value for m in at.markdown)


def _plain(markup: str) -> str:
    return html.unescape(markup).replace("\u00a0", " ")


def _conclusion(at) -> str:
    found = re.findall(r'<div class="cc-concl">(.*?)</div>', _text(at), flags=re.S)
    assert len(found) == 1, found
    return _plain(found[0])


def test_both_recorded_runs_are_ready():
    """La corrida del 17 dic quedó con manifiesto «ready»: las pruebas de abajo la cubren."""
    assert {ORIGINAL, NEW} <= set(_ids())


@pytest.mark.parametrize("run_id", _ids())
@pytest.mark.parametrize(("question", "state"), VIEWS, ids=lambda v: str(v))
def test_every_question_renders_for_every_ready_run(run_id, question, state):
    at = _app(run_id, question, state)
    assert not at.exception
    text = _text(at)
    assert "no disponible" not in text and "Traceback" not in text
    assert f"· {run_id}" in text  # la línea de corrida y ventana nombra la corrida elegida
    nav = at.session_state[analytics.NAV_KEY]
    assert nav == question
    if question != "layers":
        conclusion = _conclusion(at)
        # Una captura corta (2 min) no llega a n ≥ 20: la conclusión lo dice («insuficiente»).
        assert conclusion.startswith(("En esta ventana", "A 60 s", "Insuficiente")) or (
            "insuficiente" in conclusion.lower()
        )
        assert "Metodología y fuente" in [e.label for e in at.expander]
        assert len(at.get("plotly_chart")) >= 1
    # Las tablas tal cual siguen bajo el borde, con Q1 a Q5 en pestañas.
    assert [t.label for t in at.tabs][:5] == [label for label, _, _ in analytics.TABLES]


def test_correlation_opens_by_default():
    import streamlit as st
    from streamlit.testing.v1 import AppTest

    st.cache_data.clear()
    at = AppTest.from_file(APP, default_timeout=60)
    at.session_state["forced_recorded"] = True
    at.run()
    at.switch_page("views/analytics.py").run()
    assert not at.exception
    assert at.session_state[analytics.NAV_KEY] == "corr"
    assert "¿Qué activos se mueven juntos?" in _text(at)


# --- Concordancia: lo que se dibuja y se afirma es la celda del CSV ------------------------------


def _q2_cells(bundle) -> tuple[list[str], dict, dict]:
    res = data.resolve(bundle).results
    corr = {r["product_id"]: r for r in data.csv_rows(res / "q2_correlation.csv")}
    n = {r["product_id"]: r for r in data.csv_rows(res / "q2_pair_n.csv")}
    return list(corr), corr, n


@pytest.mark.parametrize("run_id", _ids())
def test_heatmap_cells_are_the_csv_values(run_id):
    bundle = next(b for b in _ready() if b.run_id == run_id)
    order, corr_rows, n_rows = _q2_cells(bundle)
    corr = data.load_csv("q2_correlation.csv", bundle).set_index("product_id")
    pair_n = data.load_csv("q2_pair_n.csv", bundle).set_index("product_id")
    fig = analytics.corr_heatmap(corr, pair_n)
    main, diag = fig.data[0], fig.data[1]
    assert list(main.x) == [p.split("-")[0] for p in order]
    for i, a in enumerate(order):
        for j, b in enumerate(order):
            if a == b:
                assert main.z[i][j] is None and diag.text[i][j] == "—"  # diagonal atenuada
                continue
            assert main.z[i][j] == float(corr_rows[a][b])
            assert f"<b>{float(corr_rows[a][b]):.2f}</b>" in main.text[i][j]
            assert f"n = {claims.fmt_int(int(n_rows[a][b]))}" in main.text[i][j]
    assert (main.zmin, main.zmax, main.zmid) == (-1, 1, 0)  # divergente centrada en 0


@pytest.mark.parametrize("run_id", _ids())
def test_rendered_conclusion_and_figures_quote_the_csv(run_id):
    bundle = next(b for b in _ready() if b.run_id == run_id)
    order, corr_rows, n_rows = _q2_cells(bundle)
    pairs = [
        (a, b, float(corr_rows[a][b]), int(n_rows[a][b]))
        for i, a in enumerate(order)
        for b in order[i + 1 :]
        if int(n_rows[a][b]) >= claims.MIN_N
    ]
    at = _app(run_id, "corr")
    assert not at.exception
    conclusion = _conclusion(at)
    if len(pairs) < 2:  # captura corta: ningún par con n ≥ 20, no se nombran extremos
        assert conclusion.startswith("Datos insuficientes") and "ρ =" not in conclusion
        return
    hi, lo = max(pairs, key=lambda p: p[2]), min(pairs, key=lambda p: p[2])
    text = _plain(_text(at))
    for a, b, rho, n in (hi, lo):
        assert f"{claims.pair_label(a, b)} (ρ = {rho:.2f}, n = {claims.fmt_int(n)})" in conclusion
        assert f'<div class="v">{rho:.2f}</div>' in text  # la cifra clave es la misma celda
    # La cláusula por frecuencia cita x4 tal cual (el mismo par, a cada frecuencia).
    x4 = data.csv_rows(data.resolve(bundle).extra / "x4_corr_by_freq.csv")
    for r in x4:
        if {r["product_a"], r["product_b"]} == {hi[0], hi[1]} and int(r["n_obs"]) >= claims.MIN_N:
            assert f"{r['freq_s']} s {float(r['corr']):.2f} (n = {r['n_obs']})" in conclusion


@pytest.mark.parametrize("run_id", _ids())
def test_frequency_matrix_is_the_x4_rows(run_id):
    bundle = next(b for b in _ready() if b.run_id == run_id)
    x4 = data.load_extra_csv("x4_corr_by_freq.csv", bundle)
    order = list(data.load_csv("q2_correlation.csv", bundle)["product_id"])
    for r in data.csv_rows(data.resolve(bundle).extra / "x4_corr_by_freq.csv"):
        mat, n = analytics.freq_matrix(x4, int(r["freq_s"]), order)
        a, b = r["product_a"], r["product_b"]
        if r["corr"] == "":  # coeficiente nulo (pocas cubetas comunes): hueco, nunca 0
            assert pd.isna(mat.loc[a, b]) and pd.isna(mat.loc[b, a])
        else:
            assert mat.loc[a, b] == mat.loc[b, a] == float(r["corr"])
        assert n.loc[a, b] == int(r["n_obs"])
    mat, _ = analytics.freq_matrix(x4, 60, order)
    assert all(pd.isna(mat.loc[p, p]) for p in order)  # x4 no trae diagonal: queda vacía


@pytest.mark.parametrize("run_id", _ids())
def test_crossover_marks_match_q5_counts_for_sma_and_ema(run_id):
    bundle = next(b for b in _ready() if b.run_id == run_id)
    ma = data.load_series("q5_ma_series.csv", bundle)
    cross = data.load_csv("q5_crossovers.csv", bundle).set_index("product_id")
    for product in cross.index:
        sub = ma[ma["product_id"] == product].sort_values("bar_start")
        for kind, column in (("SMA", "sma_crossovers"), ("EMA", "ema_crossovers")):
            fig = analytics.trend_fig(sub, product, kind, 6, 18, 10)
            marks = next(t for t in fig.data if t.name == "cruce")
            assert len(marks.x) == cross.loc[product, column], (product, kind)


@pytest.mark.parametrize("run_id", _ids())
def test_rolling_gaps_stay_gaps(run_id):
    """Una ventana bajo el mínimo es nula en x2 y llega nula a la línea (hueco, nunca 0)."""
    bundle = next(b for b in _ready() if b.run_id == run_id)
    x2 = data.load_extra_csv("x2_rolling_corr.csv", bundle)
    a, b = x2.iloc[0]["product_a"], x2.iloc[0]["product_b"]
    sub = x2[(x2["product_a"] == a) & (x2["product_b"] == b)]
    fig = analytics.rolling_corr_fig(sub, a, b, None)
    ys = list(fig.data[0].y)
    assert sum(pd.isna(y) for y in ys) == int(sub["corr"].isna().sum()) > 0
    assert fig.data[0].connectgaps is False


@pytest.mark.parametrize("run_id", _ids())
def test_unscored_returns_are_marked_not_plotted_at_zero(run_id):
    bundle = next(b for b in _ready() if b.run_id == run_id)
    z = data.load_series("q3_zscore_series.csv", bundle)
    by = data.load_csv("q3_abrupt_by_product.csv", bundle).set_index("product_id")
    q1 = data.load_csv("q1_volatility.csv", bundle).set_index("product_id")
    for product in by.index:
        fig = analytics.zscore_fig(z, product, 3.0, bar_s=10)
        line = next(t for t in fig.data if t.name == "z")
        events = next(t for t in fig.data if t.name.startswith("|z|"))
        rug = next(t for t in fig.data if t.name.startswith("retorno sin z"))
        # La línea solo lleva z calculados (o huecos de la rejilla): tantos valores como evaluados.
        assert sum(not pd.isna(y) for y in line.y) == by.loc[product, "n_scored"]
        assert len(events.x) == by.loc[product, "n_abs_z_gt_3"]
        assert len(rug.x) == q1.loc[product, "n_returns"] - by.loc[product, "n_scored"]


# --- Corrida sin extras (sintética): degrada con un aviso neutro, nunca un cero -----------------


def _synthetic(tmp_path, monkeypatch) -> runs.RunBundle:
    out = tmp_path / "runs" / SYNTH
    results = out / "results"
    shutil.copytree(ROOT / "results", results)
    etl = json.loads((results / "etl_summary.json").read_text(encoding="utf-8"))
    etl["ingest_run_id"] = SYNTH
    etl["rows_by_ingest_run_in_source"][SYNTH] = etl["rows_by_ingest_run_in_source"].pop(ORIGINAL)
    (results / "etl_summary.json").write_text(json.dumps(etl), encoding="utf-8")
    report = json.loads(data.CAPTURE_REPORT.read_text(encoding="utf-8"))
    report["run_id"] = SYNTH
    (out / "collect_report.json").write_text(json.dumps(report), encoding="utf-8")
    shutil.copy(data.HISTORIC_RECONCILE, out / "reconcile.json")
    synth = dataclasses.replace(
        runs.DEFAULT_BUNDLE,
        run_id=SYNTH,
        label="Corrida sintética sin extras",
        results=results,
        trace_md=None,
        capture_report=out / "collect_report.json",
        reconcile=out / "reconcile.json",
        journal=tmp_path / "journal",
        lake=tmp_path / "lake",
        extra=None,
        default=False,
        digest="sintetico",
    )
    original = next(b for b in runs.discover(ROOT)[0] if b.run_id == ORIGINAL)
    monkeypatch.setattr(runs, "discover", lambda root=None: ([original, synth], []))
    return synth


EXTRA_ONLY = {
    ("corr", "freq"): "Correlación por frecuencia (x4)",
    ("corr", "roll"): "Correlación móvil (x2)",
    ("perf", ""): "Precios normalizados (x1)",
    ("vol", ""): "Volatilidad móvil (x3)",
}


@pytest.mark.parametrize(("question", "state"), VIEWS, ids=lambda v: str(v))
def test_run_without_extras_degrades_gracefully(question, state, tmp_path, monkeypatch):
    _synthetic(tmp_path, monkeypatch)
    at = _app(SYNTH, question, state)
    assert not at.exception
    text = _plain(_text(at))
    assert "Traceback" not in text and "· no disponible:" not in text  # ningún panel caído
    expected = EXTRA_ONLY.get((question, state.get("an_corr_mode", "")))
    if expected:
        assert f"<b>{expected}</b>: no disponible para esta grabación" in text
    else:
        assert "no disponible" not in text
    if question == "corr" and not state:
        assert "Por frecuencia" not in _conclusion(at)  # sin x4 no se afirma nada de frecuencias
    if question == "perf":
        assert not at.get("plotly_chart")  # sin x1 no se recalcula nada desde las barras


# --- Corrida delgada (sintética, con nulos): ningún «nan», ningún «n = 0», ningún panel caído ---

NAN_RE = re.compile(r"\bnan\b|n = 0(?![\d.])", re.IGNORECASE)


def _edit_csv(path: Path, fn) -> None:
    import csv

    with path.open(newline="", encoding="utf-8") as fh:
        rows = list(csv.DictReader(fh))
    columns = list(rows[0])
    rows = [r for r in rows if fn(r) is not False]
    with path.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, columns)
        writer.writeheader()
        writer.writerows(rows)


def _with_extras(tmp_path, monkeypatch, label: str) -> tuple[runs.RunBundle, Path, Path]:
    """La corrida sintética, ahora CON una copia de los extras del 23 nov para dañarla a mano."""
    synth = _synthetic(tmp_path, monkeypatch)
    extra = tmp_path / "runs" / SYNTH / "extra"
    shutil.copytree(ROOT / "runs" / ORIGINAL / "extra", extra)
    synth = dataclasses.replace(synth, extra=extra, label=label)
    original = _original_bundle()
    monkeypatch.setattr(runs, "discover", lambda root=None: ([original, synth], []))
    return synth, synth.results, extra


def _original_bundle() -> runs.RunBundle:
    return next(b for b in _REAL_DISCOVER(ROOT)[0] if b.run_id == ORIGINAL)


_REAL_DISCOVER = runs.discover


def _thin(tmp_path, monkeypatch) -> runs.RunBundle:
    """Celdas vacías donde Spark escribiría nulo: sigma de un activo, un par sin rho ni n, ventanas
    móviles bajo el mínimo, actividad y caída máxima sin dato, un spread sin p95 y un par
    ausente de x4."""
    synth, res, extra = _with_extras(tmp_path, monkeypatch, "Corrida sintética delgada")

    def doge(fields: dict):
        return lambda r: r.update(fields) if r["product_id"] == "DOGE-USD" else None

    _edit_csv(res / "q1_volatility.csv", doge({"std_10s": "", "annualized_illustrative": ""}))
    _edit_csv(res / "q2_correlation.csv", lambda r: r.update({"DOGE-USD": ""}) if r["product_id"] == "BTC-USD" else None)  # fmt: skip
    _edit_csv(res / "q2_pair_n.csv", lambda r: r.update({"DOGE-USD": ""}) if r["product_id"] == "BTC-USD" else None)  # fmt: skip
    _edit_csv(res / "q4_spread_vs_vol.csv", doge({"p95_bps": ""}))
    _edit_csv(extra / "x2_rolling_corr.csv", lambda r: r.update(corr=""))
    _edit_csv(extra / "x3_rolling_vol.csv", lambda r: r.update(std_10s="", rv_window=""))
    _edit_csv(
        extra / "x5_activity_vs_vol.csv",
        doge({"corr_ticks_absret": "", "mean_ticks_per_bar": "", "n_obs": ""}),
    )
    _edit_csv(
        extra / "x6_drawdown.csv",
        doge({"max_drawdown_pct": "", "peak_bar_start": "", "trough_bar_start": ""}),
    )
    # Un par que x4 no trae a 30 s: se dibuja «sin rho, n sin dato», nunca n = 0.
    _edit_csv(
        extra / "x4_corr_by_freq.csv",
        lambda r: not (r["freq_s"] == "30" and {r["product_a"], r["product_b"]} == {"BTC-USD", "SOL-USD"}),
    )  # fmt: skip
    return synth


THIN_VIEWS = [
    *VIEWS,
    ("corr", {"an_corr_mode": "freq", "an_freq": 10}),
    ("corr", {"an_corr_mode": "freq", "an_freq": 60}),
    ("corr", {"an_corr_mode": "roll", "an_pair": "BTC-USD|DOGE-USD"}),
]


def _specs(at) -> str:
    return " ".join(chart.proto.spec for chart in at.get("plotly_chart"))


@pytest.mark.parametrize(("question", "state"), THIN_VIEWS, ids=lambda v: str(v))
def test_thin_run_never_shows_nan_or_zero_counts(question, state, tmp_path, monkeypatch):
    _thin(tmp_path, monkeypatch)
    at = _app(SYNTH, question, state)
    assert not at.exception
    text = _plain(_text(at))
    assert "· no disponible" not in text and "Traceback" not in text  # ningún panel caído
    assert not NAN_RE.search(text), NAN_RE.search(text)
    assert not NAN_RE.search(_specs(at)), NAN_RE.search(_specs(at))
    if question == "vol":
        # Ningún activo con ventanas de sigma: Q1 es la gráfica y una sola línea dice por qué.
        assert text.count("Ningún activo tiene una ventana de 5 min con n_obs ≥ 20") == 1
        assert "ninguna ventana de 5 min" not in text
        assert "sin dato" in text  # sigma de DOGE en Q1 (barras) y su anualizada


def test_thin_heatmap_cells_say_sin_dato():
    corr = pd.DataFrame([[1, 0.5], [0.5, 1]], index=["BTC-USD", "ETH-USD"], columns=["BTC-USD", "ETH-USD"])  # fmt: skip
    pair_n = pd.DataFrame([[10, None], [None, 10]], index=corr.index, columns=corr.columns)
    fig = analytics.corr_heatmap(corr, pair_n)
    assert "n = sin dato" in fig.data[0].text[0][1]
    assert fig.data[0].customdata[0][1] == "sin dato"
    x4 = pd.DataFrame([{"freq_s": 10, "product_a": "BTC-USD", "product_b": "ETH-USD", "n_obs": 30, "corr": 0.4}])  # fmt: skip
    mat, n = analytics.freq_matrix(x4, 10, ["BTC-USD", "ETH-USD", "SOL-USD"])
    assert pd.isna(mat.loc["BTC-USD", "SOL-USD"]) and pd.isna(n.loc["BTC-USD", "SOL-USD"])
    assert "n = sin dato" in analytics.corr_heatmap(mat, n).data[0].text[0][2]


# --- Extras secundarios rotos: se omite esa parte, la pregunta sigue en pie ----------------------


@pytest.mark.parametrize(
    ("question", "state", "name", "damage", "check"),
    [
        ("corr", {}, "x4_corr_by_freq.csv", "freq_s,product_a,product_b,n_obs\n10,BTC-USD,ETH-USD,72\n", "BTC–ETH (ρ = 0.83, n = 72)"),
        ("vol", {}, "x5_activity_vs_vol.csv", "product_id\nBTC-USD\n", "tuvo la mayor variación"),
        ("vol", {}, "x3_rolling_vol.csv", "product_id,bar_start\n", "tuvo la mayor variación"),
        ("perf", {}, "x6_drawdown.csv", "product_id\nBTC-USD\n", "terminó más arriba"),
        ("vol", {}, "analytics_extra_meta.json", "{roto", "tuvo la mayor variación"),
    ],
    ids=["x4-en-Q2", "x5", "x3", "x6", "meta"],
)  # fmt: skip
def test_broken_secondary_extra_keeps_the_question(
    question, state, name, damage, check, tmp_path, monkeypatch
):
    _synth, _res, extra = _with_extras(tmp_path, monkeypatch, "Corrida sintética con un extra roto")
    (extra / name).write_text(damage, encoding="utf-8")
    at = _app(SYNTH, question, state)
    assert not at.exception
    text = _plain(_text(at))
    assert "· no disponible" not in text  # ningún panel caído
    assert check in _conclusion(at)
    assert f"<b>{name}</b>: archivo inválido; se omite esta parte." in text
    if name == "x4_corr_by_freq.csv":
        assert "Por frecuencia" not in _conclusion(at)  # sin x4 legible no se afirma nada de él


def test_broken_protagonist_extra_takes_down_only_its_panel(tmp_path, monkeypatch):
    """x2 es la gráfica y la conclusión del modo «Móvil»: roto, cae ese panel (y solo ese)."""
    _synth, _res, extra = _with_extras(tmp_path, monkeypatch, "Corrida sintética con x2 roto")
    (extra / "x2_rolling_corr.csv").write_text("product_a\nBTC-USD\n", encoding="utf-8")
    at = _app(SYNTH, "corr", {"an_corr_mode": "roll"})
    assert not at.exception
    text = _plain(_text(at))
    assert "<b>Correlación</b> · no disponible" in text
    assert "<b>Capas</b> · no disponible" not in text


# --- Controles al cambiar de corrida -------------------------------------------------------------


def _worst(run_id: str) -> str:
    bundle = next(b for b in _ready() if b.run_id == run_id)
    by = data.load_csv("q3_abrupt_by_product.csv", bundle)
    return str(by.loc[by["max_abs_z"].idxmax(), "product_id"])


def test_abrupt_asset_follows_the_run_when_switching():
    """23 nov → 17 dic en Abruptos: la gráfica abre en el activo de mayor |z| de la corrida nueva,
    el mismo que nombra la conclusión (antes se quedaba en el de la corrida anterior)."""
    at = _app(ORIGINAL, "abrupt")
    assert at.session_state["an_z_asset"] == _worst(ORIGINAL) == "XRP-USD"
    at.session_state["cb_run"] = NEW
    at.run()
    assert not at.exception
    worst = _worst(NEW)
    assert at.session_state["an_z_asset"] == worst == "BTC-USD"
    assert f"en {claims.short(worst)})" in _conclusion(at)
    assert f"máximo |z| · {claims.short(worst)}" in _plain(_text(at))


def test_explicit_asset_choice_survives_question_changes_within_a_run():
    at = _app(NEW, "abrupt")
    at.session_state["an_z_asset"] = "SOL-USD"
    at.run()
    at.session_state[analytics.NAV_KEY] = "corr"
    at.run()
    at.session_state[analytics.NAV_KEY] = "abrupt"
    at.run()
    assert not at.exception
    assert at.session_state["an_z_asset"] == "SOL-USD"


def test_question_survives_a_run_switch():
    at = _app(ORIGINAL, "liq")
    at.session_state["cb_run"] = NEW
    at.run()
    assert at.session_state[analytics.NAV_KEY] == "liq"
    assert "¿Cuánto cuesta cruzar el bid-ask" in _text(at)


# --- Más controles y concordancia de las cifras clave con el CSV ---------------------------------


@pytest.mark.parametrize("run_id", _ids())
@pytest.mark.parametrize("freq", [10, 30, 60])
def test_every_frequency_renders_with_its_unit(run_id, freq):
    at = _app(run_id, "corr", {"an_corr_mode": "freq", "an_freq": freq})
    assert not at.exception
    text = _plain(_text(at))
    assert "no disponible" not in text
    assert _conclusion(at).startswith(("En esta ventana", f"A {freq} s"))
    assert f"cubetas de {freq} s" in _conclusion(at) or f"A {freq} s" in _conclusion(at)
    assert "cubetas comunes" in text and "barras comunes" not in text
    assert not NAN_RE.search(text)


@pytest.mark.parametrize("run_id", _ids())
def test_rolling_pair_with_doge(run_id):
    at = _app(run_id, "corr", {"an_corr_mode": "roll", "an_pair": "BTC-USD|DOGE-USD"})
    assert not at.exception
    assert _conclusion(at).startswith(("En esta ventana, BTC–DOGE", "BTC–DOGE: insuficiente"))
    assert not NAN_RE.search(_plain(_text(at)))


def _figures(at) -> list[tuple[str, str]]:
    """(valor, rótulo) de cada cifra clave tal como se dibuja."""
    found = re.findall(
        r'<div class="v">(.*?)(?:<small>.*?</small>)?</div><div class="l">(.*?)</div>', _text(at)
    )
    return [(_plain(v), _plain(label)) for v, label in found]


@pytest.mark.parametrize("run_id", _ids())
def test_abrupt_figures_for_every_asset_quote_the_csv(run_id):
    bundle = next(b for b in _ready() if b.run_id == run_id)
    by = {r["product_id"]: r for r in data.csv_rows(data.resolve(bundle).results / "q3_abrupt_by_product.csv")}  # fmt: skip
    q1 = {r["product_id"]: r for r in data.csv_rows(data.resolve(bundle).results / "q1_volatility.csv")}  # fmt: skip
    for product, row in by.items():
        at = _app(run_id, "abrupt", {"an_z_asset": product})
        assert not at.exception
        s = claims.short(product)
        figures = dict((label, v) for v, label in _figures(at))
        assert figures[f"eventos |z| > 3 · {s}"] == claims.fmt_int(int(row["n_abs_z_gt_3"]))
        assert figures[f"retornos evaluados · {s}"] == claims.fmt_int(int(row["n_scored"]))
        unscored = int(q1[product]["n_returns"]) - int(row["n_scored"])
        assert figures[f"no evaluados · {s}"] == claims.fmt_int(unscored)
        top = "—" if row["max_abs_z"] == "" else f"{float(row['max_abs_z']):.2f}"
        assert figures[f"máximo |z| · {s}"] == top


@pytest.mark.parametrize("run_id", _ids())
def test_liquidity_figures_quote_the_csv(run_id):
    bundle = next(b for b in _ready() if b.run_id == run_id)
    rows = data.csv_rows(data.resolve(bundle).results / "q4_spread_vs_vol.csv")
    rows = [r for r in rows if r["median_bps"] and int(r["n_quotes"]) > 0]
    lo = min(rows, key=lambda r: float(r["median_bps"]))
    hi = max(rows, key=lambda r: float(r["median_bps"]))
    at = _app(run_id, "liq")
    assert not at.exception
    figures = dict((label, v) for v, label in _figures(at))
    assert figures[f"mediana más baja · {claims.short(lo['product_id'])}"] == claims.fmt_bps(float(lo["median_bps"]))  # fmt: skip
    assert figures[f"mediana más alta · {claims.short(hi['product_id'])}"] == claims.fmt_bps(float(hi["median_bps"]))  # fmt: skip
    total = sum(int(r["n_quotes"]) for r in data.csv_rows(data.resolve(bundle).results / "q4_spread_vs_vol.csv"))  # fmt: skip
    assert figures["cotizaciones"] == claims.fmt_int(total)
    text = _plain(_text(at))
    assert f"p95 {claims.fmt_bps(float(lo['p95_bps']))} bps" in text


@pytest.mark.parametrize("run_id", _ids())
def test_performance_figures_and_drawdowns_quote_the_csv(run_id):
    bundle = next(b for b in _ready() if b.run_id == run_id)
    extra = data.resolve(bundle).extra
    last: dict[str, tuple[str, float]] = {}
    for r in data.csv_rows(extra / "x1_normalized.csv"):
        if r["index_100"] and (r["product_id"] not in last or r["bar_start"] > last[r["product_id"]][0]):  # fmt: skip
            last[r["product_id"]] = (r["bar_start"], float(r["index_100"]))
    hi = max(last, key=lambda p: last[p][1])
    lo = min(last, key=lambda p: last[p][1])
    at = _app(run_id, "perf")
    assert not at.exception
    figures = dict((label, v) for v, label in _figures(at))
    assert figures[f"final más alto · {claims.short(hi)}"] == f"{last[hi][1]:.2f}"
    assert figures[f"final más bajo · {claims.short(lo)}"] == f"{last[lo][1]:.2f}"
    text = _plain(_text(at))
    for r in data.csv_rows(extra / "x6_drawdown.csv"):
        assert f"{float(r['max_drawdown_pct']):.2f} %" in text
        assert f"{r['peak_bar_start'][11:16]}→{r['trough_bar_start'][11:16]}" in text


# --- Volatilidad: un activo sin ventanas lo dice; una serie que termina antes, hasta cuándo ------


@pytest.mark.parametrize("run_id", _ids())
def test_volatility_names_assets_without_windows(run_id):
    bundle = next(b for b in _ready() if b.run_id == run_id)
    x3 = data.load_extra_csv("x3_rolling_vol.csv", bundle)
    empty = [p for p, s in x3.groupby("product_id") if s["std_10s"].notna().sum() == 0]
    at = _app(run_id, "vol")
    assert not at.exception
    text = _plain(_text(at))
    assets = x3["product_id"].nunique()
    if len(empty) == assets:
        # Ninguna línea que dibujar (la grabación de 2 min): una sola frase con el n máximo de
        # cada activo, y la cifra clave dice que todas las ventanas quedaron en hueco.
        tops = ", ".join(
            f"{claims.short(p)} {int(x3[x3['product_id'] == p]['n_obs'].max())}"
            for p in dict.fromkeys(x3["product_id"])  # en el orden del CSV
        )
        assert f"(máximo por activo: {tops}): no hay líneas móviles" in text
        assert "ventanas con σ móvil" in [lbl for _, lbl in _figures(at)]
        return
    for p in empty:
        top = int(x3[x3["product_id"] == p]["n_obs"].max())
        assert f"{claims.short(p)}: ninguna ventana de 5 min con n_obs ≥ 20 (máximo {top})" in text
    who = f"{assets - len(empty)} de {assets} activos" if empty else f"{assets} activos"
    label = f"ventanas con σ · {who}"
    assert label in [lbl for _, lbl in _figures(at)]
    if run_id == ORIGINAL:
        assert empty == ["DOGE-USD"]  # el caso que se veía: cuatro líneas sin explicar la quinta


@pytest.mark.parametrize("run_id", _ids())
def test_end_labels_stay_on_the_right_edge(run_id):
    """Toda etiqueta de fin de serie va en la pila del borde derecho; la de una serie que termina
    antes dice «(hasta HH:MM)» en vez de caer a media gráfica sobre las otras líneas."""
    bundle = next(b for b in _ready() if b.run_id == run_id)
    x3 = data.load_extra_csv("x3_rolling_vol.csv", bundle)
    fig = analytics._lines_fig(x3, "std_10s", scale=1e4, hover="")
    labels = [(a.text, a.x) for a in fig.layout.annotations]
    ok = x3[x3["std_10s"].notna()]
    if ok.empty:  # captura corta: ninguna ventana con desviación, ninguna etiqueta
        assert not labels
        return
    assert {(a.xref, a.x, a.xanchor) for a in fig.layout.annotations} == {("paper", 1, "left")}
    last_x = ok["bar_start"].max()
    for p, sub in ok.groupby("product_id"):
        end = sub["bar_start"].max()
        expected = claims.short(p) + ("" if end == last_x else f" (hasta {end:%H:%M})")
        assert expected in [t for t, _ in labels]
    if run_id == NEW:
        assert "DOGE (hasta 17:53)" in [t for t, _ in labels]
