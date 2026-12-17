"""Corridas grabadas que el tablero puede mostrar: un manifiesto por corrida en `runs/<run_id>/`.

Cada corrida procesada deja `runs/<run_id>/manifest.json` (lo escribe `scripts/build_manifest.py`
al final, cuando todo lo demás ya existe). Aquí se descubren esos manifiestos y solo se aceptan los
que se sostienen solos:

- `status == "ready"`;
- cada archivo de `artifacts` existe y su sha256 coincide (un CSV editado a mano después de
  generar el manifiesto invalida la corrida entera, no un panel), y entre ellos están todos los que
  lee el tablero (`REQUIRED_RESULTS`, el reporte, la reconciliación y la traza si la hay);
- el `run_id` del manifiesto coincide con el de su carpeta, con `etl_summary.json["ingest_run_id"]`
  y con `capture_report["run_id"]` (nunca se mezclan resultados de una corrida con otra);
- la reconciliación diario contra Cassandra de esa corrida coincide.

Un manifiesto inválido se omite con un motivo legible y nunca tumba el tablero. Si ninguno es
válido, el tablero usa `DEFAULT_BUNDLE`: las rutas históricas de siempre (`results/`,
`docs/TRACE.md`, `evidence/...`).

Sin Streamlit: se prueba sin servidor. La caché de hashes es por proceso y su clave incluye la
fecha de modificación y el tamaño, así que un archivo cambiado se vuelve a leer.
"""

from __future__ import annotations

import hashlib
import json
import threading
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

from dashboard import data

ROOT = data.ROOT
RUNS_DIR = "runs"
MANIFEST = "manifest.json"
SCHEMA = 1
# Lo que las vistas leen de `results/` de la corrida (Mercado, Spark, Trazabilidad). Cada uno tiene
# que estar entre los artefactos con hash. Misma lista que `scripts/build_manifest.py` (que solo
# usa la biblioteca estándar y no importa el tablero); una prueba exige que coincidan.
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


@dataclass(frozen=True)
class RunBundle:
    """Rutas (absolutas) de una corrida y lo que su manifiesto declara de ella."""

    run_id: str
    label: str
    results: Path
    trace_md: Path | None
    capture_report: Path
    reconcile: Path
    journal: Path
    lake: Path
    extra: Path | None
    window_start: datetime | None
    window_end: datetime | None
    counts: dict = field(default_factory=dict, hash=False, compare=False)
    default: bool = False
    digest: str = ""  # hash corto de `artifacts`; vacío en las rutas históricas

    @property
    def key(self) -> str:
        """Va en TODAS las claves de caché: dos corridas (o dos versiones de una) nunca comparten."""
        return f"{self.run_id}@{self.digest or 'historico'}"


# Las constantes históricas de `data.py`. Las funciones de `data` las resuelven contra los
# atributos vigentes del módulo al llamar (las pruebas los sustituyen), no contra estas rutas.
DEFAULT_BUNDLE = RunBundle(
    run_id="collect-" + data.CAPTURE_REPORT.stem.removeprefix("collect_"),
    label="Evidencia histórica (results/ y evidence/)",
    results=data.RESULTS,
    trace_md=data.TRACE_MD,
    capture_report=data.CAPTURE_REPORT,
    reconcile=data.HISTORIC_RECONCILE,
    journal=data.HISTORIC_JOURNAL,
    lake=data.LAKE,
    extra=None,
    window_start=None,
    window_end=None,
    counts={},
    default=True,
)


# --- Hash de archivos, con caché por (ruta, mtime, tamaño) -------------------------------------

_HASHES: dict[tuple[str, int, int], str] = {}
_HASH_LOCK = threading.Lock()


def sha256_file(path: Path) -> str:
    """sha256 del archivo. Se recalcula solo si cambió su fecha de modificación o su tamaño."""
    stat = path.stat()
    key = (str(path.resolve()), stat.st_mtime_ns, stat.st_size)
    with _HASH_LOCK:
        cached = _HASHES.get(key)
    if cached is not None:
        return cached
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            digest.update(chunk)
    value = digest.hexdigest()
    with _HASH_LOCK:
        _HASHES[key] = value
    return value


def artifacts_digest(artifacts: dict[str, str]) -> str:
    """Hash corto y estable del conjunto de artefactos (ruta → sha256)."""
    text = json.dumps(sorted(artifacts.items()), separators=(",", ":"))
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:12]


# --- Validación de un manifiesto -----------------------------------------------------------------


class ManifestError(Exception):
    """El manifiesto no se acepta; el mensaje es el motivo que se muestra."""


def _inside(root: Path, relative: Any, what: str, *, optional: bool = False) -> Path | None:
    """Ruta del manifiesto → absoluta. Debe ser relativa y quedar dentro del repositorio."""
    if relative is None and optional:
        return None
    if not isinstance(relative, str) or not relative:
        raise ManifestError(f"paths.{what} falta o no es texto")
    candidate = Path(relative)
    if candidate.is_absolute():
        raise ManifestError(f"paths.{what} debe ser relativa a la raíz del repositorio")
    resolved = (root / candidate).resolve()
    if not resolved.is_relative_to(root.resolve()):
        raise ManifestError(f"paths.{what} sale del repositorio: {relative}")
    return root / candidate


def _when(value: Any) -> datetime | None:
    if not isinstance(value, str) or not value:
        return None
    try:
        return data.as_utc(datetime.fromisoformat(value.replace("Z", "+00:00")))
    except ValueError:
        return None


def _read_json(path: Path, what: str) -> dict[str, Any]:
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise ManifestError(f"falta {what} ({data.rel(path)})") from None
    except (OSError, ValueError) as exc:
        raise ManifestError(f"{what} ilegible ({type(exc).__name__})") from None
    if not isinstance(doc, dict):
        raise ManifestError(f"{what} no es un objeto JSON")
    return doc


def load_manifest(path: Path, root: Path = ROOT) -> RunBundle:
    """El bundle de un manifiesto, o `ManifestError` con el motivo por el que no se acepta."""
    doc = _read_json(path, "manifest.json")
    if doc.get("schema") != SCHEMA:
        raise ManifestError(f"schema {doc.get('schema')!r} no soportado (se espera {SCHEMA})")
    run_id = doc.get("run_id")
    if not isinstance(run_id, str) or not run_id:
        raise ManifestError("sin run_id")
    if run_id != path.parent.name:
        raise ManifestError(f"run_id {run_id} no coincide con su carpeta {path.parent.name}")
    status = doc.get("status")
    if status != "ready":
        detail = doc.get("status_detail") or "sin detalle"
        raise ManifestError(f"status {status!r} (no está lista): {detail}")

    paths = doc.get("paths")
    if not isinstance(paths, dict):
        raise ManifestError("sin paths")
    results = _inside(root, paths.get("results"), "results")
    trace_md = _inside(root, paths.get("trace_md"), "trace_md", optional=True)
    capture_report = _inside(root, paths.get("capture_report"), "capture_report")
    reconcile = _inside(root, paths.get("reconcile"), "reconcile")
    journal = _inside(root, paths.get("journal"), "journal")
    lake = _inside(root, paths.get("lake"), "lake")
    extra = _inside(root, paths.get("extra"), "extra", optional=True)

    artifacts = doc.get("artifacts")
    if not isinstance(artifacts, dict) or not artifacts:
        raise ManifestError("sin artifacts")
    for relative, expected in sorted(artifacts.items()):
        target = _inside(root, relative, f"artifacts[{relative}]")
        if not target.is_file():
            raise ManifestError(f"falta el artefacto {relative}")
        if sha256_file(target) != expected:
            raise ManifestError(f"{relative} cambió después de generar el manifiesto (sha256)")
    # Lo que el tablero lee de la corrida tiene que estar entre los artefactos verificados.
    root_resolved = root.resolve()
    declared = {(root / r).resolve() for r in artifacts}
    for name, target in (
        *((f"results/{n}", results / n) for n in REQUIRED_RESULTS),
        ("capture_report", capture_report),
        ("reconcile", reconcile),
        *((("trace_md", trace_md),) if trace_md is not None else ()),
    ):
        if target.resolve() not in declared:
            shown = data.rel(target) if target.resolve().is_relative_to(root_resolved) else name
            raise ManifestError(f"{shown} no está entre los artifacts con hash")

    etl = _read_json(results / "etl_summary.json", "etl_summary.json")
    if etl.get("ingest_run_id") != run_id:
        raise ManifestError(
            f"etl_summary.json analizó {etl.get('ingest_run_id')!r}, no {run_id} (corridas mezcladas)"
        )
    report = _read_json(capture_report, "capture_report")
    if report.get("run_id") != run_id:
        raise ManifestError(
            f"capture_report es de {report.get('run_id')!r}, no de {run_id} (corridas mezcladas)"
        )
    rec = _read_json(reconcile, "reconcile")
    if rec.get("matches") is not True:
        raise ManifestError(f"la reconciliación no coincide (faltan {rec.get('missing')!r})")

    window = doc.get("window_utc") if isinstance(doc.get("window_utc"), dict) else {}
    counts = doc.get("counts") if isinstance(doc.get("counts"), dict) else {}
    label = doc.get("label") if isinstance(doc.get("label"), str) and doc.get("label") else run_id
    return RunBundle(
        run_id=run_id,
        label=label,
        results=results,
        trace_md=trace_md,
        capture_report=capture_report,
        reconcile=reconcile,
        journal=journal,
        lake=lake,
        extra=extra,
        window_start=_when(window.get("start")),
        window_end=_when(window.get("end")),
        counts=dict(counts),
        default=doc.get("default") is True,
        digest=artifacts_digest(artifacts),
    )


def discover(root: Path = ROOT) -> tuple[list[RunBundle], list[str]]:
    """(corridas válidas, motivos de omisión). La corrida por omisión va primero.

    Sin manifiestos válidos devuelve `[DEFAULT_BUNDLE]` (rutas históricas) solo si `root` es el
    repositorio; para otra raíz (pruebas) devuelve la lista vacía y el que llama decide.
    """
    valid: list[RunBundle] = []
    skipped: list[str] = []
    base = root / RUNS_DIR
    manifests = sorted(base.glob(f"*/{MANIFEST}")) if base.is_dir() else []
    seen: set[str] = set()
    for path in manifests:
        try:
            bundle = load_manifest(path, root)
        except ManifestError as exc:
            skipped.append(f"{path.parent.name}: {exc}")
            continue
        except Exception as exc:  # un manifiesto raro nunca tumba el tablero
            skipped.append(f"{path.parent.name}: no se pudo leer ({type(exc).__name__})")
            continue
        if bundle.run_id in seen:
            skipped.append(f"{path.parent.name}: run_id repetido")
            continue
        seen.add(bundle.run_id)
        valid.append(bundle)
    # Una sola corrida por omisión: la primera marcada (en orden de run_id); si ninguna, la primera.
    defaults = [b for b in valid if b.default]
    chosen = defaults[0] if defaults else (valid[0] if valid else None)
    for extra_default in defaults[1:]:
        skipped.append(f"{extra_default.run_id}: también marcada default; se usa {chosen.run_id}")
    if chosen is not None:
        valid.sort(
            key=lambda b: (
                b is not chosen,
                b.window_start or datetime.min.replace(tzinfo=data.UTC),
                b.run_id,
            )
        )
    if not valid and root.resolve() == ROOT.resolve():
        return [DEFAULT_BUNDLE], skipped
    return valid, skipped


def choose(bundles: list[RunBundle], run_id: str | None) -> RunBundle:
    """La corrida con ese `run_id`; si ya no es válida (o no se eligió), la de por omisión."""
    if not bundles:
        return DEFAULT_BUNDLE
    for bundle in bundles:
        if bundle.run_id == run_id:
            return bundle
    return next((b for b in bundles if b.default), bundles[0])


def is_historic(bundle: RunBundle | None) -> bool:
    """¿Lee las rutas históricas de `data.py`? (la captura original, con o sin manifiesto)."""
    return bundle is None or (
        bundle.results == data.HISTORIC["results"]
        and bundle.capture_report == data.HISTORIC["capture_report"]
    )
