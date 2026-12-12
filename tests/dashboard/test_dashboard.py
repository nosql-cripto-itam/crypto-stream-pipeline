"""Pruebas del tablero: fidelidad con la evidencia, regla de «en vivo» y degradación sin servicios.

Requieren el grupo `dashboard` (`uv run --group dashboard pytest tests/dashboard`);
sin él se omiten.
"""

from __future__ import annotations

import json
import os
import re
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

pd = pytest.importorskip("pandas")
pytest.importorskip("streamlit")

from dashboard import data, live  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
APP = str(ROOT / "dashboard" / "app.py")
NOW = datetime(2026, 11, 23, 23, 0, tzinfo=UTC)
UNREACHABLE = "127.0.0.1:1,127.0.0.1:2,127.0.0.1:3"


# --- Regla de frescura y modo ---------------------------------------------------------------


@pytest.mark.parametrize(
    ("age_s", "expected"),
    [(0, data.Freshness.LIVE), (14, data.Freshness.LIVE), (15, data.Freshness.LIVE),
     (16, data.Freshness.STALE), (3600, data.Freshness.STALE)],
)  # fmt: skip
def test_freshness_boundaries(age_s, expected):
    state, age = data.classify_freshness(NOW - timedelta(seconds=age_s), NOW)
    assert state is expected
    assert age == pytest.approx(age_s)


def test_freshness_none_and_future():
    assert data.classify_freshness(None, NOW)[0] is data.Freshness.NONE
    # Un reloj adelantado no convierte una marca en «vivo».
    assert data.classify_freshness(NOW + timedelta(minutes=5), NOW)[0] is data.Freshness.STALE
    # Sin zona = UTC (así entrega el driver los `timestamp`).
    naive = (NOW - timedelta(seconds=3)).replace(tzinfo=None)
    assert data.classify_freshness(naive, NOW)[0] is data.Freshness.LIVE


def test_recorded_timestamps_never_live():
    cap = data.load_capture()
    for moment in (cap.start, cap.end):
        assert data.classify_freshness(moment, datetime.now(UTC))[0] is not data.Freshness.LIVE


def test_overall_mode_is_conservative():
    live, stale = data.Freshness.LIVE, data.Freshness.STALE
    mode = data.overall_mode
    assert (
        mode(forced_recorded=True, cassandra_ok=True, collector=live, newest_tick=live).kind
        == "recorded"
    )
    assert (
        mode(forced_recorded=False, cassandra_ok=False, collector=live, newest_tick=live).kind
        == "recorded"
    )
    assert (
        mode(forced_recorded=False, cassandra_ok=True, collector=live, newest_tick=stale).kind
        == "connected"
    )
    assert (
        mode(forced_recorded=False, cassandra_ok=True, collector=stale, newest_tick=live).kind
        == "connected"
    )
    assert (
        mode(forced_recorded=False, cassandra_ok=True, collector=live, newest_tick=live).kind
        == "live"
    )


# --- Experimentos de falla ------------------------------------------------------------------


def test_experiment_one_steps():
    exp = data.parse_fault_log(data.EVIDENCE / "cassandra_node_down.txt")
    kinds = [s.kind for s in exp.steps]
    assert kinds[:5] == ["baseline", "stop", "during", "start", "healthy"]
    stop = exp.steps[1]
    assert stop.nodes_named == ["cb-cassandra-3"]
    assert stop.node_state["cb-cassandra-3"] == "down" and stop.quorum_ok
    assert ("DN", "172.22.0.4") in stop.nodetool  # confirmación de nodetool
    counters = [s.counters for s in exp.steps if s.counters]
    assert counters[0]["written"] == 1305 and counters[1]["written"] == 3010
    assert all(c["pending"] == 0 and c["retries"] == 0 for c in counters)
    assert exp.steps[-1].nodes_up == 3


def test_experiment_two_steps():
    exp = data.parse_fault_log(data.EVIDENCE / "cassandra_two_nodes_down.txt")
    stop = next(s for s in exp.steps if s.kind == "stop")
    assert set(stop.nodes_named) == {"cb-cassandra-2", "cb-cassandra-3"}
    assert stop.nodes_up == 1 and not stop.quorum_ok
    during = next(s for s in exp.steps if s.kind == "during")
    assert during.counters["pending"] == 675 and not during.quorum_ok
    healthy = next(s for s in exp.steps if s.kind == "healthy")
    assert healthy.counters["pending"] == 960 and healthy.quorum_ok
    # Los registros del colector están en hora local (UTC-6); se llevan a UTC.
    assert healthy.counters_at == datetime(2026, 11, 23, 18, 51, 14, tzinfo=UTC)


def test_reconcile_matches_evidence():
    rec = data.load_reconcile()
    assert int(rec["missing_before"].sum()) == 960
    assert int(rec["missing_after"].sum()) == 0
    assert int(rec["journal"].sum()) == 16266


# --- Fidelidad con results/ -----------------------------------------------------------------


def test_capture_summary_matches_evidence():
    cap = data.load_capture()
    assert cap.run_id == "collect-20261123T184518Z"
    assert cap.valid_tickers == 16266 and cap.journal_lines == 19862
    assert cap.gaps == 0 and cap.duplicates == 0 and cap.pending_for_replay == 960
    assert sum(cap.by_product.values()) == 16266


def test_market_summary_reads_bars_without_filling():
    bars = data.load_bars()
    assert len(bars) == 366
    summary = data.market_summary(bars).set_index("product_id")
    raw = [r for r in data.csv_rows(data.RESULTS / "bars_10s.csv") if r["product_id"] == "BTC-USD"]
    closes = [r["close"] for r in raw if r["close"]]
    assert summary.loc["BTC-USD", "last_close"] == float(closes[-1])
    assert summary.loc["BTC-USD", "first_close"] == float(closes[0])
    assert summary.loc["BTC-USD", "n_ticks"] == 10915
    # DOGE tiene barras vacías: se cuentan solo las que tienen cierre.
    assert summary.loc["DOGE-USD", "n_bars"] == sum(
        1
        for r in data.csv_rows(data.RESULTS / "bars_10s.csv")
        if r["product_id"] == "DOGE-USD" and r["close"]
    )


@pytest.mark.parametrize(
    "name",
    ["q1_volatility.csv", "q2_correlation.csv", "q2_pair_n.csv", "q3_abrupt_by_product.csv",
     "q4_spread_vs_vol.csv", "q5_crossovers.csv"],
)  # fmt: skip
def test_analytics_tables_are_read_verbatim(name):
    frame = data.load_csv(name)
    rows = data.csv_rows(data.RESULTS / name)
    assert len(frame) == len(rows)
    for i, row in enumerate(rows):
        for key, value in row.items():
            got = frame.iloc[i][key]
            if re.fullmatch(r"-?[\d.e+-]+", value or ""):
                assert float(got) == float(value), (name, key)
            else:
                assert str(got) == value, (name, key)


# --- Traza ----------------------------------------------------------------------------------


def test_trace_md_parsed():
    sec = data.parse_trace_md()
    raw = json.loads(sec[1].code)
    assert raw["trade_id"] == 1144508450 and raw["price"] == "61285.26"
    journal = json.loads(sec[0].code)
    assert journal["raw"] == sec[1].code  # el payload del diario es el mismo texto
    assert sec[2].table["ingest_run_id"] == "collect-20261123T184518Z"
    assert sec[4].table["close"].startswith("61285.26")
    metrics = data.trace_metrics(sec)
    assert metrics == {
        "n_returns": 72, "std_10s": 0.0002310835, "share_var_pct": 6.19, "share_rv_pct": 5.73,
        "sma_fast": 61318.2733, "sma_slow": 61340.3378, "regime_sma": -1,
    }  # fmt: skip


def _trace(product, trade_id, **kw):
    return data.trace_event(
        product,
        trade_id,
        capture=data.load_capture(),
        bars=data.load_bars(),
        q5=data.load_series("q5_ma_series.csv"),
        q3=data.load_series("q3_zscore_series.csv"),
        q1=data.load_csv("q1_volatility.csv"),
        **kw,
    )


def test_trace_engine_from_committed_files_only():
    """Sin data/ ni Cassandra: gold y métricas salen de results/ y coinciden con TRACE.md."""
    missing = lambda *_: (_ for _ in ()).throw(data.SourceMissing("sin lago"))  # noqa: E731
    result = _trace(
        "BTC-USD", 1144508450, journal_index=None, journal_error="sin diario", silver_reader=missing
    )
    stages = {s.key: s for s in result}
    assert not stages["journal"].available and not stages["cassandra"].available
    assert not stages["silver"].available
    gold, metrics = stages["gold"].values, stages["metrics"].values
    trace = data.parse_trace_md()
    assert gold["bar_start"].startswith(trace[4].table["bar_start"])
    assert gold["last_trade_id"] == 1144508450 and gold["n_ticks"] == 253
    assert gold["log_return"] == pytest.approx(float(trace[4].table["log_return"]), rel=1e-12)
    assert metrics["q1_aporte_varianza_pct"] == 6.19
    assert metrics["q1_aporte_suma_cuadrados_pct"] == 5.73
    assert metrics["q1_std_10s_recalculada"] == pytest.approx(metrics["q1_std_10s_csv"], rel=1e-9)
    assert round(metrics["q5_sma6"], 4) == 61318.2733 and metrics["q5_regimen"] == -1


def test_trace_rejects_events_outside_capture():
    with pytest.raises(data.SourceMissing, match="no pertenece a la captura"):
        _trace("BTC-USD", 1, journal_index=None)


def test_trace_engine_with_local_journal_and_lake():
    try:
        index = data.build_journal_index(data.journal_dir())
    except data.SourceMissing:
        pytest.skip("data/journal no está en este equipo (no se versiona)")
    stages = {s.key: s for s in _trace("BTC-USD", 1144508450, journal_index=index)}
    trace = data.parse_trace_md()
    journal = json.loads(trace[0].code)
    assert stages["journal"].raw == journal["raw"]
    assert stages["journal"].values["latencia_recepcion_ms"] == 47.5
    if stages["silver"].available:
        assert stages["silver"].values["rel_spread_bps"] == trace[3].table["rel_spread_bps"]


# --- Servicios ausentes ---------------------------------------------------------------------


def test_probe_unreachable(monkeypatch):
    monkeypatch.setenv("CB_CASSANDRA_HOSTS", UNREACHABLE)
    assert not any(n.reachable for n in live.probe_nodes(timeout=0.2))


def test_missing_credentials_is_clean(monkeypatch):
    monkeypatch.setattr(data.config, "load_dotenv", lambda *_: None)
    monkeypatch.delenv("CB_MONITOR_PASSWORD", raising=False)
    client = live.LiveClient()
    # cb_analytics sí puede tener contraseña (de un `.env` que otra prueba cargó): sin red (R08).
    monkeypatch.setattr(client, "_connect", lambda u, p: (_ for _ in ()).throw(OSError("sin red")))
    snap = client.observe([])
    assert snap.status_error == "Falta CB_MONITOR_PASSWORD (ver .env.example)"
    assert snap.status is None and not snap.observation_ok


def test_admin_role_is_refused():
    with pytest.raises(ValueError, match="rol no permitido"):
        live.LiveClient().session("admin")


def test_describe_error_hides_details():
    class NoHostAvailable(Exception):
        pass

    secret = "contraseña-super-secreta"
    assert secret not in data.describe_error(NoHostAvailable(secret))
    assert secret not in data.describe_error(RuntimeError(secret))


def test_missing_evidence_file(tmp_path):
    with pytest.raises(data.SourceMissing, match="No se encontró"):
        data.parse_fault_log(tmp_path / "no_existe.txt")


def test_capture_report_from_another_run_is_rejected(monkeypatch, tmp_path):
    """El resumen de captura junta el reporte del colector y el ETL: deben ser la misma corrida."""
    report = json.loads(data.CAPTURE_REPORT.read_text(encoding="utf-8"))
    report["run_id"] = "collect-otra-corrida"
    other = tmp_path / "collect.json"
    other.write_text(json.dumps(report), encoding="utf-8")
    monkeypatch.setattr(data, "CAPTURE_REPORT", other)
    with pytest.raises(data.SourceMissing, match=r"collect-otra-corrida.*analizó"):
        data.load_capture()


def test_no_destructive_code_in_dashboard():
    """El tablero no ejecuta procesos, no habla con Docker y no escribe en Cassandra."""
    source = "\n".join(p.read_text(encoding="utf-8") for p in (ROOT / "dashboard").rglob("*.py"))
    for pattern in (r"\bsubprocess\b", r"os\.system", r"import docker", r"[\"']docker[\"']\s*,",
                    r"\bINSERT\s+INTO\b", r"\bUPDATE\s+\w+\s+SET\b", r"\bDELETE\s+FROM\b",
                    r"\bDROP\s+(TABLE|KEYSPACE)\b", r"\bTRUNCATE\b",
                    r"credentials\(\"admin\"\)"):  # fmt: skip
        assert not re.search(pattern, source), pattern


# --- La aplicación completa (Streamlit AppTest, sin navegador) -------------------------------

PAGES = ["views/market.py", "views/resilience.py", "views/analytics.py", "views/trace.py"]


def _run(page: str, *, forced: bool):
    import streamlit as st
    from streamlit.testing.v1 import AppTest

    st.cache_data.clear()
    st.cache_resource.clear()
    at = AppTest.from_file(APP, default_timeout=60)
    at.session_state["forced_recorded"] = forced
    at.run()
    if page != PAGES[0]:
        at.switch_page(page).run()
    return at


def _header(at) -> str:
    return next(m.value for m in at.markdown if '<div class="cc-top">' in m.value)


def _all_text(at) -> str:
    return " ".join(m.value for m in at.markdown)


@pytest.mark.parametrize("page", PAGES)
def test_pages_render_in_forced_recorded_mode(page):
    at = _run(page, forced=True)
    assert not at.exception
    header = _header(at)
    assert "GRABADO" in header and "EN VIVO" not in header
    assert "HISTÓRICO" in _all_text(at) or "VERIFICADO" in _all_text(at)


@pytest.mark.parametrize("page", PAGES)
def test_pages_render_with_cassandra_unreachable(page, monkeypatch):
    monkeypatch.setenv("CB_CASSANDRA_HOSTS", UNREACHABLE)
    at = _run(page, forced=False)
    assert not at.exception
    header = _header(at)
    assert "GRABADO" in header and "ningún puerto CQL responde" in header


def test_missing_evidence_degrades_only_its_panel(monkeypatch, tmp_path):
    monkeypatch.setattr(data, "EVIDENCE", tmp_path)
    monkeypatch.setattr(data, "CAPTURE_REPORT", tmp_path / "collect_x.json")
    monkeypatch.setenv("CB_CASSANDRA_HOSTS", UNREACHABLE)
    at = _run("views/resilience.py", forced=False)
    assert not at.exception
    text = _all_text(at)
    assert "Experimentos de falla</b> · no disponible" in text
    assert "Traceback" not in text
    analytics = _run("views/analytics.py", forced=False)  # las demás vistas siguen
    assert not analytics.exception and "Q1" in " ".join(t.label for t in analytics.tabs)


BROKEN = {
    "vacío": "",
    "JSON inválido": "{no es json",
    "forma equivocada": '{"run_id": "collect-20261123T184518Z"}',  # sin stream ni ingestion
}


@pytest.mark.parametrize("kind", list(BROKEN))
@pytest.mark.parametrize("page", PAGES)
def test_broken_evidence_never_kills_a_page(page, kind, monkeypatch, tmp_path):
    """Reporte de captura y registros de falla dañados: cada página sigue y nombra lo que falta."""
    for name in ("collect_x.json", "cassandra_node_down.txt", "cassandra_two_nodes_down.txt",
                 "reconcile_capture.json", "reconcile_capture_before_replay.json"):  # fmt: skip
        (tmp_path / name).write_text(BROKEN[kind], encoding="utf-8")
    monkeypatch.setattr(data, "EVIDENCE", tmp_path)
    monkeypatch.setattr(data, "CAPTURE_REPORT", tmp_path / "collect_x.json")
    at = _run(page, forced=True)
    assert not at.exception
    text = _all_text(at)
    assert "Traceback" not in text
    assert "GRABADO" in _header(at)
    if page != "views/analytics.py":  # analítica solo lee results/
        assert "no disponible" in text


def _secrets() -> list[str]:
    env = ROOT / ".env"
    if not env.exists():
        return []
    values = [
        line.split("=", 1)[1].strip()
        for line in env.read_text().splitlines()
        if "=" in line and not line.startswith("#")
    ]
    return [v for v in values if len(v) >= 6 and "," not in v]


def _cluster_up() -> bool:
    return any(n.reachable for n in live.probe_nodes(timeout=0.3))


@pytest.mark.live_readonly
@pytest.mark.skipif(not os.path.exists(ROOT / ".env"), reason="sin .env")
def test_connected_mode_against_real_cluster():
    if not _cluster_up():
        pytest.skip("clúster apagado")
    client = live.LiveClient()
    try:
        snap = client.observe(live.probe_nodes(), budget_s=5, connect_wait_s=4)
    finally:
        client.close()
    assert snap.status is not None, snap.failure()
    assert snap.status["release_version"].startswith("5.0") and snap.status["data_center"] == "dc1"
    for page in PAGES:
        at = _run(page, forced=False)
        assert not at.exception
        header = _header(at)
        assert "CONECTADO" in header or "EN VIVO" in header
        text = _all_text(at) + " ".join(str(e.value) for e in at.exception)
        for secret in _secrets():
            assert secret not in text


# --- Regresiones de la revisión independiente ----------------------------------------------


def test_mode_label_names_the_failing_signal():
    live, stale, none = data.Freshness.LIVE, data.Freshness.STALE, data.Freshness.NONE
    mode = data.overall_mode
    common = {"forced_recorded": False, "cassandra_ok": True}
    assert (
        "SIN ESTADO RECIENTE DEL COLECTOR"
        in mode(**common, collector=stale, newest_tick=live).label
    )
    assert "SIN TICKS RECIENTES" in mode(**common, collector=live, newest_tick=stale).label
    assert (
        "PRECIOS FALLÓ"
        in mode(**common, collector=live, newest_tick=none, prices_failed=True).label
    )
    assert "SIN COLECTOR" in mode(**common, collector=none, newest_tick=none).label


def test_human_age_tolerates_small_skew():
    assert data.human_age(-2) == "hace 0 s"
    assert data.human_age(-60) == "marca en el futuro"


def test_regime_runs_keep_single_bar_regimes():
    from dashboard.views.analytics import regime_runs

    t = pd.date_range("2026-11-23 18:50", periods=5, freq="10s", tz="UTC")
    frame = pd.DataFrame({"bar_start": t, "regime_sma": [1, 1, -1, 1, 1]})
    runs = regime_runs(frame)
    assert [(r[0], r[1], r[2]) for r in runs] == [
        (t[0], t[2], 1), (t[2], t[3], -1), (t[3], t[4] + pd.Timedelta(seconds=10), 1),
    ]  # fmt: skip


def test_regime_runs_match_crossover_counts():
    """Cruces = cambios de tramo; debe coincidir con q5_crossovers.csv para cada activo."""
    from dashboard.views.analytics import regime_runs

    ma = data.load_series("q5_ma_series.csv")
    cross = data.load_csv("q5_crossovers.csv").set_index("product_id")
    for product in data.PRODUCTS:
        regime = ma[ma["product_id"] == product].dropna(subset=["regime_sma"])
        assert len(regime_runs(regime)) - 1 == cross.loc[product, "sma_crossovers"], product


def test_empty_bars_are_counted_from_null_close():
    bars = data.load_bars()
    doge = bars[bars["product_id"] == "DOGE-USD"]
    assert int(doge["close"].isna().sum()) == 29  # etl_summary: gold_empty_bars = 29 (todas DOGE)
    assert data.load_json(data.RESULTS / "etl_summary.json")["counts"]["gold_empty_bars"] == 29


def test_malformed_hosts_do_not_crash_probe(monkeypatch):
    monkeypatch.setenv("CB_CASSANDRA_HOSTS", "sin-puerto")
    assert not any(n.reachable for n in live.probe_nodes(timeout=0.1))


# --- Fuentes independientes: una evidencia ausente no apaga paneles que no la necesitan --------

FAULT_LOGS = ("cassandra_node_down.txt", "cassandra_two_nodes_down.txt")


def _evidence_copy(tmp_path: Path) -> Path:
    import shutil

    target = tmp_path / "evidence"
    shutil.copytree(ROOT / "evidence", target, ignore=shutil.ignore_patterns("*/"))
    return target


@pytest.mark.parametrize("damage", ["ausente", "vacío", "inválido"])
@pytest.mark.parametrize("log", FAULT_LOGS)
def test_reconciliation_survives_a_missing_or_invalid_fault_log(log, damage, monkeypatch, tmp_path):
    """F10: la reconciliación 960 → 0 tiene su propia evidencia; el registro de falla es aparte."""
    evidence = _evidence_copy(tmp_path)
    if damage == "ausente":
        (evidence / log).unlink()
    else:
        (evidence / log).write_text("" if damage == "vacío" else "basura\nsin pasos\n", "utf-8")
    monkeypatch.setattr(data, "EVIDENCE", evidence)
    monkeypatch.setattr(data, "CAPTURE_REPORT", evidence / data.CAPTURE_REPORT.name)
    at = _run("views/resilience.py", forced=True)
    assert not at.exception
    text = _all_text(at)
    assert "Experimentos de falla</b> · no disponible" in text  # este sí depende de los registros
    assert "Reconciliación</b> · no disponible" not in text
    assert "Faltantes antes del replay" in text and "Faltantes después de cb replay" in text
    assert ">960<" in text and "pendientes registrados en el diario" in text  # sin comparación
    assert "960 pendientes → 0 tras replay" in text  # el flujo de ingesta también sigue
    assert len(at.get("plotly_chart")) >= 1


def test_trace_explorer_works_without_the_verified_trace(monkeypatch, tmp_path):
    """F12: sin docs/TRACE.md, la traza verificada falla sola y el explorador sigue usable."""
    monkeypatch.setattr(data, "TRACE_MD", tmp_path / "TRACE.md")
    at = _run("views/trace.py", forced=True)
    assert not at.exception
    assert "Traza</b> · no disponible" in _all_text(at)  # la verificada nombra lo que falta
    at.segmented_control(key="trace_view").set_value("Rastrear otro evento").run()
    assert not at.exception
    assert "no disponible" not in _all_text(at)
    # Valor inicial: la primera sugerencia de Q3 (XRP, el |z| más alto), no la traza verificada.
    assert at.session_state["tr_product"] == "XRP-USD"
    submit = next(b for b in at.get("button") if getattr(b, "label", "") == "Rastrear")
    submit.click().run()
    assert not at.exception
    text = _all_text(at)
    assert "Etapa 1" in text and "Traza</b> · no disponible" not in text


# --- Una observación por ciclo: cabecera y paneles vivos dicen lo mismo (F06, F07, F08) ----------


def _live_snap(now: datetime, *, ok: bool = True) -> live.LiveSnapshot:
    probe = [live.NodeProbe(n, "127.0.0.1", 19041 + i, True, 0.2) for i, n in enumerate(data.NODES)]
    if not ok:
        return live.LiveSnapshot(fetched_at=now, probe=probe, status_error="t", latest_error="t")
    tick = lambda age, run: {  # noqa: E731
        "event_time": now - timedelta(seconds=age), "price": 100.0, "ingest_run_id": run,
    }  # fmt: skip
    latest = dict.fromkeys(data.PRODUCTS)
    latest.update({"BTC-USD": tick(3, "collect-A"), "ETH-USD": tick(1, "collect-B"),
                   "SOL-USD": tick(2, None)})  # fmt: skip
    return live.LiveSnapshot(
        fetched_at=now, probe=probe,
        status={"collectors": [{"run_id": "collect-A", "updated_at": now - timedelta(seconds=2),
                                "pending": 0}], "release_version": "5.0.9", "data_center": "dc1"},
        status_at=now, latest=latest, latest_at=now,
        quorum=live.QuorumRead(True, "lectura de collector_status a LOCAL_QUORUM", "puerto 19041", now),
        nodes=[live.NodeCheck(p.name, p.port, True, 0.2, 1, 3.0) for p in probe],
    )  # fmt: skip


def test_observation_is_reused_within_a_cycle_even_if_the_cache_or_clock_moves(monkeypatch):
    """F07: dentro del ciclo, la segunda lectura no vuelve a observar: misma foto y misma hora."""
    from dashboard import runtime

    t0 = datetime.now(UTC)
    snaps = iter([_live_snap(t0), _live_snap(t0, ok=False), _live_snap(t0)])
    monkeypatch.setattr(runtime, "live_snapshot", lambda: next(snaps))
    monkeypatch.setattr(runtime, "forced_recorded", lambda: False)
    store: dict = {}
    first = runtime.observation(refresh=True, store=store)  # el fragmento de cabecera
    assert first.mode.kind is data.ModeKind.LIVE and first.runs == {"collect-A"}
    # La caché de 5 s ya devolvería otra foto (fallida) y el reloj avanzó más allá del umbral de
    # 30 s de un tick: los paneles del mismo ciclo siguen viendo exactamente lo mismo.
    later = t0 + timedelta(seconds=40)
    monkeypatch.setattr(
        runtime, "datetime", type("D", (), {"now": staticmethod(lambda tz=None: later)})
    )
    assert runtime.observation(store=store) is first
    nxt = runtime.observation(refresh=True, store=store)  # siguiente ciclo: foto nueva
    assert nxt is not first and nxt.mode.kind is data.ModeKind.RECORDED
    # Cambiar «Forzar modo grabado» invalida la observación guardada.
    monkeypatch.setattr(runtime, "forced_recorded", lambda: True)
    assert runtime.observation(store=store).forced is True


def test_header_and_market_panel_share_one_observation(monkeypatch):
    """F06 + F07 en la app: una sola observación por ejecución; cada tarjeta, su propia procedencia."""
    from dashboard import runtime

    calls = []

    def snapshot():
        calls.append(1)  # si un panel observara por su cuenta, la 2.ª foto sería la fallida
        return _live_snap(datetime.now(UTC), ok=len(calls) == 1)

    now = datetime.now(UTC)
    ticks = pd.DataFrame({
        "event_time": [now - timedelta(seconds=s) for s in (40, 30, 5, 2)],
        "price": [1.0, 2.0, 3.0, 4.0],
        "ingest_run_id": ["collect-B", None, "collect-A", "collect-A"],
    })  # fmt: skip
    monkeypatch.setattr(runtime, "live_snapshot", snapshot)
    monkeypatch.setattr(runtime, "recent_ticks", lambda product: (ticks, False))
    at = _run(PAGES[0], forced=False)
    assert not at.exception and len(calls) == 1
    header, text = _header(at), _all_text(at)
    assert "EN VIVO" in header and "decidido" in header
    cards = re.findall(r'<div class="cc-card tight">.*?</div></div>', text, re.S)
    by = {p: next(c for c in cards if p.split("-")[0] in c and "evento" in c) for p in ("BTC-USD", "ETH-USD", "SOL-USD")}  # fmt: skip
    assert ">EN VIVO" in by["BTC-USD"]
    assert (
        "ALMACENADO" in by["ETH-USD"] and "corrida sin estado reciente (collect-B)" in by["ETH-USD"]
    )
    assert "ALMACENADO" in by["SOL-USD"] and "sin corrida registrada" in by["SOL-USD"]
    assert "ESTADO RECIENTE" in text and "COLECTOR ACTIVO" not in text
    assert "(2 de otra corrida o sin corrida, en gris) · EN VIVO" in text


def test_infrastructure_probe_without_cql_is_never_labeled_live(monkeypatch):
    """F08: sin sesión CQL autenticada, el diagnóstico dice SONDEO ACTUAL y CQL SIN VERIFICAR."""
    from dashboard import runtime

    def snapshot():
        snap = _live_snap(datetime.now(UTC), ok=False)
        snap.connecting, snap.nodes = True, []
        return snap

    monkeypatch.setattr(runtime, "live_snapshot", snapshot)
    at = _run(PAGES[1], forced=False)
    assert not at.exception
    assert "GRABADO" in _header(at)
    card = next(m.value for m in at.markdown if "SONDEO ACTUAL" in m.value)
    assert "TCP DISPONIBLE en 3 de 3 nodos · CQL SIN VERIFICAR" in card
    assert "EN VIVO" not in card and "CQL sin verificar (sin sesión autenticada" in card
    ring = next(m.value for m in at.markdown if "Anillo Cassandra" in m.value)
    assert ">TCP disponible</tspan>" in ring and ">CQL sin verificar</tspan>" in ring
    assert "lectura CQL confirmada" not in ring


def test_recorded_launcher_starts_each_session_in_forced_recorded_mode(monkeypatch):
    """`scripts/dashboard.sh` (grabado) exporta CB_DASHBOARD_RECORDED=1: la sesión nueva arranca con
    el toggle encendido, sin observar Cassandra. Las demás pruebas fijan el estado a mano y no lo
    cubrían (regresión hallada en Chromium sobre un clon limpio)."""
    import streamlit as st
    from streamlit.testing.v1 import AppTest

    from dashboard import runtime

    monkeypatch.setenv("CB_DASHBOARD_RECORDED", "1")
    monkeypatch.setattr(runtime, "live_snapshot", lambda: pytest.fail("grabado forzado no observa"))
    st.cache_data.clear()
    st.cache_resource.clear()
    at = AppTest.from_file(APP, default_timeout=60)
    at.run()
    assert not at.exception
    assert at.toggle(key=runtime.FORCE_KEY).value is True
    assert "GRABADO" in _header(at) and "decidido" not in _header(at)


def test_live_footers_never_say_en_vivo_when_the_header_does_not(monkeypatch):
    """Colector con estado reciente pero sin ticks recientes de su corrida: la cabecera dice
    CONECTADO y ningún pie del panel puede decir EN VIVO (revisión: pie del colector)."""
    from dashboard import runtime

    def snapshot():
        snap = _live_snap(datetime.now(UTC))
        snap.latest["BTC-USD"]["event_time"] -= timedelta(seconds=120)
        return snap

    monkeypatch.setattr(runtime, "live_snapshot", snapshot)
    at = _run(PAGES[0], forced=False)
    assert not at.exception
    assert _header(at).count("CONECTADO") >= 1 and ">EN VIVO<" not in _header(at)
    text = _all_text(at)
    assert "<b>EN VIVO</b>" not in text
    assert "<b>LECTURA ACTUAL</b> · <code>crypto.collector_status" in text


def test_cluster_panel_does_not_claim_recorded_mode_when_the_probe_failed(monkeypatch):
    """Sin forzar grabado, una observación sin sondeo es una falla, no «modo grabado»."""
    from dashboard import runtime

    monkeypatch.setattr(
        runtime,
        "live_snapshot",
        lambda: live.LiveSnapshot(fetched_at=datetime.now(UTC), status_error="error del cliente"),
    )
    at = _run(PAGES[1], forced=False)
    assert not at.exception
    text = _all_text(at)
    assert "sondeo no disponible" in text and "error del cliente" in text
    assert "En modo grabado el tablero no toca la red" not in text


def test_flow_note_uses_absolute_time_not_a_relative_age(monkeypatch):
    """El pie del flujo queda fuera del fragmento que se refresca: nunca «hace N s»."""
    from dashboard import runtime

    monkeypatch.setattr(runtime, "live_snapshot", lambda: _live_snap(datetime.now(UTC)))
    # La primera carga pasa por Mercado, que en EN VIVO pide la gráfica: también va con doble
    # (antes llegaba al driver real; la barrera de tests/conftest.py lo detectó, R08).
    monkeypatch.setattr(runtime, "recent_ticks", lambda product: (pd.DataFrame(), False))
    at = _run(PAGES[1], forced=False)
    note = next(m.value for m in at.markdown if "<b>collector_status</b>" in m.value)
    assert re.search(r"estado del colector \(publicado \d\d:\d\d:\d\d UTC\)", note)
    assert "hace" not in note.split("<b>collector_status</b>")[1]


@pytest.mark.parametrize(
    ("name", "change", "broken", "intact"),
    [
        ("analytics_meta.json", lambda d: d["q5"].pop("fast"), "Q5", ["Q1", "Q3", "Capas"]),
        ("etl_summary.json", lambda d: d["counts"].pop("gold_bars"), "Capas", ["Q1", "Q5"]),
    ],
    ids=["sin-q5-fast", "sin-gold-bars"],
)
def test_broken_metadata_takes_down_only_its_panel(
    monkeypatch, tmp_path, name, change, broken, intact
):
    """R07: la revisión previa falla con estos daños, pero en la página cae solo el panel afectado."""
    import shutil

    results = tmp_path / "results"
    shutil.copytree(ROOT / "results", results)
    doc = json.loads((results / name).read_text(encoding="utf-8"))
    change(doc)
    (results / name).write_text(json.dumps(doc), encoding="utf-8")
    monkeypatch.setattr(data, "RESULTS", results)
    at = _run("views/analytics.py", forced=True)
    assert not at.exception
    text = _all_text(at)
    assert f"<b>{broken}</b> · no disponible" in text
    for title in intact:
        assert f"<b>{title}</b> · no disponible" not in text
