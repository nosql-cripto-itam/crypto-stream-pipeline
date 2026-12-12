"""Ciclo de vida del clúster DESECHABLE de pruebas (`compose.test.yaml`), con identidad fija.

    uv run python scripts/disposable_cluster.py config  # solo lee y verifica la configuración
    uv run python scripts/disposable_cluster.py up      # arranca y espera healthy
    uv run python scripts/disposable_cluster.py test    # pytest -m integration (+ args de pytest)
    uv run python scripts/disposable_cluster.py down    # nunca -v, --rmi ni --remove-orphans

Por qué existe (hallazgo F01 de la revisión de Codex): `docker compose -f compose.test.yaml` toma el
nombre de proyecto de `COMPOSE_PROJECT_NAME` (entorno o `.env` del directorio) antes que del `name:`
del archivo. Con `COMPOSE_PROJECT_NAME=coinbase-pipeline` resolvía al proyecto ACADÉMICO, y con la
eliminación de huérfanos activada un `up` podía borrar sus contenedores antes de que pytest
verificara nada. Aquí cada llamada a Compose:

- fija `--project-name`, `--project-directory`, `--file` (rutas absolutas) y `--env-file` vacío;
- corre sin ninguna variable `COMPOSE_*` heredada y con `COMPOSE_REMOVE_ORPHANS=false`;
- antes de cualquier acción que cambie algo, verifica la configuración resuelta (`config --format
  json`) y los contenedores del daemon con esa etiqueta de proyecto. Si algo no coincide, aborta.

La barrera de Python (`tests/integration/conftest.py`: `cluster_name` = `cb-test-cluster` antes de
escribir) sigue vigente; esta es la de infraestructura, previa a ella.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
COMPOSE_FILE = ROOT / "compose.test.yaml"
PROJECT = "coinbase-pipeline-test"
SERVICE = "cassandra-test"
CONTAINER = "cb-test-cassandra"
CLUSTER_NAME = "cb-test-cluster"
PORT = "19141"
ACADEMIC_PROJECT = "coinbase-pipeline"  # compose.yaml: nunca debe resolverse a este nombre
# Lo único que se acepta pasar a `up` y `down`: sin -v/--volumes, --rmi ni --remove-orphans.
UP_ARGS = ("up", "-d", "--wait")
DOWN_ARGS = ("down",)

Runner = Callable[[Sequence[str], Mapping[str, str]], subprocess.CompletedProcess]


class UnsafeConfig(SystemExit):
    """La configuración resuelta o el daemon no son los del clúster desechable: no se toca nada."""

    def __init__(self, problems: Sequence[str]) -> None:
        super().__init__(
            "ABORTADO, no se ejecutó ninguna acción de Docker que cambie algo:\n  - "
            + "\n  - ".join(problems)
        )
        self.problems = list(problems)


def compose_env(base: Mapping[str, str] | None = None) -> dict[str, str]:
    """El entorno heredado sin `COMPOSE_*` (nombre, archivos, perfiles, huérfanos, env files...)."""
    env = {k: v for k, v in (os.environ if base is None else base).items()}
    for key in [k for k in env if k.upper().startswith("COMPOSE_")]:
        del env[key]
    env["COMPOSE_REMOVE_ORPHANS"] = "false"
    return env


def compose_argv(*args: str) -> list[str]:
    """Una invocación de Compose que no depende del directorio actual ni de `.env`."""
    return [
        "docker", "compose",
        "--project-name", PROJECT,
        "--project-directory", str(ROOT),
        "--file", str(COMPOSE_FILE),
        "--env-file", os.devnull,
        *args,
    ]  # fmt: skip


def verify_config(cfg: Mapping) -> list[str]:
    """Problemas de la configuración resuelta; vacío si es exactamente el clúster desechable."""
    problems = []
    if cfg.get("name") != PROJECT:
        problems.append(f"proyecto resuelto {cfg.get('name')!r}, se esperaba {PROJECT!r}")
    services = cfg.get("services") or {}
    if set(services) != {SERVICE}:
        problems.append(f"servicios {sorted(services)}, se esperaba solo {SERVICE!r}")
    if cfg.get("volumes"):
        problems.append(
            f"declara volúmenes {sorted(cfg['volumes'])}; el clúster de pruebas usa tmpfs"
        )
    svc = services.get(SERVICE) or {}
    if svc.get("container_name") != CONTAINER:
        problems.append(f"contenedor {svc.get('container_name')!r}, se esperaba {CONTAINER!r}")
    env = svc.get("environment") or {}
    if env.get("CASSANDRA_CLUSTER_NAME") != CLUSTER_NAME:
        problems.append(f"CASSANDRA_CLUSTER_NAME={env.get('CASSANDRA_CLUSTER_NAME')!r}")
    ports = [
        (p.get("host_ip"), str(p.get("published")), str(p.get("target")))
        for p in svc.get("ports") or []
    ]
    if ports != [("127.0.0.1", PORT, PORT)]:
        problems.append(f"puertos {ports}, se esperaba solo 127.0.0.1:{PORT}:{PORT}")
    if svc.get("volumes"):
        problems.append("el servicio monta volúmenes o carpetas del host")
    return problems


def verify_daemon(run: Runner, env: Mapping[str, str]) -> list[str]:
    """Contenedores que llevan la etiqueta de este proyecto, y dueño del nombre del contenedor."""
    problems = []
    labelled = run(
        ["docker", "ps", "-a", "--filter", f"label=com.docker.compose.project={PROJECT}",
         "--format", "{{.Names}}"],
        env,
    ).stdout.split()  # fmt: skip
    strangers = sorted(set(labelled) - {CONTAINER})
    if strangers:
        problems.append(f"el proyecto {PROJECT!r} ya tiene contenedores ajenos: {strangers}")
    owner = run(
        ["docker", "ps", "-a", "--filter", f"name=^{CONTAINER}$",
         "--format", '{{.Label "com.docker.compose.project"}}'],
        env,
    ).stdout.split()  # fmt: skip
    if owner and owner != [PROJECT]:
        problems.append(f"{CONTAINER} existe y pertenece al proyecto {owner}, no a {PROJECT!r}")
    return problems


def _run(argv: Sequence[str], env: Mapping[str, str]) -> subprocess.CompletedProcess:
    return subprocess.run(list(argv), env=dict(env), capture_output=True, text=True, check=True)


def resolved_config(run: Runner = _run, env: Mapping[str, str] | None = None) -> dict:
    env = compose_env() if env is None else env
    return json.loads(run(compose_argv("config", "--format", "json"), env).stdout)


def preflight(run: Runner = _run, env: Mapping[str, str] | None = None) -> dict:
    """Verifica configuración y daemon; lanza `UnsafeConfig` antes de cualquier mutación."""
    env = compose_env() if env is None else env
    cfg = resolved_config(run, env)
    problems = verify_config(cfg) + verify_daemon(run, env)
    if problems:
        raise UnsafeConfig(problems)
    return cfg


def main(argv: Sequence[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    command, extra = (args[0], args[1:]) if args else ("config", [])
    if command not in ("config", "up", "test", "down"):
        print(__doc__)
        return 2
    env = compose_env()
    cfg = preflight(env=env)
    print(f"proyecto {cfg['name']} · servicio {SERVICE} · contenedor {CONTAINER} · "
          f"127.0.0.1:{PORT} · verificado")  # fmt: skip
    if command == "config":
        return 0
    if command == "test":
        # pytest vuelve a verificar la identidad del clúster (cluster_name) antes de escribir.
        cmd = [sys.executable, "-m", "pytest", "-m", "integration", *extra]
        print("+", " ".join(cmd), flush=True)
        return subprocess.call(cmd, cwd=ROOT)
    if extra:
        print(f"{command} no acepta argumentos extra: {extra}", file=sys.stderr)
        return 2
    cmd = compose_argv(*(UP_ARGS if command == "up" else DOWN_ARGS))
    print("+", " ".join(cmd), flush=True)
    return subprocess.call(cmd, env=env, cwd=ROOT)


if __name__ == "__main__":
    raise SystemExit(main())
