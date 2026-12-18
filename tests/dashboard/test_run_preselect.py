"""Preselección de corrida al arrancar: `CB_DASHBOARD_RUN` y `dashboard.sh --corrida`.

Solo lectura de `runs/` y AppTest en modo grabado forzado (sin red). El lanzador se prueba con un
`uv` falso en el PATH que imprime lo que recibió: no arranca Streamlit.
"""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest

pytest.importorskip("streamlit")

from dashboard import runs, runtime

ROOT = Path(__file__).resolve().parents[2]
APP = str(ROOT / "dashboard" / "app.py")
SCRIPT = ROOT / "scripts" / "dashboard.sh"


def _valid() -> list[runs.RunBundle]:
    bundles, _ = runs.discover()
    return bundles


def _other() -> runs.RunBundle:
    """Una corrida válida que NO es la de por omisión (las pruebas asumen el 23 nov por omisión)."""
    others = [b for b in _valid() if not b.default]
    if not others:
        pytest.skip("solo hay una corrida válida en runs/")
    return others[0]


def _default() -> runs.RunBundle:
    return runs.choose(_valid(), None)


# --- runtime (sin Streamlit corriendo: el store es un dict) -------------------------------------


def test_valid_env_run_is_selected_once(monkeypatch):
    other = _other()
    monkeypatch.setenv(runtime.RUN_ENV, other.run_id)
    store: dict = {}
    assert runtime.bundle(store).run_id == other.run_id
    assert store[runtime.RUN_KEY] == other.run_id
    assert runtime.DROPPED_KEY not in store
    # El usuario cambia de corrida: la variable ya no la pisa.
    runtime.select_run(_default().run_id, store)
    assert runtime.pin_bundle(store).run_id == _default().run_id


def test_invalid_env_run_is_ignored_with_the_unavailable_notice(monkeypatch):
    monkeypatch.setenv(runtime.RUN_ENV, "collect-20990101T000000Z")
    store: dict = {}
    chosen = runtime.pin_bundle(store)
    assert chosen.run_id == _default().run_id
    assert store.get(runtime.RUN_KEY) is None  # el id inválido no se guarda
    wanted, why, shown = store[runtime.DROPPED_KEY]
    assert wanted == "collect-20990101T000000Z" and shown == _default().run_id
    assert "CB_DASHBOARD_RUN" in why


def test_env_does_not_override_an_existing_choice(monkeypatch):
    other = _other()
    monkeypatch.setenv(runtime.RUN_ENV, other.run_id)
    store = {runtime.RUN_KEY: _default().run_id}
    assert runtime.bundle(store).run_id == _default().run_id


def test_without_env_the_default_is_unchanged(monkeypatch):
    monkeypatch.delenv(runtime.RUN_ENV, raising=False)
    store: dict = {}
    assert runtime.bundle(store).run_id == _default().run_id
    assert runtime.DROPPED_KEY not in store


# --- AppTest -------------------------------------------------------------------------------------


def _app(monkeypatch, run_id: str):
    import streamlit as st
    from streamlit.testing.v1 import AppTest

    monkeypatch.setenv(runtime.RUN_ENV, run_id)
    monkeypatch.setenv("CB_DASHBOARD_RECORDED", "1")
    monkeypatch.setattr(runtime, "live_snapshot", lambda: pytest.fail("grabado forzado no observa"))
    st.cache_data.clear()
    st.cache_resource.clear()
    at = AppTest.from_file(APP, default_timeout=60)
    at.run()
    assert not at.exception, at.exception
    return at


def _text(at) -> str:
    return " ".join(m.value for m in at.markdown)


def test_apptest_opens_on_the_env_run_and_the_selector_then_wins(monkeypatch):
    other = _other()
    at = _app(monkeypatch, other.run_id)
    assert at.session_state[runtime.RUN_KEY] == other.run_id
    assert f"· {other.run_id}" in _text(at)  # la cabecera nombra la corrida preseleccionada
    assert "ya no está disponible" not in _text(at)
    # El selector cambia la corrida y la variable no la vuelve a imponer.
    default = _default().run_id
    at.selectbox(key="_cb_run_select").set_value(default).run()
    assert not at.exception
    assert at.session_state[runtime.RUN_KEY] == default
    at.run()
    assert at.session_state[runtime.RUN_KEY] == default
    assert f"· {default}" in _text(at)


def test_apptest_invalid_env_run_shows_the_notice_and_the_default(monkeypatch):
    at = _app(monkeypatch, "collect-20990101T000000Z")
    text = _text(at)
    assert "La corrida <code>collect-20990101T000000Z</code> ya no está disponible" in text
    assert f"Se muestra <code>{_default().run_id}</code>" in text
    assert f"· {_default().run_id}" in text


# --- Lanzador ------------------------------------------------------------------------------------


@pytest.fixture
def fake_uv(tmp_path):
    """`uv` falso: imprime CB_DASHBOARD_RUN, CB_DASHBOARD_RECORDED y sus argumentos."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    uv = bin_dir / "uv"
    uv.write_text(
        "#!/usr/bin/env bash\n"
        'echo "RUN=${CB_DASHBOARD_RUN-<sin>}"\n'
        'echo "RECORDED=${CB_DASHBOARD_RECORDED-<sin>}"\n'
        'printf "ARG=%s\\n" "$@"\n',
        encoding="utf-8",
    )
    uv.chmod(0o755)
    return bin_dir


def _launch(fake_uv: Path, *args: str, env_run: str | None = None):
    env = {**os.environ, "PATH": f"{fake_uv}:{os.environ['PATH']}"}
    env.pop("CB_DASHBOARD_RUN", None)
    if env_run is not None:
        env["CB_DASHBOARD_RUN"] = env_run
    return subprocess.run(
        ["bash", str(SCRIPT), *args], capture_output=True, text=True, env=env, timeout=30
    )


@pytest.mark.parametrize(
    "args",
    [
        ("vivo", "--corrida", "collect-20261217T170221Z", "--server.port", "8635"),
        ("vivo", "--server.port", "8635", "--corrida", "collect-20261217T170221Z"),
        ("vivo", "--corrida=collect-20261217T170221Z", "--server.port", "8635"),
    ],
    ids=["antes", "despues", "igual"],
)
def test_launcher_exports_corrida_and_does_not_pass_it_to_streamlit(fake_uv, args):
    out = _launch(fake_uv, *args)
    assert out.returncode == 0, out.stderr
    lines = out.stdout.splitlines()
    assert "RUN=collect-20261217T170221Z" in lines and "RECORDED=0" in lines
    argv = [line.removeprefix("ARG=") for line in lines if line.startswith("ARG=")]
    assert "--corrida" not in " ".join(argv) and "collect-20261217T170221Z" not in argv
    assert argv[-2:] == ["--server.port", "8635"]
    assert "dashboard/app.py" in argv


def test_launcher_default_mode_with_corrida(fake_uv):
    out = _launch(fake_uv, "--corrida", "collect-20261217T192618Z")
    assert out.returncode == 0, out.stderr
    assert "RUN=collect-20261217T192618Z" in out.stdout and "RECORDED=1" in out.stdout


def test_launcher_keeps_an_inherited_value_and_corrida_wins(fake_uv):
    inherited = _launch(fake_uv, "grabado", env_run="collect-20261217T170221Z")
    assert inherited.returncode == 0, inherited.stderr
    assert "RUN=collect-20261217T170221Z" in inherited.stdout.splitlines()
    both = _launch(fake_uv, "--corrida", "collect-20261217T192618Z", env_run="collect-x")
    assert "RUN=collect-20261217T192618Z" in both.stdout.splitlines()
    none = _launch(fake_uv, "grabado")
    assert "RUN=" in none.stdout.splitlines()


@pytest.mark.parametrize(
    "args", [("vivo", "--corrida"), ("--corrida", "--server.port"), ("--corrida=",)]
)
def test_launcher_rejects_corrida_without_value(fake_uv, args):
    out = _launch(fake_uv, *args)
    assert out.returncode == 2
    assert "--corrida necesita un run_id" in out.stderr
    assert "ARG=" not in out.stdout
