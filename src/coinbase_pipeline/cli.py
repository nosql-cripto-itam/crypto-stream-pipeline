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

from coinbase_pipeline import config
from coinbase_pipeline.feed import DEFAULT_PRODUCTS, URI
from coinbase_pipeline.probe import run_probe

_STAMP = "%Y%m%dT%H%M%SZ"


def _dump(report: object, evidence: Path | None = None) -> None:
    text = json.dumps(report, indent=2, ensure_ascii=False, default=str)
    print(text)
    if evidence is not None:
        evidence.parent.mkdir(parents=True, exist_ok=True)
        evidence.write_text(text + "\n", encoding="utf-8")


def _setup_db(args: argparse.Namespace) -> int:
    from coinbase_pipeline.ops import setup_db

    _dump(setup_db())
    return 0


def _collect(args: argparse.Namespace) -> int:
    from coinbase_pipeline.collector import run_collector
    from coinbase_pipeline.store import connect

    stamp = datetime.now(UTC).strftime(_STAMP)
    run_id = f"collect-{stamp}"
    cluster, session = connect(*config.credentials("ingest"))
    try:
        report = asyncio.run(
            run_collector(
                session,
                products=tuple(dict.fromkeys(args.products)),
                duration_s=args.seconds,
                journal_dir=args.out or Path("data/journal") / run_id,
                run_id=run_id,
                queue_size=args.queue_size,
            )
        )
    finally:
        cluster.shutdown()
    _dump(report, Path("evidence") / f"collect_{stamp}.json")
    return 0


def _replay(args: argparse.Namespace) -> int:
    from coinbase_pipeline.ops import replay

    stamp = datetime.now(UTC).strftime(_STAMP)
    report = replay(
        args.journal, keyspace=args.keyspace, run_id=f"replay-{stamp}", concurrency=args.concurrency
    )
    _dump(report, Path(args.evidence) if args.evidence else None)
    return 0 if report["failed"] == 0 else 2


def _reconcile(args: argparse.Namespace) -> int:
    from coinbase_pipeline.ops import reconcile

    report = reconcile(args.journal, keyspace=args.keyspace)
    _dump(report, Path(args.evidence) if args.evidence else None)
    return 0 if report["matches"] else 2


def _export(args: argparse.Namespace) -> int:
    from coinbase_pipeline.ops import export

    _dump(export(args.out))
    return 0


def _latest(args: argparse.Namespace) -> int:
    from cassandra import ConsistencyLevel

    from coinbase_pipeline.store import connect, latest_price

    cluster, session = connect(*config.credentials("analytics"))
    level = getattr(ConsistencyLevel, args.consistency)
    try:
        for product in args.products:
            _dump(
                {"product_id": product, **(latest_price(session, product, consistency=level) or {})}
            )
    finally:
        cluster.shutdown()
    return 0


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

    sub.add_parser("setup-db", help="roles, permisos y esquema (idempotente)").set_defaults(
        func=_setup_db
    )

    collect = sub.add_parser("collect", help="captura real: diario + escritura a Cassandra")
    collect.add_argument("--seconds", type=float, default=600.0)
    collect.add_argument("--products", nargs="+", default=list(DEFAULT_PRODUCTS))
    collect.add_argument("--out", type=Path, default=None, help="carpeta del diario")
    collect.add_argument("--queue-size", type=int, default=10_000)
    collect.set_defaults(func=_collect)

    for name, helptext in (
        ("replay", "reenvía un diario a Cassandra (idempotente)"),
        ("reconcile", "compara diario contra Cassandra"),
    ):
        cmd = sub.add_parser(name, help=helptext)
        cmd.add_argument("--journal", type=Path, required=True)
        cmd.add_argument("--keyspace", default=config.KEYSPACE)
        cmd.add_argument("--evidence", default=None, help="ruta JSON de evidencia")
        if name == "replay":
            cmd.add_argument("--concurrency", type=int, default=64)
        cmd.set_defaults(func=_replay if name == "replay" else _reconcile)

    exp = sub.add_parser("export", help="vuelca la tabla de ticks a NDJSON (respaldo para Spark)")
    exp.add_argument("--out", type=Path, default=Path("data/export/ticks.ndjson"))
    exp.set_defaults(func=_export)

    latest = sub.add_parser("latest", help="último precio por producto (≤2 lecturas puntuales)")
    latest.add_argument("--products", nargs="+", default=list(DEFAULT_PRODUCTS))
    latest.add_argument(
        "--consistency", default="LOCAL_QUORUM", choices=["LOCAL_ONE", "LOCAL_QUORUM"]
    )
    latest.set_defaults(func=_latest)
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    config.load_dotenv()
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
