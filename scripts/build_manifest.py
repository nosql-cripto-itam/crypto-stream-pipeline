"""Escribe `runs/<RUN_ID>/manifest.json`: el índice de una corrida procesada para el tablero.

Es el ÚLTIMO paso de `scripts/process_run.sh`: se ejecuta cuando ya existen los resultados de
Spark, la reconciliación y el reporte del colector, y el tablero solo acepta el manifiesto si
`status == "ready"` y los sha256 de `artifacts` coinciden (`dashboard/runs.py`).

    uv run python scripts/build_manifest.py collect-20261217T170221Z \
        --label "Captura de 1 h · 17 dic 2026"

    # La corrida original, con sus rutas históricas (no se mueve nada):
    uv run python scripts/build_manifest.py collect-20261123T184518Z \
        --results results --trace docs/TRACE.md \
        --capture-report evidence/collect_20261123T184518Z.json \
        --reconcile evidence/reconcile_capture.json \
        --journal data/journal/capture-20261123T184518Z --lake data/lake \
        --extra runs/collect-20261123T184518Z/extra \
        --label "Captura de 12 min · 23 nov 2026" --default

Con `--processing DETALLE` solo escribe `status: "processing"` (el primer paso de
`process_run.sh`, antes de reescribir nada): el tablero deja de ofrecer la corrida hasta que el
manifiesto final la vuelva a declarar lista.

Valida que existan los archivos obligatorios, que todos hablen de la misma corrida (run_id del
ETL, del reporte y de los extras; lago y ventana de analytics; diario y conteos de la
reconciliación) y que la reconciliación diario contra Cassandra coincida. Si algo falla, escribe
igual el manifiesto con `status: "failed"` y el motivo (el tablero lo omite y muestra por qué) y
sale con 1. Escribe en un temporal y lo renombra (`os.replace`): un lector nunca ve un manifiesto
a medias.

Solo biblioteca estándar; no toca Cassandra, Docker ni la red.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import os
import re
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
SCHEMA = 1
SOURCE = "Coinbase Exchange WebSocket ticker → cb collect → Cassandra (LOCAL_QUORUM)"
RUN_ID = re.compile(r"^collect-\d{8}T\d{6}Z$")
# Lo que el tablero lee de results/ (vistas Mercado, Spark y Trazabilidad).
REQUIRED_RESULTS = (
    "etl_summary.json",
    "analytics_meta.json",
    "bars_10s.csv",
    "q1_volatility.csv",
    "q2_correlation.csv",
    "q2_pair_n.csv",
    "q3_abrupt_by_product.csv",
    "q3_abrupt_moves.csv",
    "q3_zscore_series.csv",
    "q4_spread_vs_vol.csv",
    "q5_crossovers.csv",
    "q5_ma_series.csv",
)
# Salidas de spark_jobs/analytics_extra.py (opcionales: la corrida sirve sin ellas, pero si están,
# su meta debe declarar esta corrida). Una prueba exige que cubran `data.EXTRA_CSV_CONTRACT`.
EXTRA_META = "analytics_extra_meta.json"
EXTRA_GLOB = ("x*.csv", EXTRA_META)


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def rel(path: Path, root: Path) -> str:
    return path.resolve().relative_to(root.resolve()).as_posix()


def _read(path: Path, problems: list[str], what: str) -> dict[str, Any]:
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        problems.append(f"falta {what}")
        return {}
    except (OSError, ValueError) as exc:
        problems.append(f"{what} ilegible ({type(exc).__name__})")
        return {}
    if not isinstance(doc, dict):
        problems.append(f"{what} no es un objeto JSON")
        return {}
    return doc


def _iso(value: Any) -> str | None:
    """Marca del ETL (UTC sin zona) → ISO con zona explícita."""
    if not isinstance(value, str) or not value:
        return None
    try:
        moment = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    moment = moment.replace(tzinfo=UTC) if moment.tzinfo is None else moment.astimezone(UTC)
    return moment.isoformat()


def _int(value: Any) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def _naive(value: Any) -> datetime | None:
    """Marca de Spark (UTC, con o sin zona) → datetime sin zona; None si no es fecha."""
    try:
        moment = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    return moment.astimezone(UTC).replace(tzinfo=None) if moment.tzinfo else moment


def _analytics_problems(results: Path, meta: dict[str, Any], etl: dict[str, Any]) -> list[str]:
    """Mismas reglas que `dashboard/runs.py`: lago del ETL, ventana dentro, barras que la cubren."""
    if meta.get("lake") != etl.get("lake"):
        return [
            f"analytics_meta.json[lake] = {meta.get('lake')!r}, el ETL leyó {etl.get('lake')!r} "
            "(corridas mezcladas)"
        ]
    bar_s = meta.get("bar_seconds")
    gold = meta.get("gold_window") if isinstance(meta.get("gold_window"), dict) else {}
    events = etl.get("event_time_window_utc")
    events = events if isinstance(events, dict) else {}
    lo, hi = _naive(gold.get("min")), _naive(gold.get("max"))
    first, last = _naive(events.get("min")), _naive(events.get("max"))
    if not isinstance(bar_s, int) or bar_s <= 0 or None in (lo, hi, first, last):
        return ["analytics_meta.json o etl_summary.json sin ventana o sin bar_seconds"]
    seconds = first.hour * 3600 + first.minute * 60 + first.second
    floor = first.replace(microsecond=0) - timedelta(seconds=seconds % bar_s)
    if not floor <= lo <= hi <= last:
        return [
            f"las barras de analytics_meta.json ({gold.get('min')} a {gold.get('max')}) caen "
            f"fuera de la ventana del ETL ({events.get('min')} a {events.get('max')}) "
            "(corridas mezcladas)"
        ]
    try:
        with (results / "bars_10s.csv").open(newline="", encoding="utf-8") as fh:
            starts = [_naive(row["bar_start"]) for row in csv.DictReader(fh)]
    except (OSError, KeyError, csv.Error):
        return ["bars_10s.csv ilegible o sin bar_start"]
    if not starts or None in starts or (min(starts), max(starts)) != (lo, hi):
        return ["bars_10s.csv no cubre la ventana de analytics_meta.json (corridas mezcladas)"]
    return []


def _reconcile_problems(
    rec: dict[str, Any], etl: dict[str, Any], journal: Path, root: Path
) -> list[str]:
    """La reconciliación es la del diario de esta corrida y bronze cabe en lo que encontró.

    Menor o igual y no igual: `cb reconcile` busca por clave primaria sin mirar ingest_run_id, y
    una corrida posterior que reciba otra vez el último ticker de esta reescribe esa fila.
    """
    raw = rec.get("journal_dir")
    if not isinstance(raw, str) or not raw:
        return ["reconcile sin journal_dir"]
    target = Path(raw) if Path(raw).is_absolute() else root / raw
    if target.resolve() != journal.resolve():
        return [f"reconcile es del diario {raw}, no de {rel(journal, root)} (corridas mezcladas)"]
    counts = etl.get("counts") if isinstance(etl.get("counts"), dict) else {}
    found = (rec.get("journal_unique_valid_tickers"), rec.get("found_in_cassandra"))
    bronze = counts.get("bronze")
    numbers = all(isinstance(v, int) and not isinstance(v, bool) for v in (*found, bronze))
    if not numbers or found[0] != found[1] or not 0 < bronze <= found[1]:
        return [
            f"reconcile cuenta {found[0]!r} en el diario y {found[1]!r} en Cassandra, pero bronze "
            f"tiene {bronze!r} (corridas mezcladas)"
        ]
    return []


def build(
    run_id: str,
    *,
    root: Path,
    results: Path,
    trace: Path | None,
    capture_report: Path,
    reconcile: Path,
    journal: Path,
    lake: Path,
    extra: Path | None,
    label: str,
    default: bool,
) -> dict[str, Any]:
    """El manifiesto como dict. `status` es «ready» solo si no hubo ningún problema."""
    problems: list[str] = []
    notes: list[str] = []
    if not RUN_ID.match(run_id):
        problems.append(f"run_id {run_id!r} no tiene la forma collect-AAAAMMDDTHHMMSSZ")
    for what, path in (
        ("results", results),
        ("capture_report", capture_report),
        ("reconcile", reconcile),
        ("journal", journal),
        ("lake", lake),
        *((("trace", trace),) if trace is not None else ()),
        *((("extra", extra),) if extra is not None else ()),
    ):
        if not path.resolve().is_relative_to(root.resolve()):
            problems.append(f"{what} fuera del repositorio: {path}")
    if problems:
        raise SystemExit("; ".join(problems))  # rutas imposibles: ni siquiera hay manifiesto

    artifacts: dict[str, str] = {}

    def add(path: Path) -> None:
        artifacts[rel(path, root)] = sha256(path)

    for name in REQUIRED_RESULTS:
        path = results / name
        if path.is_file():
            add(path)
        else:
            problems.append(f"falta {rel(path, root)}")
    # Cualquier otro CSV/JSON de results/ (p. ej. las salidas extra escritas en el mismo lugar).
    for path in sorted([*results.glob("*.csv"), *results.glob("*.json")]):
        if rel(path, root) not in artifacts:
            add(path)
    if trace is not None:
        if trace.is_file():
            add(trace)
        else:
            notes.append(f"sin traza ({rel(trace, root)} no existe)")
            trace = None
    for path, what in ((capture_report, "capture_report"), (reconcile, "reconcile")):
        if path.is_file():
            add(path)
        else:
            problems.append(f"falta {what} ({rel(path, root)})")
    if extra is not None:
        files = sorted({p for pattern in EXTRA_GLOB for p in extra.glob(pattern) if p.is_file()})
        if files:
            for path in files:
                if rel(path, root) not in artifacts:
                    add(path)
        else:
            notes.append(f"sin análisis extra ({rel(extra, root)} vacío o inexistente)")
            extra = None

    etl = _read(results / "etl_summary.json", problems, "etl_summary.json")
    report = _read(capture_report, problems, "capture_report")
    rec = _read(reconcile, problems, "reconcile")
    for what, found in (
        ("etl_summary.json[ingest_run_id]", etl.get("ingest_run_id")),
        ("capture_report[run_id]", report.get("run_id")),
    ):
        # Un valor ausente cuenta como distinto: el tablero exige que coincida (dashboard/runs.py)
        # y un manifiesto «ready» que luego se rechaza nunca aparecería en el selector.
        if found != run_id:
            problems.append(f"{what} = {found!r}, no {run_id} (corridas mezcladas)")
    # analytics_meta.json no siempre trae ingest_run_id (analytics.py no lo escribe); si lo trae,
    # debe ser esta corrida. Q1 a Q5 se atan a la corrida por lago y ventana (abajo).
    meta_doc = _read(results / "analytics_meta.json", [], "analytics_meta.json")
    if meta_doc.get("ingest_run_id") not in (None, run_id):
        problems.append(
            f"analytics_meta.json[ingest_run_id] = {meta_doc['ingest_run_id']!r}, no {run_id}"
        )
    if meta_doc and etl:
        problems += _analytics_problems(results, meta_doc, etl)
    if extra is not None:
        # Los extras sí deben declarar su corrida: analytics_extra.py siempre lo escribe.
        extra_meta = _read(extra / EXTRA_META, problems, f"{EXTRA_META} de los extras")
        if extra_meta and extra_meta.get("ingest_run_id") != run_id:
            problems.append(
                f"{EXTRA_META}[ingest_run_id] = {extra_meta.get('ingest_run_id')!r}, no {run_id}"
            )
        if extra_meta and etl and extra_meta.get("lake") != etl.get("lake"):
            problems.append(
                f"{EXTRA_META}[lake] = {extra_meta.get('lake')!r}, el ETL leyó {etl.get('lake')!r}"
            )
    if rec and rec.get("matches") is not True:
        problems.append(
            f"la reconciliación no coincide: faltan {rec.get('missing')!r} en Cassandra "
            "(ejecuta cb replay y vuelve a reconciliar)"
        )
    if rec and etl:
        problems += _reconcile_problems(rec, etl, journal, root)
    if not journal.is_dir():
        notes.append(f"{rel(journal, root)} no existe en este equipo (data/ no se versiona)")
    if not lake.is_dir():
        notes.append(f"{rel(lake, root)} no existe en este equipo (data/ no se versiona)")

    window = (
        etl.get("event_time_window_utc")
        if isinstance(etl.get("event_time_window_utc"), dict)
        else {}
    )
    counts = etl.get("counts") if isinstance(etl.get("counts"), dict) else {}
    ingestion = report.get("ingestion") if isinstance(report.get("ingestion"), dict) else {}
    status = "failed" if problems else "ready"
    return {
        "schema": SCHEMA,
        "run_id": run_id,
        "label": label,
        "source": SOURCE,
        "status": status,
        "status_detail": "; ".join(problems + notes) or "todas las validaciones pasaron",
        "window_utc": {"start": _iso(window.get("min")), "end": _iso(window.get("max"))},
        "counts": {
            "journal_lines": _int(report.get("journal_lines")),
            "valid_tickers": _int(ingestion.get("valid_tickers")),
            "silver_rows": _int(counts.get("silver")),
            "gold_bars": _int(counts.get("gold_bars")),
        },
        "reconcile": {
            "matches": rec.get("matches") is True,
            "missing": _int(rec.get("missing")),
            "found_in_cassandra": _int(rec.get("found_in_cassandra")),
        },
        "paths": {
            "results": rel(results, root),
            "trace_md": rel(trace, root) if trace is not None else None,
            "capture_report": rel(capture_report, root),
            "reconcile": rel(reconcile, root),
            "journal": rel(journal, root),
            "lake": rel(lake, root),
            "extra": rel(extra, root) if extra is not None else None,
        },
        "artifacts": dict(sorted(artifacts.items())),
        "generated_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "default": default,
    }


def processing(run_id: str, detail: str) -> dict[str, Any]:
    """Manifiesto mínimo que retira la corrida del tablero mientras se reprocesa.

    `process_run.sh` lo escribe ANTES de tocar los archivos con hash (reconciliación, resultados de
    Spark, traza): mientras un manifiesto «ready» anterior siga vivo, el tablero leería CSV a medio
    reescribir. Sin `artifacts` ni `paths`: el tablero solo mira `status` y muestra el detalle.
    """
    return {
        "schema": SCHEMA,
        "run_id": run_id,
        "status": "processing",
        "status_detail": detail,
        "generated_at": datetime.now(UTC).isoformat(timespec="seconds"),
    }


def write(manifest: dict[str, Any], path: Path) -> None:
    """Escritura atómica: temporal en la misma carpeta + `os.replace`."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    try:
        with tmp.open("w", encoding="utf-8") as fh:
            json.dump(manifest, fh, ensure_ascii=False, indent=2)
            fh.write("\n")
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("run_id")
    ap.add_argument("--results", help="por omisión runs/RUN_ID/results")
    ap.add_argument("--trace", help="por omisión runs/RUN_ID/TRACE.md (opcional)")
    ap.add_argument("--capture-report", help="por omisión runs/RUN_ID/collect_report.json")
    ap.add_argument("--reconcile", help="por omisión runs/RUN_ID/reconcile.json")
    ap.add_argument("--journal", help="por omisión data/journal/RUN_ID")
    ap.add_argument("--lake", help="por omisión data/runs/RUN_ID/lake")
    ap.add_argument(
        "--extra", help="CSV de analytics_extra.py; por omisión el directorio de resultados"
    )
    ap.add_argument("--label", help="etiqueta del selector del tablero")
    ap.add_argument("--default", action="store_true", help="corrida que el tablero abre primero")
    ap.add_argument(
        "--processing",
        metavar="DETALLE",
        help="solo escribe un manifiesto con status processing (retira la corrida del tablero)",
    )
    ap.add_argument("--root", default=str(ROOT), help=argparse.SUPPRESS)  # para las pruebas
    args = ap.parse_args(argv)

    root = Path(args.root).resolve()
    run = args.run_id
    here = root / "runs" / run
    if args.processing is not None:
        if not RUN_ID.match(run):
            raise SystemExit(f"run_id {run!r} no tiene la forma collect-AAAAMMDDTHHMMSSZ")
        target = here / "manifest.json"
        write(processing(run, args.processing), target)
        print(f"{rel(target, root)}: status=processing · {args.processing}")
        return 0

    def path(value: str | None, fallback: Path) -> Path:
        return (
            fallback
            if value is None
            else (root / value if not Path(value).is_absolute() else Path(value))
        )

    results = path(args.results, here / "results")
    manifest = build(
        run,
        root=root,
        results=results,
        trace=path(args.trace, here / "TRACE.md"),
        capture_report=path(args.capture_report, here / "collect_report.json"),
        reconcile=path(args.reconcile, here / "reconcile.json"),
        journal=path(args.journal, root / "data" / "journal" / run),
        lake=path(args.lake, root / "data" / "runs" / run / "lake"),
        extra=path(args.extra, results),
        label=args.label or run,
        default=args.default,
    )
    target = here / "manifest.json"
    write(manifest, target)
    print(f"{rel(target, root)}: status={manifest['status']} · {manifest['status_detail']}")
    print(f"  {len(manifest['artifacts'])} artefactos con sha256")
    return 0 if manifest["status"] == "ready" else 1


if __name__ == "__main__":
    sys.exit(main())
