"""R01, R02, R03 y R10 con el código anterior y el nuevo, con dobles de Docker y de pytest.

    python evidence/review_closure_20261212/wrapper_old_vs_new.py <raíz del código>

Carga `scripts/disposable_cluster.py` y `tests/integration/conftest.py` de esa raíz (p. ej. una
copia de 012b075 hecha con `git archive`) y reproduce los escenarios de Codex. Nada llama a Docker
ni a pytest de verdad: `run` y `call` son dobles, y `DOCKER_HOST` apunta a una dirección TEST-NET
(192.0.2.0/24, reservada para documentación) que nadie contacta.
"""

from __future__ import annotations

import importlib.util
import inspect
import json
import os
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(sys.argv[1]).resolve()
GOOD = {
    "name": "coinbase-pipeline-test",
    "services": {
        "cassandra-test": {
            "container_name": "cb-test-cassandra",
            "environment": {"CASSANDRA_CLUSTER_NAME": "cb-test-cluster"},
            "ports": [{"host_ip": "127.0.0.1", "published": "19141", "target": 19141}],
        }
    },
}
PORTS = {"19141/tcp": [{"HostIp": "127.0.0.1", "HostPort": "19141"}]}


def load(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


dc = load("dc_under_test", ROOT / "scripts" / "disposable_cluster.py")
guard = load("guard_under_test", ROOT / "tests" / "integration" / "conftest.py")
calls: list[list[str]] = []


def run(argv, env):
    """Docker simulado y sano: contenedor del proyecto, healthy, con su único puerto."""
    calls.append(list(argv))
    text = " ".join(argv)
    if "context inspect" in text:
        out = "default\tunix:///var/run/docker.sock"
    elif " info " in f" {text} ":
        out = "daemon-simulado"
    elif " config " in f" {text} ":
        out = json.dumps(GOOD)
    elif "inspect" in argv:
        out = f"healthy\tcoinbase-pipeline-test\t{json.dumps(PORTS)}"
    elif "{{.Status}}" in text:
        out = "Up 1 minute (healthy)"
    elif "label=" in text:
        out = "cb-test-cassandra\n"
    else:
        out = "cb-test-cassandra\tcoinbase-pipeline-test\n"
    return subprocess.CompletedProcess(argv, 0, stdout=out, stderr="")


def pytest_double(skipped: int):
    """`pytest` simulado: sale con 0 (como pytest cuando todo se salta) y deja su JUnit."""

    def call(cmd, **kw):
        calls.append(list(cmd))
        junit = next((a.split("=", 1)[1] for a in cmd if a.startswith("--junitxml=")), None)
        if junit:
            Path(junit).write_text(
                f'<testsuites><testsuite tests="5" skipped="{skipped}" failures="0" errors="0"/>'
                "</testsuites>",
                encoding="utf-8",
            )
        return 0

    return call


def main_kw(**extra):
    accepted = inspect.signature(dc.main).parameters
    return {k: v for k, v in extra.items() if k in accepted}


def scenario(title, argv, environ, call, **extra):
    calls.clear()
    saved = dict(os.environ)
    os.environ.clear()
    os.environ.update(environ)
    try:
        code = dc.main(argv, run=run, call=call, **main_kw(environ=environ, **extra))
        outcome = f"exit {code}"
    except SystemExit as exc:
        outcome = "ABORTADO: " + str(exc).splitlines()[-1].strip(" -")
    finally:
        os.environ.clear()
        os.environ.update(saved)
    docker = [c for c in calls if c[:1] == ["docker"]]
    unpinned = [c for c in docker if "--host" not in c and c[1:3] != ["context", "inspect"]]
    mutating = [c for c in docker if "up" in c or "down" in c]
    pytest_runs = [c for c in calls if "pytest" in c]
    print(f"{title}: {outcome}; llamadas a Docker {len(docker)} (sin --host: {len(unpinned)}), "
          f"mutaciones {len(mutating)}, pytest {len(pytest_runs)}")  # fmt: skip


print(f"código: {ROOT}")
base = {"PATH": os.environ.get("PATH", "/usr/bin")}
hostile = {**base, "DOCKER_HOST": "tcp://192.0.2.10:2376"}
scenario("R01 up con DOCKER_HOST heredado (TEST-NET)", ["up"], hostile, pytest_double(0))
scenario("R01 up con DOCKER_CONTEXT heredado", ["up"], {**base, "DOCKER_CONTEXT": "remoto"},
         pytest_double(0))  # fmt: skip
scenario("R02 test, contenedor sano y CQL inalcanzable (pytest salta las 5)", ["test"], base,
         pytest_double(5), port_open=lambda: False)  # fmt: skip
scenario("R02 test, pytest sale 0 con las 5 saltadas", ["test"], base, pytest_double(5),
         port_open=lambda: True)  # fmt: skip
scenario("R02 test, 5 ejecutadas y pasan", ["test"], base, pytest_double(0),
         port_open=lambda: True)  # fmt: skip
for arg in ("tests/integration/../dashboard", "tests/integration/../../tests/dashboard"):
    print(f"R10 check_test_args([{arg!r}]) → rechazados: {dc.check_test_args([arg])}")


class Clock:
    t = 0.0

    def __call__(self):
        return self.t

    def sleep(self, s):
        self.t += s


clock, attempts = Clock(), []


def attempt(*_remaining):
    """Cada intento tarda 6 s; el primero no está listo, el segundo da el nombre correcto."""
    attempts.append(clock.t)
    clock.t += 6.0
    if len(attempts) == 1:
        raise guard.NotReady("servidor no disponible", "simulado")
    return "cb-test-cluster"


try:
    name = guard.wait_for_identity(attempt, timeout_s=10, retry_s=2, clock=clock,
                                   sleep=clock.sleep)  # fmt: skip
    print(f"R03 plazo 10 s: ACEPTÓ {name!r} a los {clock.t:.0f} s (intentos a {attempts})")
except RuntimeError as exc:
    print(f"R03 plazo 10 s: rechazó a los {clock.t:.0f} s: {re.sub(r'\s+', ' ', str(exc))}")
