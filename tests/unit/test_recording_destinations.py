"""F03 (revisión de Codex sobre `ac511ce`): una grabación solo escribe en los 3 nodos del
proyecto (127.0.0.1, puertos 19041 a 19043).

Solo dobles: ningún destino prohibido recibe una conexión. `cli.main` y `store.connect` fallan si
alguien llega a ellos con un destino no aprobado; la barrera de `tests/conftest.py` bloquea además
cualquier `Cluster.connect`.
"""

from __future__ import annotations

import json
import os
from types import SimpleNamespace

import pytest

from coinbase_pipeline import cli, config, recording, store

RID = "collect-20261217T190000Z"
APPROVED = "127.0.0.1:19041,127.0.0.1:19042,127.0.0.1:19043"

PROHIBITED = [
    "127.0.0.1:9041,127.0.0.1:9042,127.0.0.1:9043",  # clúster del curso (labs-setup)
    "127.0.0.1:9042",
    "cassandra-node-1:9042",
    "10.0.0.5:19041",
    "192.168.1.20:19042",
    "db.example.com:19041",
    "127.0.0.1:19044",  # otro puerto local
    "127.0.0.1:9",
    "localhost:19041",  # puede resolver a otra cosa (::1): solo el literal aprobado
    "0.0.0.0:19041",
    "[::1]:19041",
    "127.0.0.1:19041,10.0.0.5:19042",  # uno bueno no tapa uno malo
    "127.0.0.1",
    "127.0.0.1:abc",
    "",
    " , ",
    "127.0.0.1:19041,",
]


@pytest.mark.parametrize("value", PROHIBITED)
def test_recording_hosts_rejects_unapproved(value, monkeypatch):
    monkeypatch.setenv("CB_CASSANDRA_HOSTS", value)
    with pytest.raises(ValueError, match="CB_CASSANDRA_HOSTS"):
        config.recording_hosts()


@pytest.mark.parametrize(
    ("value", "canonical"),
    [
        (APPROVED, APPROVED),
        (" 127.0.0.1:19041 , 127.0.0.1:19042,127.0.0.1:19043 ", APPROVED),
        ("127.0.0.1:19042", "127.0.0.1:19042"),
        ("127.0.0.1:19043,127.0.0.1:19041", "127.0.0.1:19043,127.0.0.1:19041"),
    ],
)
def test_recording_hosts_accepts_the_project_nodes(value, canonical, monkeypatch):
    monkeypatch.setenv("CB_CASSANDRA_HOSTS", value)
    assert config.recording_hosts() == canonical


def test_recording_hosts_default_is_the_project_cluster(monkeypatch):
    monkeypatch.delenv("CB_CASSANDRA_HOSTS", raising=False)
    assert config.recording_hosts() == APPROVED


# --- El envoltorio valida antes de llamar a la CLI --------------------------------------------


@pytest.fixture
def paths(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)  # el envoltorio carga ./.env, como la CLI
    # Registrar el valor de antes: el envoltorio fija la variable en el entorno del proceso.
    monkeypatch.setenv("CB_CASSANDRA_HOSTS", APPROVED)
    control = tmp_path / "data" / "recordings"
    control.mkdir(parents=True)
    lock = control / recording.LOCK_NAME
    lock.write_text(json.dumps({"pid": None, "run_id": RID}), encoding="utf-8")
    monkeypatch.setattr(
        store, "connect", lambda *a, **k: pytest.fail("store.connect con destino no aprobado")
    )
    return SimpleNamespace(root=tmp_path, state=control / f"{RID}.state.json", lock=lock)


def run_wrapper(paths) -> int:
    return recording.main(["--minutes", "2", "--run-id", RID, "--state", str(paths.state)])


def never_called(argv):
    pytest.fail("cli.main no debía correr con un destino no aprobado")


@pytest.mark.parametrize(
    "value", ["127.0.0.1:9041,127.0.0.1:9042,127.0.0.1:9043", "10.0.0.5:19041", "127.0.0.1:19044"]
)
def test_wrapper_refuses_inherited_destination(value, paths, monkeypatch):
    monkeypatch.setenv("CB_CASSANDRA_HOSTS", value)
    monkeypatch.setattr(cli, "main", never_called)
    assert run_wrapper(paths) != 0
    final = json.loads(paths.state.read_text(encoding="utf-8"))
    assert final["phase"] == "failed"
    assert "CB_CASSANDRA_HOSTS" in final["error"]
    assert not paths.lock.exists()


def test_wrapper_refuses_dotenv_destination(paths, monkeypatch):
    monkeypatch.delenv("CB_CASSANDRA_HOSTS", raising=False)
    (paths.root / ".env").write_text(
        "CB_CASSANDRA_HOSTS=127.0.0.1:9041,127.0.0.1:9042\n", encoding="utf-8"
    )
    monkeypatch.setattr(cli, "main", never_called)
    assert run_wrapper(paths) != 0
    final = json.loads(paths.state.read_text(encoding="utf-8"))
    assert final["phase"] == "failed"
    assert "CB_CASSANDRA_HOSTS" in final["error"]


def test_wrapper_pins_the_validated_destination(paths, monkeypatch):
    """Lo validado es lo que usa la CLI: un .env que cambia después no lo mueve."""
    monkeypatch.delenv("CB_CASSANDRA_HOSTS", raising=False)
    seen = {}

    def fake_main(argv):
        (paths.root / ".env").write_text("CB_CASSANDRA_HOSTS=10.0.0.5:19041\n", encoding="utf-8")
        config.load_dotenv()  # lo primero que hace la CLI real
        seen["hosts"] = config.hosts()
        return 1

    monkeypatch.setattr(cli, "main", fake_main)
    run_wrapper(paths)
    assert seen["hosts"] == [("127.0.0.1", 19041), ("127.0.0.1", 19042), ("127.0.0.1", 19043)]
    assert os.environ["CB_CASSANDRA_HOSTS"] == APPROVED
