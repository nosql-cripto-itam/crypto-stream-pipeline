#!/usr/bin/env bash
# Tablero de demostración en http://localhost:8501 (solo 127.0.0.1). Solo lectura salvo `grabar`.
#
#   bash scripts/dashboard.sh            # modo grabado (por omisión): no toca la red ni Cassandra
#   bash scripts/dashboard.sh vivo       # intenta Cassandra (cb_monitor / cb_analytics de .env)
#   bash scripts/dashboard.sh grabar     # como `vivo` y además habilita, en 01 · Mercado, lanzar
#                                        # una grabación de 2/5/15/60 min (CB_DASHBOARD_RECORDING=1)
#   bash scripts/dashboard.sh revisar    # revisión previa del modo grabado (no arranca nada)
#   bash scripts/dashboard.sh revisar --vivo   # además, una observación de solo lectura
#   bash scripts/dashboard.sh [grabado|vivo|grabar] --corrida <run_id>
#                                        # cada sesión nueva abre en esa corrida (CB_DASHBOARD_RUN);
#                                        # si no está entre las válidas, abre la de por omisión y
#                                        # lo avisa. Después manda el selector de corrida.
#                                        # Con `revisar --corrida <run_id>`, revisa que sea válida.
#
# `grabar` es lo único que escribe: el tablero lanza `python -m coinbase_pipeline.recording`
# (= `cb collect --seconds N --run-id ...`, rol de ingesta de .env) en su propia sesión, con
# candado (data/recordings/active.lock): una captura a la vez, y nunca si ya hay un colector vivo
# o si collector_status se actualizó hace <30 s. No hay botón de detener. Al terminar, se procesa
# con `bash scripts/process_run.sh <run_id>` y aparece en el selector cuando su manifiesto está listo.
# Con `grabar`, antes de arrancar Streamlit (`python -m dashboard.launch_check`, sale con 2 si no):
#   - la dirección es fija, 127.0.0.1: se rechaza `--server.address` en cualquier forma, no se hereda
#     STREAMLIT_SERVER_ADDRESS y se comprueba la dirección efectiva con el cargador de Streamlit;
#   - CB_CASSANDRA_HOSTS (entorno + .env) debe ser del clúster del proyecto (127.0.0.1:19041–19043).
#     El destino validado se le pasa a Streamlit en CB_CASSANDRA_HOSTS: un `.env` que cambie después
#     ya no lo mueve (el tablero no pisa variables ya puestas y, al grabar, lo vuelve a validar).
#
# Las banderas extra pasan a Streamlit (p. ej. `--server.port 8502`).
# `env -u PYTHONPATH`: el ROS del equipo contamina el entorno de Python (LESSONS.md L5).
set -euo pipefail
cd "$(dirname "$0")/.."

mode="grabado"
case "${1:-}" in
  grabado|vivo|grabar|revisar) mode="$1"; shift ;;
esac

# `--corrida <run_id>` (en cualquier posición) se exporta como CB_DASHBOARD_RUN y no llega a
# Streamlit. Sin la opción, vale un CB_DASHBOARD_RUN ya puesto en el entorno (la opción gana).
corrida=""
rest=()
while (( $# )); do
  case "$1" in
    --corrida)
      if (( $# < 2 )) || [[ -z "$2" || "$2" == --* ]]; then
        echo "dashboard.sh: --corrida necesita un run_id (p. ej. collect-20261217T170221Z)" >&2
        exit 2
      fi
      corrida="$2"; shift 2 ;;
    --corrida=?*) corrida="${1#--corrida=}"; shift ;;
    --corrida=)
      echo "dashboard.sh: --corrida necesita un run_id (p. ej. collect-20261217T170221Z)" >&2
      exit 2 ;;
    *) rest+=("$1"); shift ;;
  esac
done
set -- ${rest[@]+"${rest[@]}"}
export CB_DASHBOARD_RUN="${corrida:-${CB_DASHBOARD_RUN:-}}"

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
# Las banderas repiten .streamlit/config.toml para que no dependan del directorio de trabajo. La
# dirección va justo después del script: así un `--` de quien llama no la convierte en argumento
# del script (lo que va tras `--` llega a app.py, no a Streamlit).
st_args=(dashboard/app.py --server.address 127.0.0.1 --client.showErrorDetails none "$@")
if [[ "$mode" == "grabar" ]]; then
  # Primera barrera, con un mensaje claro; la revisión de abajo cubre cualquier otra sintaxis.
  for arg in "$@"; do
    case "$arg" in
      --server.address|--server.address=*)
        echo "dashboard.sh grabar: la dirección es fija (127.0.0.1); quita $arg" >&2
        exit 2 ;;
    esac
  done
  hosts="$(env -u PYTHONPATH -u STREAMLIT_SERVER_ADDRESS uv run --locked --group dashboard \
    python -m dashboard.launch_check -- "${st_args[@]}")" || exit 2
  if [[ -z "$hosts" || "$hosts" == *$'\n'* ]]; then
    echo "dashboard.sh grabar: la revisión previa no devolvió un destino de Cassandra" >&2
    exit 2
  fi
  exec env -u PYTHONPATH -u STREAMLIT_SERVER_ADDRESS CB_CASSANDRA_HOSTS="$hosts" \
    uv run --locked --group dashboard streamlit run "${st_args[@]}"
fi
run streamlit run "${st_args[@]}"
