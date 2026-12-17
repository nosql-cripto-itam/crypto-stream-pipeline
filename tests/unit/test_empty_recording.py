"""F01 (revisión de Codex sobre `ac511ce`): una captura que sale con código 0 sin ningún ticker
válido no es una grabación completada.

El envoltorio `coinbase_pipeline.recording` la marca como fallida (con el código del proceso tal
cual y el motivo aparte), conserva el informe y el diario para diagnóstico, y `process_run.sh` se
niega a procesarla. Sin red ni Cassandra: `cli.main` es un doble que deja un diario y un informe.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

from coinbase_pipeline import cli, recording

ROOT = Path(__file__).resolve().parents[2]
RID = "collect-20261217T190000Z"


def collect_report(valid) -> dict:
    """Informe con la forma del de `run_collector` (solo los campos que importan aquí)."""
    return {
        "run_id": RID,
        "observed_duration_s": 120.0,
        "connection": {"connections": 1, "reconnects": 0, "errors": {}},
        "journal_lines": 7,
        "ingestion": {"valid_tickers": valid, "written_ok": 0, "pending_total_for_replay": 0},
        "stream": {"tickers": {"received": 0 if valid == 0 else valid, "valid": valid}},
    }


@pytest.fixture
def paths(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    # El envoltorio fija CB_CASSANDRA_HOSTS en el entorno (F03); setenv lo restaura al final.
    monkeypatch.setenv("CB_CASSANDRA_HOSTS", "127.0.0.1:19041,127.0.0.1:19042,127.0.0.1:19043")
    control = tmp_path / "data" / "recordings"
    control.mkdir(parents=True)
    lock = control / recording.LOCK_NAME
    lock.write_text(json.dumps({"pid": None, "run_id": RID}), encoding="utf-8")
    return SimpleNamespace(
        state=control / f"{RID}.state.json",
        lock=lock,
        journal=tmp_path / "data" / "journal" / RID,
    )


def finished_capture(paths, report: dict | str):
    """Doble de `cli.main`: el colector terminó con código 0 y dejó diario e informe."""

    def main(argv):
        paths.journal.mkdir(parents=True)
        (paths.journal / "20261217T19.ndjson").write_text(
            '{"received_at":"2026-12-17T19:00:01+00:00","connection":1,"raw":"{\\"type\\":'
            '\\"subscriptions\\"}"}\n',
            encoding="utf-8",
        )
        text = report if isinstance(report, str) else json.dumps(report)
        (paths.journal / "collect_report.json").write_text(text, encoding="utf-8")
        return 0

    return main


def run_wrapper(paths) -> int:
    return recording.main(["--minutes", "2", "--run-id", RID, "--state", str(paths.state)])


def state(paths) -> dict:
    return json.loads(paths.state.read_text(encoding="utf-8"))


def test_exit_zero_with_zero_valid_tickers_is_a_failed_capture(paths, monkeypatch):
    monkeypatch.setattr(cli, "main", finished_capture(paths, collect_report(0)))
    code = run_wrapper(paths)
    final = state(paths)
    assert final["phase"] == "failed", final
    assert code != 0
    # El código del proceso se registra tal cual; el porqué va aparte, explícito.
    assert final["exit_code"] == 0
    assert final["failure"] == "empty"
    assert "0 tickers válidos" in final["error"]
    # Informe y diario quedan para diagnóstico; el candado se suelta igual.
    assert json.loads((paths.journal / "collect_report.json").read_text(encoding="utf-8"))
    assert (paths.journal / "20261217T19.ndjson").exists()
    assert not paths.lock.exists()


@pytest.mark.parametrize(
    "report",
    [
        {"run_id": RID},  # sin `stream`
        {"run_id": RID, "stream": {"tickers": {}}},  # sin el conteo
        collect_report(None),
        collect_report("12"),  # texto, no entero
        collect_report(True),  # bool no es un conteo
        collect_report(-1),
        "{no es json",
        "[]",
    ],
    ids=[
        "sin-stream",
        "sin-valid",
        "valid-null",
        "valid-texto",
        "valid-bool",
        "negativo",
        "json-roto",
        "no-objeto",
    ],
)
def test_exit_zero_without_a_readable_positive_count_is_failed(report, paths, monkeypatch):
    monkeypatch.setattr(cli, "main", finished_capture(paths, report))
    assert run_wrapper(paths) != 0
    final = state(paths)
    assert final["phase"] == "failed"
    assert final["exit_code"] == 0
    assert final["error"]
    assert (paths.journal / "collect_report.json").exists()


def test_exit_zero_with_valid_tickers_is_still_done(paths, monkeypatch):
    monkeypatch.setattr(cli, "main", finished_capture(paths, collect_report(2912)))
    assert run_wrapper(paths) == 0
    final = state(paths)
    assert final["phase"] == "done"
    assert final["exit_code"] == 0 and final["error"] is None
    assert final.get("failure") is None


@pytest.mark.parametrize(
    ("report", "problem"),
    [
        (collect_report(0), True),
        (collect_report(1), False),
        ({"stream": {"tickers": {"valid": 0}}, "ingestion": {"valid_tickers": 5}}, True),
        (None, True),
    ],
)
def test_empty_capture_reason(report, problem):
    reason = recording.empty_capture_reason(report)
    assert (reason is not None) is problem


# --- process_run.sh no procesa una captura vacía ----------------------------------------------

UNUSED_RUN = "collect-20000101T000000Z"  # nunca existió: el script no debe crear nada para ella


@pytest.mark.skipif(shutil.which("uv") is None, reason="process_run.sh usa uv")
def test_process_run_refuses_an_empty_capture(tmp_path):
    journal = tmp_path / "journal"
    journal.mkdir()
    (journal / "collect_report.json").write_text(json.dumps(collect_report(0)), encoding="utf-8")
    out = ROOT / "runs" / UNUSED_RUN
    assert not out.exists()
    env = {k: v for k, v in os.environ.items() if k != "PYTHONPATH"}
    # Si el script llegara a reconciliar, que sea contra un puerto local cerrado, nunca el clúster.
    env["CB_CASSANDRA_HOSTS"] = "127.0.0.1:9"
    try:
        done = subprocess.run(
            ["bash", "scripts/process_run.sh", UNUSED_RUN, "--journal", str(journal)],
            cwd=ROOT,
            env=env,
            capture_output=True,
            text=True,
            timeout=120,
        )
        assert done.returncode == 1, done.stdout + done.stderr
        assert "0 tickers válidos" in done.stderr
        assert not out.exists()  # se negó antes de escribir el manifiesto «processing»
    finally:
        if out.exists():  # solo si la prueba falló a mitad: no dejar basura en runs/
            shutil.rmtree(out)
