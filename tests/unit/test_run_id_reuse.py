"""`cb collect --run-id` y el arranque del tablero rechazan la identidad de una corrida existente.

Antes de `--run-id` la identidad era siempre el segundo actual; con ella, una identidad tecleada a
mano (o un segundo repetido por el reloj de WSL2, L15) se anexaría al diario de otra corrida,
reescribiría su evidencia versionada y mezclaría filas en Cassandra bajo el mismo ingest_run_id.
Solo dobles: nada conecta a Cassandra ni lanza procesos.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from types import SimpleNamespace

import pytest

from coinbase_pipeline import cli, collector, recording, store

RID = "collect-20261217T170221Z"
STAMP = RID.removeprefix("collect-")


@pytest.fixture
def calls(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("CB_INGEST_PASSWORD", "dummy-not-a-secret")
    seen: dict = {"connect": [], "run": []}

    def connect(user, password):
        seen["connect"].append(user)
        return SimpleNamespace(shutdown=lambda: None), object()

    async def run_collector(session, **kwargs):
        seen["run"].append(kwargs)
        return {"run_id": kwargs["run_id"], "new": True}

    monkeypatch.setattr(store, "connect", connect)
    monkeypatch.setattr(collector, "run_collector", run_collector)
    return seen


def _original_evidence(tmp_path):
    evidence = tmp_path / "evidence" / f"collect_{STAMP}.json"
    evidence.parent.mkdir(parents=True)
    evidence.write_text('{"original": true}\n', encoding="utf-8")
    return evidence


def test_existing_evidence_is_refused_and_left_untouched(calls, tmp_path):
    evidence = _original_evidence(tmp_path)
    with pytest.raises(SystemExit) as exc:
        cli.main(["collect", "--seconds", "1", "--run-id", RID])
    assert f"{RID} ya se usó" in str(exc.value.code)
    assert evidence.read_text(encoding="utf-8") == '{"original": true}\n'
    assert calls["connect"] == [] and calls["run"] == []  # se rechaza antes de conectar
    assert not (tmp_path / "data" / "journal" / RID).exists()


def test_existing_journal_is_refused(calls, tmp_path):
    journal = tmp_path / "data" / "journal" / RID
    journal.mkdir(parents=True)
    (journal / "collect_report.json").write_text("{}", encoding="utf-8")
    with pytest.raises(SystemExit) as exc:
        cli.main(["collect", "--seconds", "1", "--run-id", RID])
    assert "data/journal" in str(exc.value.code)
    assert (journal / "collect_report.json").read_text(encoding="utf-8") == "{}"
    assert calls["connect"] == [] and not (tmp_path / "evidence").exists()


def test_existing_out_directory_is_refused_with_run_id(calls, tmp_path):
    (tmp_path / "otra").mkdir()
    with pytest.raises(SystemExit):
        cli.main(["collect", "--seconds", "1", "--run-id", RID, "--out", "otra"])
    assert calls["connect"] == []


def test_new_run_id_still_runs(calls, tmp_path):
    assert cli.main(["collect", "--seconds", "1", "--run-id", RID]) == 0
    assert calls["run"][0]["run_id"] == RID
    doc = json.loads((tmp_path / "evidence" / f"collect_{STAMP}.json").read_text("utf-8"))
    assert doc == {"run_id": RID, "new": True}


def test_wrapper_records_the_refusal_as_failed(calls, tmp_path):
    evidence = _original_evidence(tmp_path)
    state = tmp_path / "data" / "recordings" / f"{RID}.state.json"
    code = recording.main(["--minutes", "2", "--run-id", RID, "--state", str(state)])
    assert code == 1
    doc = json.loads(state.read_text(encoding="utf-8"))
    assert doc["phase"] == "failed" and "ya se usó" in doc["error"]
    assert evidence.read_text(encoding="utf-8") == '{"original": true}\n'
    assert calls["connect"] == []


# --- El tablero no lanza un hijo que se anexaría a otra corrida -----------------------------------


@pytest.mark.parametrize("taken", ["journal", "evidence"])
def test_dashboard_start_refuses_a_run_id_that_already_has_data(taken, tmp_path, monkeypatch):
    pytest.importorskip("streamlit")
    from dashboard import recording as rec

    monkeypatch.setenv(rec.ENV_FLAG, "1")
    root = tmp_path / "repo"
    if taken == "journal":
        (root / "data" / "journal" / RID).mkdir(parents=True)
    else:
        (root / "evidence").mkdir(parents=True)
        (root / "evidence" / f"collect_{STAMP}.json").write_text("{}", encoding="utf-8")
    (tmp_path / "proc").mkdir()
    launched: list = []
    result = rec.start(
        5,
        None,
        True,
        now=datetime(2026, 12, 17, 17, 2, 21, tzinfo=UTC),
        popen=lambda argv, **kw: launched.append(argv),
        proc_root=tmp_path / "proc",
        control_dir=tmp_path / "recordings",
        root=root,
    )
    assert not result.ok and f"{RID} ya tiene datos" in result.reason
    assert launched == []
    assert rec.read_lock(rec.lock_path(tmp_path / "recordings")) is None  # candado liberado
