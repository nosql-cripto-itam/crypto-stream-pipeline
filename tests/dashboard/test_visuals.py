"""Rediseño de presentación: cifras nuevas, diagramas SVG y garantía de no pedir nada a la red."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

pd = pytest.importorskip("pandas")
pytest.importorskip("streamlit")

from dashboard import claims, data, visuals  # noqa: E402
from dashboard import components as ui  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]


# --- Cifras nuevas de las vistas principales --------------------------------------------------


def test_market_answer_and_shares_come_from_the_capture():
    cap = data.load_capture()
    share = claims.asset_share(cap)
    assert round(sum(share.values()), 6) == 100
    assert round(share["BTC-USD"], 1) == 67.1 and round(share["DOGE-USD"], 1) == 0.7


def test_indexed_bps_starts_at_zero_and_keeps_gaps():
    bars = data.load_bars()
    idx = data.indexed_bps(bars)
    firsts = idx.dropna().groupby("product_id")["bps"].first()
    assert (firsts == 0).all()
    doge = idx[idx["product_id"] == "DOGE-USD"]
    assert doge["bps"].isna().sum() == 29  # las barras vacías de DOGE siguen vacías
    last = idx.dropna().groupby("product_id")["bps"].last()
    summary = data.market_summary(bars).set_index("product_id")
    for product, bps in last.items():
        assert bps == pytest.approx(summary.loc[product, "change_pct"] * 100)


def test_ticks_per_bar_sums_to_silver_and_keeps_empty_bars_empty():
    bars = data.load_bars()
    table = data.ticks_per_bar(bars)
    cap = data.load_capture()
    for product, n in cap.by_product.items():
        assert int(table[product].sum()) == n
    assert table["DOGE-USD"].isna().sum() >= 29
    assert table.index.is_monotonic_increasing


def test_activity_note_flags_incomplete_bars():
    text = claims.activity_note(10)
    assert "por hora del evento" in text and "snapshot" in text and "parcial" in text


def test_scenarios_follow_the_recorded_steps():
    cards = claims.scenario_cards(list(data.load_experiments().values()))
    assert [c["key"] for c in cards] == ["normal", "one", "two"]
    assert [(c["up"], c["total"], c["quorum"]) for c in cards] == [
        (3, 3, True),
        (2, 3, True),
        (1, 3, False),
    ]
    assert [c["pending"] for c in cards] == [0, 0, 960]
    assert round(cards[1]["down_s"]) == 70 and round(cards[2]["down_s"]) == 41
    assert cards[0]["basis"].startswith("sin nodetool")  # el «antes» es supuesto, y se dice
    assert claims.scenario_verdict(cards[1]) == "Hay quórum: se escribe, sin pendientes"
    assert "960 tickers esperan en el diario" in claims.scenario_verdict(cards[2])


def test_q3_scope_is_bounded_to_the_evaluated_sample():
    by = data.load_csv("q3_abrupt_by_product.csv")
    q1 = data.load_csv("q1_volatility.csv")
    meta = data.load_json(data.RESULTS / "analytics_meta.json")["q3"]
    text = claims.q3_scope(by, meta, q1)
    assert text.startswith("217 de 317 retornos tenían historia suficiente")
    assert "los otros 100 no se evaluaron" in text
    assert "317" not in claims.q3_scope(by, meta)


def test_trace_stations_quote_trace_md():
    etl = data.load_json(data.RESULTS / "etl_summary.json")
    st = claims.trace_stations(data.parse_trace_md(), etl)
    by = {s["key"]: s for s in st}
    assert [s["key"] for s in st] == [
        "coinbase",
        "journal",
        "cassandra",
        "silver",
        "gold",
        "result",
    ]
    assert by["coinbase"]["value"] == '"61285.26"'
    assert by["journal"]["value"] == "+47.5 ms" and "12 354" in by["journal"]["detail"]
    assert by["silver"]["value"] == "61285.260000000000000000"
    assert by["gold"]["value"] == "barra 18:52:40" and "253 ticks" in by["gold"]["detail"]
    assert "el evento es su cierre" in by["gold"]["detail"]
    assert by["result"]["value"] == "6.19 %" and "bajista" in by["result"]["detail"]


def test_trace_stations_refuse_a_trace_without_sections():
    sections = data.parse_trace_md()
    del sections[0]
    with pytest.raises(data.InvalidSource, match="sección 0"):
        claims.trace_stations(sections, {"bar_seconds": 10})


# --- Diagramas ----------------------------------------------------------------------------------


def _stations():
    etl = data.load_json(data.RESULTS / "etl_summary.json")
    return claims.trace_stations(data.parse_trace_md(), etl)


def test_journey_svg_draws_every_station_and_groups_spark():
    svg = visuals.journey_svg(_stations(), active="gold")
    assert svg.startswith("<svg") and svg.endswith("</svg>")
    for text in ("Evento", "Diario", "Fila", "Silver", "Gold", "Métricas", "+47.5 ms", "6.19 %"):
        assert f">{text}<" in svg
    assert svg.count(">Spark<") == 1  # silver y gold comparten corchete
    assert "\n\n" not in svg  # Markdown cortaría el SVG en una línea en blanco


def test_layers_svg_requires_one_link_per_connector():
    layers = [{"name": n, "value": "1", "unit": "u", "note": "x"} for n in ("A", "B")]
    assert ">A<" in visuals.layers_svg(layers, ["paso"])
    with pytest.raises(ValueError):
        visuals.layers_svg(layers, [])


def test_svg_text_is_escaped():
    evil = '<script>alert("x")</script>'
    st = [{"key": "a", "system": evil, "title": evil, "value": evil, "detail": evil}]
    svg = visuals.journey_svg(st)
    assert "<script>" not in svg and "&lt;script&gt;" in svg
    layers = [{"name": evil, "value": evil, "unit": evil, "note": evil}] * 2
    assert "<script>" not in visuals.layers_svg(layers, [evil])


def test_dashboard_never_points_to_the_network():
    """Sin URLs remotas en el marcado ni en el CSS: la demo debe funcionar sin conexión."""
    pattern = re.compile(r"https?://(?!127\.0\.0\.1|localhost)")
    offenders = []
    for path in (ROOT / "dashboard").rglob("*.py"):
        for n, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            if pattern.search(line):
                offenders.append(f"{path.relative_to(ROOT)}:{n}")
    assert offenders == []


def test_market_answer_does_not_repeat_the_rail_figures():
    cap = data.load_capture()
    text = claims.market_answer(cap)
    assert "5 criptoactivos" in text and "16 266" not in text
    assert claims.capture_integrity(cap) == "0 huecos de trade_id · 0 duplicados"


def test_scenario_count_names_stop_to_start_as_detenido():
    cards = claims.scenario_cards(list(data.load_experiments().values()))
    assert [claims.scenario_count(c) for c in cards] == [
        "3 de 3 nodos arriba",
        "2 de 3 nodos arriba · detenido 70 s",
        "1 de 3 nodos arriba · detenido 41 s",
    ]
    assert cards[0]["basis"] == "sin nodetool en este paso: estado supuesto"


def test_trace_answer_quotes_the_traced_event():
    text = claims.trace_answer(data.parse_trace_md())
    assert text == (
        "Sí. Una operación real de BTC-USD (trade_id 1144508450), del JSON de Coinbase a dos "
        "métricas de Spark."
    )


def test_layer_cards_subtract_only_rows_from_other_runs():
    etl = data.load_json(data.RESULTS / "etl_summary.json")
    layers, links = claims.layer_cards(etl)
    assert [x["value"] for x in layers] == ["16 504", "16 266", "16 266", "366"]
    assert links[0] == "−238 de otras corridas"
    assert "238 filas de otras corridas" in claims.outside_rows(etl)  # la misma cifra, dos frases
    broken = {**etl, "counts": {**etl["counts"], "bronze_all_runs": 16600}}
    with pytest.raises(data.InvalidSource, match="otras corridas suman 238"):
        claims.layer_cards(broken)


def test_journey_marks_the_active_station_with_a_halo():
    plain = visuals.journey_svg(_stations())
    marked = visuals.journey_svg(_stations(), active="gold")
    assert 'stroke-opacity="0.35"' in marked and 'stroke-opacity="0.35"' not in plain


def test_spark_answer_names_the_three_layers_with_their_counts():
    etl = data.load_json(data.RESULTS / "etl_summary.json")
    assert claims.spark_answer(etl) == (
        "En tres capas: bronze toma las 16 266 filas de la captura, silver las tipa en decimal y "
        "las limpia (0 duplicados, 0 en cuarentena) y gold las agrega en 366 barras de 10 s, de "
        "donde salen las cinco consultas."
    )


def test_svg_font_families_are_quoted():
    """Sin comillas, «Source Serif 4» invalida el atributo y el SVG cae a la fuente por omisión."""
    assert visuals.SERIF.startswith("'Source Serif'") and "'Source Serif 4'" in visuals.SERIF
    assert "font-family=\"'Source Serif'" in visuals.journey_svg(_stations())


def test_fmt_price_drops_padding_zeros_but_keeps_two_decimals():
    assert ui.fmt_price(73.2) == "$73.20"
    assert ui.fmt_price(0.9501) == "$0.9501"
    assert ui.fmt_price(61335.19) == "$61,335.19"
    assert ui.fmt_price(0.05714) == "$0.05714"


def test_eth_color_stays_away_from_the_failure_accent():
    assert ui.ASSET_COLORS["ETH-USD"].lower() != ui.ACCENT.lower()
    assert ui.ASSET_COLORS["ETH-USD"] == "#9e5cad"


def test_timeline_pending_line_breaks_between_experiments_and_mutes_zero_segments():
    from dashboard.views import resilience

    exps = data.load_experiments()
    svg = resilience.fault_timeline_svg(exps, ("960", "0"))
    assert "<polyline" not in svg  # una línea continua cruzaría el hueco «sin registro»
    segs = re.findall(
        r'<line x1="([\d.]+)" y1="[\d.]+" x2="([\d.]+)" y2="[\d.]+" stroke="([^"]+)" stroke-width="1.5" stroke-dasharray="4 4"/>',
        svg,
    )
    assert (
        segs
        and any(c == ui.AXIS for *_, c in segs)
        and any(c.startswith("rgba(255,106,61") for *_, c in segs)
    )
    gap = re.search(r'<text x="([\d.]+)"[^>]*class="gap">sin registro', svg)
    gx = float(gap.group(1))
    assert not any(float(a) < gx < float(b) for a, b, _ in segs)


def test_timeline_without_reconciliation_keeps_lanes_and_says_so():
    from dashboard.views import resilience

    svg = resilience.fault_timeline_svg(data.load_experiments(), None)
    assert "reconciliación no disponible" in svg and "70 s con 1 caído" in svg
