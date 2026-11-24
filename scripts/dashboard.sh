#!/usr/bin/env bash
# Arranca el tablero de demostración en http://localhost:8501 (solo 127.0.0.1).
# `env -u PYTHONPATH`: el ROS del equipo contamina el entorno de Python (LESSONS.md L5).
set -euo pipefail
cd "$(dirname "$0")/.."
# Las banderas repiten .streamlit/config.toml para que no dependan del directorio de trabajo.
exec env -u PYTHONPATH uv run --group dashboard streamlit run dashboard/app.py \
  --server.address 127.0.0.1 --client.showErrorDetails none "$@"
