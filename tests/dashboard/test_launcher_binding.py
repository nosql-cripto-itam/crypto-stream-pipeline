"""F02 (revisión de Codex sobre `ac511ce`): con `grabar`, el tablero escucha solo en 127.0.0.1.

Nunca se levanta un servidor: `uv` es un doble en el PATH que, cuando le piden `streamlit`,
guarda los argumentos y sale; cualquier otra llamada (la revisión previa
`python -m dashboard.launch_check`) va al `uv` real. La dirección efectiva se calcula con el
propio analizador de Streamlit (click + `load_config_options`) en un proceso aparte, con el
entorno y la configuración heredados más hostiles: `STREAMLIT_SERVER_ADDRESS=0.0.0.0` y un
`~/.streamlit/config.toml` con `address = "0.0.0.0"`.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

pytest.importorskip("streamlit")

ROOT = Path(__file__).resolve().parents[2]
REAL_UV = shutil.which("uv")
pytestmark = pytest.mark.skipif(REAL_UV is None, reason="dashboard.sh usa uv")

LOOPBACK = "127.0.0.1"
HOSTILE = "0.0.0.0"
CLOSED = "127.0.0.1:9"
APPROVED = "127.0.0.1:19041,127.0.0.1:19042,127.0.0.1:19043"


def _uv_dirs() -> dict[str, str]:
    """Con HOME falso, uv debe seguir usando su caché y sus Python (sin red)."""
    out = {}
    for var, cmd in (("UV_CACHE_DIR", "cache"), ("UV_PYTHON_INSTALL_DIR", "python")):
        done = subprocess.run([REAL_UV, cmd, "dir"], capture_output=True, text=True, check=True)
        out[var] = done.stdout.strip()
    return out


@pytest.fixture
def launcher(tmp_path):
    """PATH con el doble de uv y HOME con una configuración global hostil."""
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    record = tmp_path / "streamlit_argv.json"
    stub = bin_dir / "uv"
    stub.write_text(
        "#!/usr/bin/env bash\n"
        "# Doble de uv: `streamlit` se registra y no corre; lo demás va al uv real.\n"
        'for a in "$@"; do\n'
        '  if [[ "$a" == streamlit ]]; then\n'
        f'    python3 -c \'import json, os, sys; json.dump({{"argv": sys.argv[1:], '
        f'"env_address": os.environ.get("STREAMLIT_SERVER_ADDRESS"), '
        f'"env_hosts": os.environ.get("CB_CASSANDRA_HOSTS"), '
        f'"env_recording": os.environ.get("CB_DASHBOARD_RECORDING")}}, open("{record}", "w"))\' "$@"\n'
        "    exit 0\n"
        "  fi\n"
        "done\n"
        f'exec {REAL_UV} "$@"\n',
        encoding="utf-8",
    )
    stub.chmod(0o755)
    home = tmp_path / "home"
    (home / ".streamlit").mkdir(parents=True)
    (home / ".streamlit" / "config.toml").write_text(
        f'[server]\naddress = "{HOSTILE}"\n', encoding="utf-8"
    )
    env = {k: v for k, v in os.environ.items() if k != "PYTHONPATH"}
    env.update(_uv_dirs())
    env.update(
        PATH=f"{bin_dir}:{env['PATH']}",
        HOME=str(home),
        STREAMLIT_SERVER_ADDRESS=HOSTILE,
        CB_DASHBOARD_RUN="",
    )
    env.pop("CB_CASSANDRA_HOSTS", None)  # el de por omisión: los tres puertos aprobados

    def run(*args: str, **extra_env: str) -> tuple[subprocess.CompletedProcess, dict | None]:
        record.unlink(missing_ok=True)
        done = subprocess.run(
            ["bash", "scripts/dashboard.sh", *args],
            cwd=ROOT,
            env={**env, **extra_env},
            capture_output=True,
            text=True,
            timeout=180,
        )
        launched = json.loads(record.read_text(encoding="utf-8")) if record.exists() else None
        return done, launched

    run.env = env
    return run


def effective_address(launched: dict, env: dict) -> str | None:
    """`server.address` que vería Streamlit con esos argumentos, ese entorno y esa HOME."""
    argv = launched["argv"]
    st_args = argv[argv.index("streamlit") + 2 :]  # lo que sigue a `streamlit run`
    code = (
        "import json, sys\n"
        "from streamlit import config\n"
        "from streamlit.web import bootstrap, cli\n"
        "ctx = cli.main_run.make_context('run', sys.argv[1:])\n"
        "flags = {k: v for k, v in ctx.params.items() if k not in ('target', 'args')}\n"
        "bootstrap.load_config_options(flag_options=flags)\n"
        "print(json.dumps(config.get_option('server.address')))\n"
    )
    child_env = dict(env)
    if launched.get("env_address") is None:
        child_env.pop("STREAMLIT_SERVER_ADDRESS", None)
    done = subprocess.run(
        [sys.executable, "-c", code, *st_args],
        cwd=ROOT,
        env=child_env,
        capture_output=True,
        text=True,
        timeout=60,
        check=True,
    )
    return json.loads(done.stdout.strip().splitlines()[-1])


@pytest.mark.parametrize(
    "override",
    [
        ["--server.address", HOSTILE],
        [f"--server.address={HOSTILE}"],
        ["--server.address", "::"],
        ["--server.address", LOOPBACK],  # aunque sea el mismo valor: la dirección no se elige
        ["--server.port", "8502", "--server.address", HOSTILE],
        ["--corrida", "collect-20261217T170221Z", "--server.address", HOSTILE],
        ["--", "--server.address", HOSTILE],
    ],
    ids=[
        "espacio",
        "igual",
        "ipv6",
        "mismo-valor",
        "tras-otra-bandera",
        "con-corrida",
        "tras-doble-guion",
    ],
)
def test_grabar_rejects_any_address_override_before_starting(override, launcher):
    done, launched = launcher("grabar", *override)
    assert done.returncode == 2, done.stdout + done.stderr
    assert launched is None, "Streamlit no debió arrancar"
    assert "127.0.0.1" in done.stderr


def test_grabar_binds_loopback_despite_inherited_configuration(launcher):
    done, launched = launcher(
        "grabar", "--corrida", "collect-20261217T170221Z",
        "--server.port", "8502", "--server.fileWatcherType", "none",
    )  # fmt: skip
    assert done.returncode == 0, done.stdout + done.stderr
    assert launched is not None
    # El entorno heredado no llega a Streamlit, y aunque llegara, la bandera fija manda.
    assert launched["env_address"] is None
    assert effective_address(launched, launcher.env) == LOOPBACK
    with_env = dict(launched, env_address=HOSTILE)
    assert effective_address(with_env, launcher.env) == LOOPBACK
    argv = launched["argv"]
    assert argv[argv.index("--server.port") + 1] == "8502"
    assert argv[argv.index("--server.fileWatcherType") + 1] == "none"


def test_grabar_refuses_unapproved_cassandra_destination_before_starting(launcher):
    done, launched = launcher("grabar", CB_CASSANDRA_HOSTS=CLOSED)
    assert done.returncode == 2, done.stdout + done.stderr
    assert launched is None
    assert "CB_CASSANDRA_HOSTS" in done.stderr


def test_grabar_passes_the_validated_destination_and_a_later_dotenv_cannot_move_it(
    launcher, tmp_path, monkeypatch, network_spy
):
    """F03 (re-revisión sobre `2d15287`): el destino que validó la revisión previa llega a
    Streamlit en CB_CASSANDRA_HOSTS. Si `.env` cambia después (127.0.0.1:9042) y el tablero lo
    vuelve a leer al arrancar, con ese entorno solo se intentan los puertos aprobados (y el espía
    los rechaza: no se contacta ningún Cassandra)."""
    from tests.dashboard.test_recording_destination_pin import (
        _REAL_LOAD_DOTENV,
        dashboard_startup,
        exercise_live,
        hostile_dotenv,
        outside_allowlist,
        recording_process,
    )

    from coinbase_pipeline import config

    done, launched = launcher("grabar", "--corrida", "collect-20261217T170221Z")
    assert done.returncode == 0, done.stdout + done.stderr
    assert launched is not None and launched["env_recording"] == "1"
    before = dict(os.environ)
    try:
        recording_process(monkeypatch, hosts=launched["env_hosts"])  # el entorno de Streamlit
        changed = hostile_dotenv(tmp_path)
        monkeypatch.setattr(config, "load_dotenv", lambda _p=None: _REAL_LOAD_DOTENV(changed))
        dashboard_startup()
        exercise_live()
        unapproved = outside_allowlist(network_spy)
        effective = os.environ.get("CB_CASSANDRA_HOSTS")
    finally:
        os.environ.clear()
        os.environ.update(before)
    assert unapproved == [], f"intentos no aprobados: {network_spy}"
    assert launched["env_hosts"] == APPROVED
    assert effective == APPROVED


# --- La revisión previa por sí sola (sin el lanzador) -----------------------------------------


def check(args: list[str], env: dict, *pre: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, "-m", "dashboard.launch_check", *pre, "--", *args],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
        timeout=60,
    )


FIXED = ["dashboard/app.py", "--server.address", LOOPBACK, "--client.showErrorDetails", "none"]


def test_check_accepts_the_fixed_binding(launcher):
    env = {k: v for k, v in launcher.env.items() if k != "STREAMLIT_SERVER_ADDRESS"}
    done = check([*FIXED, "--server.port", "8502"], env)
    assert done.returncode == 0, done.stderr
    # stdout: solo el destino validado (lo que el lanzador le pasa a Streamlit); el resumen, en stderr
    assert done.stdout.strip() == APPROVED
    assert LOOPBACK in done.stderr


@pytest.mark.parametrize(
    ("args", "drop_env"),
    [
        ([*FIXED, "--server.address", HOSTILE], True),  # la última gana en click
        ([*FIXED, f"--server.address={HOSTILE}"], True),
        (["dashboard/app.py", "--client.showErrorDetails", "none"], True),  # sin la bandera fija
        (["dashboard/app.py", "--server.address", HOSTILE], True),
        (FIXED, False),  # STREAMLIT_SERVER_ADDRESS heredada
        ([*FIXED, "--server.addres", HOSTILE], True),  # click no la reconoce: no se adivina
    ],
    ids=["override", "override-igual", "sin-fija", "fija-hostil", "env-heredada", "desconocida"],
)
def test_check_rejects_unsafe_binding(args, drop_env, launcher):
    env = dict(launcher.env)
    if drop_env:
        env.pop("STREAMLIT_SERVER_ADDRESS")
    done = check(args, env)
    assert done.returncode == 2, done.stdout + done.stderr


def test_check_reads_dotenv_destinations(tmp_path, launcher):
    env = {k: v for k, v in launcher.env.items() if k != "STREAMLIT_SERVER_ADDRESS"}
    bad = tmp_path / "bad.env"
    bad.write_text("CB_CASSANDRA_HOSTS=127.0.0.1:9041,127.0.0.1:9042\n", encoding="utf-8")
    done = check(FIXED, env, "--dotenv", str(bad))
    assert done.returncode == 2
    assert "CB_CASSANDRA_HOSTS" in done.stderr
    good = tmp_path / "good.env"
    good.write_text("CB_INGEST_PASSWORD=no-es-real\n", encoding="utf-8")
    assert check(FIXED, env, "--dotenv", str(good)).returncode == 0
