"""F01 en el tablero: una captura vacía (código 0, cero tickers válidos) se ve como fallida y no
se ofrece para procesar.

El estado lo escribe el envoltorio real (`coinbase_pipeline.recording.main`) con `cli.main`
sustituido por un doble; la franja de 01 · Mercado se dibuja con AppTest y una foto viva doble.
Ningún proceso real, ninguna conexión a Cassandra.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace

import pytest

pytest.importorskip("streamlit")

import pandas as pd

from coinbase_pipeline import cli, recording
from dashboard import recording as rec
from dashboard import runtime

ROOT = Path(__file__).resolve().parents[2]
APP = str(ROOT / "dashboard" / "app.py")
RID = "collect-20261217T190000Z"


@pytest.fixture
def control(tmp_path, monkeypatch):
    """Graba el estado como lo haría el hijo: cwd = tmp_path (diario relativo), control en tmp."""
    monkeypatch.chdir(tmp_path)
    # El conftest del tablero apunta a un puerto cerrado; el envoltorio solo acepta el clúster
    # del proyecto (F03). Nada se conecta: `cli.main` es un doble.
    monkeypatch.setenv("CB_CASSANDRA_HOSTS", "127.0.0.1:19041,127.0.0.1:19042,127.0.0.1:19043")
    control = tmp_path / "data" / "recordings"
    proc = tmp_path / "proc"
    control.mkdir(parents=True)
    proc.mkdir()
    monkeypatch.setattr(rec, "CONTROL_DIR", control)
    monkeypatch.setattr(rec, "PROC", proc)

    def no_launch(*args, **kwargs):
        pytest.fail("la prueba intentó lanzar un proceso")

    monkeypatch.setattr(rec, "launch", no_launch)
    monkeypatch.setattr(runtime, "recent_ticks", lambda product: (pd.DataFrame(), False))
    return SimpleNamespace(root=tmp_path, control=control, proc=proc)


def record_empty_capture(env, monkeypatch, valid=0) -> None:
    journal = env.root / "data" / "journal" / RID

    def main(argv):
        journal.mkdir(parents=True)
        (journal / "collect_report.json").write_text(
            json.dumps(
                {
                    "run_id": RID,
                    "ingestion": {
                        "valid_tickers": valid,
                        "written_ok": valid,
                        "pending_total_for_replay": 0,
                    },
                    "stream": {"tickers": {"received": valid, "valid": valid}},
                }
            ),
            encoding="utf-8",
        )
        return 0

    monkeypatch.setattr(cli, "main", main)
    recording.main(["--minutes", "2", "--run-id", RID, "--state", str(rec.state_path(RID))])


def test_empty_capture_is_classified_as_failed(control, monkeypatch):
    record_empty_capture(control, monkeypatch)
    view = rec.current(now=datetime.now(UTC), status_ok=True)
    assert view is not None and view.run_id == RID
    assert view.phase is rec.Phase.FAILED
    # El porqué es explícito: no «terminó con código 0», que se leería como éxito.
    assert "vacía" in view.detail.lower()
    assert "código 0" not in view.detail
    assert view.error and "0 tickers válidos" in view.error


def test_capture_with_tickers_is_still_done(control, monkeypatch):
    record_empty_capture(control, monkeypatch, valid=5)
    assert rec.current(now=datetime.now(UTC), status_ok=True).phase is rec.Phase.DONE


def test_strip_shows_failed_capture_without_processing_offer(control, monkeypatch):
    record_empty_capture(control, monkeypatch)
    # Para dibujar, de vuelta al puerto cerrado: nada de la app debe poder llegar al clúster. Y
    # de vuelta a la raíz: Streamlit lee `.streamlit/config.toml` relativo al directorio de
    # trabajo la primera vez y lo guarda para todo el proceso.
    monkeypatch.setenv("CB_CASSANDRA_HOSTS", "127.0.0.1:9")
    monkeypatch.chdir(ROOT)
    monkeypatch.setenv(rec.ENV_FLAG, "1")
    # Sin foto viva: la franja se dibuja igual (la fase sale de los archivos de control).
    from tests.dashboard.test_market_recording import run_app, strip_text, use_snapshot

    use_snapshot(monkeypatch, ok=False)
    at = run_app(forced=False)
    text = strip_text(at)
    assert "Falló" in text, text
    assert "0 tickers válidos" in text
    assert "Completada" not in text
    assert "process_run.sh" not in " ".join(m.value for m in at.markdown)
