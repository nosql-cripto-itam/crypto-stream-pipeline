"""Franja de grabación de 01 · Mercado (Streamlit AppTest, solo dobles).

Nunca hay un proceso real: `dashboard.recording.launch` queda reemplazado en TODAS las pruebas
(por un doble que falla, o por uno que registra la llamada y «arranca» el hijo en un /proc falso),
y el candado, los estados y el /proc viven en `tmp_path`. La foto viva es un doble
(`runtime.live_snapshot`), así que tampoco se habla con Cassandra.
"""

from __future__ import annotations

import json
import re
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest

pytest.importorskip("streamlit")

import pandas as pd

from dashboard import data, live, runtime
from dashboard import recording as rec

ROOT = Path(__file__).resolve().parents[2]
APP = str(ROOT / "dashboard" / "app.py")
STRIP = "cb_rec_strip"
GO = "cb_rec_go"
MINUTES = "cb_rec_minutes"
SECRET = "valor-secreto-del-doble"
NONE_COUNT = 'recibidos · escritos · pendientes</span> <span class="v nd">sin dato</span>'


# --- Dobles ------------------------------------------------------------------------------------


def make_proc(root: Path, pid: int, argv: list[str]) -> None:
    entry = root / str(pid)
    entry.mkdir(parents=True, exist_ok=True)
    (entry / "cmdline").write_bytes(b"".join(a.encode() + b"\0" for a in argv))
    (entry / "stat").write_text(f"{pid} (python3) S 1 1 1 0 -1\n", encoding="utf-8")


class FakeLaunch:
    """Ocupa el lugar de `coinbase_pipeline.recording.launch`: registra y «arranca» en el /proc falso."""

    def __init__(self, proc_root: Path):
        self.proc_root = proc_root
        self.calls: list[list[str]] = []

    def __call__(self, argv, *, cwd, log_path, popen=None, env=None):
        self.calls.append(list(argv))
        pid = 4242 + len(self.calls) - 1
        make_proc(self.proc_root, pid, list(argv))
        return SimpleNamespace(pid=pid)


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch, approved_destination):
    """Control y /proc en tmp_path; `launch` falla si alguien llega sin el doble que registra."""
    control, proc = tmp_path / "recordings", tmp_path / "proc"
    proc.mkdir()
    monkeypatch.setattr(rec, "CONTROL_DIR", control)
    monkeypatch.setattr(rec, "PROC", proc)

    def no_launch(*args, **kwargs):
        pytest.fail("una prueba de la interfaz intentó lanzar un proceso sin el doble")

    monkeypatch.setattr(rec, "launch", no_launch)
    monkeypatch.delenv(rec.ENV_FLAG, raising=False)
    monkeypatch.setattr(runtime, "recent_ticks", lambda product: (pd.DataFrame(), False))
    return SimpleNamespace(control=control, proc=proc)


@pytest.fixture
def enabled(monkeypatch):
    monkeypatch.setenv(rec.ENV_FLAG, "1")


@pytest.fixture
def fake_launch(isolated, monkeypatch):
    fake = FakeLaunch(isolated.proc)
    monkeypatch.setattr(rec, "launch", fake)
    return fake


def snapshot(*, run_id="collect-20261217T170221Z", age_s=600.0, counts=(100, 100, 0), ok=True):
    """Foto viva doble: una fila de collector_status de `run_id` con `age_s` segundos de edad."""
    now = datetime.now(UTC)
    probe = [live.NodeProbe(n, "127.0.0.1", 19041 + i, True, 0.2) for i, n in enumerate(data.NODES)]
    if not ok:
        return live.LiveSnapshot(
            fetched_at=now, probe=probe, status_error="sin sesión (doble)", latest_error="t"
        )
    received, written, pending = counts
    row = {
        "run_id": run_id,
        "updated_at": now - timedelta(seconds=age_s),
        "received": received,
        "valid": received,
        "written": written,
        "pending": pending,
    }
    return live.LiveSnapshot(
        fetched_at=now,
        probe=probe,
        status={"collectors": [row], "release_version": "5.0.9", "data_center": "dc1"},
        status_at=now,
        latest=dict.fromkeys(data.PRODUCTS),
        latest_at=now,
        quorum=live.QuorumRead(True, "doble", "puerto 19041", now),
        nodes=[live.NodeCheck(p.name, p.port, True, 0.2, 1, 3.0) for p in probe],
    )


def use_snapshot(monkeypatch, **kwargs):
    monkeypatch.setattr(runtime, "live_snapshot", lambda: snapshot(**kwargs))


def run_app(*, forced: bool):
    import streamlit as st
    from streamlit.testing.v1 import AppTest

    st.cache_data.clear()
    st.cache_resource.clear()
    at = AppTest.from_file(APP, default_timeout=60)
    at.session_state["forced_recorded"] = forced
    at.run()
    assert not at.exception, at.exception
    return at


def texts(at) -> list[str]:
    """Todo lo visible: markdown, código, rótulos de expansores/popovers y de botones."""
    out = []

    def walk(node):
        for attr in ("value", "label", "body"):
            value = getattr(node, attr, None)
            if isinstance(value, str):
                out.append(value)
        proto = getattr(node, "proto", None)
        if proto is not None:
            out.append(str(proto))
        children = getattr(node, "children", None)
        if isinstance(children, dict):
            for child in children.values():
                walk(child)

    walk(at._tree)
    return out


def strip_text(at) -> str:
    """El markdown de la franja (su clase `cc-rec`/`cc-rec-note`) y los rótulos de sus expansores."""
    parts = [m.value for m in at.markdown if "cc-rec" in m.value]
    parts += [e.label for e in at.expander if e.label.startswith("Detalles")]
    return " ".join(parts)


def has(widgets, key: str) -> bool:
    return any(w.key == key for w in widgets)


def hero_height(at) -> int:
    spec = json.loads(at.get("plotly_chart")[0].proto.spec)
    return spec["layout"]["height"]


# Archivos de control falsos (en tmp_path) para cada fase.
RID = "collect-20261217T190000Z"


def write_phase(env, phase: str, *, error: str | None = None, journal: Path | None = None):
    env.control.mkdir(parents=True, exist_ok=True)
    now = datetime.now(UTC)
    argv = rec.command(5, RID, env.control)
    lock = {"pid": 4242, "run_id": RID, "cmdline": argv}
    state = {"run_id": RID, "pid": 4242, "minutes": 5, "phase": "running", "exit_code": None,
             "finished_at": None, "journal_dir": str(journal or env.control / "j" / RID),
             "error": None}  # fmt: skip
    if phase in ("starting", "recording", "finishing"):
        started = now - timedelta(seconds={"starting": 3, "recording": 80, "finishing": 320}[phase])
        lock["started_at"] = state["started_at"] = started.isoformat()
        rec.lock_path(env.control).write_text(json.dumps(lock), encoding="utf-8")
        make_proc(env.proc, 4242, argv)
        if phase != "starting":
            rec.state_path(RID, env.control).write_text(json.dumps(state), encoding="utf-8")
        return
    started = now - timedelta(minutes=8)
    state.update(
        started_at=started.isoformat(), finished_at=(started + timedelta(seconds=303)).isoformat()
    )
    if phase == "done":
        state.update(phase="done", exit_code=0)
    else:
        state.update(phase="failed", exit_code=1, error=error)
    rec.state_path(RID, env.control).write_text(json.dumps(state), encoding="utf-8")


# --- Opt-in ------------------------------------------------------------------------------------


def test_hidden_without_flag_and_page_unchanged(monkeypatch):
    monkeypatch.setattr(rec, "current", lambda **k: pytest.fail("sin bandera no se lee nada"))
    at = run_app(forced=True)
    assert not [m for m in at.markdown if "cc-rec" in m.value]
    assert not has(at.button_group, MINUTES) and not has(at.button, GO)
    assert hero_height(at) == 540  # la gráfica conserva su alto de siempre
    sidebar = " ".join(m.value for m in at.sidebar.markdown)
    assert "Solo lectura." in sidebar and "Grabación habilitada" not in sidebar


def test_launcher_has_grabar_mode():
    script = (ROOT / "scripts" / "dashboard.sh").read_text(encoding="utf-8")
    assert "grabado|vivo|grabar|revisar)" in script
    assert "export CB_DASHBOARD_RECORDING=0" in script
    assert '[[ "$mode" == "grabar" ]] && CB_DASHBOARD_RECORDING=1' in script
    assert "bash scripts/dashboard.sh grabar" in script  # documentado en la cabecera


# --- Deshabilitado -----------------------------------------------------------------------------


def test_disabled_in_forced_recorded_mode(enabled, monkeypatch):
    monkeypatch.setattr(runtime, "live_snapshot", lambda: pytest.fail("grabado forzado no observa"))
    calls = []
    monkeypatch.setattr(rec, "start", lambda *a, **k: calls.append(a))
    at = run_app(forced=True)
    assert "Requiere conexión a Cassandra (modo grabado forzado)" in strip_text(at)
    assert at.segmented_control(key=MINUTES).disabled
    assert at.button(key=GO).disabled
    assert calls == []
    assert hero_height(at) == 540 - 68  # la franja va sobre la gráfica y esta cede su alto
    sidebar = " ".join(m.value for m in at.sidebar.markdown)
    assert "Grabación habilitada" in sidebar and "CB_DASHBOARD_RECORDING=1" in sidebar


@pytest.mark.parametrize("case", ["lectura_fallida", "lectura_reutilizada"])
def test_disabled_without_current_live_snapshot(enabled, monkeypatch, case):
    if case == "lectura_fallida":
        use_snapshot(monkeypatch, ok=False)
    else:
        snap = snapshot()
        snap.status_at = snap.fetched_at - timedelta(seconds=10)  # la de este ciclo falló
        monkeypatch.setattr(runtime, "live_snapshot", lambda: snap)
    at = run_app(forced=False)
    assert "Requiere" in strip_text(at) and "collector_status" in strip_text(at)
    assert at.button(key=GO).disabled
    assert hero_height(at) == 540  # sin grabado forzado la franja va arriba, la gráfica no cambia


def test_disabled_when_a_collector_is_alive(enabled, isolated, monkeypatch):
    use_snapshot(monkeypatch)
    make_proc(isolated.proc, 2180897, ["/repo/.venv/bin/python3", "/repo/.venv/bin/cb", "collect"])
    at = run_app(forced=False)
    assert "Ya hay un colector corriendo (pid 2180897)" in strip_text(at)
    assert at.button(key=GO).disabled


# --- Arranque ----------------------------------------------------------------------------------


def spy_start(monkeypatch) -> list[tuple]:
    calls: list[tuple] = []
    real = rec.start

    def spy(minutes, status_row, status_ok, **kwargs):
        calls.append((minutes, status_row, status_ok, kwargs))
        return real(minutes, status_row, status_ok, **kwargs)

    monkeypatch.setattr(rec, "start", spy)
    return calls


def test_start_calls_recording_start_once_with_chosen_minutes(
    enabled, isolated, fake_launch, monkeypatch
):
    use_snapshot(monkeypatch, age_s=600)
    calls = spy_start(monkeypatch)
    at = run_app(forced=False)
    assert not at.button(key=GO).disabled
    at.segmented_control(key=MINUTES).set_value(15).run()
    assert "Iniciar grabación de 15 min en Cassandra" in " ".join(m.value for m in at.markdown)
    at.button(key=GO).click().run()
    assert not at.exception
    assert len(calls) == 1
    minutes, row, ok, kwargs = calls[0]
    assert minutes == 15 and ok is True and row["run_id"] == "collect-20261217T170221Z"
    assert kwargs["control_dir"] == isolated.control and kwargs["proc_root"] == isolated.proc
    ((argv),) = fake_launch.calls
    assert argv[argv.index("--minutes") + 1] == "15"
    # La franja ya muestra la grabación activa y el arranque queda deshabilitado.
    lock = rec.read_lock(rec.lock_path(isolated.control))
    assert lock["run_id"] in strip_text(at) and "Iniciando" in strip_text(at)
    assert at.button(key=GO).disabled and at.segmented_control(key=MINUTES).disabled


def test_second_click_does_not_relaunch(enabled, isolated, fake_launch, monkeypatch):
    """Doble clic: aunque la interfaz siguiera creyendo que no hay grabación (vista vieja y sin
    colector a la vista), la segunda llamada llega a `rec.start` real y el candado la rechaza."""
    use_snapshot(monkeypatch, age_s=600)
    calls = spy_start(monkeypatch)
    real_lock = rec.lock_path(isolated.control)
    monkeypatch.setattr(rec, "current", lambda **kwargs: None)  # la vista no se entera
    monkeypatch.setattr(rec, "active_collectors", lambda proc_root=rec.PROC: [])
    at = run_app(forced=False)
    at.button(key=GO).click().run()
    run_id = rec.read_lock(real_lock)["run_id"]
    at.button(key=GO).click().run()
    assert len(calls) == 2 and len(fake_launch.calls) == 1
    assert f"No se inició: Ya hay una grabación en curso ({run_id})." in strip_text(at)


def test_other_tab_with_stale_button_does_not_call_start(
    enabled, isolated, fake_launch, monkeypatch
):
    """Dos pestañas: la segunda tenía el botón dibujado antes del arranque de la primera."""
    use_snapshot(monkeypatch, age_s=600)
    calls = spy_start(monkeypatch)
    first, second = run_app(forced=False), run_app(forced=False)
    first.button(key=GO).click().run()
    assert len(calls) == 1
    second.button(key=GO).click().run()  # al rehacerse ve la grabación activa: no hay arranque
    assert not second.exception
    assert len(calls) == 1 and len(fake_launch.calls) == 1
    assert "Iniciando" in strip_text(second)


# --- Fases -------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("phase", "expected"),
    [
        ("starting", ["Iniciando", "sin dato", "aún no hay fila"]),
        ("recording", ["Grabando", "1 200", "1 198", "El colector está escribiendo"]),
        ("finishing", ["Terminando", "Pasó la duración"]),
        ("done", ["Completada", f"bash scripts/process_run.sh {RID}", "aparecerá en el selector"]),
        ("failed", ["Falló", "no se pudo autenticar", "La captura terminó con código 1"]),
    ],
)
def test_each_phase_renders_its_text(enabled, isolated, monkeypatch, phase, expected):
    fresh = phase in ("recording", "finishing")
    use_snapshot(
        monkeypatch,
        run_id=RID if fresh else "collect-20261217T170221Z",
        age_s=2 if fresh else 600,
        counts=(1200, 1198, 2),
    )
    write_phase(isolated, phase, error="NoHostAvailable: no se pudo autenticar")
    at = run_app(forced=False)
    text = strip_text(at)
    assert RID in text
    for fragment in expected:
        assert fragment in text, (fragment, text)
    others = set(("Iniciando", "Grabando", "Terminando", "Completada", "Falló")) - {expected[0]}
    assert not [o for o in others if f"</i>{o}</span>" in text]
    active = phase in ("starting", "recording", "finishing")
    # Activa: el arranque se ve, deshabilitado. Terminal: «Grabar otra» vuelve a estar habilitado.
    assert at.button(key=GO).disabled is active


def test_done_shows_final_totals_from_collect_report(enabled, isolated, monkeypatch):
    journal = isolated.control / "journal" / RID
    journal.mkdir(parents=True)
    (journal / "collect_report.json").write_text(
        json.dumps({"stream": {"tickers": {"received": 11873}},
                    "ingestion": {"written_ok": 11870, "pending_total_for_replay": 3}}),
        encoding="utf-8",
    )  # fmt: skip
    use_snapshot(monkeypatch)
    write_phase(isolated, "done", journal=journal)
    text = strip_text(run_app(forced=False))
    assert "11 873" in text and "11 870" in text
    assert re.search(r'pendientes</span> <span class="v crit">3<', text)


def test_counters_none_are_sin_dato_never_zero(enabled, isolated, monkeypatch):
    # Grabando, pero la fila reciente es de OTRA corrida: no hay contadores de esta.
    use_snapshot(monkeypatch, run_id="collect-20261217T170221Z", age_s=1, counts=(9, 9, 0))
    write_phase(isolated, "recording")
    text = strip_text(run_app(forced=False))
    assert text.count(NONE_COUNT) == 1
    assert not re.search(r'(recibidos|escritos|pendientes)</span> <span class="v[^"]*">\d', text)
    # Completada sin collect_report.json: tampoco se inventan totales.
    rec.lock_path(isolated.control).unlink()
    write_phase(isolated, "done")
    text = strip_text(run_app(forced=False))
    assert "Completada" in text and text.count(NONE_COUNT) == 1


def test_forced_mode_shows_progress_from_process_only(enabled, isolated, monkeypatch):
    monkeypatch.setattr(runtime, "live_snapshot", lambda: pytest.fail("grabado forzado no observa"))
    write_phase(isolated, "recording")
    at = run_app(forced=True)
    text = strip_text(at)
    assert "Grabando" in text and text.count(NONE_COUNT) == 1
    assert hero_height(at) == 540 - 112


def test_no_secret_reaches_the_page(enabled, isolated, monkeypatch):
    monkeypatch.setenv("CB_INGEST_PASSWORD", SECRET)
    use_snapshot(monkeypatch)
    write_phase(isolated, "failed", error=f"RuntimeError: {SECRET} password=hunter2")
    rec.log_path(RID, isolated.control).write_text(
        f"conectando password=hunter2\ntraza: {SECRET}\nCB_INGEST_PASSWORD={SECRET}\n",
        encoding="utf-8",
    )
    at = run_app(forced=False)
    everything = "\n".join(texts(at))
    assert "Falló" in everything and "conectando password=***" in everything  # el registro está
    assert SECRET not in everything and "hunter2" not in everything
    assert not re.search(r"CB_\w*PASSWORD=(?!\*\*\*)", everything)


def test_partial_counters_say_sin_dato_only_where_missing():
    from dashboard.views import market

    html = market._counts(1200, None, 0)
    assert 'recibidos</span> <span class="v">1 200<' in html
    assert 'escritos</span> <span class="v nd">sin dato<' in html
    assert 'pendientes</span> <span class="v zero">0<' in html  # 0 real, en gris; nunca inventado


# --- Segunda ronda: forma mostrada, ventana de lo terminal, bloqueo previo ---------------------


def mark(text: str, phase_text: str) -> bool:
    """¿La franja muestra esa fase como marca (no solo como palabra suelta)?"""
    return f"</i>{phase_text}</span>" in text


def write_terminal(env, phase: str, *, finished_ago: timedelta | None, error: str | None = None):
    """state.json terminal de RID; `finished_ago=None` = murió sin `finished_at`."""
    env.control.mkdir(parents=True, exist_ok=True)
    now = datetime.now(UTC)
    finished = None if finished_ago is None else now - finished_ago
    started = (finished or now) - timedelta(seconds=303)
    state = {"run_id": RID, "pid": 4242, "minutes": 5, "started_at": started.isoformat(),
             "phase": phase, "exit_code": 0 if phase == "done" else 1,
             "finished_at": finished.isoformat() if finished else None,
             "journal_dir": str(env.control / "j" / RID), "error": error}  # fmt: skip
    rec.state_path(RID, env.control).write_text(json.dumps(state), encoding="utf-8")


def test_refresh_and_strip_shape_are_pure_functions_of_the_kind():
    from dashboard.views import market

    for kind in ("starting", "recording", "finishing", market.STALE):
        assert market.refresh_every(kind) == market.REC_EVERY_S
        assert market.strip_state(kind) == "active"
    for kind in (market.IDLE, "done", "failed"):
        assert market.refresh_every(kind) is None
        assert market.strip_state(kind) == kind


def test_hidden_without_flag_in_live_mode(monkeypatch):
    """Sin bandera y sin forzar: la rama de paneles vivos tampoco crea la franja ni lee nada."""
    use_snapshot(monkeypatch, age_s=600)
    monkeypatch.setattr(rec, "current", lambda **k: pytest.fail("sin bandera no se lee nada"))
    monkeypatch.setattr(rec, "start", lambda *a, **k: pytest.fail("sin bandera no se arranca"))
    at = run_app(forced=False)
    assert not [m for m in at.markdown if "cc-rec" in m.value]
    assert not has(at.button_group, MINUTES) and not has(at.button, GO)
    assert hero_height(at) == 540
    assert "Solo lectura." in " ".join(m.value for m in at.sidebar.markdown)


def test_other_tab_sees_the_rejection_note(enabled, isolated, fake_launch, monkeypatch):
    """El manejador de la segunda pestaña SÍ corre (es un on_click) y dice por qué no arrancó."""
    use_snapshot(monkeypatch, age_s=600)
    calls = spy_start(monkeypatch)
    first, second = run_app(forced=False), run_app(forced=False)
    first.button(key=GO).click().run()
    run_id = rec.read_lock(rec.lock_path(isolated.control))["run_id"]
    second.button(key=GO).click().run()
    assert len(calls) == 1 and len(fake_launch.calls) == 1
    assert f"No se inició: Ya hay una grabación en curso ({run_id})." in strip_text(second)


@pytest.mark.parametrize("phase", ["done", "failed"])
def test_old_terminal_recording_goes_back_to_idle(enabled, isolated, monkeypatch, phase):
    """Una grabación terminada hace días no se queda en la portada: franja inactiva y línea gris."""
    write_terminal(isolated, phase, finished_ago=timedelta(days=3), error="NoHostAvailable: x")
    use_snapshot(monkeypatch, age_s=600)
    at = run_app(forced=False)
    text = strip_text(at)
    outcome = "completada" if phase == "done" else "falló"
    assert f"Última grabación: <code>{RID}</code> · {outcome}" in text
    assert not mark(text, "Falló") and not mark(text, "Completada")
    assert "cc-rec-ph failed" not in text and "v crit" not in text and "Detalles" not in text
    assert not at.button(key=GO).disabled and "Grabar otra" not in "\n".join(texts(at))
    # En grabado forzado, la gráfica vuelve al recorte de la franja inactiva.
    forced = run_app(forced=True)
    assert hero_height(forced) == 540 - 94  # inactiva con la línea de la última grabación
    assert f"· {outcome}" in strip_text(forced)


def test_recent_terminal_recording_is_still_shown(enabled, isolated, monkeypatch):
    write_terminal(isolated, "failed", finished_ago=timedelta(minutes=29), error="boom")
    use_snapshot(monkeypatch, age_s=600)
    at = run_app(forced=True)
    assert mark(strip_text(at), "Falló") and "Grabar otra" in "\n".join(texts(at))
    assert hero_height(at) == 540 - 141


def test_terminal_without_finished_at_is_dated_by_its_files(enabled, isolated, monkeypatch):
    """Murió sin estado final: la edad sale de la última escritura de su estado o su registro."""
    import os

    from dashboard.views import market

    write_terminal(isolated, "failed", finished_ago=None, error="murió")
    old = (datetime.now(UTC) - timedelta(hours=5)).timestamp()
    os.utime(rec.state_path(RID, isolated.control), (old, old))
    view = rec.current(control_dir=isolated.control, status_ok=False, proc_root=isolated.proc)
    assert view.phase is rec.Phase.FAILED
    assert market.shown_kind(view) == market.IDLE
    os.utime(rec.state_path(RID, isolated.control))  # recién escrito: se muestra
    assert market.shown_kind(view) == "failed"


def test_stale_row_with_live_process_is_a_warning_not_a_failure(enabled, isolated, monkeypatch):
    """Fila de esta corrida con 90 s y el proceso vivo: «Sin estado reciente», activo, no «Falló»."""
    from dashboard.views import market

    write_phase(isolated, "recording")
    use_snapshot(monkeypatch, run_id=RID, age_s=90)
    at = run_app(forced=False)
    text = strip_text(at)
    assert mark(text, "Sin estado reciente") and 'cc-rec-ph stale"' in text
    assert not mark(text, "Falló") and "motivo completo" not in text
    assert r"El proceso sigue vivo, pero collector\_status de esta corrida dejó" in text
    assert at.button(key=GO).disabled  # cuenta como activa
    assert re.search(
        r'<span class="v">\d:\d\d</span> <span class="k">/ 5:00', text
    )  # sigue el reloj
    _, kind = market.recording_view(runtime.observation(store={}))
    assert kind == market.STALE and market.refresh_every(kind) == market.REC_EVERY_S
    # Si el proceso muere sin estado final, entonces sí es una falla.
    for f in (isolated.proc / "4242").iterdir():
        f.unlink()
    (isolated.proc / "4242").rmdir()
    text = strip_text(run_app(forced=False))
    assert mark(text, "Falló") and "terminó sin dejar estado final" in text


@pytest.mark.parametrize("age_s", [8.0, -5.0])
def test_recent_status_row_disables_start_beforehand(enabled, isolated, monkeypatch, age_s):
    """collector_status escrito hace <30 s (otro host, o una captura que acaba de cerrar): el botón
    sale deshabilitado con el motivo, sin esperar al clic. Una marca futura bloquea igual."""
    use_snapshot(monkeypatch, run_id="collect-otro-host", age_s=age_s)
    calls = []
    monkeypatch.setattr(rec, "start", lambda *a, **k: calls.append(a))
    at = run_app(forced=False)
    text = strip_text(at)
    shown = f"{max(age_s, 0):.0f}"
    assert f"collector_status se actualizó hace {shown} s" in text
    assert at.button(key=GO).disabled and at.segmented_control(key=MINUTES).disabled
    assert calls == []


def test_old_status_row_keeps_start_enabled(enabled, isolated, monkeypatch):
    use_snapshot(monkeypatch, age_s=31)
    assert not run_app(forced=False).button(key=GO).disabled


def test_forced_terminal_shows_why_start_is_disabled(enabled, isolated, monkeypatch):
    """Completada en grabado forzado: el motivo se lee en la franja, no solo en el tooltip."""
    monkeypatch.setattr(runtime, "live_snapshot", lambda: pytest.fail("grabado forzado no observa"))
    write_phase(isolated, "done")
    at = run_app(forced=True)
    text = strip_text(at)
    assert mark(text, "Completada")
    assert "No se puede grabar otra: requiere conexión a Cassandra (modo grabado forzado)." in text
    assert at.button(key=GO).disabled
