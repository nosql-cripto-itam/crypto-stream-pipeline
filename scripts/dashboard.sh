#!/usr/bin/env bash
# Tablero de demostración en http://localhost:8501 (solo 127.0.0.1). Solo lectura.
#
#   bash scripts/dashboard.sh            # modo grabado (por omisión): no toca la red ni Cassandra
#   bash scripts/dashboard.sh vivo       # intenta Cassandra (cb_monitor / cb_analytics de .env)
#   bash scripts/dashboard.sh revisar    # revisión previa del modo grabado (no arranca nada)
#   bash scripts/dashboard.sh revisar --vivo   # además, una observación de solo lectura
#
# Las banderas extra pasan a Streamlit (p. ej. `--server.port 8502`).
# `env -u PYTHONPATH`: el ROS del equipo contamina el entorno de Python (LESSONS.md L5).
set -euo pipefail
cd "$(dirname "$0")/.."

mode="grabado"
case "${1:-}" in
  grabado|vivo|revisar) mode="$1"; shift ;;
esac

run() { exec env -u PYTHONPATH uv run --locked --group dashboard "$@"; }

if [[ "$mode" == "revisar" ]]; then
  run python -m dashboard.preflight "$@"
fi

# En grabado cada sesión arranca con «Forzar modo grabado» activo; se puede apagar en la barra lateral.
export CB_DASHBOARD_RECORDED=0
[[ "$mode" == "grabado" ]] && CB_DASHBOARD_RECORDED=1
# Las banderas repiten .streamlit/config.toml para que no dependan del directorio de trabajo.
run streamlit run dashboard/app.py \
  --server.address 127.0.0.1 --client.showErrorDetails none "$@"
