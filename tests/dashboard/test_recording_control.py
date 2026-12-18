"""Arranque, candado y fases de la grabación desde el tablero, solo con dobles.

Nada de procesos reales ni red: `popen` es un doble que registra la llamada, `/proc` es una
carpeta en `tmp_path` y el reloj se inyecta. Así el resultado no depende de que haya (o no) una
captura real corriendo en el equipo.
"""

from __future__ import annotations

import ast
import inspect
import json
import os
import subprocess
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest

pytest.importorskip("streamlit")

from coinbase_pipeline import recording as wrapper
from coinbase_pipeline.recording import write_json_atomic
from dashboard import recording as rec

NOW = datetime(2026, 12, 17, 19, 0, 0, tzinfo=UTC)
RID = "collect-20261217T190000Z"
CB_COLLECT = [
    "/repo/.venv/bin/python3",
    "/repo/.venv/bin/cb",
    "collect",
    "--seconds",
    "3600",
]


def make_proc(root: Path, pid: int, argv: list[str], state: str = "S", comm: str = "python3"):
    entry = root / str(pid)
    entry.mkdir(parents=True, exist_ok=True)
    (entry / "cmdline").write_bytes(b"".join(a.encode() + b"\0" for a in argv))
    (entry / "stat").write_text(f"{pid} ({comm}) {state} 1 1 1 0 -1 4194304\n", encoding="utf-8")


class FakePopen:
    """Registra la llamada; con `alive=True` además «arranca» el hijo en el /proc falso."""

    def __init__(self, proc_root: Path, *, alive: bool = True, error: Exception | None = None):
        self.proc_root, self.alive, self.error = proc_root, alive, error
        self.calls: list[tuple[list[str], dict]] = []
        self.next_pid = 4242

    def __call__(self, argv, **kwargs):
        self.calls.append((list(argv), kwargs))
        if self.error is not None:
            raise self.error
        pid, self.next_pid = self.next_pid, self.next_pid + 1
        if self.alive:
            make_proc(self.proc_root, pid, list(argv))
        return SimpleNamespace(pid=pid)


@pytest.fixture
def env(tmp_path, monkeypatch, approved_destination):
    # (`approved_destination`: la validación de destino pasa sin cambiar CB_CASSANDRA_HOSTS.)
    monkeypatch.setenv(rec.ENV_FLAG, "1")
    proc = tmp_path / "proc"
    proc.mkdir()
    control = tmp_path / "recordings"
    return SimpleNamespace(
        proc=proc, control=control, popen=FakePopen(proc), hosts=approved_destination
    )


def start(env, minutes=5, status_row=None, status_ok=True, now=NOW):
    return rec.start(
        minutes,
        status_row,
        status_ok,
        now=now,
        popen=env.popen,
        proc_root=env.proc,
        control_dir=env.control,
    )


def lock_of(env) -> dict | None:
    return rec.read_lock(rec.lock_path(env.control))


def write_lock(env, **payload):
    env.control.mkdir(parents=True, exist_ok=True)
    rec.lock_path(env.control).write_text(json.dumps(payload), encoding="utf-8")


# ---------------------------------------------------------------------------------------------
# Arranque
# ---------------------------------------------------------------------------------------------


def test_start_launches_fixed_argv_without_shell(env):
    result = start(env, minutes=5)
    assert result == rec.StartResult(True, result.reason, RID)
    ((argv, kwargs),) = env.popen.calls
    assert argv == [
        sys.executable,
        "-m",
        "coinbase_pipeline.recording",
        "--minutes",
        "5",
        "--run-id",
        RID,
        "--state",
        str(env.control / f"{RID}.state.json"),
    ]
    assert argv == rec.command(5, RID, env.control)
    assert kwargs["cwd"] == rec.ROOT
    assert kwargs["start_new_session"] is True
    assert kwargs["stdin"] is subprocess.DEVNULL
    assert kwargs["stderr"] is subprocess.STDOUT
    assert kwargs["close_fds"] is True
    assert "shell" not in kwargs
    # F03: el entorno del hijo es el del tablero con el destino validado fijado; nada más cambia.
    assert kwargs["env"] == {**os.environ, "CB_CASSANDRA_HOSTS": env.hosts}
    assert kwargs["stdout"].closed  # el tablero no se queda con el descriptor del log
    assert Path(kwargs["stdout"].name) == rec.log_path(RID, env.control)
    lock = lock_of(env)
    assert lock["pid"] == 4242 and lock["run_id"] == RID and lock["cmdline"] == argv
    assert lock["started_at"] == NOW.isoformat()


@pytest.mark.parametrize("flag", [None, "0", "true"])
def test_start_refuses_when_not_enabled(env, monkeypatch, flag):
    if flag is None:
        monkeypatch.delenv(rec.ENV_FLAG)
    else:
        monkeypatch.setenv(rec.ENV_FLAG, flag)
    assert not rec.enabled()
    result = start(env)
    assert not result.ok and rec.ENV_FLAG in result.reason
    assert env.popen.calls == []
    assert lock_of(env) is None


@pytest.mark.parametrize("minutes", [0, 1, 3, 10, 61, True, "5", 5.0])
def test_start_refuses_invalid_duration(env, minutes):
    result = start(env, minutes=minutes)
    assert not result.ok and "Duración" in result.reason
    assert env.popen.calls == []


def test_second_start_is_blocked_by_lock(env, monkeypatch):
    # Sin el escaneo de /proc, el que rechaza es el candado con un pid vivo.
    monkeypatch.setattr(rec, "active_collectors", lambda proc_root=rec.PROC: [])
    first = start(env)
    second = start(env, now=NOW + timedelta(seconds=1))
    assert first.ok and not second.ok
    assert "grabación en curso" in second.reason and RID in second.reason
    assert len(env.popen.calls) == 1
    assert lock_of(env)["run_id"] == RID


def test_second_start_is_blocked_by_proc_scan(env):
    first = start(env)
    second = start(env, now=NOW + timedelta(seconds=1))
    assert first.ok and not second.ok
    assert second.reason == "Ya hay un colector corriendo (pid 4242)."
    assert len(env.popen.calls) == 1
    assert lock_of(env)["run_id"] == RID


def write_dead_lock(env, old="collect-20261217T180000Z"):
    write_lock(env, pid=999, run_id=old, started_at=NOW.isoformat(),
               cmdline=rec.command(5, old, env.control))  # fmt: skip
    return old


def test_concurrent_start_during_stale_takeover_launches_once(env, monkeypatch):
    # Intercalado forzado: mientras B juzga viejo el candado de una corrida muerta, A arranca.
    write_dead_lock(env)
    real = rec.lock_is_stale
    inner: list[rec.StartResult] = []

    def interleaved(lock, now, proc_root=rec.PROC):
        verdict = real(lock, now, proc_root)
        if not inner:
            inner.append(start(env, now=NOW + timedelta(seconds=1)))
        return verdict

    monkeypatch.setattr(rec, "lock_is_stale", interleaved)
    outer = start(env)
    (a,) = inner
    assert outer.ok and not a.ok
    assert "Otro arranque" in a.reason
    assert len(env.popen.calls) == 1
    assert lock_of(env)["run_id"] == RID


def test_guard_held_by_another_process_refuses(env):
    import fcntl

    env.control.mkdir(parents=True)
    fd = os.open(env.control / rec.GUARD_NAME, os.O_CREAT | os.O_RDWR, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)  # otra descripción de archivo = otro tablero
        result = start(env)
    finally:
        os.close(fd)
    assert not result.ok and "Otro arranque" in result.reason
    assert env.popen.calls == []
    assert start(env).ok  # soltada la guarda, se puede


def test_lock_swapped_after_stale_verdict_is_not_deleted(env, monkeypatch):
    write_dead_lock(env)
    real = rec.lock_is_stale
    fresh = {"pid": 5555, "run_id": "collect-20261217T185959Z", "started_at": NOW.isoformat()}

    def swapped(lock, now, proc_root=rec.PROC):
        verdict = real(lock, now, proc_root)
        lock.write_text(json.dumps(fresh), encoding="utf-8")  # alguien puso otro candado
        return verdict

    monkeypatch.setattr(rec, "lock_is_stale", swapped)
    result = start(env)
    assert not result.ok and "cambió" in result.reason
    assert lock_of(env) == fresh
    assert env.popen.calls == []


def test_collector_appearing_after_lock_releases_it(env, monkeypatch):
    calls = {"n": 0}

    def scan(proc_root=rec.PROC):
        calls["n"] += 1
        return [] if calls["n"] == 1 else [rec.Collector(777, "cb collect")]

    monkeypatch.setattr(rec, "active_collectors", scan)
    result = start(env)
    assert not result.ok and "777" in result.reason
    assert lock_of(env) is None
    assert env.popen.calls == []


def test_lock_without_pid_within_grace_blocks(env):
    # Otro arranque creó el candado y aún no tiene pid (entre O_EXCL y Popen).
    write_lock(env, pid=None, run_id="collect-20261217T185950Z", started_at=NOW.isoformat())
    result = start(env, now=NOW + timedelta(seconds=10))
    assert not result.ok and "collect-20261217T185950Z" in result.reason
    assert env.popen.calls == []


def test_external_collector_blocks(env):
    make_proc(env.proc, 2180897, CB_COLLECT, comm="cb")
    result = start(env)
    assert not result.ok and "2180897" in result.reason
    assert env.popen.calls == []
    assert lock_of(env) is None


def test_collector_scan_ignores_self_zombies_and_other_commands(env):
    make_proc(env.proc, os.getpid(), CB_COLLECT)
    make_proc(env.proc, 11, CB_COLLECT, state="Z")
    make_proc(env.proc, 12, ["/repo/.venv/bin/cb", "replay", "--journal", "data/journal/x"])
    make_proc(env.proc, 13, ["pytest", "-k", "collect"])
    (env.proc / "14").mkdir()  # cmdline ausente: terminó a mitad del escaneo
    (env.proc / "self").mkdir()
    assert rec.active_collectors(env.proc) == []
    make_proc(env.proc, 15, ["python", "-m", "coinbase_pipeline.cli", "-v", "collect"])
    make_proc(env.proc, 16, ["uv", "run", "cb", "collect"])
    make_proc(env.proc, 17, rec.command(2, RID, env.control))
    assert [c.pid for c in rec.active_collectors(env.proc)] == [15, 16, 17]


def test_stat_parsing_survives_parentheses_in_comm(env):
    make_proc(env.proc, 21, CB_COLLECT, state="Z", comm="a) R (b")
    assert rec.active_collectors(env.proc) == []


@pytest.mark.parametrize("age_s", [0, 10, 29.9, -120])
def test_fresh_collector_status_blocks(env, age_s):
    row = {
        "run_id": "collect-x",
        "updated_at": (NOW - timedelta(seconds=age_s)).replace(tzinfo=None),
    }
    result = start(env, status_row=row)
    assert not result.ok and "collector_status" in result.reason
    assert env.popen.calls == []


@pytest.mark.parametrize(
    "status_row",
    [
        {"run_id": "collect-x", "updated_at": (NOW - timedelta(seconds=31)).replace(tzinfo=None)},
        None,
    ],
    ids=["fila_de_hace_31_s", "tabla_vacia"],
)
def test_old_collector_status_or_empty_table_allows(env, status_row):
    assert start(env, status_row=status_row).ok


def test_without_live_snapshot_never_starts(env):
    result = start(env, status_ok=False)
    assert not result.ok and "monitor" in result.reason
    assert env.popen.calls == []


@pytest.mark.parametrize("case", ["pid_muerto", "zombi", "cmdline_ajeno", "sin_pid_viejo"])
def test_stale_lock_is_recovered(env, case):
    old = "collect-20261217T180000Z"
    expected = rec.command(5, old, env.control)
    if case == "pid_muerto":
        write_lock(env, pid=999, run_id=old, started_at=NOW.isoformat(), cmdline=expected)
    elif case == "zombi":
        make_proc(env.proc, 998, expected, state="Z")
        write_lock(env, pid=998, run_id=old, started_at=NOW.isoformat(), cmdline=expected)
    elif case == "cmdline_ajeno":
        make_proc(env.proc, 997, ["/usr/bin/bash"])  # el pid se reutilizó
        write_lock(env, pid=997, run_id=old, started_at=NOW.isoformat(), cmdline=expected)
    else:
        started = (NOW - timedelta(seconds=rec.LOCK_GRACE_S + 1)).isoformat()
        write_lock(env, pid=None, run_id=old, started_at=started, cmdline=expected)
    result = start(env)
    assert result.ok, result.reason
    assert lock_of(env)["run_id"] == RID


def test_corrupt_old_lock_is_recovered(env):
    write_lock(env)
    lock = rec.lock_path(env.control)
    lock.write_text("", encoding="utf-8")
    old = NOW.timestamp() - rec.LOCK_GRACE_S - 5
    os.utime(lock, (old, old))
    assert start(env).ok


def test_popen_failure_releases_lock(env):
    env.popen.error = OSError("sin permiso password=hunter2")
    result = start(env)
    assert not result.ok and result.run_id is None
    assert "hunter2" not in result.reason
    assert not rec.lock_path(env.control).exists()
    assert start(env, now=NOW + timedelta(seconds=1)).ok is False  # sigue fallando, sin candado
    assert not rec.lock_path(env.control).exists()


def test_child_that_already_released_lock_is_not_recreated(env):
    def popen(argv, **kwargs):
        rec.lock_path(env.control).unlink()  # el hijo terminó y soltó su candado al instante
        return SimpleNamespace(pid=5000)

    env.popen = popen
    assert start(env).ok
    assert not rec.lock_path(env.control).exists()


# ---------------------------------------------------------------------------------------------
# Fases
# ---------------------------------------------------------------------------------------------


def write_state(env, **fields):
    state = {
        "run_id": RID,
        "pid": 4242,
        "minutes": 5,
        "started_at": NOW.isoformat(),
        "phase": "running",
        "exit_code": None,
        "finished_at": None,
        "journal_dir": "/repo/data/journal/" + RID,
        "error": None,
    }
    state.update(fields)
    write_json_atomic(rec.state_path(RID, env.control), state)
    return state


def row(age_s: float, run_id: str = RID, **counts):
    base = {"received": 100, "written": 98, "pending": 2}
    base.update(counts)
    return {
        "run_id": run_id,
        "updated_at": (NOW - timedelta(seconds=age_s)).replace(tzinfo=None),
        **base,
    }


def view(env, seconds: float = 0, status_row=None, status_ok=True):
    return rec.current(
        env.control,
        NOW + timedelta(seconds=seconds),
        status_row,
        status_ok=status_ok,
        proc_root=env.proc,
    )


def test_current_is_none_without_recordings(env):
    assert view(env) is None


def test_phases_starting_recording_finishing_done(env):
    assert start(env).ok
    v = view(env, 1)
    assert v.phase is rec.Phase.STARTING  # sin state.json todavía: solo el candado
    assert v.minutes == 5 and v.duration_s == 300.0 and v.elapsed_s == 1.0
    assert v.log_path == rec.log_path(RID, env.control)

    write_state(env)
    assert view(env, 3).phase is rec.Phase.STARTING  # aún sin fila de collector_status

    status = row(-8)  # escrita en NOW+8: a los 10 s tiene 2 s
    v = view(env, 10, status)
    assert v.phase is rec.Phase.RECORDING
    assert (v.received, v.written, v.pending) == (100, 98, 2)

    v = view(env, 301, status)
    assert v.phase is rec.Phase.FINISHING

    write_state(
        env, phase="done", exit_code=0, finished_at=(NOW + timedelta(seconds=305)).isoformat()
    )
    rec.lock_path(env.control).unlink()  # el envoltorio suelta el candado al final
    v = view(env, 400)
    assert v.phase is rec.Phase.DONE
    assert v.elapsed_s == 305.0 and v.exit_code == 0
    assert v.journal_dir == Path("/repo/data/journal/" + RID)


def test_failed_with_nonzero_exit_and_sanitized_error(env, monkeypatch):
    monkeypatch.setenv("CB_INGEST_PASSWORD", "valor-secreto")
    write_state(env, phase="failed", exit_code=1, error="RuntimeError: valor-secreto password=abc")
    v = view(env, 20)
    assert v.phase is rec.Phase.FAILED and v.exit_code == 1
    assert "valor-secreto" not in v.error and "abc" not in v.error


def test_failed_when_process_died_without_terminal_state(env):
    assert start(env).ok
    write_state(env)
    (env.proc / "4242" / "stat").write_text("4242 (python3) Z 1 1 1\n", encoding="utf-8")
    assert view(env, 30, row(2)).phase is rec.Phase.FAILED
    for path in (env.proc / "4242").iterdir():
        path.unlink()
    (env.proc / "4242").rmdir()
    assert view(env, 30, row(2)).phase is rec.Phase.FAILED


def test_stale_own_status_row_with_live_process_is_stale_not_failed(env):
    """Fila de esta corrida con >60 s y el proceso vivo: STALE (aviso), nunca FAILED."""
    assert start(env).ok
    write_state(env)
    v = view(env, 100, row(-39))  # escrita en NOW+39: a los 100 s tiene 61 s
    assert v.phase is rec.Phase.STALE
    assert v.detail.startswith("El proceso sigue vivo, pero collector_status de esta corrida")
    assert "hace 61 s" in v.detail
    assert v.received is None  # sin contadores de una fila vieja
    assert v.elapsed_s == 100.0  # el reloj sigue: el proceso vive


def test_without_live_snapshot_phase_comes_from_process(env):
    assert start(env).ok
    # Sin state.json (solo candado) y sin foto viva: arrancando, sin afirmar que falte la fila.
    v = view(env, 2, status_ok=False)
    assert v.phase is rec.Phase.STARTING and "sin dato de collector_status" in v.detail
    write_state(env)
    for status in (None, row(-8), row(0)):  # a los 100 s, row(0) sería una foto de hace 100 s
        v = view(env, 100, status, status_ok=False)
        assert v.phase is rec.Phase.RECORDING, status
        assert "sin dato de collector_status" in v.detail
        assert "Cassandra" not in v.detail
        assert (v.received, v.written, v.pending) == (None, None, None)
    lock = lock_of(env)
    now = NOW + timedelta(seconds=100)
    state = rec.read_json(rec.state_path(RID, env.control))
    assert (
        rec.classify(state, lock, row(0), now, status_ok=False, proc_root=env.proc)
        is rec.Phase.RECORDING
    )
    assert rec.classify(state, lock, row(0), now, proc_root=env.proc) is rec.Phase.STALE


def test_finishing_overdue_is_flagged_but_not_failed(env):
    assert start(env).ok
    write_state(env)
    v = view(env, 300 + rec.FINISH_OVERDUE_S - 1, row(0))
    assert v.phase is rec.Phase.FINISHING and "tarde" not in v.detail
    v = view(env, 300 + rec.FINISH_OVERDUE_S + 5, row(0))
    assert v.phase is rec.Phase.FINISHING and "Va tarde" in v.detail and "4242" in v.detail


def test_failed_without_finish_time_has_no_elapsed(env):
    assert start(env).ok
    write_state(env)
    for path in (env.proc / "4242").iterdir():
        path.unlink()
    (env.proc / "4242").rmdir()
    v = view(env, 5000)
    assert v.phase is rec.Phase.FAILED and v.elapsed_s is None


def test_only_dashboard_recording_reaches_launch_and_launch_is_safe():
    """Desde que el tablero graba, el único camino a un proceso es `recording.launch`."""
    users = []
    for path in (rec.ROOT / "dashboard").rglob("*.py"):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            imported = (
                isinstance(node, ast.ImportFrom) and node.module == "coinbase_pipeline.recording"
            )
            if (imported and any(a.name in ("launch", "*") for a in node.names)) or (
                isinstance(node, ast.Attribute) and node.attr == "launch"
            ):
                users.append(path.relative_to(rec.ROOT).as_posix())
    assert sorted(set(users)) == ["dashboard/recording.py"]
    tree = ast.parse(inspect.getsource(wrapper.launch))
    calls = [n for n in ast.walk(tree) if isinstance(n, ast.Call)]
    popen_calls = [c for c in calls if isinstance(c.func, ast.Name) and c.func.id == "popen"]
    assert len(popen_calls) == 1
    (call,) = popen_calls
    keywords = {k.arg for k in call.keywords}
    assert None not in keywords  # sin **kwargs que pudieran colar shell o env
    assert not keywords & {"shell", "executable", "preexec_fn"}
    # `env` solo como copia de lo que pasa quien llama (F03: el tablero fija ahí el destino
    # validado); quien llama es solo `rec.start`, con el entorno del tablero más esa variable.
    (env_kw,) = [k for k in call.keywords if k.arg == "env"]
    assert ast.unparse(env_kw.value) == "None if env is None else dict(env)"
    source = inspect.getsource(rec._start_guarded)
    assert 'child_env = {**os.environ, "CB_CASSANDRA_HOSTS": hosts}' in source
    assert source.count("env=") == 1 and "env=child_env" in source
    first = call.args[0]
    assert isinstance(first, ast.Call) and first.func.id == "list"  # lista de argumentos


def test_lock_without_pid_phases(env):
    write_lock(
        env,
        pid=None,
        run_id=RID,
        started_at=NOW.isoformat(),
        cmdline=rec.command(2, RID, env.control),
    )
    assert view(env, 5).phase is rec.Phase.STARTING
    assert view(env, rec.LOCK_GRACE_S + 1).phase is rec.Phase.FAILED


@pytest.mark.parametrize(
    "status",
    [row(0, run_id="collect-20261217T180000Z"), row(0)],  # a los 20 s: otra corrida; fila vieja
    ids=["otra_corrida", "fila_vieja"],
)
def test_counters_only_from_own_fresh_row(env, status):
    assert start(env).ok
    write_state(env)
    v = view(env, 20, status)
    assert (v.received, v.written, v.pending) == (None, None, None)


def test_counters_never_invented_from_non_integers(env):
    assert start(env).ok
    write_state(env)
    v = view(env, 10, row(-8, received=None, written="98", pending=True))
    assert v.phase is rec.Phase.RECORDING
    assert (v.received, v.written, v.pending) == (None, None, None)


def test_classify_matches_current(env):
    assert start(env).ok
    state = write_state(env)
    lock = lock_of(env)
    now = NOW + timedelta(seconds=10)
    assert rec.classify(state, lock, row(-8), now, proc_root=env.proc) is rec.Phase.RECORDING
    assert rec.classify(None, lock, None, now, proc_root=env.proc) is rec.Phase.STARTING
    done = {**state, "phase": "done"}
    assert rec.classify(done, None, None, now, proc_root=env.proc) is rec.Phase.DONE


def test_latest_recording_is_chosen_without_lock(env):
    write_state(env, phase="failed", exit_code=2)
    other = "collect-20261217T170000Z"
    write_json_atomic(rec.state_path(other, env.control), {"run_id": other, "phase": "done"})
    (env.control / "notas.state.json").write_text("{}", encoding="utf-8")
    assert view(env, 1).run_id == RID


def test_pick_status_row_takes_latest_of_the_run():
    rows = [row(10), row(3, received=7), row(1, run_id="collect-otro"), {"run_id": RID}]
    assert rec.pick_status_row(rows, RID)["received"] == 7
    assert rec.pick_status_row(rows, "collect-nadie") is None
    assert rec.pick_status_row(None, RID) is None


def test_log_tail_keeps_last_lines_and_hides_secrets(tmp_path, monkeypatch):
    monkeypatch.setenv("CB_INGEST_PASSWORD", "clave-real-123")
    log = tmp_path / "x.log"
    lines = [f"línea {i}" for i in range(100)]
    lines += ["conectando con password=hunter2", "traza: clave-real-123", "CB_INGEST_PASSWORD=x9"]
    log.write_text("\n".join(lines) + "\n", encoding="utf-8")
    tail = rec.log_tail(log, lines=5)
    assert tail.splitlines()[0] == "línea 98"
    assert len(tail.splitlines()) == 5
    assert "hunter2" not in tail and "clave-real-123" not in tail and "x9" not in tail
    assert rec.log_tail(tmp_path / "no-existe.log") == ""
