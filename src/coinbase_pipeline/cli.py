"""Punto de entrada `cb`. Los subcomandos se agregan conforme existen sus componentes."""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import math
import re
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path

from coinbase_pipeline import config
from coinbase_pipeline.feed import DEFAULT_PRODUCTS, URI
from coinbase_pipeline.probe import run_probe

_STAMP = "%Y%m%dT%H%M%SZ"
# El run_id termina siendo un componente de ruta (diario y evidencia): solo dígitos ASCII, sin `$`
# (que aceptaría un salto de línea final).
RUN_ID_RE = re.compile(r"collect-[0-9]{8}T[0-9]{6}Z")


def _run_id(value: str) -> str:
    if not RUN_ID_RE.fullmatch(value):
        raise argparse.ArgumentTypeError(f"{value!r} no tiene la forma collect-AAAAMMDDTHHMMSSZ")
    return value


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


def _evidence_path(stamp: str) -> Path:
    """Evidencia versionada de una captura (relativa al directorio de trabajo, como el diario)."""
    return Path("evidence") / f"collect_{stamp}.json"


def _collect(args: argparse.Namespace) -> int:
    from coinbase_pipeline.collector import run_collector
    from coinbase_pipeline.store import connect

    if args.run_id:
        # Quien lanza la corrida (el tablero) ya fijó su identidad: diario y evidencia la comparten.
        run_id = args.run_id
        stamp = run_id.removeprefix("collect-")
        # Una identidad dada a mano puede ser la de una corrida que ya existe: se anexaría a su
        # diario, se reescribiría su evidencia versionada y sus filas quedarían mezcladas en
        # Cassandra bajo el mismo ingest_run_id (el filtro de Spark). Se rechaza antes de conectar.
        taken = [
            str(p)
            for p in (args.out or Path("data/journal") / run_id, _evidence_path(stamp))
            if p.exists()
        ]
        if taken:
            raise SystemExit(f"{run_id} ya se usó (existe {', '.join(taken)}); elige otro run_id")
    else:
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
    _dump(report, _evidence_path(stamp))
    return 0


def _replay(args: argparse.Namespace) -> int:
    from coinbase_pipeline.ops import replay

    stamp = datetime.now(UTC).strftime(_STAMP)
    # La procedencia de la fila es la corrida que RECIBIÓ el evento, no la que lo reenvía.
    collect_report = args.journal / "collect_report.json"
    run_id = (
        json.loads(collect_report.read_text(encoding="utf-8"))["run_id"]
        if collect_report.exists()
        else f"replay-{stamp}"
    )
    report = replay(
        args.journal, keyspace=args.keyspace, run_id=run_id, concurrency=args.concurrency
    )
    report["ingest_run_id"] = run_id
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
        if args.bench:
            _dump(
                _bench_latest(session, args.products, args.bench),
                Path(args.evidence) if args.evidence else None,
            )
            return 0
        for product in args.products:
            _dump(
                {"product_id": product, **(latest_price(session, product, consistency=level) or {})}
            )
    finally:
        cluster.shutdown()
    return 0


def _bench_latest(session, products: Sequence[str], repeat: int) -> dict:
    """Latencia de la consulta operativa (cliente→clúster, incluye red local y driver)."""
    import time

    from cassandra import ConsistencyLevel

    from coinbase_pipeline.store import latest_price, percentile

    out: dict = {"repeat_per_product": repeat, "products": list(products)}
    for name in ("LOCAL_ONE", "LOCAL_QUORUM"):
        level = getattr(ConsistencyLevel, name)
        samples = []
        for _ in range(repeat):
            for product in products:
                t0 = time.perf_counter()
                latest_price(session, product, consistency=level)
                samples.append((time.perf_counter() - t0) * 1000)
        out[name] = {
            "n": len(samples),
            "p50_ms": percentile(samples, 50),
            "p95_ms": percentile(samples, 95),
            "p99_ms": percentile(samples, 99),
        }
    out["note"] = (
        "Incluye prepare() por llamada y hasta 2 lecturas puntuales (bucket actual/previo)."
    )
    return out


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
    collect.add_argument(
        "--run-id",
        type=_run_id,
        default=None,
        help="identidad de la corrida (collect-AAAAMMDDTHHMMSSZ); por omisión, el sello de ahora",
    )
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
    latest.add_argument("--bench", type=int, default=0, help="repeticiones para medir latencia")
    latest.add_argument("--evidence", default=None)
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
