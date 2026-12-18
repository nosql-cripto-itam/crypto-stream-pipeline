"""El ciclo de vida del clúster desechable no se deja redirigir (F01: proyecto; R01: daemon).

Casi todo usa un Docker simulado (`_fake_runner`): la suite por omisión no necesita daemon (R09).
Lo único real por omisión es `docker compose ... config` con `DOCKER_HOST` apuntando a un socket
que no existe (resolver la configuración no contacta al daemon, y así se demuestra), y el script
real rechazando destinos heredados antes de llamar a Docker. Lo que sí pregunta al daemon local va
marcado `docker_daemon` y se pide aparte. Nunca `up` ni `down`: la prueba de lo destructivo es que
el comando que se ARMARÍA no puede apuntar a otro lado.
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
PINNED = ["docker", "--host", dc.DOCKER_ENDPOINT]


def test_inherited_compose_and_docker_selectors_are_dropped_and_the_endpoint_pinned():
    env = dc.docker_env(
        {**HOSTILE, "COMPOSE_ENV_FILES": "/tmp/x", "PATH": "/usr/bin",
         "DOCKER_CONTEXT": "otro", "DOCKER_TLS_VERIFY": "1", "DOCKER_CERT_PATH": "/x"}
    )  # fmt: skip
    assert env == {
        "PATH": "/usr/bin",
        "COMPOSE_REMOVE_ORPHANS": "false",
        "DOCKER_HOST": dc.DOCKER_ENDPOINT,
    }


@pytest.mark.parametrize("args", [dc.UP_ARGS, dc.DOWN_ARGS])
def test_mutating_commands_pin_the_project_and_never_remove_more(args):
    argv = dc.compose_argv(*args)
    assert argv[:3] == PINNED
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


GOOD_PORTS = {"19141/tcp": [{"HostIp": "127.0.0.1", "HostPort": "19141"}], "7000/tcp": None}


def _fake_runner(
    config: dict,
    labelled: str = "",
    owner: str | None = None,
    *,
    context: str = f"default\t{dc.DOCKER_ENDPOINT}",
    daemon: str = "daemon-local",
    container: str | None = None,
):
    """Docker simulado. `owner`: etiqueta de proyecto del contenedor con el nombre fijo (None: no
    existe; "": existe sin etiqueta). `container`: salida de `container inspect` (None: no existe).
    `daemon=None`: el daemon no responde."""
    calls = []

    def run(argv, env):
        calls.append(list(argv))
        text = " ".join(argv)
        if argv[:3] == ["docker", "context", "inspect"]:
            out = context
        elif "info" in argv:
            if daemon is None:
                raise subprocess.CalledProcessError(1, argv, stderr="Cannot connect to the daemon")
            out = daemon
        elif "config" in argv:
            out = json.dumps(config)
        elif "inspect" in argv:
            if container is None:
                raise subprocess.CalledProcessError(1, argv, stderr="No such container")
            out = container
        elif "label=" in text:
            out = labelled
        else:
            out = "" if owner is None else f"{dc.CONTAINER}\t{owner}\n"
        return subprocess.CompletedProcess(argv, 0, stdout=out, stderr="")

    return run, calls


def _healthy(ports=None, health="healthy", project=dc.PROJECT) -> str:
    return f"{health}\t{project}\t{json.dumps(GOOD_PORTS if ports is None else ports)}"


def _reads_are_pinned(calls) -> bool:
    """Toda lectura va al daemon admitido; la única excepción es leer el contexto (local)."""
    return all(c[:3] == ["docker", "context", "inspect"] or c[:3] == PINNED for c in calls)


def _socket_ok(_path) -> bool:
    return True


def test_preflight_rejects_before_any_mutation():
    """Configuración académica o contenedores ajenos con la etiqueta: aborta tras solo leer."""
    bad = copy.deepcopy(GOOD)
    bad["name"] = dc.ACADEMIC_PROJECT
    run, calls = _fake_runner(bad, labelled="cb-cassandra-1\ncb-test-cassandra\n")
    with pytest.raises(dc.UnsafeConfig) as err:
        dc.preflight(run, env={}, is_socket=_socket_ok)
    assert any("cb-cassandra-1" in p for p in err.value.problems)
    assert _reads_are_pinned(calls) and not any(set(c) & {"up", "down"} for c in calls)


def test_container_name_owned_by_another_project_is_rejected():
    run, _ = _fake_runner(GOOD, owner=dc.ACADEMIC_PROJECT)
    with pytest.raises(dc.UnsafeConfig, match="pertenece al proyecto"):
        dc.preflight(run, env={}, is_socket=_socket_ok)


def test_preflight_passes_for_the_disposable_project():
    run, calls = _fake_runner(GOOD, labelled="cb-test-cassandra\n", owner=dc.PROJECT)
    cfg, daemon = dc.preflight(run, env={}, is_socket=_socket_ok)
    assert cfg["name"] == dc.PROJECT and daemon == "daemon-local" and _reads_are_pinned(calls)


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
    """El peligro original (F01), reproducido sin daemon: `config` resuelve al proyecto académico.

    `DOCKER_HOST` apunta a un socket que no existe: si resolver la configuración contactara al
    daemon, esto fallaría. Así la suite por omisión no depende de un daemon (R09).
    """
    cwd, env = _hostile_dir(tmp_path)
    env["DOCKER_HOST"] = f"unix://{tmp_path / 'no-hay-daemon.sock'}"
    out = subprocess.run(
        ["docker", "compose", "-f", str(ROOT / "compose.test.yaml"), "config", "--format", "json"],
        cwd=cwd, env=env, capture_output=True, text=True, check=True,
    )  # fmt: skip
    assert json.loads(out.stdout)["name"] == dc.ACADEMIC_PROJECT


@docker
def test_wrapper_compose_arguments_resolve_the_disposable_project_without_a_daemon(tmp_path):
    """Los argumentos que arma el envoltorio, con todo el entorno hostil y sin daemon (R09)."""
    _, env = _hostile_dir(tmp_path)
    env = dc.docker_env(env)
    env["DOCKER_HOST"] = f"unix://{tmp_path / 'no-hay-daemon.sock'}"  # solo para esta lectura
    argv = dc.compose_argv("config", "--format", "json")
    argv[argv.index("--host") + 1] = env["DOCKER_HOST"]
    out = subprocess.run(argv, cwd=tmp_path, env=env, capture_output=True, text=True, check=True)
    assert dc.verify_config(json.loads(out.stdout)) == []


@pytest.mark.docker_daemon
def test_wrapper_config_against_the_local_daemon_under_hostile_compose_environment(tmp_path):
    """Pregunta al daemon local admitido (solo lecturas): `-m docker_daemon`, fuera de la suite."""
    cwd, env = _hostile_dir(tmp_path)
    out = subprocess.run(
        [sys.executable, str(ROOT / "scripts" / "disposable_cluster.py"), "config"],
        cwd=cwd, env=env, capture_output=True, text=True,
    )  # fmt: skip
    assert out.returncode == 0, out.stderr
    assert f"proyecto {dc.PROJECT}" in out.stdout and "verificado" in out.stdout


@pytest.mark.parametrize(
    ("variable", "value"),
    [("DOCKER_HOST", "tcp://192.0.2.10:2376"), ("DOCKER_HOST", "ssh://otro"),
     ("DOCKER_HOST", "unix:///run/otro.sock"), ("DOCKER_CONTEXT", "remoto"),
     ("DOCKER_TLS_VERIFY", "1"), ("DOCKER_CERT_PATH", "/certs")],
)  # fmt: skip
def test_real_script_rejects_inherited_destinations_before_docker(tmp_path, variable, value):
    """R01 con el script real. Sin `docker` en PATH: si intentara llamarlo, el error sería otro."""
    env = {"PATH": str(tmp_path), "HOME": str(tmp_path), variable: value}
    out = subprocess.run(
        [sys.executable, str(ROOT / "scripts" / "disposable_cluster.py"), "up"],
        env=env, capture_output=True, text=True,
    )  # fmt: skip
    assert out.returncode == 1 and "ABORTADO" in out.stderr and variable in out.stderr, out.stderr


def test_container_name_outside_compose_is_rejected():
    """Un `cb-test-cassandra` sin etiqueta de proyecto (de un `docker run`) también es ajeno."""
    run, _ = _fake_runner(GOOD, owner="")
    with pytest.raises(dc.UnsafeConfig, match="fuera de Compose"):
        dc.preflight(run, env={}, is_socket=_socket_ok)


# --- R01: el destino Docker se establece antes de todo y se fija en cada llamada -----------------


class _Recorder:
    def __init__(self, returncode=0, junit=None):
        self.calls = []
        self.returncode = returncode
        self.junit = junit  # texto del informe JUnit que «escribe» pytest

    def __call__(self, cmd, **kw):
        self.calls.append((list(cmd), kw))
        junit = next((a.split("=", 1)[1] for a in cmd if a.startswith("--junitxml=")), None)
        if junit and self.junit is not None:
            Path(junit).write_text(self.junit, encoding="utf-8")
        return self.returncode


def _main(argv, run, call, environ=None, **kw):
    kw.setdefault("is_socket", _socket_ok)
    kw.setdefault("port_open", lambda: True)
    environ = {"PATH": "/usr/bin"} if environ is None else environ
    return dc.main(argv, run=run, call=call, environ=environ, **kw)


@pytest.mark.parametrize(
    "environ",
    [{"DOCKER_HOST": "tcp://192.0.2.10:2376"}, {"DOCKER_HOST": "unix:///otro.sock"},
     {"DOCKER_CONTEXT": "remoto"}, {"DOCKER_TLS_VERIFY": "1"}],
)  # fmt: skip
def test_inherited_destination_is_rejected_before_any_docker_call(environ):
    run, calls = _fake_runner(GOOD, labelled="cb-test-cassandra\n", owner=dc.PROJECT)
    call = _Recorder()
    for command in ("config", "up", "test", "down"):
        with pytest.raises(dc.UnsafeConfig):
            _main([command], run, call, environ=environ)
    assert calls == [] and call.calls == []


def test_inherited_endpoint_equal_to_the_approved_one_is_accepted():
    run, calls = _fake_runner(GOOD, labelled="cb-test-cassandra\n", owner=dc.PROJECT)
    assert _main(["config"], run, _Recorder(), environ={"DOCKER_HOST": dc.DOCKER_ENDPOINT}) == 0
    assert _reads_are_pinned(calls)


@pytest.mark.parametrize(
    ("runner_kw", "socket_ok", "fragment"),
    [({"context": "remoto\ttcp://192.0.2.10:2376"}, True, "contexto activo"),
     ({"context": "desktop\tunix:///home/x/.docker/desktop.sock"}, True, "contexto activo"),
     ({"daemon": None}, True, "no se pudo establecer"),
     ({"daemon": ""}, True, "no informó su ID"),
     ({}, False, "no existe el socket")],
)  # fmt: skip
def test_unestablished_or_unexpected_destination_fails_closed(runner_kw, socket_ok, fragment):
    run, calls = _fake_runner(GOOD, labelled="cb-test-cassandra\n", owner=dc.PROJECT, **runner_kw)
    call = _Recorder()
    for command in ("up", "down"):
        with pytest.raises(dc.UnsafeConfig, match=fragment):
            _main([command], run, call, is_socket=lambda _p: socket_ok)
    assert call.calls == [] and not any("config" in c for c in calls)


@pytest.mark.parametrize("command", ["up", "down"])
def test_main_verifies_before_the_single_mutating_call(command):
    """F01 + R01 por `main()`: lecturas fijadas al daemon admitido, luego UNA llamada que muta."""
    hostile = {"COMPOSE_PROJECT_NAME": dc.ACADEMIC_PROJECT, "COMPOSE_REMOVE_ORPHANS": "true"}
    run, reads = _fake_runner(GOOD, labelled="cb-test-cassandra\n", owner=dc.PROJECT)
    call = _Recorder()
    assert _main([command], run, call, environ=hostile) == 0
    assert reads and _reads_are_pinned(reads)
    [(cmd, kw)] = call.calls
    assert cmd[:3] == PINNED and command in cmd
    assert cmd[cmd.index("--project-name") + 1] == dc.PROJECT
    assert not {"-v", "--volumes", "--remove-orphans", "--rmi"} & set(cmd)
    compose_vars = {k: v for k, v in kw["env"].items() if k.startswith("COMPOSE_")}
    assert compose_vars == {"COMPOSE_REMOVE_ORPHANS": "false"}
    assert kw["env"]["DOCKER_HOST"] == dc.DOCKER_ENDPOINT and "DOCKER_CONTEXT" not in kw["env"]


def test_main_mutates_nothing_when_preflight_fails():
    bad = copy.deepcopy(GOOD)
    bad["name"] = dc.ACADEMIC_PROJECT
    run, _ = _fake_runner(bad)
    call = _Recorder()
    for command in ("up", "test", "down"):
        with pytest.raises(dc.UnsafeConfig):
            _main([command], run, call)
    assert call.calls == []


# --- R10: `test` solo recoge tests/integration ---------------------------------------------------


@pytest.mark.parametrize(
    "argv",
    [["down", "-v"], ["up", "--remove-orphans"], ["test", "-m", "live_readonly"],
     ["test", "--noconftest"], ["test", "-p", "dashboard"], ["test", "-o", "addopts="],
     ["test", "tests/dashboard"], ["test", "-c", "otro.ini"],
     ["test", "tests/integration/../dashboard"], ["test", "tests/integration"],
     ["test", "tests/integration/test_cassandra.py::test_roundtrip"], ["test", "--lf"],
     ["test", "-k", "--noconftest"], ["test", "--rootdir=/"], ["test", "--pyargs", "dashboard"],
     ["test", "-k", "roundtrip"], ["test", "-q"], ["test", "-x"], ["test", "-v"]],
)  # fmt: skip
def test_main_rejects_arguments_that_could_retarget(argv):
    """Ni `-m` extra (pytest usa el último), ni `--noconftest`, ni rutas, y desde C01 nada en
    absoluto: `-k roundtrip` corría 1 de las 5 y el envoltorio decía «integración OK»."""
    run, reads = _fake_runner(GOOD, labelled="cb-test-cassandra\n", owner=dc.PROJECT)
    call = _Recorder()
    assert _main(argv, run, call) == 2
    assert call.calls == [] and reads == []


def test_pytest_always_collects_only_the_integration_directory(tmp_path):
    junit = tmp_path / "j.xml"
    assert dc.pytest_argv(junit)[1:] == [
        "-m", "pytest", "-m", "integration", str(ROOT / "tests" / "integration"),
        f"--junitxml={junit}",
    ]  # fmt: skip


# --- R02: éxito = pruebas ejecutadas de verdad contra el contenedor verificado -------------------


MODULE = "tests.integration.test_cassandra"
SUITE = sorted(name for _, name in dc.EXPECTED_TESTS)
ROUNDTRIP = "test_roundtrip_preserva_decimales_y_es_idempotente"


def _cases(names=None, outcomes=None, module=MODULE) -> str:
    names = SUITE if names is None else names
    outcomes = outcomes or {}
    return "".join(
        f'<testcase classname="{module}" name="{n}" time="0.1">'
        + (f'<{outcomes[n]} message="x"/>' if n in outcomes else "")
        + "</testcase>"
        for n in names
    )


def _junit(names=None, outcomes=None, module=MODULE, **totals) -> str:
    """Informe JUnit con la forma del de pytest 9: un `<testcase>` por prueba (por omisión, las 5
    aprobadas) y totales coherentes con los casos.

    `outcomes` mapea nombre → «skipped», «failure» o «error»; el resto aprueba. `totals` reemplaza
    atributos del testsuite (`tests`, `failures`, `errors`, `skipped`) para contradecir los casos.
    """
    names = SUITE if names is None else names
    outcomes = outcomes or {}
    count = {o: sum(1 for n in names if outcomes.get(n) == o) for o in dc.JUNIT_OUTCOMES}
    attrs = {
        "errors": count["error"],
        "failures": count["failure"],
        "skipped": count["skipped"],
        "tests": len(names),
        **totals,
    }
    suite_attrs = " ".join(f'{k}="{v}"' for k, v in attrs.items())
    return (
        '<?xml version="1.0" encoding="utf-8"?><testsuites name="pytest tests">'
        f'<testsuite name="pytest" {suite_attrs} time="0.5" timestamp="t" hostname="h">'
        f"{_cases(names, outcomes, module)}</testsuite></testsuites>"
    )


def _test_run(container=None, port_open=True, returncode=0, junit=None, environ=None):
    run, _ = _fake_runner(
        GOOD, labelled="cb-test-cassandra\n", owner=dc.PROJECT,
        container=_healthy() if container is None else container,
    )  # fmt: skip
    call = _Recorder(returncode, _junit() if junit is None else junit)
    code = _main(["test"], run, call, environ=environ, port_open=lambda: port_open)
    return code, call


@pytest.mark.parametrize(
    ("container", "fragment"),
    [("starting\tcoinbase-pipeline-test\t" + json.dumps(GOOD_PORTS), "starting"),
     (_healthy(project="coinbase-pipeline"), "pertenece al proyecto"),
     (_healthy(ports={"19141/tcp": [{"HostIp": "0.0.0.0", "HostPort": "19141"}]}), "publica"),
     (_healthy(ports={"19141/tcp": [{"HostIp": "127.0.0.1", "HostPort": "19041"}]}), "publica"),
     (_healthy(ports={**GOOD_PORTS, "9042/tcp": [{"HostIp": "127.0.0.1", "HostPort": "9042"}]}),
      "publica")],
)  # fmt: skip
def test_test_requires_the_verified_container_and_its_single_binding(container, fragment, capsys):
    code, call = _test_run(container=container)
    assert code == 3 and call.calls == [] and fragment in capsys.readouterr().err


def test_test_fails_when_the_container_does_not_exist():
    run, _ = _fake_runner(GOOD, labelled="", owner=None, container=None)
    call = _Recorder()
    assert _main(["test"], run, call) == 3 and call.calls == []


def test_healthy_container_with_unreachable_cql_port_is_a_failure_not_a_skip(capsys):
    """Lo que reprodujo Codex: contenedor sano, puerto publicado inalcanzable → antes, 0."""
    code, call = _test_run(port_open=False)
    assert code == 3 and call.calls == [] and "no acepta conexiones" in capsys.readouterr().err


@pytest.mark.parametrize(
    ("returncode", "junit", "expected"),
    [(0, _junit([]), 4),                                       # nada recogido o deseleccionado
     (0, _junit(outcomes=dict.fromkeys(SUITE, "skipped")), 4),  # todo saltado
     (0, _junit(outcomes={ROUNDTRIP: "skipped"}), 4),           # un salto inesperado
     (0, _junit(outcomes={ROUNDTRIP: "error"}), 4),             # error con pytest en 0
     (0, "", 4),                                                # sin informe legible
     (1, _junit(outcomes={ROUNDTRIP: "failure"}), 1),           # identidad/autenticación fallida
     (3, _junit([]), 3),                                        # pytest.exit de la barrera
     (0, _junit(), 0)],
)  # fmt: skip
def test_success_requires_executed_tests_and_nothing_skipped(returncode, junit, expected, capsys):
    code, call = _test_run(returncode=returncode, junit=junit)
    assert code == expected
    out = capsys.readouterr()
    if expected == 0:
        assert "5 ejecutadas, 5 pasaron, 0 saltadas" in out.out
    [(cmd, _)] = call.calls
    assert cmd[cmd.index("integration") - 1] == "-m" and str(ROOT / "tests" / "integration") in cmd


def test_pytest_runs_strict_with_the_pinned_docker_env_and_no_inherited_pytest_options():
    code, call = _test_run(environ={"PYTEST_ADDOPTS": "--noconftest", "PATH": "/usr/bin"})
    assert code == 0
    [(cmd, kw)] = call.calls
    assert not any(k.startswith("PYTEST_") for k in kw["env"])
    assert kw["env"]["CB_INTEGRATION_STRICT"] == "1"
    assert kw["env"]["DOCKER_HOST"] == dc.DOCKER_ENDPOINT  # setup_db hace `docker exec`
    assert cmd[3:] == ["-m", "integration", str(ROOT / "tests" / "integration"), *cmd[-1:]]
    assert cmd[-1].startswith("--junitxml=")


# --- C01: el éxito exige exactamente las cinco pruebas de la suite, no un conteo ----------------


@pytest.mark.parametrize(
    ("label", "junit", "fragment"),
    [("una sola prueba aprobada (lo de `-k roundtrip`)", _junit([ROUNDTRIP]), "faltan"),
     ("cinco aprobadas con otras identidades", _junit([f"test_otra_{i}" for i in range(5)]),
      "no esperadas"),
     ("las cinco con otro módulo", _junit(module="tests.integration.test_otro"), "no esperadas"),
     ("cinco casos con una repetida", _junit([*SUITE[:4], SUITE[0]]), "duplicadas"),
     ("las cinco y una repetida", _junit([*SUITE, ROUNDTRIP]), "duplicadas"),
     ("las cinco y una ajena", _junit([*SUITE, "test_extra"]), "no esperadas")],
)  # fmt: skip
def test_success_requires_exactly_the_five_expected_identities(label, junit, fragment, capsys):
    code, _ = _test_run(returncode=0, junit=junit)
    err = capsys.readouterr().err
    assert code == 4, label
    assert "integración incompleta" in err and fragment in err, (label, err)


def test_the_complete_suite_is_the_only_success(capsys):
    code, _ = _test_run(returncode=0, junit=_junit())
    out = capsys.readouterr().out
    assert code == 0
    assert "integración OK: 5 ejecutadas, 5 pasaron, 0 saltadas" in out
    assert "exactamente las 5 esperadas" in out


# --- C01 residual: el informe tiene que ser el que escribe pytest, con totales coherentes --------


@pytest.mark.parametrize(
    ("label", "junit"),
    [("declara una falla y los casos aprueban", _junit(failures=1)),
     ("declara un error y los casos aprueban", _junit(errors=1)),
     ("declara un salto y los casos aprueban", _junit(skipped=1)),
     ("declara 0 saltos y hay uno", _junit(outcomes={ROUNDTRIP: "skipped"}, skipped=0)),
     ("declara 6 pruebas y hay 5", _junit(tests=6)),
     ("declara 4 pruebas y hay 5", _junit(tests=4)),
     ("total que no es un número", _junit(tests="cinco")),
     ("total negativo", _junit(errors=-1)),
     ("total con otra notación de dígito", _junit(tests="\u00b2")),
     ("total con dígitos de otro sistema", _junit(tests="\u0665")),
     ("total con ceros a la izquierda", _junit(tests="05"))],
)  # fmt: skip
def test_contradictory_suite_totals_are_rejected(label, junit, capsys):
    """Repro de Codex: cinco casos aprobados y totales que dicen otra cosa → antes, éxito (0)."""
    code, _ = _test_run(returncode=0, junit=junit)
    err = capsys.readouterr().err
    assert code == 4, label
    assert "informe JUnit no válido" in err and "el testsuite declara" in err, (label, err)


SUITE_ATTRS = (
    'name="pytest" errors="0" failures="0" skipped="0" tests="5" time="0.5" timestamp="t" '
    'hostname="h"'
)
XML = '<?xml version="1.0" encoding="utf-8"?>'


@pytest.mark.parametrize(
    ("label", "junit", "fragment"),
    [("otra raíz con los cinco casos", f"{XML}<report>{_cases()}</report>", "raíz <report"),
     ("testsuite como raíz", f"{XML}<testsuite {SUITE_ATTRS}>{_cases()}</testsuite>",
      "raíz <testsuite"),
     ("testsuites sin el nombre de pytest",
      f"{XML}<testsuites><testsuite {SUITE_ATTRS}>{_cases()}</testsuite></testsuites>",
      "raíz <testsuites> con {}"),
     ("dos testsuites",
      f'{XML}<testsuites name="pytest tests"><testsuite {SUITE_ATTRS}>{_cases()}</testsuite>'
      f"<testsuite {SUITE_ATTRS}/></testsuites>", "un único"),
     ("testsuite con otro nombre",
      f'{XML}<testsuites name="pytest tests"><testsuite name="otro" errors="0" failures="0" '
      f'skipped="0" tests="5">{_cases()}</testsuite></testsuites>', "un único"),
     ("casos anidados en otro elemento",
      f'{XML}<testsuites name="pytest tests"><testsuite {SUITE_ATTRS}><grupo>{_cases()}</grupo>'
      "</testsuite></testsuites>", "elemento ajeno en el testsuite: <grupo"),
     ("elemento ajeno junto a los casos",
      f'{XML}<testsuites name="pytest tests"><testsuite {SUITE_ATTRS}><properties/>{_cases()}'
      "</testsuite></testsuites>", "elemento ajeno en el testsuite: <properties"),
     ("hijo ajeno en un caso",
      _junit().replace('time="0.1"></testcase>', 'time="0.1"><system-out/></testcase>', 1),
      "['system-out']"),
     ("totales también en la raíz",
      _junit().replace('<testsuites name="pytest tests">',
                       '<testsuites name="pytest tests" tests="9" failures="2" errors="1">'),
      "raíz <testsuites>"),
     ("atributo ajeno en la raíz",
      _junit().replace('name="pytest tests"', 'name="pytest tests" status="failed"'),
      "raíz <testsuites>"),
     ("atributo ajeno en el testsuite",
      _junit().replace('hostname="h"', 'hostname="h" disabled="3"'),
      "atributos del testsuite"),
     ("atributo ajeno en un caso",
      _junit().replace('time="0.1">', 'time="0.1" status="failed">', 1),
      "elemento ajeno en el testsuite: <testcase"),
     ("caso sin su atributo time", _junit().replace(' time="0.1"', "", 1),
      "elemento ajeno en el testsuite: <testcase")],
)  # fmt: skip
def test_unexpected_report_structure_is_rejected(label, junit, fragment, capsys):
    """Repro de Codex: otra raíz (los `<testcase>` se buscaban en todo el árbol) → antes 0."""
    code, _ = _test_run(returncode=0, junit=junit)
    err = capsys.readouterr().err
    assert code == 4, label
    assert "informe JUnit no válido" in err and fragment in err, (label, err)


def test_pytest_failure_still_propagates_with_a_malformed_report(capsys):
    code, _ = _test_run(returncode=1, junit=f"{XML}<report>{_cases()}</report>")
    assert code == 1 and "integración FALLÓ (pytest 1)" in capsys.readouterr().err


GENUINE_SUITE = """
import pytest

pytestmark = pytest.mark.integration
SKIP = {skip!r}
""" + "".join(
    f"\n\ndef {name}():\n    if SKIP == {name!r}:\n        pytest.skip('x')\n" for name in SUITE
)


@pytest.mark.parametrize(
    ("skip", "expected", "fragment"),
    [(None, 0, "integración OK: 5 ejecutadas, 5 pasaron"),
     (ROUNDTRIP, 4, "no aprobadas")],
)  # fmt: skip
def test_report_written_by_the_supported_pytest_invocation_is_accepted(
    tmp_path, skip, expected, fragment, capsys
):
    """El informe de verdad: este mismo pytest, con la misma invocación (`-m integration
    tests/integration --junitxml`), sobre cinco pruebas con los nombres de la suite. Su forma y sus
    totales se aceptan; lo único que decide es el resultado de cada prueba."""
    module = tmp_path / "tests" / "integration" / "test_cassandra.py"
    module.parent.mkdir(parents=True)
    module.write_text(GENUINE_SUITE.format(skip=skip), encoding="utf-8")
    (tmp_path / "pytest.ini").write_text("[pytest]\nmarkers =\n    integration: x\n")
    junit = tmp_path / "junit.xml"
    argv = dc.pytest_argv(junit)
    argv[argv.index(str(dc.INTEGRATION_DIR))] = "tests/integration"
    env = {k: v for k, v in os.environ.items() if not k.startswith("PYTEST_")}
    run = subprocess.run(
        [*argv, "-p", "no:cacheprovider"], cwd=tmp_path, env=env, capture_output=True, text=True
    )
    assert run.returncode == 0, run.stdout + run.stderr
    code, _ = _test_run(returncode=run.returncode, junit=junit.read_text(encoding="utf-8"))
    out = capsys.readouterr()
    assert code == expected
    assert "no válido" not in out.err and fragment in (out.out + out.err)
