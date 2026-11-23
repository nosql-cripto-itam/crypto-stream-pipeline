"""Punto de entrada `cb`. Los subcomandos se agregan conforme existen sus componentes."""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import math
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path

from coinbase_pipeline.feed import DEFAULT_PRODUCTS, URI
from coinbase_pipeline.probe import run_probe


def _probe(args: argparse.Namespace) -> int:
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    out = args.out or Path("data/probe") / stamp
    report = asyncio.run(
        run_probe(
            products=tuple(dict.fromkeys(args.products)),
            duration_s=args.seconds,
            out_dir=out,
            uri=args.uri,
            evidence_dir=Path(args.evidence_dir) if args.evidence_dir else None,
        )
    )
    print(json.dumps(report, indent=2, ensure_ascii=False))
    return 0 if report["verdict"]["passed"] else 2


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="cb", description="Pipeline Coinbase → Cassandra → Spark")
    parser.add_argument("-v", "--verbose", action="store_true", help="logs detallados")
    sub = parser.add_subparsers(dest="command", required=True)

    probe = sub.add_parser(
        "probe", help="mide el stream real y evalúa los requisitos de la etapa 1"
    )
    probe.add_argument("--seconds", type=float, default=120.0, help="duración de la ventana")
    probe.add_argument("--products", nargs="+", default=list(DEFAULT_PRODUCTS), metavar="PRODUCTO")
    probe.add_argument("--out", type=Path, default=None, help="carpeta del diario crudo")
    probe.add_argument(
        "--evidence-dir",
        default="evidence",
        help="copia aquí el informe JSON (vacío para no copiar)",
    )
    probe.add_argument("--uri", default=URI, help=argparse.SUPPRESS)
    probe.set_defaults(func=_probe)
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    seconds = getattr(args, "seconds", 1.0)
    # `nan <= 0` es False: sin isfinite, `--seconds nan` pasaría y vencería al instante.
    if not math.isfinite(seconds) or seconds <= 0:
        build_parser().error("--seconds debe ser un número positivo y finito")
    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
