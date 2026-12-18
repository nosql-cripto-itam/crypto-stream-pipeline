"""F02: arranque en frío con la autenticación retrasada a propósito (contenedor desechable aparte).

    env -u PYTHONPATH uv run --locked python evidence/review_fixes_20261212/identity_wait.py

Arranca un Cassandra desechable (misma imagen que compose.test.yaml, tmpfs, `--rm`, puerto
127.0.0.1:19142, nombre de clúster cb-test-cluster) con `-Dcassandra.superuser_setup_delay_ms=45000`:
el puerto CQL abre ~45 s antes de que exista el rol `cassandra`. En cuanto el puerto acepta TCP,
corre `wait_for_identity` (la misma función que usa tests/integration/conftest.py) y registra cada
intento. Al final detiene el contenedor. No toca el clúster académico ni el de compose.test.yaml.
"""

from __future__ import annotations

import socket
import subprocess
import sys
import time
from datetime import UTC, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT / "tests"), str(ROOT)]

from integration.conftest import NotReady, _attempt_identity, wait_for_identity  # noqa: E402

NAME, PORT, DELAY_MS = "cb-test-delayauth", 19142, 45000


def stamp() -> str:
    return datetime.now(UTC).strftime("%H:%M:%S.%f")[:-3]


def main() -> None:
    subprocess.run(
        ["docker", "run", "-d", "--rm", "--name", NAME, "--hostname", NAME,
         "-p", f"127.0.0.1:{PORT}:{PORT}", "--tmpfs", "/var/lib/cassandra",
         "-e", f"CB_NATIVE_PORT={PORT}", "-e", "CASSANDRA_CLUSTER_NAME=cb-test-cluster",
         "-e", "CASSANDRA_DC=dc1", "-e", "CASSANDRA_ENDPOINT_SNITCH=GossipingPropertyFileSnitch",
         "-e", "CASSANDRA_RPC_ADDRESS=0.0.0.0", "-e", "CASSANDRA_BROADCAST_RPC_ADDRESS=127.0.0.1",
         "-e", "MAX_HEAP_SIZE=512M", "-e", "HEAP_NEWSIZE=128M",
         "-e", f"JVM_EXTRA_OPTS=-Dcassandra.superuser_setup_delay_ms={DELAY_MS}",
         "coinbase-pipeline/cassandra:5.0.9-auth"],
        check=True, capture_output=True,
    )  # fmt: skip
    print(f"{stamp()} contenedor {NAME} arrancado (retraso de roles {DELAY_MS} ms)")
    try:
        while True:
            try:
                socket.create_connection(("127.0.0.1", PORT), timeout=0.5).close()
                break
            except OSError:
                time.sleep(0.5)
        print(f"{stamp()} el puerto {PORT} acepta TCP: empieza wait_for_identity")
        attempts = []

        def recorded() -> str:
            try:
                name = _attempt_identity(f"127.0.0.1:{PORT}")
            except NotReady as exc:
                attempts.append(exc.kind)
                print(f"{stamp()} intento {len(attempts)}: reintentable · {exc.kind}")
                raise
            attempts.append(name)
            print(f"{stamp()} intento {len(attempts)}: autenticado · cluster_name={name!r}")
            return name

        started = time.monotonic()
        name = wait_for_identity(recorded, timeout_s=150)
        print(
            f"{stamp()} identidad tras {time.monotonic() - started:.1f} s y {len(attempts)} "
            f"intentos: {name!r}; el código anterior (un solo intento) habría fallado en el 1.º"
        )
        logs = subprocess.run(["docker", "logs", NAME], capture_output=True, text=True)
        for line in (logs.stdout + logs.stderr).splitlines():
            if "Starting listening for CQL" in line or "Created default superuser" in line:
                print("  log de Cassandra:", line.split(" - ", 1)[0].split("] ", 1)[1], "-",
                      line.split(" - ", 1)[1][:70])  # fmt: skip
        if "-Dcassandra.superuser_setup_delay_ms" not in subprocess.run(
            ["docker", "exec", NAME, "ps", "-o", "args=", "-C", "java"],
            capture_output=True, text=True,
        ).stdout:  # fmt: skip
            print("AVISO: la propiedad no aparece en la línea de comandos del JVM")
        else:
            print("  la propiedad -Dcassandra.superuser_setup_delay_ms está en la línea del JVM")
    finally:
        subprocess.run(["docker", "stop", NAME], capture_output=True)
        print(f"{stamp()} contenedor {NAME} detenido (--rm: se elimina solo)")


if __name__ == "__main__":
    main()
