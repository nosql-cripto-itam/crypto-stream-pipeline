"""Frases de la vista Spark por pregunta: salen de los CSV de Spark y nunca rellenan con cero.

Con datos sintéticos se fija qué se afirma con cada dato (y que, con datos insuficientes, la frase
dice «insuficiente»); contra las dos corridas versionadas, que las cifras de la frase son las de
la celda del CSV.
"""

from __future__ import annotations

import json
import math
from pathlib import Path

import pytest

pd = pytest.importorskip("pandas")
pytest.importorskip("streamlit")

from dashboard import claims, data, runs  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
P3 = ["BTC-USD", "ETH-USD", "DOGE-USD"]


def _square(values: dict[tuple[str, str], float], diag: float, order=P3) -> pd.DataFrame:
    frame = pd.DataFrame(diag, index=order, columns=order, dtype=float)
    for (a, b), v in values.items():
        frame.loc[a, b] = v
        frame.loc[b, a] = v
    frame.index.name = "product_id"
    return frame


def _corr_inputs(n_doge: int = 50):
    corr = _square(
        {("BTC-USD", "ETH-USD"): 0.9, ("BTC-USD", "DOGE-USD"): 0.4, ("ETH-USD", "DOGE-USD"): 0.6},
        1.0,
    )
    pair_n = _square(
        {
            ("BTC-USD", "ETH-USD"): 80,
            ("BTC-USD", "DOGE-USD"): n_doge,
            ("ETH-USD", "DOGE-USD"): n_doge,
        },
        80,
    )
    return corr, pair_n


# --- Correlación ---------------------------------------------------------------------------------


def test_corr_answer_names_both_extremes_with_their_n():
    corr, pair_n = _corr_inputs()
    text = claims.corr_answer(corr, pair_n)
    assert "BTC–ETH (ρ = 0.90, n = 80) es el par más correlacionado" in text
    assert "BTC–DOGE (ρ = 0.40, n = 50) el menos" in text
    assert text.startswith("En esta ventana")
    assert "Por frecuencia" not in text  # sin x4 no se dice nada de otras frecuencias


def test_corr_answer_ignores_thin_pairs_and_says_insufficient_when_too_few():
    corr, pair_n = _corr_inputs(n_doge=12)  # solo el par BTC y ETH llega a n ≥ 20
    text = claims.corr_answer(corr, pair_n)
    assert claims.INSUFFICIENT in text
    assert "ρ =" not in text and " 0." not in text  # ni un coeficiente inventado ni un cero


def test_corr_answer_reads_the_row_a_column_b_cell_verbatim():
    corr, pair_n = _corr_inputs()
    corr.loc["ETH-USD", "BTC-USD"] = 0.95  # la simétrica distinta no se promedia ni se usa
    assert "ρ = 0.90" in claims.corr_answer(corr, pair_n)


def test_matrix_pairs_keep_nulls_as_nan_not_zero():
    corr, pair_n = _corr_inputs()
    corr.loc["BTC-USD", "DOGE-USD"] = float("nan")
    pairs = claims.matrix_pairs(corr, pair_n)
    doge = next(p for p in pairs if p[:2] == ("BTC-USD", "DOGE-USD"))
    assert math.isnan(doge[2])
    assert claims.extreme_pairs(pairs)[1][:2] == ("ETH-USD", "DOGE-USD")


def _by_freq(n60: int = 12) -> pd.DataFrame:
    rows = []
    for freq, n, rhos in [(10, 80, (0.9, 0.4, 0.6)), (30, 40, (0.85, 0.5, 0.55)),
                          (60, n60, (0.8, 0.45, 0.7))]:  # fmt: skip
        for (a, b), rho in zip(
            [("BTC-USD", "ETH-USD"), ("BTC-USD", "DOGE-USD"), ("ETH-USD", "DOGE-USD")],
            rhos,
            strict=True,
        ):
            rows.append({"freq_s": freq, "product_a": a, "product_b": b, "n_obs": n, "corr": rho})
    return pd.DataFrame(rows)


def test_freq_clause_lists_the_pair_side_by_side_and_marks_thin_frequencies():
    clause = claims.freq_clause(_by_freq(), "BTC-USD", "ETH-USD")
    assert "10 s 0.90 (n = 80)" in clause and "30 s 0.85 (n = 40)" in clause
    assert "60 s insuficiente (n = 12 < 20)" in clause
    corr, pair_n = _corr_inputs()
    assert clause in claims.corr_answer(corr, pair_n, _by_freq())


def test_freq_clause_finds_the_pair_in_either_order():
    clause = claims.freq_clause(_by_freq(n60=30), "ETH-USD", "BTC-USD")
    assert "60 s 0.80 (n = 30)" in clause


def test_freq_answer_and_its_insufficient_case():
    assert "con cubetas de 30 s, BTC–ETH (ρ = 0.85, n = 40)" in claims.freq_answer(_by_freq(), 30)
    thin = claims.freq_answer(_by_freq(), 60)
    assert claims.INSUFFICIENT in thin and "máximo n = 12" in thin


def test_rolling_corr_answer_counts_windows_and_never_fills():
    t = pd.date_range("2026-12-17 17:00", periods=5, freq="10s", tz="UTC")
    sub = pd.DataFrame({"bar_start": t, "n_obs": [5, 10, 20, 25, 30],
                        "corr": [None, None, 0.61, 0.7, 0.93]})  # fmt: skip
    text = claims.rolling_corr_answer(sub, "BTC-USD", "ETH-USD")
    assert "3 de 5 ventanas de 5 min" in text and "de 0.61 a 0.93" in text
    assert claims.rolling_coverage(sub, "corr") == (3, 5)
    empty = claims.rolling_corr_answer(sub.assign(corr=None), "BTC-USD", "ETH-USD")
    assert claims.INSUFFICIENT in empty and "0.00" not in empty


# --- Volatilidad, rendimiento, liquidez --------------------------------------------------------


def test_vol_answer_and_insufficient():
    q1 = pd.DataFrame({"product_id": P3, "n_returns": [72, 72, 9],
                       "std_10s": [0.0002, 0.0003, 0.0005]})  # fmt: skip
    text = claims.vol_answer(q1)
    # DOGE (n = 9 < MIN_N) no compite aunque tenga la sigma mayor: se dice que quedó fuera.
    assert "ETH (σ = 3.00 bps, n = 72) tuvo la mayor" in text
    assert "BTC (σ = 2.00 bps, n = 72) la menor" in text
    assert text.endswith("menos de 20 retornos: DOGE (n = 9).")
    one = q1.assign(std_10s=[0.0002, None, None])
    assert claims.INSUFFICIENT in claims.vol_answer(one)
    # Todos bajo el mínimo (la grabación de 2 min): no se nombra mayor ni menor.
    thin = q1.assign(n_returns=[12, 12, 3])
    text = claims.vol_answer(thin)
    assert text.startswith("Datos insuficientes") and "(máximo n = 12)" in text
    assert "DOGE" not in text and "tuvo la mayor" not in text


def test_activity_answer_says_messages_not_volume():
    x5 = pd.DataFrame({"product_id": P3, "corr_ticks_absret": [0.5, 0.2, None]})
    text = claims.activity_answer(x5)
    assert "Mensajes ticker por barra" in text and "no volumen" in text
    assert "de 0.20 (ETH) a 0.50 (BTC)" in text and "1 activos sin barras" in text
    assert claims.INSUFFICIENT in claims.activity_answer(x5.assign(corr_ticks_absret=None))


def _x1() -> pd.DataFrame:
    t = pd.date_range("2026-12-17 17:00", periods=3, freq="10s", tz="UTC")
    return pd.DataFrame({
        "product_id": ["BTC-USD"] * 3 + ["ETH-USD"] * 3,
        "bar_start": list(t) * 2,
        "index_100": [100.0, 100.5, None, 100.0, 99.0, 99.4],  # el último de BTC es nulo
    })  # fmt: skip


def test_perf_answer_uses_the_last_non_null_index_and_the_deepest_drawdown():
    x6 = pd.DataFrame({
        "product_id": ["BTC-USD", "ETH-USD"], "max_drawdown_pct": [-0.2, -1.0],
        "peak_bar_start": ["2026-12-17T17:00:00", "2026-12-17T17:08:10"],
        "trough_bar_start": ["2026-12-17T17:00:10", "2026-12-17T17:58:40"],
    })  # fmt: skip
    ends = claims.last_index(_x1())
    assert ends["BTC-USD"][0] == 100.5  # no 0 ni el nulo final
    text = claims.perf_answer(_x1(), x6)
    assert "BTC terminó más arriba (100.50) y ETH más abajo (99.40)" in text
    assert "ETH: -1.00 % (de 17:08 a 17:58 UTC)" in text
    assert "caída" not in claims.perf_answer(_x1())  # sin x6 no se habla de caídas
    only_btc = _x1()[_x1()["product_id"] == "BTC-USD"]
    assert claims.INSUFFICIENT in claims.perf_answer(only_btc)


def test_liquidity_answer_and_insufficient():
    q4 = pd.DataFrame({"product_id": P3, "n_quotes": [10915, 1486, 0],
                       "median_bps": [0.00326, 0.69, None]})  # fmt: skip
    text = claims.liquidity_answer(q4)
    assert "BTC tuvo el spread mediano más ajustado (0.0033 bps, n = 10 915 cotizaciones)" in text
    assert "ETH el más amplio (0.69 bps, n = 1 486)" in text
    assert claims.INSUFFICIENT in claims.liquidity_answer(q4.iloc[:1])


# --- Movimientos abruptos y tendencias ---------------------------------------------------------

META_Q3 = {"window_rows": 30, "min_obs": 20, "threshold": 3.0}


def _q3(exceeded=(0, 0, 0), scored=(52, 52, 9)):
    by = pd.DataFrame({"product_id": P3, "n_scored": list(scored),
                       "n_abs_z_gt_3": list(exceeded), "max_abs_z": [2.5, 5.05, 2.2]})  # fmt: skip
    q1 = pd.DataFrame({"product_id": P3, "n_returns": [72, 72, 29]})
    return by, q1


def test_abrupt_answer_distinguishes_evaluated_from_not_evaluated():
    by, q1 = _q3()
    text = claims.abrupt_answer(by, META_Q3, q1)
    assert "ninguno de los 113 retornos evaluados superó |z| > 3" in text
    assert "Otros 60 retornos no se evaluaron (sin 20 retornos previos o con σ previa 0)" in text
    by, q1 = _q3(exceeded=(0, 2, 0))
    text = claims.abrupt_answer(by, META_Q3, q1)
    assert "2 de 113 retornos evaluados superaron |z| > 3 (el mayor, |z| = 5.05 en ETH)" in text


def test_abrupt_answer_without_scored_returns_is_insufficient():
    by, q1 = _q3(scored=(0, 0, 0))
    text = claims.abrupt_answer(by.assign(max_abs_z=None), META_Q3, q1)
    assert text.startswith("Insuficiente") and "ningún retorno" in text


def test_abrupt_asset_counts():
    by, q1 = _q3(exceeded=(0, 2, 0))
    k = claims.abrupt_asset_counts(by, q1, "DOGE-USD")
    assert k == {"scored": 9, "total": 29, "unscored": 20, "exceeded": 0, "max_abs_z": 2.2}
    assert claims.abrupt_asset_counts(by, None, "DOGE-USD")["unscored"] is None


def test_trend_answer_describes_without_predicting():
    cross = pd.DataFrame({"product_id": ["BTC-USD", "DOGE-USD"], "n_regime_bars": [56, 0],
                          "sma_crossovers": [7, 0], "sma_up": [3, 0], "sma_down": [4, 0],
                          "ema_crossovers": [4, 0]})  # fmt: skip
    meta = {"fast": 6, "slow": 18}
    text = claims.trend_answer(cross, meta, "BTC-USD")
    assert "la SMA6 cruzó a la SMA18 7 veces (3 al alza, 4 a la baja) en 56 barras" in text
    assert "no anticipa" in text
    assert "EMA6 cruzó a la EMA18 4 veces" in claims.trend_answer(cross, meta, "BTC-USD", "EMA")
    assert claims.INSUFFICIENT in claims.trend_answer(cross, meta, "DOGE-USD")


# --- Contra las corridas versionadas -----------------------------------------------------------


def _bundles() -> list[runs.RunBundle]:
    return runs.discover(ROOT)[0]


def _rows(path: Path) -> list[dict[str, str]]:
    return data.csv_rows(path)


@pytest.mark.parametrize("bundle", _bundles(), ids=lambda b: b.run_id)
def test_corr_answer_numbers_are_the_csv_cells(bundle):
    """El par más y menos correlacionado (n ≥ 20) se busca aquí sobre el texto del CSV."""
    res = data.resolve(bundle).results
    corr_rows = {r["product_id"]: r for r in _rows(res / "q2_correlation.csv")}
    n_rows = {r["product_id"]: r for r in _rows(res / "q2_pair_n.csv")}
    order = list(corr_rows)
    pairs = [
        (a, b, float(corr_rows[a][b]), int(n_rows[a][b]))
        for i, a in enumerate(order)
        for b in order[i + 1 :]
        if int(n_rows[a][b]) >= claims.MIN_N
    ]
    corr = data.load_csv("q2_correlation.csv", bundle).set_index("product_id")
    pair_n = data.load_csv("q2_pair_n.csv", bundle).set_index("product_id")
    text = claims.corr_answer(corr, pair_n)
    if len(pairs) < 2:  # captura corta: la frase dice «insuficientes» y no nombra pares
        assert text.startswith("Datos insuficientes") and "ρ =" not in text
        return
    hi, lo = max(pairs, key=lambda p: p[2]), min(pairs, key=lambda p: p[2])
    for a, b, rho, n in (hi, lo):
        assert f"{claims.pair_label(a, b)} (ρ = {rho:.2f}, n = {claims.fmt_int(n)})" in text


@pytest.mark.parametrize("bundle", _bundles(), ids=lambda b: b.run_id)
def test_extras_of_each_run_load_and_x4_at_10s_matches_q2(bundle):
    x4 = data.load_extra_csv("x4_corr_by_freq.csv", bundle)
    corr = data.load_csv("q2_correlation.csv", bundle).set_index("product_id")
    for a, b, rho, _ in claims.freq_pairs(x4, 10):
        assert rho == pytest.approx(corr.loc[a, b], abs=1e-12)  # mismo cálculo salvo redondeo
    for name in data.EXTRA_CSV_CONTRACT:
        frame = data.load_extra_csv(name, bundle)
        assert not frame.empty
    meta = data.load_extra_json(bundle=bundle)
    assert meta["ingest_run_id"] == bundle.run_id


def test_scope_line_and_page_answer_of_the_original_run():
    etl = json.loads((ROOT / "results" / "etl_summary.json").read_text(encoding="utf-8"))
    line = claims.scope_line(etl, "Captura de 12 min · 23 nov 2026")
    assert line.startswith("Captura de 12 min · 23 nov 2026 · collect-20261123T184518Z · eventos")
    assert "366 barras de 10 s" in line and "Spark 3.5.8" in line
    assert "366 barras de 10 s, de donde salen las preguntas" in claims.spark_questions_answer(etl)


# --- Carga de extras -----------------------------------------------------------------------------


def test_run_without_extras_raises_extra_missing_not_invalid():
    with pytest.raises(data.ExtraMissing):
        data.load_extra_csv("x1_normalized.csv", runs.DEFAULT_BUNDLE)
    assert not issubclass(data.InvalidSource, data.ExtraMissing)


def test_broken_extra_is_invalid_source(tmp_path):
    import dataclasses

    (tmp_path / "x6_drawdown.csv").write_text("product_id,n_bars\nBTC-USD,3\n", encoding="utf-8")
    bundle = dataclasses.replace(runs.DEFAULT_BUNDLE, extra=tmp_path)
    with pytest.raises(data.InvalidSource) as err:
        data.load_extra_csv("x6_drawdown.csv", bundle)
    assert not isinstance(err.value, data.ExtraMissing)
    with pytest.raises(data.ExtraMissing):  # archivo ausente en un directorio que sí existe
        data.load_extra_csv("x1_normalized.csv", bundle)


# --- Nulos: «sin dato», nunca 0 ni «nan» ----------------------------------------------------------


def test_null_formatters_say_sin_dato():
    assert claims.fmt_n(None) == claims.fmt_n(float("nan")) == "sin dato"
    assert claims.fmt_n(1562) == "1 562"
    assert claims.fmt_num(float("nan"), ".2f", " bps") == "sin dato"
    assert claims.fmt_num(0.000123 * 1e4, ".2f", " bps") == "1.23 bps"
    assert claims.fmt_num(0.0, ".2f") == "0.00"  # un cero real sigue siendo cero
    assert claims.fmt_hhmm(pd.NaT) == claims.fmt_hhmm(None) == "sin dato"
    assert claims.fmt_hhmm(pd.Timestamp("2026-12-17T17:53:50Z")) == "17:53"


def test_matrix_pairs_keep_null_n_as_none_and_skip_it():
    corr, pair_n = _corr_inputs()
    pair_n.loc["BTC-USD", "DOGE-USD"] = float("nan")
    pairs = claims.matrix_pairs(corr, pair_n)
    doge = next(p for p in pairs if p[:2] == ("BTC-USD", "DOGE-USD"))
    assert doge[3] is None  # n nulo no es 0
    hi, lo = claims.extreme_pairs(pairs)
    assert ("BTC-USD", "DOGE-USD") not in {hi[:2], lo[:2]}  # sin n no se compara


def test_freq_pairs_with_null_n_say_sin_dato():
    x4 = _by_freq()
    x4.loc[(x4["freq_s"] == 30) & (x4["product_b"] == "ETH-USD"), "n_obs"] = float("nan")
    pairs = claims.freq_pairs(x4, 30)
    assert next(p for p in pairs if p[1] == "ETH-USD")[3] is None
    clause = claims.freq_clause(x4, "BTC-USD", "ETH-USD")
    assert "30 s insuficiente (sin dato)" in clause and "nan" not in clause
    x4["n_obs"] = float("nan")
    text = claims.freq_answer(x4, 60)
    assert "n sin dato" in text and "nan" not in text and "n = 0" not in text


# --- Volatilidad móvil por activo -----------------------------------------------------------------


def _x3(rows) -> pd.DataFrame:
    return pd.DataFrame(rows, columns=["product_id", "bar_start", "n_obs", "std_10s"])


def test_rolling_gap_lines_name_only_assets_without_windows():
    t = [pd.Timestamp("2026-11-23T18:45:00Z") + pd.Timedelta(seconds=10 * i) for i in range(3)]
    x3 = _x3(
        [("BTC-USD", t[0], 19, None), ("BTC-USD", t[1], 20, 2e-4), ("BTC-USD", t[2], 21, 3e-4),
         ("DOGE-USD", t[0], 9, None), ("DOGE-USD", t[1], 16, None), ("DOGE-USD", t[2], 12, None)]
    )  # fmt: skip
    by = claims.rolling_by_asset(x3, "std_10s")
    assert by["BTC-USD"] == {"ok": 2, "total": 3, "last": t[2], "max_n_obs": 21}
    assert by["DOGE-USD"]["ok"] == 0 and by["DOGE-USD"]["last"] is None
    assert claims.rolling_gap_lines(x3, "std_10s") == [
        "DOGE: ninguna ventana de 5 min con n_obs ≥ 20 (máximo 16); sin línea, hueco completo."
    ]


def test_original_run_x3_has_doge_without_windows():
    bundle = next(b for b in runs.discover(ROOT)[0] if b.run_id == "collect-20261123T184518Z")
    x3 = data.load_extra_csv("x3_rolling_vol.csv", bundle)
    lines = claims.rolling_gap_lines(x3, "std_10s")
    assert len(lines) == 1 and lines[0].startswith("DOGE: ninguna ventana de 5 min")


# --- Linaje: el spread y la correlación por frecuencia salen de silver -----------------------------


def test_page_answer_names_silver_for_spread_and_frequency():
    etl = json.loads((ROOT / "results" / "etl_summary.json").read_text(encoding="utf-8"))
    text = claims.spark_questions_answer(etl)
    assert text.startswith("Bronze lee de Cassandra las 16 266 filas de la corrida")
    assert "(spread y correlación por frecuencia, de silver)" in text
