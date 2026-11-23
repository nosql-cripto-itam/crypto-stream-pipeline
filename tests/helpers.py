"""Utilidades compartidas por las pruebas: carga del fixture de frames reales."""

from __future__ import annotations

import json
from pathlib import Path

FIXTURE = Path(__file__).parent / "fixtures" / "real_frames.ndjson"


def real_frames() -> list[str]:
    """Frames de texto exactos capturados del feed real (ver tests/fixtures/README.md)."""
    return [line for line in FIXTURE.read_text(encoding="utf-8").splitlines() if line]


def real_tickers() -> list[dict]:
    return [m for m in map(json.loads, real_frames()) if m["type"] == "ticker"]
