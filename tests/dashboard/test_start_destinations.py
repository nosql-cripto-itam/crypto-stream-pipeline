"""F03 en el tablero: `rec.start` valida el destino de Cassandra antes de todo y le pasa al hijo
exactamente el valor validado; la franja dice por qué no se puede grabar.

Solo dobles (Popen falso, /proc falso, foto viva falsa): ninguna conexión, ningún proceso.
"""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace

import pytest

from dashboard import recording as rec

NOW = datetime(2026, 12, 17, 19, 0, tzinfo=UTC)
APPROVED = "127.0.0.1:19041,127.0.0.1:19042,127.0.0.1:19043"


class FakePopen:
    def __init__(self):
        self.calls: list[tuple[list[str], dict]] = []

    def __call__(self, argv, **kwargs):
        self.calls.append((list(argv), kwargs))
        return SimpleNamespace(pid=4242)


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setenv(rec.ENV_FLAG, "1")
    proc = tmp_path / "proc"
    proc.mkdir()
    return SimpleNamespace(
        proc=proc, control=tmp_path / "recordings", popen=FakePopen(), root=tmp_path / "repo"
    )


def start(env):
    return rec.start(
        2, None, True, now=NOW, popen=env.popen, proc_root=env.proc,
        control_dir=env.control, root=env.root,
    )  # fmt: skip


@pytest.mark.parametrize(
    "value",
    [
        "127.0.0.1:9041,127.0.0.1:9042,127.0.0.1:9043",
        "10.0.0.5:19041",
        "127.0.0.1:19044",
        "localhost:19041",
        "127.0.0.1:19041,10.0.0.5:19042",
        "",
    ],
)
def test_start_refuses_unapproved_destination_before_anything(value, env, monkeypatch):
    monkeypatch.setenv("CB_CASSANDRA_HOSTS", value)
    result = start(env)
    assert not result.ok
    assert "CB_CASSANDRA_HOSTS" in result.reason
    assert env.popen.calls == []
    assert not rec.lock_path(env.control).exists()


def test_start_pins_the_validated_destination_for_the_child(env, monkeypatch):
    monkeypatch.setenv("CB_CASSANDRA_HOSTS", " 127.0.0.1:19041 ,127.0.0.1:19042,127.0.0.1:19043")
    result = start(env)
    assert result.ok, result.reason
    ((_argv, kwargs),) = env.popen.calls
    child_env = kwargs["env"]
    assert child_env["CB_CASSANDRA_HOSTS"] == APPROVED
    # El resto del entorno se hereda (el hijo necesita PATH, HOME…); solo se fija el destino.
    assert child_env.get("PATH") == __import__("os").environ.get("PATH")
    assert child_env[rec.ENV_FLAG] == "1"


def test_destination_problem_reports_reason(monkeypatch):
    monkeypatch.setenv("CB_CASSANDRA_HOSTS", "127.0.0.1:9")
    assert "CB_CASSANDRA_HOSTS" in rec.destination_problem()
    monkeypatch.setenv("CB_CASSANDRA_HOSTS", APPROVED)
    assert rec.destination_problem() is None


@pytest.fixture
def loopback():
    """`server.address` = 127.0.0.1 explícito durante la prueba: no depender de qué directorio de
    trabajo tenía el proceso cuando Streamlit leyó su configuración por primera vez (la guarda
    para todo el proceso). Se restaura al terminar."""
    st_config = pytest.importorskip("streamlit.config")
    before = st_config.get_option("server.address")
    st_config.set_option("server.address", "127.0.0.1")
    yield
    st_config.set_option("server.address", before)


def test_strip_explains_unapproved_destination(tmp_path, monkeypatch, loopback):
    """`tests/dashboard/conftest.py` deja CB_CASSANDRA_HOSTS en un puerto cerrado: la franja lo
    dice y el botón no se puede usar."""
    pytest.importorskip("streamlit")
    import pandas as pd
    from tests.dashboard.test_market_recording import GO, run_app, strip_text, use_snapshot

    from dashboard import runtime

    monkeypatch.setattr(rec, "CONTROL_DIR", tmp_path / "recordings")
    (tmp_path / "proc").mkdir()
    monkeypatch.setattr(rec, "PROC", tmp_path / "proc")
    monkeypatch.setattr(rec, "launch", lambda *a, **k: pytest.fail("no debía lanzar"))
    monkeypatch.setattr(runtime, "recent_ticks", lambda product: (pd.DataFrame(), False))
    monkeypatch.setenv(rec.ENV_FLAG, "1")
    monkeypatch.setenv("CB_CASSANDRA_HOSTS", "127.0.0.1:9")
    use_snapshot(monkeypatch)
    at = run_app(forced=False)
    assert "CB_CASSANDRA_HOSTS" in strip_text(at)
    go = [b for b in at.button if b.key == GO]
    assert go and all(b.disabled for b in go)


def test_strip_allows_recording_with_approved_destination(
    tmp_path, monkeypatch, approved_destination, loopback
):
    """Control: con destino aprobado y 127.0.0.1, la misma franja sí deja grabar."""
    pytest.importorskip("streamlit")
    import pandas as pd
    from tests.dashboard.test_market_recording import GO, run_app, use_snapshot

    from dashboard import runtime

    monkeypatch.setattr(rec, "CONTROL_DIR", tmp_path / "recordings")
    (tmp_path / "proc").mkdir()
    monkeypatch.setattr(rec, "PROC", tmp_path / "proc")
    monkeypatch.setattr(rec, "launch", lambda *a, **k: pytest.fail("no debía lanzar"))
    monkeypatch.setattr(runtime, "recent_ticks", lambda product: (pd.DataFrame(), False))
    monkeypatch.setenv(rec.ENV_FLAG, "1")
    use_snapshot(monkeypatch)
    at = run_app(forced=False)
    go = [b for b in at.button if b.key == GO]
    assert go and not any(b.disabled for b in go)


def test_strip_disabled_when_not_bound_to_loopback(tmp_path, monkeypatch, approved_destination):
    """F02 dentro de la app: si la dirección efectiva no es 127.0.0.1, no hay grabación."""
    pytest.importorskip("streamlit")
    import pandas as pd
    from streamlit import config as st_config
    from tests.dashboard.test_market_recording import GO, run_app, use_snapshot

    from dashboard import runtime

    monkeypatch.setattr(rec, "CONTROL_DIR", tmp_path / "recordings")
    (tmp_path / "proc").mkdir()
    monkeypatch.setattr(rec, "PROC", tmp_path / "proc")
    monkeypatch.setattr(rec, "launch", lambda *a, **k: pytest.fail("no debía lanzar"))
    monkeypatch.setattr(runtime, "recent_ticks", lambda product: (pd.DataFrame(), False))
    monkeypatch.setenv(rec.ENV_FLAG, "1")
    use_snapshot(monkeypatch)
    before = st_config.get_option("server.address")
    st_config.set_option("server.address", "0.0.0.0")
    try:
        at = run_app(forced=False)
    finally:
        st_config.set_option("server.address", before)
    go = [b for b in at.button if b.key == GO]
    assert not go or all(b.disabled for b in go)
    assert any("127.0.0.1" in m.value for m in at.markdown if "cc-rec" in m.value)


def test_launch_passes_env_through():
    from coinbase_pipeline import recording

    seen = {}

    def popen(argv, **kwargs):
        seen.update(kwargs)
        return SimpleNamespace(pid=1)

    recording.launch(["x"], cwd=Path("."), log_path=Path("/dev/null"), popen=popen, env={"A": "1"})
    assert seen["env"] == {"A": "1"}
