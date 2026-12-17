#!/usr/bin/env bash
# Tablero de demostración en http://localhost:8501 (solo 127.0.0.1). Solo lectura salvo `grabar`.
#
#   bash scripts/dashboard.sh            # modo grabado (por omisión): no toca la red ni Cassandra
#   bash scripts/dashboard.sh vivo       # intenta Cassandra (cb_monitor / cb_analytics de .env)
#   bash scripts/dashboard.sh grabar     # como `vivo` y además habilita, en 01 · Mercado, lanzar
#                                        # una grabación de 2/5/15/60 min (CB_DASHBOARD_RECORDING=1)
#   bash scripts/dashboard.sh revisar    # revisión previa del modo grabado (no arranca nada)
#   bash scripts/dashboard.sh revisar --vivo   # además, una observación de solo lectura
#
# `grabar` es lo único que escribe: el tablero lanza `python -m coinbase_pipeline.recording`
# (= `cb collect --seconds N --run-id ...`, rol de ingesta de .env) en su propia sesión, con
# candado (data/recordings/active.lock): una captura a la vez, y nunca si ya hay un colector vivo
# o si collector_status se actualizó hace <30 s. No hay botón de detener. Al terminar, se procesa
# con `bash scripts/process_run.sh <run_id>` y aparece en el selector cuando su manifiesto está listo.
#
# Las banderas extra pasan a Streamlit (p. ej. `--server.port 8502`).
# `env -u PYTHONPATH`: el ROS del equipo contamina el entorno de Python (LESSONS.md L5).
set -euo pipefail
cd "$(dirname "$0")/.."

mode="grabado"
case "${1:-}" in
  grabado|vivo|grabar|revisar) mode="$1"; shift ;;
esac

run() { exec env -u PYTHONPATH uv run --locked --group dashboard "$@"; }

if [[ "$mode" == "revisar" ]]; then
  run python -m dashboard.preflight "$@"
fi

# En grabado cada sesión arranca con «Forzar modo grabado» activo; se puede apagar en la barra lateral.
export CB_DASHBOARD_RECORDED=0
[[ "$mode" == "grabado" ]] && CB_DASHBOARD_RECORDED=1
# La grabación es opt-in: solo `grabar` la habilita (un valor heredado del entorno no cuenta).
export CB_DASHBOARD_RECORDING=0
[[ "$mode" == "grabar" ]] && CB_DASHBOARD_RECORDING=1
# Las banderas repiten .streamlit/config.toml para que no dependan del directorio de trabajo.
run streamlit run dashboard/app.py \
  --server.address 127.0.0.1 --client.showErrorDetails none "$@"
