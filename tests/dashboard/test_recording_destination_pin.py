"""F03, residuo (re-revisión de Codex sobre `2d15287`): al grabar, el tablero solo contacta el
clúster del proyecto, aunque `.env` cambie después de la revisión previa o Streamlit se lance
directo, sin `scripts/dashboard.sh`.

Toda conexión pasa por `network_spy` (`tests/dashboard/conftest.py`): se registra el destino y se
rechaza sin llamar al socket ni al driver reales. Ni el destino prohibido (127.0.0.1:9042, el CQL
del clúster del curso) ni los aprobados (127.0.0.1:19041 a 19043) se contactan de verdad.
"""

from __future__ import annotations

import contextlib
import os
from pathlib import Path

import pytest

from coinbase_pipeline import config
from dashboard import data, live

FORBIDDEN = "127.0.0.1:9042"  # el CQL del clúster del curso (../labs-setup)
APPROVED = ",".join(config.RECORDING_HOSTS)
ALLOWED = {(h, int(p)) for h, p in (item.rsplit(":", 1) for item in config.RECORDING_HOSTS)}
FAKE_PASSWORDS = ("CB_MONITOR_PASSWORD", "CB_ANALYTICS_PASSWORD")


@pytest.fixture
def restore_environ():
    """`config.load_dotenv` escribe en `os.environ` directamente: se deja todo como estaba."""
    before = dict(os.environ)
    yield
    os.environ.clear()
    os.environ.update(before)


def hostile_dotenv(tmp_path: Path) -> Path:
    """El `.env` que el tablero encontraría si alguien lo cambiara: destino prohibido."""
    path = tmp_path / "changed.env"
    lines = [f"CB_CASSANDRA_HOSTS={FORBIDDEN}"] + [f"{v}=no-es-real" for v in FAKE_PASSWORDS]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def clean_dotenv(tmp_path: Path) -> Path:
    """Un `.env` como el real: solo contraseñas (falsas), sin CB_CASSANDRA_HOSTS."""
    path = tmp_path / "clean.env"
    path.write_text("".join(f"{v}=no-es-real\n" for v in FAKE_PASSWORDS), encoding="utf-8")
    return path


_REAL_LOAD_DOTENV = config.load_dotenv  # el original, tomado al importar (antes de cualquier doble)


def read_dotenv_from(monkeypatch, path: Path) -> None:
    """Toda carga de `.env` del tablero (`data`, `LiveClient`) lee `path` en lugar del real."""
    monkeypatch.setattr(config, "load_dotenv", lambda _path=None: _REAL_LOAD_DOTENV(path))


def dashboard_startup() -> None:
    """Lo que hace el proceso de Streamlit al importar el tablero: cargar `.env` (y, desde esta
    corrección, fijar el destino validado al grabar). En `2d15287` no existía `data.load_env`:
    la importación solo llamaba a `config.load_dotenv`; se usa eso para poder correr esta misma
    prueba contra la versión anterior y ver el intento de conexión."""
    startup = getattr(data, "load_env", None)
    if startup is None:
        config.load_dotenv(data.ROOT / ".env")
    else:
        startup()


def exercise_live() -> None:
    """Todo lo que el tablero hace contra Cassandra: sondeo TCP y apertura de las sesiones de
    `cb_monitor` (estado del colector) y `cb_analytics` (lecturas). `LiveClient` vuelve a cargar
    `.env` al crearse, como en el tablero."""
    live.probe_nodes(timeout=0.2)
    client = live.LiveClient(connect_timeout=0.5, cooldown_s=0.0)
    try:
        for role in ("monitor", "analytics"):
            with contextlib.suppress(live.SourceMissing):
                client.session(role, wait=5.0)
    finally:
        client.close(wait_s=2.0)


def outside_allowlist(attempts) -> list:
    return [a for a in attempts if a not in ALLOWED]


def recording_process(monkeypatch, *, hosts: str | None) -> None:
    """Entorno del proceso de Streamlit con la grabación habilitada; `hosts` None = sin fijar."""
    monkeypatch.setenv("CB_DASHBOARD_RECORDING", "1")
    if hosts is None:
        monkeypatch.delenv("CB_CASSANDRA_HOSTS", raising=False)
    else:
        monkeypatch.setenv("CB_CASSANDRA_HOSTS", hosts)
    for var in FAKE_PASSWORDS:  # las del .env falso, nunca las reales que otra prueba cargó
        monkeypatch.delenv(var, raising=False)


# --- 1. `.env` cambia después de validar ------------------------------------------------------


def test_env_change_after_startup_cannot_move_the_destination(
    tmp_path, monkeypatch, restore_environ, network_spy
):
    """Lanzamiento directo: al arrancar, `.env` no trae destino (vale el de por omisión, aprobado);
    después alguien pone 127.0.0.1:9042 y `LiveClient` vuelve a leerlo. El destino fijado al
    arrancar no se mueve: solo hay intentos hacia los puertos aprobados (rechazados por el espía)."""
    recording_process(monkeypatch, hosts=None)
    read_dotenv_from(monkeypatch, clean_dotenv(tmp_path))
    dashboard_startup()
    read_dotenv_from(monkeypatch, hostile_dotenv(tmp_path))  # cambia entre arranque y conexión
    exercise_live()
    assert outside_allowlist(network_spy) == [], f"intentos no aprobados: {network_spy}"
    assert network_spy, "el tablero debía intentar el destino aprobado (y el espía, rechazarlo)"
    assert os.environ["CB_CASSANDRA_HOSTS"] == APPROVED


def test_pinned_destination_survives_a_changed_dotenv(
    tmp_path, monkeypatch, restore_environ, network_spy
):
    """Con el destino que pasa el lanzador (`CB_CASSANDRA_HOSTS` ya validado en el entorno), un
    `.env` que ya dice 127.0.0.1:9042 al arrancar Streamlit no cambia nada. (Control: también pasa
    en `2d15287`, donde una variable ya puesta se respetaba; lo que faltaba era ponerla.)"""
    recording_process(monkeypatch, hosts=APPROVED)
    read_dotenv_from(monkeypatch, hostile_dotenv(tmp_path))
    dashboard_startup()
    exercise_live()
    assert outside_allowlist(network_spy) == [], f"intentos no aprobados: {network_spy}"
    assert config.hosts() == sorted(ALLOWED)


# --- 2. Streamlit directo con 127.0.0.1:9042 ---------------------------------------------------


def test_direct_recording_process_never_contacts_an_unapproved_destination(
    tmp_path, monkeypatch, restore_environ, network_spy
):
    """Sin pasar por el lanzador: grabación habilitada y CB_CASSANDRA_HOSTS=127.0.0.1:9042. Ni
    sondeo, ni sesión: cero intentos, y las sesiones dicen por qué."""
    recording_process(monkeypatch, hosts=FORBIDDEN)
    read_dotenv_from(monkeypatch, clean_dotenv(tmp_path))
    dashboard_startup()
    probes = live.probe_nodes(timeout=0.2)
    assert not any(p.reachable for p in probes)
    client = live.LiveClient(connect_timeout=0.5, cooldown_s=0.0)
    try:
        client.session("monitor", wait=5.0)
    except live.SourceMissing as exc:
        reason = str(exc)
    else:
        reason = None
    finally:
        client.close(wait_s=2.0)
    assert network_spy == [], f"intentos de conexión: {network_spy}"
    assert reason and "CB_CASSANDRA_HOSTS" in reason, reason
    assert os.environ["CB_CASSANDRA_HOSTS"] == FORBIDDEN  # no se fija un destino no aprobado


def test_direct_streamlit_launch_with_forbidden_destination_renders_recorded_demo(
    tmp_path, monkeypatch, restore_environ, network_spy
):
    """La app completa (AppTest, modo vivo, grabación habilitada, 127.0.0.1:9042): cero intentos
    de conexión, la corrida grabada se sigue viendo y la franja dice por qué no se graba."""
    pytest.importorskip("streamlit")
    import pandas as pd
    from streamlit import config as st_config
    from tests.dashboard.test_market_recording import GO, run_app, strip_text

    from dashboard import recording as rec
    from dashboard import runtime

    monkeypatch.chdir(data.ROOT)
    monkeypatch.setattr(rec, "CONTROL_DIR", tmp_path / "recordings")
    (tmp_path / "proc").mkdir()
    monkeypatch.setattr(rec, "PROC", tmp_path / "proc")
    monkeypatch.setattr(rec, "launch", lambda *a, **k: pytest.fail("no debía lanzar"))
    monkeypatch.setattr(runtime, "recent_ticks", lambda product: (pd.DataFrame(), False))
    monkeypatch.setenv("CB_DASHBOARD_RECORDED", "0")
    monkeypatch.setenv("CB_DASHBOARD_RUN", "collect-20261217T170221Z")
    recording_process(monkeypatch, hosts=FORBIDDEN)
    for var in FAKE_PASSWORDS:
        monkeypatch.setenv(var, "no-es-real")  # si algo llegara al driver, con credenciales falsas
    before = st_config.get_option("server.address")
    st_config.set_option("server.address", "127.0.0.1")
    try:
        at = run_app(forced=False)  # limpia las cachés: nada viene de una prueba anterior
    finally:
        st_config.set_option("server.address", before)
    assert network_spy == [], f"intentos de conexión: {network_spy}"
    shown = " ".join(m.value for m in at.markdown)
    assert "collect-20261217T170221Z" in shown  # la corrida grabada sigue disponible
    assert "CB_CASSANDRA_HOSTS" in strip_text(at)
    go = [b for b in at.button if b.key == GO]
    assert not go or all(b.disabled for b in go)


# --- Alcance --------------------------------------------------------------------------------


def test_guard_only_applies_when_recording(monkeypatch, network_spy):
    """Control: sin grabación (modo `vivo`) el sondeo sigue igual; aquí al puerto cerrado de las
    pruebas, rechazado por el espía."""
    monkeypatch.delenv("CB_DASHBOARD_RECORDING", raising=False)
    assert data.recording_destination_block() is None
    live.probe_nodes(timeout=0.2)
    assert network_spy == [("127.0.0.1", 9)]


def test_block_reason_names_the_destination(monkeypatch):
    monkeypatch.setenv("CB_DASHBOARD_RECORDING", "1")
    monkeypatch.setenv("CB_CASSANDRA_HOSTS", FORBIDDEN)
    reason = data.recording_destination_block()
    assert reason and FORBIDDEN in reason
    monkeypatch.setenv("CB_CASSANDRA_HOSTS", APPROVED)
    assert data.recording_destination_block() is None


def test_gate_reads_the_same_flag_that_enables_recording():
    """Si los dos nombres se separaran, la barrera de red se apagaría sin aviso."""
    from dashboard import recording as rec

    assert data.RECORDING_FLAG == rec.ENV_FLAG
