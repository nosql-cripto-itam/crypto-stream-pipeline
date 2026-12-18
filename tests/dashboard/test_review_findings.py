"""Lo que muestra el tablero con las corridas nuevas: frases y cifras que no afirman de más.

Cada prueba corresponde a un caso visto con las grabaciones del 17 dic (la de 1 h sin sección 0 en
su traza; la de 2 min sin ventanas móviles ni retornos evaluados por Q3). Solo archivos
versionados y AppTest en modo grabado: nada toca Cassandra ni la red.
"""

from __future__ import annotations

import html
import json
import re
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest

pd = pytest.importorskip("pandas")
pytest.importorskip("streamlit")

from dashboard.views import analytics  # noqa: E402

from dashboard import claims, data, runs  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
APP = str(ROOT / "dashboard" / "app.py")
ORIGINAL = "collect-20261123T184518Z"
ONE_HOUR = "collect-20261217T170221Z"
SHORT = "collect-20261217T192618Z"


def _bundle(run_id: str) -> runs.RunBundle:
    return next(b for b in runs.discover()[0] if b.run_id == run_id)


def _app(run_id: str, question: str | None = None, state: dict | None = None):
    import streamlit as st
    from streamlit.testing.v1 import AppTest

    st.cache_data.clear()
    st.cache_resource.clear()
    at = AppTest.from_file(APP, default_timeout=60)
    at.session_state["forced_recorded"] = True
    at.session_state["cb_run"] = run_id
    if question is not None:
        at.session_state[analytics.NAV_KEY] = question
    for key, value in (state or {}).items():
        at.session_state[key] = value
    at.run()
    if question is not None:
        at.switch_page("views/analytics.py").run()
    assert not at.exception
    return at


def _plain(at) -> str:
    return html.unescape(" ".join(m.value for m in at.markdown)).replace("\u00a0", " ")


def _figures(text: str) -> dict[str, str]:
    found = re.findall(
        r'<div class="v">(.*?)(?:<small>.*?</small>)?</div><div class="l">(.*?)</div>', text
    )
    return {label: value for value, label in found}


# --- Trazabilidad ---------------------------------------------------------------------------------


def test_trace_answer_without_section_0_does_not_claim_end_to_end():
    sections = data.parse_trace_md(ROOT / "runs" / ONE_HOUR / "TRACE.md")
    assert 0 not in sections
    text = claims.trace_answer(sections)
    assert text.startswith("Sí, desde Cassandra: una operación real de BTC-USD")
    assert "la línea del diario no está en esta traza" in text


@pytest.mark.parametrize(
    ("run_id", "expected"),
    [
        (ORIGINAL, "traza de docs/TRACE.md"),
        (ONE_HOUR, f"traza de runs/{ONE_HOUR}/TRACE.md"),
        (SHORT, "esta corrida no tiene traza verificada"),
    ],
)
def test_sidebar_legend_names_the_trace_of_the_chosen_run(run_id, expected):
    text = _plain(_app(run_id))
    assert f'VERIFICADO</span><div class="d">{expected}</div>' in text
    if run_id != ORIGINAL:
        assert "traza de docs/TRACE.md" not in text


def _hit(received_at: str, event_time: str) -> dict:
    raw = {"product_id": "BTC-USD", "trade_id": 1144508450, "time": event_time}
    return {
        ("BTC-USD", 1144508450): data.JournalHit(
            file="f.jsonl", line=1, received_at=received_at, connection=1, raw=json.dumps(raw)
        )
    }


def _journal_stage(index) -> data.TraceStage:
    stages = data.trace_event(
        "BTC-USD",
        1144508450,
        capture=data.load_capture(),
        bars=data.load_bars(),
        q5=data.load_series("q5_ma_series.csv"),
        q3=data.load_series("q3_zscore_series.csv"),
        q1=data.load_csv("q1_volatility.csv"),
        journal_index=index,
    )
    return next(s for s in stages if s.key == "journal")


def test_negative_reception_latency_is_never_shown_as_a_measurement():
    event = "2026-11-23T18:50:00.500000Z"
    late = _journal_stage(_hit("2026-11-23T18:50:00.549100+00:00", event))
    assert late.values["latencia_recepcion_ms"] == 49.1
    early = _journal_stage(_hit("2026-11-23T18:50:00.400000+00:00", event))
    assert early.values["latencia_recepcion_ms"] == data.NEGATIVE_LATENCY
    assert "no fiable" in data.NEGATIVE_LATENCY and "L15" in data.NEGATIVE_LATENCY


# --- Mercado ----------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("gaps", "dups", "text"),
    [
        (4, 1, "4 huecos de trade_id · 1 duplicado"),
        (1, 2, "1 hueco de trade_id · 2 duplicados"),
        (0, 0, "0 huecos de trade_id · 0 duplicados"),
    ],
)
def test_capture_integrity_agrees_in_number(gaps, dups, text):
    assert claims.capture_integrity(SimpleNamespace(gaps=gaps, duplicates=dups)) == text


def test_one_hour_integrity_reads_singular_duplicate():
    cap = data.load_capture(_bundle(ONE_HOUR))
    assert cap.duplicates == 1
    assert claims.capture_integrity(cap).endswith("· 1 duplicado")


# --- Spark con la grabación de 2 min ---------------------------------------------------------------


def test_short_run_volatility_ranks_nothing_below_min_n():
    q1 = data.load_csv("q1_volatility.csv", _bundle(SHORT))
    assert (q1["n_returns"] < claims.MIN_N).all()
    text = claims.vol_answer(q1)
    assert text.startswith("Datos insuficientes") and "(máximo n = 12)" in text
    assert "DOGE" not in text and "12.15" not in text


def test_short_run_volatility_page_uses_q1_bars_and_one_gap_line():
    at = _app(SHORT, "vol")
    text = _plain(at)
    assert text.count("Ningún activo tiene una ventana de 5 min con n_obs ≥ 20") == 1
    assert "sin línea, hueco completo" not in text
    assert _figures(text)["ventanas con σ móvil"] == "0 / 63"
    (chart,) = at.get("plotly_chart")
    spec = json.loads(chart.proto.spec)
    (bars,) = spec["data"]
    assert bars["type"] == "bar"  # Q1 protagonista, no un eje vacío de x3
    assert all("pocos datos" in t for t in bars["text"])  # todos con n < 20, en gris
    # La anualizada ilustrativa no se calcula con n = 3.
    assert "DOGE sin dato (n = 3 < 20)" in text and "216%" not in text


def test_q1_bars_gray_only_below_min_n():
    q1 = data.load_csv("q1_volatility.csv", _bundle(ORIGINAL))
    fig = analytics.q1_bars(q1, height=200, bar_s=10)
    assert not any("pocos datos" in t for t in fig.data[0].text)  # DOGE tiene n = 29


def test_short_run_abrupt_count_is_sin_dato_not_zero():
    at = _app(SHORT, "abrupt", {"an_z_asset": "BTC-USD"})
    text = _plain(at)
    figures = _figures(text)
    assert figures["eventos |z| > 3 · BTC"] == "sin dato"
    assert figures["retornos evaluados · BTC"] == "0"
    assert "σ de hasta 30 retornos previos (mínimo 20)" in text


def test_original_run_abrupt_count_is_still_the_csv_value():
    by = data.load_csv("q3_abrupt_by_product.csv", _bundle(ORIGINAL)).set_index("product_id")
    at = _app(ORIGINAL, "abrupt", {"an_z_asset": "BTC-USD"})
    expected = claims.fmt_int(int(by.loc["BTC-USD", "n_abs_z_gt_3"]))
    assert _figures(_plain(at))["eventos |z| > 3 · BTC"] == expected


def test_short_run_crossovers_without_regime_are_a_dash():
    at = _app(SHORT, "trend")
    text = _plain(at)
    rows = re.findall(r"<td class='n'>(.*?)</td><td class='m'>(\d+) barras con régimen</td>", text)
    assert len(rows) == 5 and all(v == "—" and n == "0" for v, n in rows)


def test_original_run_crossovers_keep_their_counts():
    cross = data.load_csv("q5_crossovers.csv", _bundle(ORIGINAL))
    at = _app(ORIGINAL, "trend")
    rows = re.findall(
        r"<td class='n'>(.*?)</td><td class='m'>\d+ barras con régimen</td>", _plain(at)
    )
    assert sorted(rows) == sorted(claims.fmt_n(v) for v in cross["sma_crossovers"])


# --- Rendimiento: un cierre aislado también se dibuja ---------------------------------------------


def test_isolated_values_get_a_marker():
    t0 = datetime(2026, 12, 17, 19, 26, 10, tzinfo=UTC)
    frame = pd.DataFrame(
        {
            "product_id": ["DOGE-USD"] * 5,
            "bar_start": [t0 + timedelta(seconds=10 * i) for i in range(5)],
            "index_100": [100.0, None, 100.2, 100.1, None],
        }
    )
    fig = analytics._lines_fig(frame, "index_100", hover="")
    (trace,) = fig.data
    assert trace.mode == "lines+markers" and trace.connectgaps is False
    assert list(trace.marker.size) == [6, 0, 0, 0, 0]  # solo el 100 de la base, sin vecinos


def test_short_run_base_100_of_doge_is_drawn():
    x1 = data.load_extra_csv("x1_normalized.csv", _bundle(SHORT))
    fig = analytics._lines_fig(x1, "index_100", hover="")
    doge = next(t for t in fig.data if t.name == "DOGE")
    sizes = dict(zip(pd.to_datetime(doge.x), doge.marker.size, strict=True))  # UTC sin zona
    for alone in ("2026-12-17T19:26:10", "2026-12-17T19:26:30"):  # la base 100 y el siguiente
        assert sizes[pd.Timestamp(alone)] > 0
