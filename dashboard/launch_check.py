"""Revisión previa de `scripts/dashboard.sh grabar`: se corre ANTES de arrancar Streamlit.

    python -m dashboard.launch_check [--dotenv RUTA] -- dashboard/app.py --server.address 127.0.0.1 ...

Recibe exactamente los argumentos con los que el lanzador va a ejecutar `streamlit run` y sale con
2 (sin arrancar nada) si:

- **La dirección no es 127.0.0.1.** La lista debe empezar con la bandera fija
  `--server.address 127.0.0.1` justo después del script, y el resto (lo que pasó quien llama) no
  puede volver a fijar la dirección, con ninguna sintaxis que acepte Streamlit (`--opción valor`,
  `--opción=valor`), ni heredarla de `STREAMLIT_SERVER_ADDRESS`. Los argumentos se analizan con el
  propio comando de click de Streamlit, y la dirección efectiva se calcula con su cargador de
  configuración (banderas sobre entorno sobre `config.toml` del proyecto y de `~`), sin levantar
  ningún servidor.
- **El destino de Cassandra no es el del proyecto.** Con el `.env` cargado como lo hace el tablero
  (sin pisar el entorno), `CB_CASSANDRA_HOSTS` debe ser uno o varios de 127.0.0.1:19041–19043. La
  foto del rol monitor ya es una conexión relacionada con la grabación: se valida antes.

Si todo está bien, sale con 0 e imprime en stdout SOLO el destino validado (el resumen va a
stderr): el lanzador se lo pasa a Streamlit como `CB_CASSANDRA_HOSTS`, así que lo que use el
tablero es lo que se validó aquí aunque `.env` cambie entre esta revisión y el arranque.

Dentro de la app, `views.market.loopback_problem`, `data.recording_destination_block` y
`recording.start` vuelven a comprobarlo.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from coinbase_pipeline import config

ROOT = Path(__file__).resolve().parent.parent
LOOPBACK = "127.0.0.1"
ADDRESS_FLAG = "--server.address"
ADDRESS_PARAM = "server_address"
ADDRESS_ENV = "STREAMLIT_SERVER_ADDRESS"


class Unsafe(Exception):
    """Configuración insegura para grabar: el mensaje se muestra tal cual."""


def _context(st_args: list[str]):
    """Analiza `streamlit run <st_args>` con el comando de click de Streamlit (sin ejecutarlo)."""
    import click
    from streamlit.web import cli

    try:
        return cli.main_run.make_context("run", list(st_args))
    except click.ClickException as exc:  # opción desconocida o mal formada: no se adivina
        raise Unsafe(f"argumentos de Streamlit inválidos: {exc.format_message()}") from None


def check_binding(st_args: list[str]) -> str:
    """La dirección efectiva (siempre 127.0.0.1) o `Unsafe` con el motivo."""
    from click.core import ParameterSource
    from streamlit import config as st_config
    from streamlit.web import bootstrap

    if st_args[1:3] != [ADDRESS_FLAG, LOOPBACK]:
        raise Unsafe(f"falta la bandera fija {ADDRESS_FLAG} {LOOPBACK} justo después del script")
    caller = _context(st_args[:1] + st_args[3:])
    source = caller.get_parameter_source(ADDRESS_PARAM)
    if source is ParameterSource.COMMANDLINE:
        raise Unsafe(f"la dirección es fija ({LOOPBACK}): quita {ADDRESS_FLAG} de los argumentos")
    if source is ParameterSource.ENVIRONMENT:
        raise Unsafe(f"{ADDRESS_ENV} viene del entorno; la dirección es fija ({LOOPBACK})")
    full = _context(st_args)
    flags = {k: v for k, v in full.params.items() if k not in ("target", "args")}
    bootstrap.load_config_options(flag_options=flags)
    address = st_config.get_option("server.address")
    if address != LOOPBACK:
        raise Unsafe(f"la dirección efectiva sería {address!r}, no {LOOPBACK}")
    return address


def check_destinations(dotenv: Path) -> str:
    """`CB_CASSANDRA_HOSTS` efectivo y validado, o `Unsafe` con el motivo."""
    try:
        config.load_dotenv(dotenv)
    except OSError as exc:
        raise Unsafe(f"no se pudo leer {dotenv}: {exc}") from None
    try:
        return config.recording_hosts()
    except ValueError as exc:
        raise Unsafe(str(exc)) from None


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m dashboard.launch_check")
    parser.add_argument("--dotenv", type=Path, default=ROOT / ".env")
    parser.add_argument("st_args", nargs=argparse.REMAINDER)
    args = parser.parse_args(argv)
    st_args = args.st_args[1:] if args.st_args[:1] == ["--"] else args.st_args
    try:
        if not st_args:
            raise Unsafe("faltan los argumentos de `streamlit run`")
        address = check_binding(st_args)
        hosts = check_destinations(args.dotenv)
    except Unsafe as exc:
        print(f"dashboard.sh grabar: no se arranca: {exc}.", file=sys.stderr)
        return 2
    print(f"grabar: el tablero escuchará en {address}; Cassandra: {hosts}", file=sys.stderr)
    print(hosts)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
