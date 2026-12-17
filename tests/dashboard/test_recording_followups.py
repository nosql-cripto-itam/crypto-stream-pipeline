"""Grabación: carpetas resueltas al llamar y fila vieja con el proceso vivo (solo dobles).

Sin procesos reales ni red: `/proc` y el control viven en `tmp_path` y `popen` es un doble.
"""

from __future__ import annotations

import inspect
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest

pytest.importorskip("streamlit")

from coinbase_pipeline.recording import write_json_atomic
from dashboard import recording as rec

NOW = datetime(2026, 12, 17, 19, 0, 0, tzinfo=UTC)
RID = "collect-20261217T190000Z"


def make_proc(root: Path, pid: int, argv: list[str], state: str = "S") -> None:
    entry = root / str(pid)
    entry.mkdir(parents=True, exist_ok=True)
    (entry / "cmdline").write_bytes(b"".join(a.encode() + b"\0" for a in argv))
    (entry / "stat").write_text(f"{pid} (python3) {state} 1 1 1 0 -1\n", encoding="utf-8")


def kill(root: Path, pid: int) -> None:
    for path in (root / str(pid)).iterdir():
        path.unlink()
    (root / str(pid)).rmdir()


@pytest.fixture
def redirected(tmp_path, monkeypatch, approved_destination):
    """`rec.CONTROL_DIR` y `rec.PROC` reasignados: nadie pasa carpetas explícitas."""
    monkeypatch.setenv(rec.ENV_FLAG, "1")
    control, proc = tmp_path / "recordings", tmp_path / "proc"
    proc.mkdir()
    monkeypatch.setattr(rec, "CONTROL_DIR", control)
    monkeypatch.setattr(rec, "PROC", proc)
    return SimpleNamespace(control=control, proc=proc)


def fake_popen(proc: Path):
    def popen(argv, **kwargs):
        make_proc(proc, 4242, list(argv))
        return SimpleNamespace(pid=4242)

    return popen


def write_state(control: Path, **fields) -> dict:
    state = {"run_id": RID, "pid": 4242, "minutes": 5, "started_at": NOW.isoformat(),
             "phase": "running", "exit_code": None, "finished_at": None,
             "journal_dir": "/repo/data/journal/" + RID, "error": None}  # fmt: skip
    state.update(fields)
    write_json_atomic(control / f"{RID}.state.json", state)
    return state


def row(age_s: float | None, run_id: str = RID) -> dict:
    updated = "no-es-fecha" if age_s is None else NOW - timedelta(seconds=age_s)
    return {"run_id": run_id, "updated_at": updated, "received": 9, "written": 9, "pending": 0}


# --- 1a: carpetas por omisión resueltas al llamar -----------------------------------------------


def test_no_signature_freezes_a_directory_at_definition_time():
    """Ningún parámetro `control_dir`/`proc_root` lleva la carpeta del módulo como valor por omisión."""
    for name in ("active_collectors", "lock_path", "state_path", "log_path", "command",
                 "lock_is_stale", "start", "classify", "current"):  # fmt: skip
        params = inspect.signature(getattr(rec, name)).parameters
        for param in ("control_dir", "proc_root"):
            if param in params:
                assert params[param].default is None, (name, param)


def test_reassigned_module_directories_are_used_without_arguments(redirected):
    assert rec.lock_path() == redirected.control / "active.lock"
    assert rec.state_path(RID) == redirected.control / f"{RID}.state.json"
    assert rec.log_path(RID) == redirected.control / f"{RID}.log"
    assert rec.command(5, RID)[-1] == str(redirected.control / f"{RID}.state.json")
    make_proc(redirected.proc, 77, ["/venv/bin/cb", "collect", "--seconds", "60"])
    assert [c.pid for c in rec.active_collectors()] == [77]
    kill(redirected.proc, 77)

    result = rec.start(5, None, True, now=NOW, popen=fake_popen(redirected.proc))
    assert result.ok and result.run_id == RID
    assert rec.read_lock(redirected.control / "active.lock")["pid"] == 4242
    assert not rec.lock_is_stale(redirected.control / "active.lock", NOW)
    view = rec.current(now=NOW + timedelta(seconds=2))
    assert view is not None and view.run_id == RID and view.phase is rec.Phase.STARTING
    assert view.log_path.parent == redirected.control


# --- 1c: fila vieja con el proceso vivo = STALE, nunca FAILED ------------------------------------


@pytest.fixture
def recording(redirected):
    assert rec.start(5, None, True, now=NOW, popen=fake_popen(redirected.proc)).ok
    write_state(redirected.control)
    return redirected


@pytest.mark.parametrize("age_s", [61.0, 600.0, None], ids=["61s", "10min", "sin-marca"])
def test_old_or_unreadable_row_with_live_process_is_stale(recording, age_s):
    now = NOW + timedelta(seconds=100)
    status = row(None if age_s is None else age_s - 100)  # edad `age_s` a los 100 s
    if age_s is None:
        status = row(None)
    view = rec.current(now=now, status_row=status)
    assert view.phase is rec.Phase.STALE
    assert view.detail.startswith("El proceso sigue vivo, pero collector_status")
    assert (
        ("sin marca legible" in view.detail)
        if age_s is None
        else (f"hace {age_s:.0f} s" in view.detail)
    )
    assert (view.received, view.written, view.pending) == (None, None, None)
    assert view.elapsed_s == 100.0
    state = rec.read_json(rec.state_path(RID))
    lock = rec.read_lock(rec.lock_path())
    assert rec.classify(state, lock, status, now) is rec.Phase.STALE


def test_stale_returns_to_recording_when_the_row_is_fresh_again(recording):
    now = NOW + timedelta(seconds=100)
    assert rec.current(now=now, status_row=row(-30)).phase is rec.Phase.STALE  # 70 s
    assert rec.current(now=now, status_row=row(-95)).phase is rec.Phase.RECORDING  # 5 s


def test_failed_only_with_failed_state_or_dead_process(recording):
    now = NOW + timedelta(seconds=100)
    old = row(-30)
    kill(recording.proc, 4242)
    view = rec.current(now=now, status_row=old)
    assert view.phase is rec.Phase.FAILED and "sin dejar estado final" in view.detail
    make_proc(recording.proc, 4242, rec.command(5, RID))
    write_state(recording.control, phase="failed", exit_code=2, finished_at=now.isoformat())
    assert rec.current(now=now, status_row=old).phase is rec.Phase.FAILED


def test_current_picks_its_own_row_from_all_rows(recording):
    now = NOW + timedelta(seconds=100)
    rows = [row(-95, run_id="collect-otra"), row(-30), row(-90), {"run_id": RID}]
    view = rec.current(now=now, status_rows=rows)
    assert view.phase is rec.Phase.RECORDING and view.received == 9  # la de hace 10 s
    stale = rec.current(now=now, status_rows=[row(-95, run_id="collect-otra"), row(-30)])
    assert stale.phase is rec.Phase.STALE
    # Sin foto viva las filas se ignoran: la fase sale solo del proceso.
    blind = rec.current(now=now, status_rows=[row(-30)], status_ok=False)
    assert blind.phase is rec.Phase.RECORDING and blind.received is None


# --- La franja usa la fase del backend sin duplicar lógica -------------------------------------


def test_market_kind_is_the_backend_phase(recording):
    from dashboard.views import market

    view = rec.current(now=NOW + timedelta(seconds=100), status_row=row(-30))
    assert market.shown_kind(view) == market.STALE == rec.Phase.STALE.value
    assert market.STALE in market.KIND_ACTIVE and market.KIND_TEXT[market.STALE]
    source = inspect.getsource(market)
    assert "process_view" not in source and "dataclasses.replace" not in source


def test_market_recording_view_calls_current_once_with_keywords(recording, monkeypatch):
    from dashboard.views import market

    from dashboard import runtime

    calls = []
    real = rec.current

    def spy(*args, **kwargs):
        assert not args  # solo palabras clave (las pruebas lo sustituyen con `lambda **k`)
        calls.append(kwargs)
        return real(**kwargs)

    monkeypatch.setattr(rec, "current", spy)
    obs = runtime.Observation(mode=None, snap=None, now=NOW, runs=frozenset(), forced=True)
    view, kind = market.recording_view(obs)
    assert len(calls) == 1 and calls[0]["status_ok"] is False
    assert view.run_id == RID and kind in market.KIND_ACTIVE


def test_lock_file_is_json_with_the_cmdline(recording):
    lock = json.loads(rec.lock_path().read_text(encoding="utf-8"))
    assert lock["cmdline"] == rec.command(5, RID)
