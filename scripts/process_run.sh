#!/usr/bin/env bash
# Procesa una corrida grabada por `cb collect` y deja su bundle versionado en runs/<RUN_ID>/.
#
# Uso (desde cualquier carpeta; trabaja en la raíz del repositorio):
#   bash scripts/process_run.sh collect-20261217T170221Z
#   bash scripts/process_run.sh collect-20261217T170221Z --label "Captura de 1 h · 17 dic 2026"
#   bash scripts/process_run.sh RUN_ID --journal data/journal/otro-dir --default
#
# Pasos, en orden (cualquier fallo detiene el script, salvo la traza):
#   1. Comprueba que no haya un colector vivo (cb collect o coinbase_pipeline.recording): procesar
#      una corrida que aún escribe daría conteos de una foto a medias. Una captura con 0 tickers
#      válidos tampoco se procesa (se detiene sin escribir nada). Después escribe
#      runs/RUN/manifest.json con status processing: el tablero deja de ofrecer la corrida antes
#      de que se reescriba cualquiera de sus archivos (al reprocesar, el manifiesto viejo seguía
#      «ready» mientras Spark vaciaba los CSV).
#   2. cb reconcile (diario contra Cassandra) → runs/RUN/reconcile.json. Si no coincide: guarda ese
#      informe como reconcile_before_replay.json, ejecuta cb replay → runs/RUN/replay.json
#      y reconcilia de nuevo; si aún no coincide, se detiene (no hay bundle sin reconciliación).
#   3. Spark etl.py → lago data/runs/RUN/lake (no versionado) y runs/RUN/results/etl_summary.json.
#   4. Spark analytics.py y analytics_extra.py sobre el mismo lago → runs/RUN/results/.
#   5. Spark trace.py → runs/RUN/TRACE.md. Si falla, sigue sin traza y lo anota (el tablero muestra
#      la traza de esa corrida como no disponible).
#   6. Copia el reporte del colector (data/journal/RUN/collect_report.json → runs/RUN/).
#   7. scripts/build_manifest.py: valida todo y escribe runs/RUN/manifest.json AL FINAL (el tablero
#      solo ve la corrida cuando el manifiesto existe con status ready).
#
# Escribe en Cassandra solo si hace falta el replay (idempotente: mismas claves primarias). Los
# trabajos Spark usan el contenedor de compose.spark.yaml con el patrón documentado ahí.
set -euo pipefail

usage() {
  sed -n '2,8p' "$0" | sed 's/^# \{0,1\}//' >&2
  exit 2
}

[[ $# -ge 1 ]] || usage
RUN="$1"
shift
[[ "$RUN" =~ ^collect-[0-9]{8}T[0-9]{6}Z$ ]] || { echo "RUN_ID inválido: $RUN" >&2; usage; }

JOURNAL="data/journal/$RUN"
LABEL=""
DEFAULT_FLAG=()
while [[ $# -gt 0 ]]; do
  case "$1" in
    --journal) JOURNAL="$2"; shift 2 ;;
    --label) LABEL="$2"; shift 2 ;;
    --default) DEFAULT_FLAG=(--default); shift ;;
    *) echo "opción desconocida: $1" >&2; usage ;;
  esac
done

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"
# LESSONS L5: un PYTHONPATH heredado (p. ej. ROS) tapa el entorno fijado por uv.
unset PYTHONPATH

OUT="runs/$RUN"
RESULTS="$OUT/results"
LAKE="data/runs/$RUN/lake"
JAR="jars/spark-cassandra-connector-assembly_2.12-3.5.1.jar"
NOTES=()

log() { printf '\n== %s\n' "$*"; }

spark() {
  # Mismo patrón que la cabecera de compose.spark.yaml: UID/GID del usuario, 2 GB al driver y el
  # conector de Cassandra como JAR local (scripts/fetch_spark_jars.py).
  CB_UID=$(id -u) CB_GID=$(id -g) docker compose -f compose.spark.yaml run --rm spark \
    /opt/spark/bin/spark-submit --driver-memory 2g \
    --jars "$JAR" "$@"
}

# --- 1. Ningún colector vivo -------------------------------------------------------------------
log "1/7 colectores vivos"
if pgrep -af 'bin/cb collect|cb collect |coinbase_pipeline\.recording' >&2; then
  echo "Hay un colector corriendo (arriba). Espera a que termine antes de procesar $RUN." >&2
  exit 1
fi
[[ -d "$JOURNAL" ]] || { echo "No existe el diario $JOURNAL" >&2; exit 1; }
[[ -f "$JOURNAL/collect_report.json" ]] || {
  echo "Falta $JOURNAL/collect_report.json: la captura no terminó limpia." >&2
  exit 1
}
# Una captura vacía (0 tickers válidos, aunque el colector saliera con 0) no se procesa: misma regla
# que el envoltorio de grabación (coinbase_pipeline.recording.empty_capture_reason). Antes de
# escribir nada: su diario y su informe quedan como estaban, para diagnóstico.
uv run python - "$JOURNAL/collect_report.json" "$RUN" <<'PY' || exit 1
import sys
from pathlib import Path

from coinbase_pipeline.recording import empty_capture_reason, read_json

reason = empty_capture_reason(read_json(Path(sys.argv[1])))
if reason:
    print(f"{sys.argv[2]}: {reason}; no se procesa (el diario y el informe se conservan).", file=sys.stderr)
    sys.exit(1)
PY
[[ -f "$JAR" ]] || { echo "Falta $JAR (uv run python scripts/fetch_spark_jars.py)" >&2; exit 1; }
mkdir -p "$RESULTS"
# Antes de reescribir cualquier archivo con hash (reconcile.json, results/, TRACE.md): si la corrida
# ya tenía un manifiesto «ready», el tablero seguiría leyendo sus rutas mientras Spark vacía y
# reescribe los CSV. Un manifiesto «processing» la retira del selector (dashboard/runs.py lo omite
# con este detalle). Si el script se detiene a medias, el estado queda así hasta volver a correrlo.
uv run python scripts/build_manifest.py "$RUN" --processing \
  "process_run.sh empezó a reprocesarla el $(date -u +%Y-%m-%dT%H:%M:%SZ); si sigue así, se detuvo antes del paso 7: vuelve a ejecutarlo"

# --- 2. Reconciliación (y replay si hace falta) ------------------------------------------------
log "2/7 cb reconcile"
# cb reconcile sale con 2 si no coincide: se captura con `if` para que set -e no corte aquí.
if uv run cb reconcile --journal "$JOURNAL" --evidence "$OUT/reconcile.json"; then
  echo "reconcile: coincide"
else
  code=$?
  [[ $code -eq 2 ]] || { echo "cb reconcile falló (código $code)" >&2; exit "$code"; }
  mv "$OUT/reconcile.json" "$OUT/reconcile_before_replay.json"
  log "2/7 no coincide: cb replay y nueva reconciliación"
  if ! uv run cb replay --journal "$JOURNAL" --evidence "$OUT/replay.json"; then
    echo "cb replay reportó fallas (ver $OUT/replay.json)" >&2
    exit 1
  fi
  if ! uv run cb reconcile --journal "$JOURNAL" --evidence "$OUT/reconcile.json"; then
    echo "Tras el replay la reconciliación sigue sin coincidir (ver $OUT/reconcile.json)" >&2
    exit 1
  fi
  NOTES+=("reconcile coincidió tras replay")
fi

# --- 3. ETL ------------------------------------------------------------------------------------
log "3/7 spark etl.py"
spark spark_jobs/etl.py --ingest-run-id "$RUN" --lake "$LAKE" --out "$RESULTS"

# --- 4. Análisis -------------------------------------------------------------------------------
log "4/7 spark analytics.py y analytics_extra.py"
spark spark_jobs/analytics.py --lake "$LAKE" --out "$RESULTS"
spark spark_jobs/analytics_extra.py --lake "$LAKE" --out "$RESULTS"

# --- 5. Traza (opcional) -----------------------------------------------------------------------
log "5/7 spark trace.py"
if spark spark_jobs/trace.py --lake "$LAKE" --results "$RESULTS" --out "$OUT/TRACE.md"; then
  echo "traza: $OUT/TRACE.md"
else
  rm -f "$OUT/TRACE.md"  # una traza a medias no debe entrar al manifiesto
  NOTES+=("trace.py falló: la corrida queda sin traza verificada")
  echo "AVISO: trace.py falló; se sigue sin traza." >&2
fi

# --- 6. Reporte del colector -------------------------------------------------------------------
log "6/7 reporte del colector"
cp "$JOURNAL/collect_report.json" "$OUT/collect_report.json"

# --- 7. Manifiesto (al final) ------------------------------------------------------------------
log "7/7 manifiesto"
uv run python scripts/build_manifest.py "$RUN" \
  --results "$RESULTS" \
  --capture-report "$OUT/collect_report.json" \
  --reconcile "$OUT/reconcile.json" \
  --journal "$JOURNAL" \
  --lake "$LAKE" \
  --extra "$RESULTS" \
  ${LABEL:+--label "$LABEL"} \
  "${DEFAULT_FLAG[@]}"

if [[ ${#NOTES[@]} -gt 0 ]]; then
  printf '\nNotas:\n'
  printf '  - %s\n' "${NOTES[@]}"
fi
echo "Listo: $OUT"
