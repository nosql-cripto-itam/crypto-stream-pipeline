"""Grabación desde el tablero: arranque, candado y fase de una captura de duración fija.

Solo lógica (sin Streamlit): la interfaz llama a `start` y a `current` y pinta lo que devuelven.

- **Una sola captura a la vez.** Antes de lanzar se exige: grabación habilitada
  (`CB_DASHBOARD_RECORDING=1`), duración permitida, ningún colector vivo en `/proc`, una foto viva
  del rol monitor y que `collector_status` no se haya actualizado en los últimos 30 s, y el
  candado `active.lock` libre (O_CREAT|O_EXCL). El candado se crea ANTES de lanzar el proceso.
  Todo eso, desde el escaneo de `/proc` hasta reescribir el candado con el pid, corre bajo una
  guarda: un `threading.Lock` del módulo (dos pestañas de Streamlit son hilos del mismo proceso) y
  `flock` sobre `.guard` (dos tableros). La guarda no espera: si está tomada, se rechaza.
- **Solo el clúster del proyecto.** Antes de todo, `CB_CASSANDRA_HOSTS` efectivo (entorno + `.env`,
  ya cargado por `dashboard.data`) debe ser uno o varios de 127.0.0.1:19041–19043
  (`config.recording_hosts`); el hijo recibe ese valor validado fijado en su entorno.
- **Sin shell y sin secretos.** El hijo es `python -m coinbase_pipeline.recording` con una lista de
  argumentos fija y lo lanza `coinbase_pipeline.recording.launch` (`dashboard/` no lanza procesos
  por su cuenta); hereda el entorno del tablero (con el destino fijado) y carga `.env` por su
  cuenta. Lo que se muestra (error, log) pasa por `sanitize`.
- **Nunca se inventa progreso.** Recibidos/escritos/pendientes salen de la fila de
  `collector_status` de ESTA corrida y solo si tiene ≤15 s; si no, None («sin dato»).

Archivos en `data/recordings/` (no versionado): `active.lock`, `.guard` (vacío, solo para `flock`),
`<run_id>.state.json` (lo escribe el hijo) y `<run_id>.log` (stdout y stderr del hijo).
"""

from __future__ import annotations

import fcntl
import json
import os
import sys
import threading
from collections.abc import Callable, Iterable, Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from enum import StrEnum
from pathlib import Path
from typing import Any

from coinbase_pipeline import config
from coinbase_pipeline.recording import (
    LOCK_NAME,
    MINUTES,
    launch,
    read_json,
    release_lock,
    sanitize,
    write_json_atomic,
)
from dashboard.data import ROOT, Freshness, as_utc, classify_freshness

CONTROL_DIR = ROOT / "data" / "recordings"
PROC = Path("/proc")
ENV_FLAG = "CB_DASHBOARD_RECORDING"
# collector_status más nuevo que esto: hay (o hubo hace nada) un colector escribiendo.
STATUS_BUSY_S = 30.0
# Mientras graba, una fila de esta corrida más vieja que esto es «sin estado reciente» (STALE).
STATUS_STALE_S = 60.0
# Un candado sin pid (entre su creación y el Popen) cuenta como activo durante este margen.
LOCK_GRACE_S = 30.0
# Después de la duración el colector vacía la cola (hasta 60 s) y cierra el driver; pasado este
# margen extra se avisa que va tarde. No se marca como falla: el proceso sigue vivo y aún puede
# terminar bien (y el arranque del envoltorio antes del reloj de la captura no se conoce).
FINISH_OVERDUE_S = 60.0 + 120.0
GUARD_NAME = ".guard"
LOG_TAIL_LINES = 40
_LOG_TAIL_BYTES = 64 * 1024
_STAMP = "%Y%m%dT%H%M%SZ"
_START_GUARD = threading.Lock()


class Phase(StrEnum):
    STARTING = "starting"
    RECORDING = "recording"
    FINISHING = "finishing"
    # Proceso vivo, pero la fila de collector_status de su corrida dejó de actualizarse (o no
    # trae marca legible). No es terminal: puede volver a RECORDING o terminar en DONE; FAILED
    # queda para `state.phase == "failed"` o para un proceso muerto sin estado terminal.
    STALE = "stale"
    DONE = "done"
    FAILED = "failed"


@dataclass(frozen=True)
class StartResult:
    ok: bool
    reason: str  # texto para mostrar tal cual (en español)
    run_id: str | None = None


@dataclass(frozen=True)
class RecordingView:
    run_id: str
    phase: Phase
    detail: str  # por qué esa fase, para mostrar tal cual
    minutes: int | None
    duration_s: float | None
    elapsed_s: float | None
    received: int | None  # None = sin dato (fila de otra corrida, vieja o ausente)
    written: int | None
    pending: int | None
    exit_code: int | None
    error: str | None  # ya saneado
    journal_dir: Path | None
    log_path: Path
    state_path: Path


@dataclass(frozen=True)
class Collector:
    pid: int
    cmdline: str


# ---------------------------------------------------------------------------------------------
# Procesos
# ---------------------------------------------------------------------------------------------


def enabled() -> bool:
    return os.environ.get(ENV_FLAG) == "1"


def destination_problem() -> str | None:
    """Por qué el destino de Cassandra no sirve para grabar; None si es el clúster del proyecto."""
    try:
        config.recording_hosts()
    except ValueError as exc:
        return str(exc)
    return None


# Las carpetas se resuelven al llamar, no al definir la función: así reasignar `CONTROL_DIR` o
# `PROC` del módulo (pruebas, arnés de capturas) redirige también a quien llama sin argumentos.
def _control(control_dir: Path | None) -> Path:
    return CONTROL_DIR if control_dir is None else control_dir


def _proc(proc_root: Path | None) -> Path:
    return PROC if proc_root is None else proc_root


def _argv(pid: int, proc_root: Path) -> list[str] | None:
    try:
        raw = (proc_root / str(pid) / "cmdline").read_bytes()
    except OSError:  # el proceso terminó a mitad del escaneo, o no es legible
        return None
    return [part.decode("utf-8", "replace") for part in raw.split(b"\0") if part] or None


def _proc_state(pid: int, proc_root: Path) -> str | None:
    """Letra de estado de `/proc/<pid>/stat` (R, S, Z…); `comm` puede traer espacios y paréntesis."""
    try:
        raw = (proc_root / str(pid) / "stat").read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    rest = raw.rpartition(")")[2].split()
    return rest[0] if rest else None


def _is_collector(argv: list[str]) -> bool:
    if "coinbase_pipeline.recording" in argv:
        return True
    for i, token in enumerate(argv):
        # `cb collect`, `cb -v collect`, `uv run cb collect` o `python -m coinbase_pipeline.cli collect`
        if (Path(token).name == "cb" or token == "coinbase_pipeline.cli") and "collect" in argv[
            i + 1 :
        ]:
            return True
    return False


def active_collectors(proc_root: Path | None = None) -> list[Collector]:
    """Procesos vivos de `cb collect` o del envoltorio de grabación, excluyendo a este proceso."""
    proc_root = _proc(proc_root)
    found = []
    try:
        entries = list(proc_root.iterdir())
    except OSError:
        return found
    for entry in entries:
        if not entry.name.isdigit() or int(entry.name) == os.getpid():
            continue
        pid = int(entry.name)
        argv = _argv(pid, proc_root)
        if argv and _is_collector(argv) and _proc_state(pid, proc_root) != "Z":
            found.append(Collector(pid, " ".join(argv)))
    return sorted(found, key=lambda c: c.pid)


def _alive(pid: int | None, proc_root: Path, expected: list[str] | None = None) -> bool:
    """¿Sigue vivo ESTE proceso? Pid inexistente, zombi o con otra línea de órdenes cuenta como muerto."""
    if not isinstance(pid, int):
        return False
    argv = _argv(pid, proc_root)
    if argv is None or _proc_state(pid, proc_root) in (None, "Z"):
        return False
    if expected is not None:
        return argv == expected
    return "coinbase_pipeline.recording" in argv


# ---------------------------------------------------------------------------------------------
# Candado
# ---------------------------------------------------------------------------------------------


def lock_path(control_dir: Path | None = None) -> Path:
    return _control(control_dir) / LOCK_NAME


def state_path(run_id: str, control_dir: Path | None = None) -> Path:
    return _control(control_dir) / f"{run_id}.state.json"


def log_path(run_id: str, control_dir: Path | None = None) -> Path:
    return _control(control_dir) / f"{run_id}.log"


def command(minutes: int, run_id: str, control_dir: Path | None = None) -> list[str]:
    """Lista de argumentos fija del hijo; también es la línea de órdenes que identifica al candado."""
    return [
        sys.executable,
        "-m",
        "coinbase_pipeline.recording",
        "--minutes",
        str(minutes),
        "--run-id",
        run_id,
        "--state",
        str(state_path(run_id, control_dir)),
    ]


def _parse_time(value: Any) -> datetime | None:
    if isinstance(value, datetime):
        return as_utc(value)
    if not isinstance(value, str):
        return None
    try:
        return as_utc(datetime.fromisoformat(value))
    except ValueError:
        return None


def acquire_lock(lock: Path, payload: Mapping[str, Any]) -> bool:
    """Crea el candado con O_CREAT|O_EXCL; False si ya existe."""
    lock.parent.mkdir(parents=True, exist_ok=True)
    try:
        fd = os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    except FileExistsError:
        return False
    with os.fdopen(fd, "w", encoding="utf-8") as handle:
        handle.write(json.dumps(dict(payload), ensure_ascii=False) + "\n")
    return True


def read_lock(lock: Path) -> dict | None:
    return read_json(lock)


def lock_is_stale(lock: Path, now: datetime, proc_root: Path | None = None) -> bool:
    """¿El candado ya no protege nada? (pid inexistente, zombi o con otra línea de órdenes).

    Sin pid (aún no hay Popen) o ilegible (se está escribiendo), vale como activo durante
    `LOCK_GRACE_S` desde su creación.
    """
    data = read_lock(lock)
    if data is None:
        try:
            age = as_utc(now).timestamp() - lock.stat().st_mtime
        except FileNotFoundError:
            return True
        return age > LOCK_GRACE_S
    pid = data.get("pid")
    if pid is None:
        started = _parse_time(data.get("started_at"))
        return started is None or (as_utc(now) - started).total_seconds() > LOCK_GRACE_S
    expected = data.get("cmdline")
    return not _alive(pid, _proc(proc_root), expected if isinstance(expected, list) else None)


@contextmanager
def _start_guard(control_dir: Path) -> Iterator[bool]:
    """Serializa los arranques: True si se obtuvo la guarda, False si otro arranque la tiene.

    Sin espera a propósito: la sección crítica dura milisegundos, y esperar dentro de un rerun de
    Streamlit (o reentrar desde el mismo hilo) no aporta nada frente a «inténtalo de nuevo».
    El descriptor de `.guard` no se hereda al hijo (Python abre sin herencia y `launch` usa
    `close_fds=True`), así que la guarda no queda tomada durante la captura.
    """
    if not _START_GUARD.acquire(blocking=False):
        yield False
        return
    try:
        control_dir.mkdir(parents=True, exist_ok=True)
        fd = os.open(control_dir / GUARD_NAME, os.O_CREAT | os.O_RDWR, 0o600)
        try:
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                yield False
                return
            yield True
        finally:
            os.close(fd)  # también suelta el flock
    finally:
        _START_GUARD.release()


def _lock_identity(data: Mapping[str, Any] | None) -> tuple | None:
    return None if data is None else (data.get("run_id"), data.get("started_at"), data.get("pid"))


def _take_lock(
    lock: Path, payload: Mapping[str, Any], now: datetime, proc_root: Path
) -> str | None:
    """Crea el candado o toma uno viejo; None si quedó tomado, o el motivo del rechazo."""
    if acquire_lock(lock, payload):
        return None
    judged = read_lock(lock)
    if not lock_is_stale(lock, now, proc_root):
        holder = (read_lock(lock) or {}).get("run_id", "desconocida")
        return f"Ya hay una grabación en curso ({holder})."
    # Solo se borra el candado que se juzgó viejo: si entre el juicio y el borrado alguien puso
    # otro (un arranque que no pasó por la guarda), ese no se toca.
    if _lock_identity(read_lock(lock)) != _lock_identity(judged):
        return "El candado de grabación cambió mientras se revisaba; intenta de nuevo."
    lock.unlink(missing_ok=True)
    if not acquire_lock(lock, payload):
        return "Otra grabación tomó el candado al mismo tiempo."
    return None


# ---------------------------------------------------------------------------------------------
# Arranque
# ---------------------------------------------------------------------------------------------


def start(
    minutes: int,
    status_row: Mapping[str, Any] | None,
    status_ok: bool,
    *,
    now: datetime | None = None,
    popen: Callable[..., Any] | None = None,
    proc_root: Path | None = None,
    control_dir: Path | None = None,
    root: Path | None = None,
) -> StartResult:
    """Lanza una grabación de `minutes` minutos si se cumplen todas las condiciones.

    `status_row` es la fila más reciente de `collector_status` (None si la tabla está vacía) y
    `status_ok` dice si la foto viva del rol monitor se pudo leer; sin ella no se arranca.
    `popen` solo se sustituye en pruebas (None = el de la biblioteca estándar); el lanzamiento real
    lo hace `coinbase_pipeline.recording.launch`. `root` (directorio de trabajo del hijo, donde
    quedan su diario y su evidencia) solo se sustituye en pruebas.
    """
    now = as_utc(now or datetime.now(UTC))
    proc_root, control_dir = _proc(proc_root), _control(control_dir)
    if not enabled():
        return StartResult(
            False, f"La grabación desde el tablero está deshabilitada ({ENV_FLAG}=1)."
        )
    # Antes de cualquier otra cosa (ni /proc ni candado): el destino debe ser el clúster propio.
    try:
        hosts = config.recording_hosts()
    except ValueError as exc:
        return StartResult(False, f"{exc}.")
    # Solo enteros: `5.0 in MINUTES` es True, pero el hijo recibiría «5.0» y argparse lo rechaza.
    if type(minutes) is not int or minutes not in MINUTES:
        allowed = ", ".join(str(m) for m in MINUTES)
        return StartResult(False, f"Duración no permitida: {minutes!r} (minutos: {allowed}).")
    with _start_guard(control_dir) as guarded:
        if not guarded:
            return StartResult(False, "Otro arranque de grabación está en curso; intenta de nuevo.")
        return _start_guarded(
            minutes, status_row, status_ok, now, popen, proc_root, control_dir, root or ROOT, hosts
        )


def _start_guarded(
    minutes: int,
    status_row: Mapping[str, Any] | None,
    status_ok: bool,
    now: datetime,
    popen: Callable[..., Any] | None,
    proc_root: Path,
    control_dir: Path,
    root: Path,
    hosts: str,
) -> StartResult:
    collectors = active_collectors(proc_root)
    if collectors:
        pids = ", ".join(str(c.pid) for c in collectors)
        return StartResult(False, f"Ya hay un colector corriendo (pid {pids}).")
    if not status_ok:
        return StartResult(
            False,
            "Sin foto viva del clúster (rol monitor): no se puede comprobar collector_status.",
        )
    updated = _parse_time((status_row or {}).get("updated_at"))
    if updated is not None:
        age = (now - updated).total_seconds()
        # Una marca en el futuro tampoco prueba que no haya nadie escribiendo: bloquea igual.
        if age < STATUS_BUSY_S:
            return StartResult(
                False,
                f"collector_status se actualizó hace {max(age, 0):.0f} s: puede haber otro "
                f"colector escribiendo (espera {STATUS_BUSY_S:.0f} s sin actualizaciones).",
            )
    run_id = f"collect-{now.strftime(_STAMP)}"
    argv = command(minutes, run_id, control_dir)
    lock = lock_path(control_dir)
    payload = {"pid": None, "run_id": run_id, "started_at": now.isoformat(), "cmdline": argv}
    refused = _take_lock(lock, payload, now, proc_root)
    if refused:
        return StartResult(False, refused)
    # Con el candado en la mano, otra mirada a /proc: cubre un `cb collect` lanzado a mano (que no
    # pasa por la guarda) entre el primer escaneo y este punto.
    collectors = active_collectors(proc_root)
    if collectors:
        release_lock(lock, run_id)
        pids = ", ".join(str(c.pid) for c in collectors)
        return StartResult(False, f"Ya hay un colector corriendo (pid {pids}).")
    if state_path(run_id, control_dir).exists() or log_path(run_id, control_dir).exists():
        release_lock(lock, run_id)
        return StartResult(False, f"Ya existe una grabación {run_id}; intenta en un segundo.")
    # El reloj de pared de WSL2 puede repetir un segundo (L15): si ese run_id ya tiene diario o
    # evidencia, el hijo se anexaría a esa corrida. `cb collect --run-id` también lo rechaza; aquí
    # se evita lanzar un proceso que solo fallaría.
    stamp = run_id.removeprefix("collect-")
    taken = [
        p
        for p in (root / "data" / "journal" / run_id, root / "evidence" / f"collect_{stamp}.json")
        if p.exists()
    ]
    if taken:
        release_lock(lock, run_id)
        shown = ", ".join(p.relative_to(root).as_posix() for p in taken)
        return StartResult(False, f"{run_id} ya tiene datos ({shown}); intenta en un segundo.")
    # El hijo usa exactamente el destino validado: `load_dotenv` no pisa una variable ya puesta,
    # así que un `.env` que cambie entre esta validación y el arranque del hijo no lo mueve.
    child_env = {**os.environ, "CB_CASSANDRA_HOSTS": hosts}
    try:
        child = launch(
            argv, cwd=root, log_path=log_path(run_id, control_dir), popen=popen, env=child_env
        )
    except Exception as exc:
        release_lock(lock, run_id)
        return StartResult(False, sanitize(f"No se pudo lanzar la grabación: {exc}"))
    # Con el pid, el candado ya se puede verificar contra /proc. Si el hijo terminó y lo borró
    # antes de esta línea, no se recrea (y si se recreara, su pid muerto lo delata como viejo).
    if (read_lock(lock) or {}).get("run_id") == run_id:
        write_json_atomic(lock, {**payload, "pid": child.pid})
    return StartResult(True, f"Grabación {run_id} iniciada ({minutes} min).", run_id)


# ---------------------------------------------------------------------------------------------
# Fase y progreso
# ---------------------------------------------------------------------------------------------


def pick_status_row(
    rows: Iterable[Mapping[str, Any]] | None, run_id: str
) -> Mapping[str, Any] | None:
    """La fila más reciente de `collector_status` de esa corrida (la tabla puede tener varias)."""
    mine = [r for r in rows or () if r.get("run_id") == run_id and r.get("updated_at") is not None]
    return max(mine, key=lambda r: as_utc(r["updated_at"])) if mine else None


def _int_or_none(value: Any) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def _assess(
    state: Mapping[str, Any] | None,
    lock: Mapping[str, Any] | None,
    status_row: Mapping[str, Any] | None,
    now: datetime,
    proc_root: Path,
    status_ok: bool = True,
) -> tuple[Phase, str]:
    now = as_utc(now)
    if state and state.get("phase") == "done":
        return Phase.DONE, "La captura terminó y dejó collect_report.json."
    if state and state.get("phase") == "failed":
        if state.get("failure") == "empty":
            return (
                Phase.FAILED,
                "Captura vacía: el colector terminó sin ningún ticker válido; no se procesa.",
            )
        if state.get("exit_code") == 0:
            return Phase.FAILED, "La captura terminó sin un informe utilizable."
        return Phase.FAILED, f"La captura terminó con código {state.get('exit_code')}."
    source = state or lock or {}
    run_id = source.get("run_id")
    pid = (state or {}).get("pid", (lock or {}).get("pid"))
    started = _parse_time(source.get("started_at"))
    if pid is None:
        if started and (now - started).total_seconds() <= LOCK_GRACE_S:
            return Phase.STARTING, "Lanzando el proceso de grabación."
        return Phase.FAILED, "El proceso de grabación no llegó a arrancar."
    expected = (lock or {}).get("cmdline") if (lock or {}).get("pid") == pid else None
    if not _alive(pid, proc_root, expected if isinstance(expected, list) else None):
        return Phase.FAILED, "El proceso de grabación terminó sin dejar estado final."
    minutes = source.get("minutes") or _minutes_from(lock)
    if started and minutes and (now - started).total_seconds() >= minutes * 60:
        over = (now - started).total_seconds() - minutes * 60
        if over > FINISH_OVERDUE_S:
            return (
                Phase.FINISHING,
                f"Va tarde: pasaron {over:.0f} s desde la duración y el proceso (pid {pid}) "
                "sigue vivo sin estado final; revisa el log.",
            )
        return (
            Phase.FINISHING,
            "Pasó la duración; el colector está cerrando y escribiendo el informe.",
        )
    if not status_ok:
        # Sin foto viva no se sabe nada de collector_status: ni que falte la fila ni que esté
        # vieja. La fase sale solo del proceso (state.json lo escribe el envoltorio ya corriendo).
        if state:
            return (
                Phase.RECORDING,
                "Proceso vivo; sin foto viva del clúster: sin dato de collector_status.",
            )
        return (
            Phase.STARTING,
            "Proceso vivo; sin foto viva del clúster: sin dato de collector_status.",
        )
    if status_row and status_row.get("run_id") == run_id:
        updated = _parse_time(status_row.get("updated_at"))
        age = (now - updated).total_seconds() if updated else None
        if age is None or age > STATUS_STALE_S:
            # El proceso sigue vivo (se comprobó arriba): aviso, no falla.
            shown = "sin marca legible" if age is None else f"hace {age:.0f} s"
            return (
                Phase.STALE,
                f"El proceso sigue vivo, pero collector_status de esta corrida dejó de "
                f"actualizarse ({shown}).",
            )
        return Phase.RECORDING, "El colector está escribiendo en Cassandra."
    return Phase.STARTING, "Proceso vivo; aún no hay fila de collector_status de esta corrida."


def _minutes_from(lock: Mapping[str, Any] | None) -> int | None:
    argv = (lock or {}).get("cmdline")
    if isinstance(argv, list) and "--minutes" in argv:
        index = argv.index("--minutes") + 1
        if index < len(argv) and str(argv[index]).isdigit():
            return int(argv[index])
    return None


def classify(
    state: Mapping[str, Any] | None,
    lock: Mapping[str, Any] | None,
    status_row: Mapping[str, Any] | None,
    now: datetime,
    *,
    status_ok: bool = True,
    proc_root: Path | None = None,
) -> Phase:
    """Fase de una grabación a partir de su estado, su candado, su fila de estado y /proc.

    `status_ok=False` = no se pudo leer la foto viva del rol monitor: `status_row` se ignora.
    """
    return _assess(state, lock, status_row, now, _proc(proc_root), status_ok)[0]


_STATE_GLOB = "collect-" + "[0-9]" * 8 + "T" + "[0-9]" * 6 + "Z.state.json"


def _latest_run_id(control_dir: Path) -> str | None:
    names = [p.name.removesuffix(".state.json") for p in control_dir.glob(_STATE_GLOB)]
    return max(names) if names else None  # el sello UTC ordena cronológicamente


def current(
    control_dir: Path | None = None,
    now: datetime | None = None,
    status_row: Mapping[str, Any] | None = None,
    *,
    status_ok: bool = True,
    proc_root: Path | None = None,
    status_rows: Iterable[Mapping[str, Any]] | None = None,
) -> RecordingView | None:
    """La grabación en curso (la del candado) o, si no hay, la más reciente; None si nunca hubo.

    `status_row` puede ser cualquier fila de `collector_status`: solo se usa si es de esta corrida
    (conviene pasar `pick_status_row(filas, run_id)`). Si en su lugar se pasan `status_rows` (todas
    las filas de la foto), aquí se elige la más reciente de la corrida que resulte.

    La interfaz DEBE pasar `status_ok`: True si la foto viva del rol monitor se leyó (entonces
    `status_row=None` significa «aún no hay fila de esta corrida») y False si la lectura falló o no
    hay foto (entonces se ignora `status_row`, aunque sea una foto vieja en caché: ni contadores ni
    «sin estado reciente» por fila vieja; la fase sale solo del proceso). Con la foto leída, una
    fila vieja de esta corrida con el proceso vivo da `Phase.STALE`, nunca `Phase.FAILED`.
    """
    now = as_utc(now or datetime.now(UTC))
    control_dir, proc_root = _control(control_dir), _proc(proc_root)
    lock = read_lock(lock_path(control_dir))
    run_id = (lock or {}).get("run_id") or _latest_run_id(control_dir)
    if not isinstance(run_id, str):
        return None
    if status_rows is not None:
        status_row = pick_status_row(status_rows, run_id)
    if not status_ok:
        status_row = None
    state = read_json(state_path(run_id, control_dir))
    phase, detail = _assess(state, lock, status_row, now, proc_root, status_ok)
    source = state or lock or {}
    minutes = _int_or_none(source.get("minutes")) or _minutes_from(lock)
    started = _parse_time(source.get("started_at"))
    finished = _parse_time((state or {}).get("finished_at"))
    elapsed = ((finished or now) - started).total_seconds() if started else None
    if phase is Phase.FAILED and finished is None:
        elapsed = None  # no se sabe cuándo murió: no se sigue contando ni se inventa un final
    received = written = pending = None
    if status_row and status_row.get("run_id") == run_id:
        freshness, _ = classify_freshness(_parse_time(status_row.get("updated_at")), now)
        if freshness is Freshness.LIVE:
            received = _int_or_none(status_row.get("received"))
            written = _int_or_none(status_row.get("written"))
            pending = _int_or_none(status_row.get("pending"))
    error = (state or {}).get("error")
    journal = (state or {}).get("journal_dir")
    return RecordingView(
        run_id=run_id,
        phase=phase,
        detail=detail,
        minutes=minutes,
        duration_s=float(minutes * 60) if minutes else None,
        elapsed_s=max(elapsed, 0.0) if elapsed is not None else None,
        received=received,
        written=written,
        pending=pending,
        exit_code=_int_or_none((state or {}).get("exit_code")),
        error=sanitize(error) if isinstance(error, str) else None,
        journal_dir=Path(journal) if isinstance(journal, str) else None,
        log_path=log_path(run_id, control_dir),
        state_path=state_path(run_id, control_dir),
    )


def log_tail(path: Path, lines: int = LOG_TAIL_LINES) -> str:
    """Las últimas `lines` líneas del log del hijo, saneadas; "" si no existe."""
    try:
        with path.open("rb") as handle:
            handle.seek(0, os.SEEK_END)
            size = handle.tell()
            handle.seek(max(size - _LOG_TAIL_BYTES, 0))
            raw = handle.read()
    except OSError:
        return ""
    text = raw.decode("utf-8", "replace").splitlines()[-lines:]
    return sanitize("\n".join(text))
