"""`cb collect --run-id` y el envoltorio `coinbase_pipeline.recording`, sin red ni Cassandra.

`connect` y `run_collector` se sustituyen por dobles y cada prueba corre en `tmp_path` (la CLI
escribe el diario y la evidencia relativos al directorio de trabajo y carga `./.env`).
"""

from __future__ import annotations

import json
import re
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace

import pytest

from coinbase_pipeline import cli, collector, config, recording, store

RID = "collect-20261217T190000Z"


@pytest.fixture
def workdir(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    return tmp_path


@pytest.fixture
def fake_collect(workdir, monkeypatch):
    """Dobles de `connect` y `run_collector`; devuelve las llamadas registradas."""
    calls: dict = {"connect": [], "run": [], "shutdown": 0}
    monkeypatch.setenv("CB_INGEST_PASSWORD", "dummy-not-a-secret")

    def connect(user, password):
        calls["connect"].append(user)

        def shutdown():
            calls["shutdown"] += 1

        return SimpleNamespace(shutdown=shutdown), object()

    async def run_collector(session, **kwargs):
        calls["run"].append(kwargs)
        return {"run_id": kwargs["run_id"], "journal_dir": str(kwargs["journal_dir"])}

    monkeypatch.setattr(store, "connect", connect)
    monkeypatch.setattr(collector, "run_collector", run_collector)
    return calls


# ---------------------------------------------------------------------------------------------
# cb collect --run-id
# ---------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "value",
    [
        "collect-2026",
        "collect-20261217T190000",
        "replay-20261217T190000Z",
        f"{RID}\n",
        "../collect-20261217T190000Z",
        "collect-\u0662\u0660\u0662\u0666\u0661\u0662\u0661\u0667T190000Z",  # dígitos árabes
    ],
)
def test_collect_rejects_invalid_run_id(value, fake_collect, capsys):
    with pytest.raises(SystemExit) as exc:
        cli.main(["collect", "--seconds", "1", "--run-id", value])
    assert exc.value.code == 2
    assert "collect-AAAAMMDDTHHMMSSZ" in capsys.readouterr().err
    assert fake_collect["connect"] == []
    assert fake_collect["run"] == []


def test_collect_with_run_id_uses_it_for_journal_and_evidence(fake_collect, workdir):
    assert cli.main(["collect", "--seconds", "1", "--run-id", RID]) == 0
    (run,) = fake_collect["run"]
    assert run["run_id"] == RID
    assert run["journal_dir"] == Path("data/journal") / RID
    assert run["duration_s"] == 1.0
    assert (workdir / "evidence" / "collect_20261217T190000Z.json").exists()
    assert fake_collect["connect"] == ["cb_ingest"]
    assert fake_collect["shutdown"] == 1


def test_collect_without_run_id_behaves_as_before(fake_collect, workdir):
    before = datetime.now(UTC).replace(microsecond=0)
    assert cli.main(["collect", "--seconds", "1"]) == 0
    after = datetime.now(UTC)
    (run,) = fake_collect["run"]
    run_id = run["run_id"]
    assert re.fullmatch(r"collect-[0-9]{8}T[0-9]{6}Z", run_id)
    stamp = run_id.removeprefix("collect-")
    assert before <= datetime.strptime(stamp, "%Y%m%dT%H%M%SZ").replace(tzinfo=UTC) <= after
    assert run["journal_dir"] == Path("data/journal") / run_id
    assert (workdir / "evidence" / f"collect_{stamp}.json").exists()
    assert set(run) == {"products", "duration_s", "journal_dir", "run_id", "queue_size"}


def test_collect_out_still_wins_over_run_id_journal(fake_collect, workdir):
    cli.main(["collect", "--seconds", "1", "--run-id", RID, "--out", "otra"])
    assert fake_collect["run"][0]["journal_dir"] == Path("otra")


# ---------------------------------------------------------------------------------------------
# Envoltorio
# ---------------------------------------------------------------------------------------------


@pytest.fixture
def paths(workdir, monkeypatch):
    # El envoltorio valida y fija CB_CASSANDRA_HOSTS en el entorno del proceso (F03): con setenv,
    # monkeypatch lo restaura al terminar cada prueba.
    monkeypatch.setenv("CB_CASSANDRA_HOSTS", config.DEFAULT_HOSTS)
    control = workdir / "data" / "recordings"
    control.mkdir(parents=True)
    lock = control / recording.LOCK_NAME
    lock.write_text(json.dumps({"pid": None, "run_id": RID}), encoding="utf-8")
    return SimpleNamespace(
        state=control / f"{RID}.state.json",
        lock=lock,
        journal=workdir / "data" / "journal" / RID,
    )


def _wrapper(paths, minutes=2):
    return recording.main(["--minutes", str(minutes), "--run-id", RID, "--state", str(paths.state)])


def _state(paths) -> dict:
    return json.loads(paths.state.read_text(encoding="utf-8"))


def test_wrapper_done_when_exit_zero_and_report_exists(paths, monkeypatch):
    seen = {}

    def fake_main(argv):
        seen["argv"] = argv
        seen["state"] = _state(paths)  # «running» ya está escrito mientras corre la captura
        paths.journal.mkdir(parents=True)
        # Con al menos un ticker válido: una captura vacía no es «done» (F01, test_empty_recording).
        (paths.journal / "collect_report.json").write_text(
            '{"stream": {"tickers": {"valid": 1}}}', encoding="utf-8"
        )
        return 0

    monkeypatch.setattr(cli, "main", fake_main)
    assert _wrapper(paths, minutes=5) == 0
    assert seen["argv"] == ["collect", "--seconds", "300", "--run-id", RID]
    running = seen["state"]
    assert running["phase"] == "running"
    assert running["exit_code"] is None and running["finished_at"] is None
    assert running["minutes"] == 5 and isinstance(running["pid"], int)
    final = _state(paths)
    assert final["phase"] == "done"
    assert final["exit_code"] == 0 and final["error"] is None
    assert final["journal_dir"] == str(paths.journal.resolve())
    assert final["started_at"] <= final["finished_at"]
    assert not paths.lock.exists()


def test_wrapper_failed_when_exit_zero_without_report(paths, monkeypatch):
    monkeypatch.setattr(cli, "main", lambda argv: 0)
    assert _wrapper(paths) == 1
    final = _state(paths)
    assert final["phase"] == "failed"
    assert final["exit_code"] == 0
    assert "collect_report.json" in final["error"]
    assert not paths.lock.exists()


def test_wrapper_failed_with_nonzero_exit(paths, monkeypatch):
    monkeypatch.setattr(cli, "main", lambda argv: 2)
    assert _wrapper(paths) == 2
    assert _state(paths)["phase"] == "failed"
    assert _state(paths)["exit_code"] == 2


def test_wrapper_writes_terminal_state_on_exception_without_secrets(paths, monkeypatch):
    monkeypatch.setenv("CB_INGEST_PASSWORD", "s3cr3t-valor")

    def boom(argv):
        raise RuntimeError("falló con password=hunter2 y s3cr3t-valor en la traza")

    monkeypatch.setattr(cli, "main", boom)
    assert _wrapper(paths) == 1
    final = _state(paths)
    assert final["phase"] == "failed"
    assert final["exit_code"] == 1
    assert final["error"].startswith("RuntimeError: ")
    assert "hunter2" not in final["error"] and "s3cr3t-valor" not in final["error"]
    assert final["finished_at"] is not None
    assert not paths.lock.exists()


@pytest.mark.parametrize(
    ("exc", "code", "error"),
    [
        (SystemExit("Falta CB_INGEST_PASSWORD (ver .env.example)"), 1, "Falta CB_INGEST_PASSWORD"),
        (SystemExit(3), 3, "SystemExit(3)"),
        (KeyboardInterrupt(), 1, "KeyboardInterrupt"),
    ],
)
def test_wrapper_normalizes_exits(paths, monkeypatch, exc, code, error):
    def raiser(argv):
        raise exc

    monkeypatch.setattr(cli, "main", raiser)
    assert _wrapper(paths) == code
    final = _state(paths)
    assert final["phase"] == "failed"
    assert final["exit_code"] == code
    assert error in final["error"]
    assert not paths.lock.exists()


def test_wrapper_never_removes_another_runs_lock(paths, monkeypatch):
    other = {"pid": 1, "run_id": "collect-20261217T180000Z"}
    paths.lock.write_text(json.dumps(other), encoding="utf-8")
    monkeypatch.setattr(cli, "main", lambda argv: 1)
    _wrapper(paths)
    assert json.loads(paths.lock.read_text(encoding="utf-8")) == other


@pytest.mark.parametrize(
    "argv",
    [
        ["--minutes", "3", "--run-id", RID, "--state", "STATE"],
        ["--minutes", "2", "--run-id", "collect-hoy", "--state", "STATE"],
        ["--minutes", "2", "--run-id", RID],  # falta --state
    ],
)
def test_wrapper_rejects_bad_arguments_before_anything(argv, paths, monkeypatch):
    monkeypatch.setattr(cli, "main", lambda a: pytest.fail("no debió correr"))
    argv = [str(paths.state) if a == "STATE" else a for a in argv]
    with pytest.raises(SystemExit) as exc:
        recording.main(argv)
    assert exc.value.code == 2
    assert not paths.state.exists()
    assert paths.lock.exists()


def test_sanitize_hides_values_but_keeps_names(monkeypatch):
    monkeypatch.setenv("CB_MONITOR_PASSWORD", "abcd1234")
    text = recording.sanitize(
        "CB_MONITOR_PASSWORD=abcd1234 password: 'x y' token=zzz raw abcd1234 Falta CB_X_PASSWORD"
    )
    assert "abcd1234" not in text and "zzz" not in text and "x y" not in text
    assert "CB_MONITOR_PASSWORD=***" in text
    assert "Falta CB_X_PASSWORD" in text


@pytest.mark.parametrize(
    "text",
    [
        '{"password": "other99"}',
        "{'password': 'hunter2'}",
        '{"CB_INGEST_PASSWORD":"ab", "user": "x"}',
        "{'db_token' : 'p q'}",
    ],
    ids=["json", "repr_dict", "json_sin_espacios", "repr_con_espacios"],
)
def test_sanitize_hides_quoted_keys(text):
    out = recording.sanitize(text)
    for secret in ("other99", "hunter2", '"ab"', "p q"):
        assert secret not in out
    assert "***" in out
    assert ("password" in out.lower()) or ("token" in out)


def test_write_json_atomic_leaves_no_temporary(tmp_path):
    target = tmp_path / "s" / "state.json"
    recording.write_json_atomic(target, {"a": 1})
    recording.write_json_atomic(target, {"a": 2})
    assert recording.read_json(target) == {"a": 2}
    assert [p.name for p in target.parent.iterdir()] == ["state.json"]
