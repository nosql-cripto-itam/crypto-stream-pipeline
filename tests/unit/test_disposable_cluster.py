"""El ciclo de vida del clúster desechable no se deja redirigir al proyecto académico (F01).

Solo se ejecuta `docker compose ... config` (lee y resuelve; no toca contenedores). Nunca `up` ni
`down`: la prueba de lo destructivo es que el comando que se ARMARÍA no puede apuntar a otro lado.
"""

from __future__ import annotations

import copy
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
from scripts import disposable_cluster as dc

ROOT = Path(__file__).resolve().parents[2]
HOSTILE = {
    "COMPOSE_PROJECT_NAME": dc.ACADEMIC_PROJECT,
    "COMPOSE_FILE": str(ROOT / "compose.yaml"),
    "COMPOSE_REMOVE_ORPHANS": "true",
    "COMPOSE_PROFILES": "todo",
    "COMPOSE_PATH_SEPARATOR": ";",
    "COMPOSE_PROJECT_DIRECTORY": "/",
}
GOOD = {
    "name": dc.PROJECT,
    "services": {
        dc.SERVICE: {
            "container_name": dc.CONTAINER,
            "environment": {"CASSANDRA_CLUSTER_NAME": dc.CLUSTER_NAME},
            "ports": [{"host_ip": "127.0.0.1", "published": "19141", "target": 19141}],
            "tmpfs": ["/var/lib/cassandra"],
        }
    },
}
docker = pytest.mark.skipif(shutil.which("docker") is None, reason="sin CLI de Docker")


def test_inherited_compose_variables_are_dropped():
    env = dc.compose_env({**HOSTILE, "COMPOSE_ENV_FILES": "/tmp/x", "PATH": "/usr/bin"})
    assert env == {"PATH": "/usr/bin", "COMPOSE_REMOVE_ORPHANS": "false"}


@pytest.mark.parametrize("args", [dc.UP_ARGS, dc.DOWN_ARGS])
def test_mutating_commands_pin_the_project_and_never_remove_more(args):
    argv = dc.compose_argv(*args)
    assert argv[argv.index("--project-name") + 1] == dc.PROJECT
    assert argv[argv.index("--file") + 1] == str(ROOT / "compose.test.yaml")
    assert argv[argv.index("--project-directory") + 1] == str(ROOT)
    assert argv[argv.index("--env-file") + 1] == os.devnull
    for forbidden in ("-v", "--volumes", "--remove-orphans", "--rmi"):
        assert forbidden not in argv


def test_good_config_passes():
    assert dc.verify_config(GOOD) == []


@pytest.mark.parametrize(
    ("change", "fragment"),
    [
        (lambda c: c.update(name=dc.ACADEMIC_PROJECT), "proyecto resuelto 'coinbase-pipeline'"),
        (lambda c: c["services"].update({"cassandra-1": {}}), "servicios"),
        (lambda c: c.update(volumes={"cb-data-1": {}}), "volúmenes"),
        (lambda c: c["services"][dc.SERVICE].update(container_name="cb-cassandra-1"), "contenedor"),
        (lambda c: c["services"][dc.SERVICE]["ports"][0].update(published="19041"), "puertos"),
        (lambda c: c["services"][dc.SERVICE]["ports"][0].update(host_ip="0.0.0.0"), "puertos"),
        (
            lambda c: c["services"][dc.SERVICE]["environment"].update(
                CASSANDRA_CLUSTER_NAME="cb-cluster"
            ),
            "CASSANDRA_CLUSTER_NAME",
        ),
        (lambda c: c["services"][dc.SERVICE].update(volumes=[{"source": "/x"}]), "monta"),
    ],
)  # fmt: skip
def test_any_deviation_is_rejected(change, fragment):
    cfg = copy.deepcopy(GOOD)
    change(cfg)
    problems = dc.verify_config(cfg)
    assert problems and any(fragment in p for p in problems), problems


def _fake_runner(config: dict, labelled: str = "", owner: str = ""):
    calls = []

    def run(argv, env):
        calls.append(list(argv))
        out = (
            json.dumps(config)
            if "config" in argv
            else labelled
            if "label=" in " ".join(argv)
            else owner
        )
        return subprocess.CompletedProcess(argv, 0, stdout=out, stderr="")

    return run, calls


def test_preflight_rejects_before_any_mutation():
    """Configuración académica o contenedores ajenos con la etiqueta: aborta tras solo leer."""
    bad = copy.deepcopy(GOOD)
    bad["name"] = dc.ACADEMIC_PROJECT
    run, calls = _fake_runner(bad, labelled="cb-cassandra-1\ncb-test-cassandra\n")
    with pytest.raises(dc.UnsafeConfig) as err:
        dc.preflight(run, env={})
    assert any("cb-cassandra-1" in p for p in err.value.problems)
    assert all(c[:3] == ["docker", "ps", "-a"] or "config" in c for c in calls)


def test_container_name_owned_by_another_project_is_rejected():
    run, _ = _fake_runner(GOOD, owner=dc.ACADEMIC_PROJECT)
    with pytest.raises(dc.UnsafeConfig, match="pertenece al proyecto"):
        dc.preflight(run, env={})


def test_preflight_passes_for_the_disposable_project():
    run, _ = _fake_runner(GOOD, labelled="cb-test-cassandra\n", owner=dc.PROJECT)
    assert dc.preflight(run, env={})["name"] == dc.PROJECT


def _hostile_dir(tmp_path: Path) -> tuple[Path, dict[str, str]]:
    """Directorio con `.env`, override y env file que intentan llevar todo al proyecto académico."""
    (tmp_path / ".env").write_text(
        "COMPOSE_PROJECT_NAME=coinbase-pipeline\nCOMPOSE_REMOVE_ORPHANS=true\n", encoding="utf-8"
    )
    (tmp_path / "hostile.env").write_text(
        "COMPOSE_PROJECT_NAME=coinbase-pipeline\n", encoding="utf-8"
    )
    (tmp_path / "compose.override.yaml").write_text(
        "services:\n  cassandra-test:\n    container_name: cb-cassandra-1\n", encoding="utf-8"
    )
    env = {**os.environ, **HOSTILE, "COMPOSE_ENV_FILES": str(tmp_path / "hostile.env")}
    env.pop("PYTHONPATH", None)
    return tmp_path, env


@docker
def test_plain_invocation_is_redirected_by_inherited_environment(tmp_path):
    """El peligro original, reproducido sin mutar nada: `config` resuelve al proyecto académico."""
    cwd, env = _hostile_dir(tmp_path)
    out = subprocess.run(
        ["docker", "compose", "-f", str(ROOT / "compose.test.yaml"), "config", "--format", "json"],
        cwd=cwd, env=env, capture_output=True, text=True, check=True,
    )  # fmt: skip
    assert json.loads(out.stdout)["name"] == dc.ACADEMIC_PROJECT


@docker
def test_wrapper_resolves_the_disposable_project_under_hostile_environment(tmp_path):
    cwd, env = _hostile_dir(tmp_path)
    out = subprocess.run(
        [sys.executable, str(ROOT / "scripts" / "disposable_cluster.py"), "config"],
        cwd=cwd, env=env, capture_output=True, text=True,
    )  # fmt: skip
    assert out.returncode == 0, out.stderr
    assert f"proyecto {dc.PROJECT}" in out.stdout and "verificado" in out.stdout
    # Y la configuración que resolvería cualquier subcomando es la del clúster desechable.
    cfg = dc.resolved_config(env=dc.compose_env(env))
    assert dc.verify_config(cfg) == []
