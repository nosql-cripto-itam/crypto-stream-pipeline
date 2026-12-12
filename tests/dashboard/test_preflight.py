"""La revisión previa: detecta evidencia rota, no toca la red sin --vivo y nunca escribe."""

from __future__ import annotations

import re
import socket
from pathlib import Path

import pytest

pytest.importorskip("pandas")
pytest.importorskip("streamlit")

from dashboard import data, preflight


def _run(**kw) -> tuple[int, str]:
    lines: list[str] = []
    code = preflight.run(
        port=kw.pop("port", 0), check_live=kw.pop("check_live", False), out=lines.append
    )
    return code, "\n".join(lines)


def test_recorded_mode_is_ready_with_the_versioned_evidence(monkeypatch):
    def no_network(*args, **kwargs):
        raise AssertionError("sin --vivo no se abre ninguna conexión")

    monkeypatch.setattr(socket, "create_connection", no_network)
    code, text = _run()
    assert code == 0 and "FALLA" not in text
    assert "960 pendientes → 0 tras replay" in text and "16 266 tickers" in text
    assert text.endswith("el modo grabado está listo")


@pytest.mark.parametrize("target", ["missing", "corrupt", "empty"])
def test_broken_evidence_fails_the_check_and_names_the_source(monkeypatch, tmp_path, target):
    report = tmp_path / "collect.json"
    if target == "corrupt":
        report.write_text("{no es json", encoding="utf-8")
    elif target == "empty":
        report.write_text("", encoding="utf-8")
    monkeypatch.setattr(data, "CAPTURE_REPORT", report)
    code, text = _run()
    assert code == 1
    assert re.search(r"FALLA captura \(colector \+ ETL\): .+", text)
    assert "el modo grabado NO está listo" in text


def test_busy_port_is_only_a_warning():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        s.listen()
        code, text = _run(port=s.getsockname()[1])
    assert code == 0 and "ocupado" in text


def test_preflight_source_never_writes():
    source = Path(preflight.__file__).read_text(encoding="utf-8")
    for pattern in (
        r"\bINSERT\b",
        r"\bUPDATE\b",
        r"\bDELETE\b",
        r"write_text",
        r"open\([^)]*['\"]w",
    ):
        assert not re.search(pattern, source), pattern
