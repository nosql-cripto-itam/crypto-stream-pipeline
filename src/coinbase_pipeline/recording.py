"""Envoltorio de `cb collect` para las grabaciones que lanza el tablero.

`python -m coinbase_pipeline.recording --minutes M --run-id collect-... --state <ruta>` corre la
misma captura que `cb collect --seconds M*60 --run-id ...` y deja en `--state` un JSON que el
tablero puede leer sin hablar con el proceso: `running` al empezar y `done`/`failed` al terminar,
escrito en `finally` para que una excepción no deje la corrida «grabando» para siempre.

El candado `active.lock` vive junto al estado (misma carpeta). Lo crea el tablero antes de lanzar
este proceso; aquí solo se borra al final, y solo si sigue siendo el de esta corrida.

Antes de llamar a la CLI se valida el destino de Cassandra (`config.recording_hosts`: solo los 3
nodos del proyecto, contando el `.env`) y se fija en `CB_CASSANDRA_HOSTS`: `load_dotenv` no pisa
variables ya definidas, así que la CLI usa exactamente lo validado aunque el `.env` cambie después.

Una captura que sale con código 0 sin ningún ticker válido no cuenta como completada: queda
`failed` con `failure: "empty"` (el código del proceso se guarda tal cual), y el informe y el diario
se conservan para diagnóstico. `process_run.sh` usa la misma regla (`empty_capture_reason`).

Este módulo se importa también desde el tablero (`launch`, `sanitize`, `read_json`): a nivel de
módulo usa solo la biblioteca estándar y la CLI se importa al correr.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import traceback
from collections.abc import Callable, Mapping, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

MINUTES = (2, 5, 15, 60)
LOCK_NAME = "active.lock"
ERROR_MAX_CHARS = 500

# `password=…`, `CB_INGEST_PASSWORD: …`, `token=…`, y también con el nombre entre comillas como en
# JSON (`"password": "…"`) o en el repr de un dict (`'password': '…'`): se conserva el nombre y se
# borra el valor.
# - Entre comillas: se borra completo aunque traiga espacios o comillas escapadas (`\"`); si la
#   comilla no cierra (un error truncado), hasta el fin de la línea.
# - Sin comillas: hasta el siguiente espacio, pero la puntuación pegada al final (`)`, `,`, `;`)
#   se conserva: «(password=x) en …» queda «(password=***) en …». Solo la del final: en
#   `password=ab,cd` la coma está dentro del valor y se borra todo (ante la duda, se oculta de más).
_SECRET_ASSIGNMENT = re.compile(
    r"(?i)\b([\w.-]*(?:password|passwd|pwd|secret|token)[\w.-]*)([\"']?\s*[=:]\s*)"
    r"(\"(?:[^\"\\\n]|\\.)*(?:\"|$)|'(?:[^'\\\n]|\\.)*(?:'|$)|\S+?(?=[),;]*(?:\s|$)))",
    re.MULTILINE,
)
_SECRET_ENV = re.compile(r"CB_\w*PASSWORD")


def sanitize(text: str) -> str:
    """Quita del texto los valores que parecen secretos y los de las variables `CB_*PASSWORD`.

    Primero los valores literales del entorno (aunque aparezcan sin `password=` delante, p. ej. en
    una traza del driver) y luego cualquier asignación con nombre de secreto.
    """
    for key, value in os.environ.items():
        if _SECRET_ENV.fullmatch(key) and len(value) >= 4:
            text = text.replace(value, "***")
    return _SECRET_ASSIGNMENT.sub(lambda m: f"{m.group(1)}{m.group(2)}***", text)


def now_iso() -> str:
    return datetime.now(UTC).isoformat()


def write_json_atomic(path: Path, payload: dict) -> None:
    """tmp + `os.replace` en la misma carpeta: quien lee ve el JSON anterior o el nuevo."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp, path)


def read_json(path: Path) -> dict | None:
    """El JSON del archivo, o None si falta, está vacío o no es un objeto."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def release_lock(lock: Path, run_id: str) -> bool:
    """Borra el candado solo si es de `run_id`.

    Se decide por run_id y no por pid: este proceso puede terminar antes de que el tablero
    reescriba el candado con su pid (al crearlo aún no lo conoce).
    """
    data = read_json(lock)
    if data is None or data.get("run_id") != run_id:
        return False
    try:
        lock.unlink()
    except FileNotFoundError:
        return False
    return True


def empty_capture_reason(report: Any) -> str | None:
    """None si el informe del colector trae al menos un ticker válido; si no, por qué no sirve.

    Mira `stream.tickers.valid` (lo que contó el colector al validar). Un conteo ausente, ilegible o
    que no es un entero positivo también descalifica la captura: ante la duda, no se procesa.
    """
    tickers = report.get("stream") if isinstance(report, dict) else None
    tickers = tickers.get("tickers") if isinstance(tickers, dict) else None
    valid = tickers.get("valid") if isinstance(tickers, dict) else None
    if not isinstance(valid, int) or isinstance(valid, bool):
        return "el informe del colector no trae un conteo legible de tickers válidos"
    if valid <= 0:
        return f"captura vacía: {valid} tickers válidos"
    return None


def launch(
    argv: Sequence[str],
    *,
    cwd: Path,
    log_path: Path,
    popen: Callable[..., Any] | None = None,
    env: Mapping[str, str] | None = None,
) -> Any:
    """Lanza el envoltorio desacoplado del proceso que llama (el tablero) y devuelve el `Popen`.

    Vive aquí y no en `dashboard/`: el tablero no lanza procesos por su cuenta (lo vigila
    `test_no_destructive_code_in_dashboard`); este es el único punto, con lista de argumentos y
    sin shell. Sesión propia para que un Ctrl+C del tablero no corte la captura; sin stdin;
    stdout y stderr al log. El descriptor del log se cierra aquí: el hijo tiene su copia. `env`
    (None = heredar) es el entorno completo del hijo: el tablero lo pasa con el destino validado.
    """
    popen = popen or subprocess.Popen
    with log_path.open("ab") as log:
        return popen(
            list(argv),
            cwd=cwd,
            start_new_session=True,
            stdin=subprocess.DEVNULL,
            stdout=log,
            stderr=subprocess.STDOUT,
            close_fds=True,
            env=None if env is None else dict(env),
        )


def _exit_code(exc: SystemExit) -> tuple[int, str | None]:
    """`SystemExit` trae None (0), un entero o un texto (p. ej. «Falta CB_INGEST_PASSWORD»)."""
    if exc.code is None:
        return 0, None
    if isinstance(exc.code, int):
        return exc.code, None if exc.code == 0 else f"SystemExit({exc.code})"
    return 1, str(exc.code)


def _run_id(value: str) -> str:
    from coinbase_pipeline.cli import RUN_ID_RE

    if not RUN_ID_RE.fullmatch(value):
        raise argparse.ArgumentTypeError(f"{value!r} no tiene la forma collect-AAAAMMDDTHHMMSSZ")
    return value


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m coinbase_pipeline.recording",
        description="Captura de duración fija con estado legible por el tablero",
    )
    parser.add_argument("--minutes", type=int, choices=MINUTES, required=True)
    parser.add_argument("--run-id", type=_run_id, required=True)
    parser.add_argument("--state", type=Path, required=True, help="ruta del state.json")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    # La CLI escribe el diario relativo al directorio de trabajo (el tablero lanza con cwd=ROOT).
    journal_dir = (Path("data/journal") / args.run_id).resolve()
    lock = args.state.parent / LOCK_NAME
    state = {
        "run_id": args.run_id,
        "pid": os.getpid(),
        "minutes": args.minutes,
        "started_at": now_iso(),
        "phase": "running",
        "exit_code": None,
        "finished_at": None,
        "journal_dir": str(journal_dir),
        "error": None,
        "failure": None,
    }
    code, error, failure = 1, None, None
    try:
        write_json_atomic(args.state, state)
        from coinbase_pipeline import cli, config

        # Mismo orden que la CLI (`.env` relativo al directorio de trabajo, sin pisar el entorno),
        # pero antes de cualquier conexión: si el destino no es el clúster del proyecto, no se
        # llama a la CLI. Fijarlo en el entorno hace que la CLI use exactamente lo validado.
        config.load_dotenv()
        try:
            os.environ["CB_CASSANDRA_HOSTS"] = config.recording_hosts()
        except ValueError as exc:
            raise SystemExit(str(exc)) from None
        code = cli.main(["collect", "--seconds", str(args.minutes * 60), "--run-id", args.run_id])
        if not isinstance(code, int):
            code, error = 1, f"cli.main devolvió {code!r}"
    except SystemExit as exc:
        code, error = _exit_code(exc)
    except BaseException as exc:  # también KeyboardInterrupt: el estado final se escribe igual
        code, error = 1, f"{type(exc).__name__}: {exc}"
        traceback.print_exc()
    finally:
        report_path = journal_dir / "collect_report.json"
        done = code == 0 and report_path.exists()
        if code == 0 and not done:
            error = "la captura terminó con código 0 pero falta collect_report.json en el diario"
        elif done:
            empty = empty_capture_reason(read_json(report_path))
            if empty:
                # El proceso salió bien, pero no hay nada que analizar: no es una grabación
                # completada. Diario e informe se quedan donde están, para diagnóstico.
                done, failure = False, "empty"
                error = f"{empty}; se conservan el informe y el diario ({journal_dir})"
        state.update(
            phase="done" if done else "failed",
            exit_code=code,
            finished_at=now_iso(),
            error=sanitize(error)[:ERROR_MAX_CHARS] if error else None,
            failure=failure,
        )
        # Primero el estado terminal y después el candado: así nunca se ve «running» sin candado.
        try:
            write_json_atomic(args.state, state)
        except OSError as exc:
            print(f"no se pudo escribir {args.state}: {exc}", file=sys.stderr, flush=True)
        release_lock(lock, args.run_id)
    return 0 if done else (code or 1)


if __name__ == "__main__":
    raise SystemExit(main())
