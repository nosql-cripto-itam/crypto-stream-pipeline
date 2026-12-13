"""Ciclo de vida del clúster DESECHABLE de pruebas (`compose.test.yaml`), con identidad fija.

    uv run python scripts/disposable_cluster.py config  # solo lee: verifica destino y configuración
    uv run python scripts/disposable_cluster.py up      # arranca y espera healthy
    uv run python scripts/disposable_cluster.py test    # la integración completa, sin argumentos
    uv run python scripts/disposable_cluster.py down    # nunca -v, --rmi ni --remove-orphans

Por qué existe (hallazgos F01 y R01 de la revisión de Codex): `docker compose -f compose.test.yaml`
toma el nombre de proyecto de `COMPOSE_PROJECT_NAME` (entorno o `.env`) antes que del `name:` del
archivo, y el daemon de `DOCKER_HOST`, `DOCKER_CONTEXT` o el contexto activo. Con un nombre heredado
resolvía al proyecto ACADÉMICO; con un destino heredado, verificación y mutación podían ir a otro
daemon. Aquí:

- **Destino**: solo se admite el daemon local de esta instalación WSL, `unix:///var/run/docker.sock`.
  Un `DOCKER_HOST` o `DOCKER_CONTEXT` heredado distinto, variables TLS (daemon remoto) o un contexto
  activo con otro endpoint abortan antes de cualquier llamada a Docker. Cada invocación lleva
  `--host` con ese socket (el flag gana a las variables y llega también al plugin de Compose) y
  el entorno lo fija en `DOCKER_HOST` para los `docker exec` que hace `setup_db` dentro de pytest.
  Si el socket no existe o el daemon no responde, se aborta (nunca se «adivina» otro destino).
- **Proyecto**: `--project-name`, `--project-directory`, `--file` (rutas absolutas) y `--env-file`
  vacío; sin variables `COMPOSE_*` heredadas y con `COMPOSE_REMOVE_ORPHANS=false`.
- **Antes de cualquier acción que cambie algo** se verifican la configuración resuelta (`config
  --format json`) y los contenedores de ese daemon con la etiqueta del proyecto. Si algo no
  coincide, aborta.

`test` exige además: el contenedor de ese daemon sano, de este proyecto y publicando exactamente
`127.0.0.1:19141`, y ese puerto aceptando TCP. No acepta argumentos (C01: con `-k roundtrip`
corría 1 de 5 y decía «integración OK»): es la verificación de integración documentada completa, no
un lanzador de pytest. Corre siempre `pytest -m integration tests/integration`, sin `PYTEST_*`
heredadas y en modo estricto: si el CQL no responde, la sesión falla en vez de saltarse las pruebas.
Al terminar lee el informe JUnit: el éxito exige exactamente las cinco pruebas de `EXPECTED_TESTS`,
cada una una sola vez y aprobada (ni faltantes, ni ajenas, ni duplicadas, ni saltadas, ni fallidas
ni con error). Una prueba nueva o renombrada exige actualizar esa lista: hasta entonces, falla.
Y el informe tiene que ser el que escribe esa invocación de pytest: `<testsuites name="pytest
tests">` con un único `<testsuite name="pytest">` de `<testcase>` directos, con los atributos
exactos que escribe pytest y totales (`tests`, `failures`, `errors`, `skipped`) que coinciden con
los casos; otra raíz, otra forma, atributos ajenos o totales contradictorios también fallan.
La barrera de Python (`tests/integration/conftest.py`: `cluster_name` = `cb-test-cluster` antes de
escribir) sigue vigente; esta es la de infraestructura, previa a ella.
"""

from __future__ import annotations

import json
import os
import socket
import stat
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET
from collections import Counter
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
COMPOSE_FILE = ROOT / "compose.test.yaml"
INTEGRATION_DIR = ROOT / "tests" / "integration"
PROJECT = "coinbase-pipeline-test"
SERVICE = "cassandra-test"
CONTAINER = "cb-test-cassandra"
CLUSTER_NAME = "cb-test-cluster"
PORT = "19141"
ACADEMIC_PROJECT = "coinbase-pipeline"  # compose.yaml: nunca debe resolverse a este nombre
# El único daemon admitido: el Docker Engine local de esta instalación WSL.
DOCKER_SOCKET = Path("/var/run/docker.sock")
DOCKER_ENDPOINT = f"unix://{DOCKER_SOCKET}"
# Variables que eligen o configuran el daemon. Heredadas, se rechazan si contradicen el destino
# admitido; en cualquier caso no pasan a los procesos hijos.
DOCKER_SELECTORS = ("DOCKER_HOST", "DOCKER_CONTEXT")
DOCKER_TLS = ("DOCKER_TLS_VERIFY", "DOCKER_CERT_PATH", "DOCKER_TLS")
STRICT_ENV = "CB_INTEGRATION_STRICT"  # tests/integration/conftest.py: CQL inalcanzable = fallo
# La suite de integración completa, tal como la nombra el informe JUnit de pytest (classname, name).
# `test` solo da éxito si aparecen exactamente estas, una vez cada una y aprobadas.
EXPECTED_TESTS = frozenset(
    ("tests.integration.test_cassandra", name)
    for name in (
        "test_roundtrip_preserva_decimales_y_es_idempotente",
        "test_analytics_no_puede_escribir_ni_borrar",
        "test_monitor_solo_lee_collector_status",
        "test_ingest_no_puede_leer_ticks",
        "test_sin_credenciales_o_superusuario_por_defecto_rechazado",
    )
)
# Lo único que se acepta pasar a `up` y `down`: sin -v/--volumes, --rmi ni --remove-orphans.
UP_ARGS = ("up", "-d", "--wait")
DOWN_ARGS = ("down",)

Runner = Callable[[Sequence[str], Mapping[str, str]], subprocess.CompletedProcess]


class UnsafeConfig(SystemExit):
    """Destino, configuración o daemon no son los del clúster desechable: no se toca nada."""

    def __init__(self, problems: Sequence[str]) -> None:
        super().__init__(
            "ABORTADO, no se ejecutó ninguna acción de Docker que cambie algo:\n  - "
            + "\n  - ".join(problems)
        )
        self.problems = list(problems)


# --- destino Docker -------------------------------------------------------------------------------


def check_docker_env(base: Mapping[str, str]) -> list[str]:
    """Configuración heredada que apunta (o podría apuntar) a otro daemon. No llama a Docker."""
    problems = []
    host = base.get("DOCKER_HOST", "")
    if host and host != DOCKER_ENDPOINT:
        problems.append(
            f"DOCKER_HOST heredado = {host!r}; solo se admite el daemon local {DOCKER_ENDPOINT}"
        )
    context = base.get("DOCKER_CONTEXT", "")
    if context not in ("", "default"):
        problems.append(f"DOCKER_CONTEXT heredado = {context!r}; solo se admite 'default'")
    tls = sorted(k for k in DOCKER_TLS if base.get(k))
    if tls:
        problems.append(f"variables TLS de Docker heredadas {tls}: indican un daemon remoto")
    return problems


def docker_env(base: Mapping[str, str] | None = None) -> dict[str, str]:
    """Entorno de los procesos hijos: destino fijo, sin `COMPOSE_*` ni selectores heredados."""
    env = dict(os.environ if base is None else base)
    for key in [k for k in env if k.upper().startswith("COMPOSE_")]:
        del env[key]
    for key in (*DOCKER_SELECTORS, *DOCKER_TLS):
        env.pop(key, None)
    env["DOCKER_HOST"] = DOCKER_ENDPOINT  # para los `docker` que no arma este script (setup_db)
    env["COMPOSE_REMOVE_ORPHANS"] = "false"
    return env


def docker_argv(*args: str) -> list[str]:
    """Toda llamada a Docker de este script: con el daemon admitido explícito."""
    return ["docker", "--host", DOCKER_ENDPOINT, *args]


def compose_argv(*args: str) -> list[str]:
    """Una invocación de Compose que no depende del directorio actual, de `.env` ni del contexto."""
    return docker_argv(
        "compose",
        "--project-name", PROJECT,
        "--project-directory", str(ROOT),
        "--file", str(COMPOSE_FILE),
        "--env-file", os.devnull,
        *args,
    )  # fmt: skip


def _is_socket(path: Path) -> bool:
    try:
        return stat.S_ISSOCK(path.stat().st_mode)
    except OSError:
        return False


def verify_endpoint(
    run: Runner, env: Mapping[str, str], is_socket: Callable[[Path], bool] = _is_socket
) -> tuple[list[str], str | None]:
    """(problemas, ID del daemon). Lee el contexto activo y pregunta al daemon admitido quién es."""
    if not is_socket(DOCKER_SOCKET):
        return [f"no existe el socket local {DOCKER_SOCKET}: sin daemon admitido no se sigue"], None
    problems = []
    # El contexto activo de la configuración del usuario (lectura local, sin contactar daemons),
    # sin selectores en el entorno para que no lo enmascaren.
    bare = {k: v for k, v in env.items() if k not in DOCKER_SELECTORS}
    context = run(
        ["docker", "context", "inspect", "--format", "{{.Name}}\t{{.Endpoints.docker.Host}}"],
        bare,
    ).stdout.strip()  # fmt: skip
    name, _, endpoint = context.partition("\t")
    if endpoint != DOCKER_ENDPOINT:
        problems.append(
            f"el contexto activo {name!r} apunta a {endpoint!r}; solo se admite {DOCKER_ENDPOINT}"
        )
    daemon = run(docker_argv("info", "--format", "{{.ID}}"), env).stdout.strip()
    if not daemon:
        problems.append(f"el daemon de {DOCKER_ENDPOINT} no informó su ID")
    return problems, daemon or None


# --- configuración y contenedores -----------------------------------------------------------------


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
    """Contenedores que llevan la etiqueta de este proyecto, y dueño del nombre del contenedor.

    Si el nombre ya existe, su etiqueta de proyecto debe ser la de este proyecto: un contenedor sin
    etiqueta (creado fuera de Compose) también es ajeno.
    """
    problems = []
    labelled = run(
        docker_argv("ps", "-a", "--filter", f"label=com.docker.compose.project={PROJECT}",
                    "--format", "{{.Names}}"),
        env,
    ).stdout.split()  # fmt: skip
    strangers = sorted(set(labelled) - {CONTAINER})
    if strangers:
        problems.append(f"el proyecto {PROJECT!r} ya tiene contenedores ajenos: {strangers}")
    rows = run(
        docker_argv("ps", "-a", "--filter", f"name=^{CONTAINER}$",
                    "--format", '{{.Names}}\t{{.Label "com.docker.compose.project"}}'),
        env,
    ).stdout.splitlines()  # fmt: skip
    for row in rows:
        name, _, owner = row.partition("\t")
        if name.strip() != CONTAINER:
            continue  # el filtro de Docker es por expresión regular; solo cuenta el nombre exacto
        if owner.strip() != PROJECT:
            who = (
                f"al proyecto {owner.strip()!r}" if owner.strip() else "a nadie (fuera de Compose)"
            )
            problems.append(f"{CONTAINER} existe y pertenece {who}, no a {PROJECT!r}")
    return problems


def container_problems(run: Runner, env: Mapping[str, str]) -> list[str]:
    """Para `test`: el contenedor de ESTE daemon, sano, de este proyecto y con su único puerto."""
    try:
        out = run(
            docker_argv("container", "inspect", "--format",
                        '{{if .State.Health}}{{.State.Health.Status}}{{else}}sin healthcheck{{end}}'
                        '\t{{index .Config.Labels "com.docker.compose.project"}}'
                        "\t{{json .NetworkSettings.Ports}}", CONTAINER),
            env,
        ).stdout.strip()  # fmt: skip
    except subprocess.CalledProcessError:
        return [f"{CONTAINER} no existe en {DOCKER_ENDPOINT}"]
    health, project, ports_json = [*out.split("\t"), "", "", ""][:3]
    problems = []
    if health != "healthy":
        problems.append(f"{CONTAINER}: estado {health!r}, se esperaba 'healthy'")
    if project != PROJECT:
        problems.append(f"{CONTAINER} pertenece al proyecto {project!r}, no a {PROJECT!r}")
    try:
        ports = json.loads(ports_json or "null") or {}
    except json.JSONDecodeError:
        ports = {"?": ports_json}
    published = sorted(
        (key, b.get("HostIp"), b.get("HostPort"))
        for key, binds in ports.items()
        for b in binds or []
    )
    if published != [(f"{PORT}/tcp", "127.0.0.1", PORT)]:
        problems.append(f"{CONTAINER} publica {published}; se esperaba solo 127.0.0.1:{PORT}")
    return problems


def _port_open(host: str = "127.0.0.1", port: int = int(PORT), timeout: float = 2.0) -> bool:
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


# --- pytest ---------------------------------------------------------------------------------------


def pytest_env(base: Mapping[str, str]) -> dict[str, str]:
    """Entorno de pytest: el de Docker fijado, sin `PYTEST_*` heredadas y en modo estricto."""
    env = {k: v for k, v in base.items() if not k.startswith("PYTEST_")}
    env[STRICT_ENV] = "1"
    return env


def pytest_argv(junit: Path) -> list[str]:
    """Siempre la misma recolección: todo `tests/integration`, sin argumentos del usuario."""
    return [
        sys.executable, "-m", "pytest", "-m", "integration", str(INTEGRATION_DIR),
        f"--junitxml={junit}",
    ]  # fmt: skip


# Lo único que escribe `pytest --junitxml` (9.x) con esta invocación: una raíz, un testsuite, y en
# cada testcase a lo sumo estos hijos de resultado (sin `junit_logging` ni `record_property`).
JUNIT_OUTCOMES = ("skipped", "failure", "error")
# Total del testsuite → hijo de resultado que cuenta (None: cada testcase). Como en pytest, se
# cuentan testcases que TIENEN ese hijo: una prueba aprobada con error al cerrar es un testcase.
JUNIT_TOTALS = {"tests": None, "failures": "failure", "errors": "error", "skipped": "skipped"}
# Atributos exactos de cada nivel (xunit2, el formato por omisión), ni más ni menos: así no hay
# otros totales (p. ej. en la raíz) ni marcas de estado que contradigan a los casos sin que se note.
JUNIT_ATTRS = {
    "testsuites": {"name"},
    "testsuite": {
        "name",
        "errors",
        "failures",
        "skipped",
        "tests",
        "time",
        "timestamp",
        "hostname",
    },
    "testcase": {"classname", "name", "time"},
}

Case = tuple[str, str, str]


def junit_report(path: Path) -> tuple[list[Case], list[str]] | None:
    """(casos, problemas de forma) del informe; None si no se puede leer.

    Cada caso es (classname, name, resultado): «passed», o el primer hijo «skipped», «failure» o
    «error». Problemas de forma: otra raíz, otro testsuite, elementos o atributos ajenos, o totales
    que no coinciden con los casos; con alguno, el informe no es el de la invocación soportada.
    """
    try:
        root = ET.parse(path).getroot()
    except (OSError, ET.ParseError):
        return None
    if (
        root.tag != "testsuites"
        or root.get("name") != "pytest tests"
        or set(root.attrib) != JUNIT_ATTRS["testsuites"]
    ):
        return [], [
            f'raíz <{root.tag}> con {dict(root.attrib)}, no <testsuites name="pytest tests">'
        ]
    suites = list(root)
    if len(suites) != 1 or suites[0].tag != "testsuite" or suites[0].get("name") != "pytest":
        found = [f"<{s.tag} name={s.get('name')!r}>" for s in suites]
        return [], [f'se esperaba un único <testsuite name="pytest"> y hay {found}']
    if set(suites[0].attrib) != JUNIT_ATTRS["testsuite"]:
        return [], [
            f"atributos del testsuite {sorted(suites[0].attrib)} distintos de los de pytest"
        ]
    suite, cases, problems, has = suites[0], [], [], Counter()
    for node in suite:
        tags = [child.tag for child in node]
        if (
            node.tag != "testcase"
            or set(node.attrib) != JUNIT_ATTRS["testcase"]
            or not node.get("classname")
            or not node.get("name")
            or any(tag not in JUNIT_OUTCOMES for tag in tags)
            or len(set(tags)) != len(tags)
        ):
            problems.append(
                f"elemento ajeno en el testsuite: <{node.tag} {sorted(node.attrib)}> con {tags}"
            )
            continue
        cases.append((node.get("classname"), node.get("name"), tags[0] if tags else "passed"))
        has.update(tags)  # cada etiqueta a lo sumo una vez por testcase: cuenta por presencia
    for total, tag in JUNIT_TOTALS.items():
        declared = suite.get(total)
        actual = len(cases) if tag is None else has[tag]
        if declared != str(actual):  # como lo escribe pytest: str(int), sin otra notación
            problems.append(f"el testsuite declara {total}={declared!r} y los casos dan {actual}")
    return cases, problems


def integration_verdict(
    returncode: int, report: tuple[list[Case], list[str]] | None
) -> tuple[int, str]:
    """(código de salida, explicación). Éxito = pytest 0, informe con la forma de pytest y
    exactamente EXPECTED_TESTS aprobadas."""
    if report is None:
        return (returncode or 4), "pytest no dejó informe JUnit: no se puede afirmar nada"
    cases, malformed = report
    outcomes = Counter(outcome for *_, outcome in cases)
    counts = (
        f"{len(cases) - outcomes['skipped']} ejecutadas, {outcomes['passed']} pasaron, "
        f"{outcomes['skipped']} saltadas, {outcomes['failure']} fallaron, "
        f"{outcomes['error']} con error"
    )
    if returncode != 0:  # el código de pytest (o de la barrera de identidad) manda
        return returncode, f"integración FALLÓ (pytest {returncode}): {counts}"
    if malformed:  # sin la forma de pytest, ni los casos ni los totales son de fiar
        return 4, "informe JUnit no válido: " + "; ".join(malformed)
    seen = Counter((module, name) for module, name, _ in cases)
    problems = []
    if missing := sorted(name for module, name in EXPECTED_TESTS - seen.keys()):
        problems.append(f"faltan {missing}")
    if unexpected := sorted(f"{m}::{n}" for m, n in seen.keys() - EXPECTED_TESTS):
        problems.append(f"no esperadas {unexpected}")
    if repeated := sorted(name for (_, name), times in seen.items() if times > 1):
        problems.append(f"duplicadas {repeated}")
    if not_passed := sorted(
        f"{name} ({outcome})" for _, name, outcome in cases if outcome != "passed"
    ):
        problems.append(f"no aprobadas {not_passed}")
    if problems:
        return 4, f"integración incompleta: {counts}; " + "; ".join(problems)
    return 0, f"integración OK: {counts}; son exactamente las {len(EXPECTED_TESTS)} esperadas"


# --- orquestación ---------------------------------------------------------------------------------


def _run(argv: Sequence[str], env: Mapping[str, str]) -> subprocess.CompletedProcess:
    return subprocess.run(list(argv), env=dict(env), capture_output=True, text=True, check=True)


def resolved_config(run: Runner = _run, env: Mapping[str, str] | None = None) -> dict:
    env = docker_env() if env is None else env
    return json.loads(run(compose_argv("config", "--format", "json"), env).stdout)


def preflight(
    run: Runner = _run,
    env: Mapping[str, str] | None = None,
    is_socket: Callable[[Path], bool] = _is_socket,
) -> tuple[dict, str]:
    """Verifica destino, configuración y daemon; lanza `UnsafeConfig` antes de cualquier mutación.

    Cualquier fallo al leer (CLI ausente, daemon caído, salida ilegible) también aborta: sin destino
    establecido no se sigue.
    """
    env = docker_env() if env is None else env
    try:
        problems, daemon = verify_endpoint(run, env, is_socket)
        if problems:
            raise UnsafeConfig(problems)
        cfg = resolved_config(run, env)
        problems = verify_config(cfg) + verify_daemon(run, env)
    except (subprocess.CalledProcessError, OSError, json.JSONDecodeError) as exc:
        detail = getattr(exc, "stderr", "") or exc
        raise UnsafeConfig([f"no se pudo establecer el destino Docker: {detail}".strip()]) from None
    if problems:
        raise UnsafeConfig(problems)
    return cfg, daemon or "?"


def main(
    argv: Sequence[str] | None = None,
    *,
    run: Runner = _run,
    call: Callable[..., int] = subprocess.call,
    environ: Mapping[str, str] | None = None,
    is_socket: Callable[[Path], bool] = _is_socket,
    port_open: Callable[[], bool] = _port_open,
) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    command, extra = (args[0], args[1:]) if args else ("config", [])
    if command not in ("config", "up", "test", "down"):
        print(__doc__)
        return 2
    if command != "config" and extra:  # `test` corre siempre la suite completa (C01)
        print(f"{command} no acepta argumentos extra: {extra}", file=sys.stderr)
        return 2
    base = os.environ if environ is None else environ
    if problems := check_docker_env(base):  # antes de cualquier llamada a Docker
        raise UnsafeConfig(problems)
    env = docker_env(base)
    cfg, daemon = preflight(run, env, is_socket)
    print(f"daemon {daemon} en {DOCKER_ENDPOINT} · proyecto {cfg['name']} · servicio {SERVICE} · "
          f"contenedor {CONTAINER} · 127.0.0.1:{PORT} · verificado")  # fmt: skip
    if command == "config":
        return 0
    if command == "test":
        problems = container_problems(run, env)
        if not problems and not port_open():
            problems = [f"127.0.0.1:{PORT} no acepta conexiones aunque {CONTAINER} está sano"]
        if problems:
            print("; ".join(problems) + "; primero `disposable_cluster.py up`", file=sys.stderr)
            return 3
        with tempfile.TemporaryDirectory(prefix="cb-integration-") as tmp:
            junit = Path(tmp) / "junit.xml"
            cmd = pytest_argv(junit)
            print("+", " ".join(cmd), flush=True)
            # pytest vuelve a verificar la identidad del clúster (cluster_name) antes de escribir.
            code, message = integration_verdict(
                call(cmd, cwd=ROOT, env=pytest_env(env)), junit_report(junit)
            )
        print(message, file=sys.stderr if code else sys.stdout)
        return code
    cmd = compose_argv(*(UP_ARGS if command == "up" else DOWN_ARGS))
    print("+", " ".join(cmd), flush=True)
    return call(cmd, env=env, cwd=ROOT)


if __name__ == "__main__":
    raise SystemExit(main())
