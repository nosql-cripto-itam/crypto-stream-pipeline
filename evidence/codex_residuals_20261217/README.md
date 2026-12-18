# Residuos de F03 y F05 (re-revisión de Codex sobre `2d15287`, 2026-12-17)

Matriz: `docs/VERIFICATION.md` §11j. Sin grabaciones, sin escrituras en Cassandra, sin cambios de infraestructura.

## F03: el destino validado es el que usa el tablero, y al grabar nada toca otro

- `dashboard/launch_check.py`: si todo está bien imprime en stdout SOLO el destino validado (el resumen pasa a stderr).
- `scripts/dashboard.sh grabar`: captura ese destino y lo pasa a Streamlit como `CB_CASSANDRA_HOSTS` (`exec env … CB_CASSANDRA_HOSTS="$hosts" uv run … streamlit run`).
- `dashboard/data.py`: `load_env()` (lo que antes hacía la importación) carga `.env` sin pisar el entorno y, con `CB_DASHBOARD_RECORDING=1` y destino aprobado, lo escribe en `os.environ`; las cargas posteriores de `.env` (la de `LiveClient`) ya no lo cambian. `recording_destination_block()` dice por qué no se toca Cassandra al grabar.
- `dashboard/live.py`: `probe_nodes` no abre sockets y `LiveClient._connect` no crea el `Cluster` si hay bloqueo. `dashboard/runtime.py`: `_live_snapshot` queda en GRABADO con el motivo, sin sondear.

Pruebas (`tests/dashboard/test_recording_destination_pin.py` y una en `test_launcher_binding.py`) con `network_spy` (`tests/dashboard/conftest.py`): registra cada `socket.create_connection`, `socket.socket.connect`/`connect_ex` y `Cluster.connect` y lo rechaza sin llamar al real. Ningún Cassandra se contactó.

| Prueba | `2d15287` | ahora |
|---|---|---|
| lanzador + `.env` cambiado a 127.0.0.1:9042 después de la revisión | 3 intentos a 9042; Streamlit sin `CB_CASSANDRA_HOSTS` | solo 19041–19043 (rechazados por el espía); Streamlit recibe el destino validado |
| arranque directo, `.env` cambia antes de `LiveClient` | 2 intentos a 9042 | solo 19041–19043 |
| proceso directo con 127.0.0.1:9042 | 2 intentos a 9042 | 0 intentos; la sesión dice por qué |
| app completa (AppTest, modo vivo) con 127.0.0.1:9042 | 1 intento a 9042 | 0 intentos; la corrida de 1 h se ve; «Grabar» deshabilitado con el motivo |
| destino fijado + `.env` hostil (control) | pasa | pasa |

`before_2d15287.txt`: 9 pruebas nuevas o cambiadas (8 nuevas + `test_check_accepts_the_fixed_binding`, por el stdout nuevo). 8 fallan: 4 por el espía (la reproducción), 3 `AttributeError` (prueban directamente `data.recording_destination_block` y `data.RECORDING_FLAG`, no reproducen el defecto) y 1 por el stdout nuevo de `launch_check`. Pasan el control y 16 pruebas del lanzador sin cambios.

## F05

`docs/DEMO_DASHBOARD.md`, «Por frecuencia»: el texto descriptivo de Codex tal cual. Cifras comprobadas en `runs/collect-20261217T170221Z/results/x4_corr_by_freq.csv`: 0.8296 (n = 367), 0.8171 (n = 123), 0.8374 (n = 61); mínimos 0.676, 0.623, 0.677. No hay análisis nuevo.

## Resultados

- `after_relevant.txt`: pruebas relacionadas (destinos, lanzador, franja, control de grabación, vivo, captura vacía): 217 passed (antes de añadir la prueba del nombre de la bandera; con ella, los dos archivos nuevos/cambiados dan 25 passed).
- `after_full_suite.txt`: 998 passed, 2 skipped (pyspark), 7 deselected. Ruff limpio.
- `revisar.txt`: exit 0, «listo» con 3 avisos de traza; la corrida de 1 h y la del 23 nov cargan.
- `demo_launch/`: con el `.env` real, `bash scripts/dashboard.sh grabar --corrida collect-20261217T170221Z --server.fileWatcherType none --server.headless true`. El entorno del proceso de Streamlit tenía `CB_DASHBOARD_RECORDING=1` y `CB_CASSANDRA_HOSTS=127.0.0.1:19041,127.0.0.1:19042,127.0.0.1:19043`; escuchó solo en 127.0.0.1:8501; cabecera CONECTADO · SIN ESTADO RECIENTE DEL COLECTOR, «Grabar» habilitado, 0 peticiones fuera de loopback (`demo_launch_check.py` de la ronda anterior, solo mira). Sin clic; luego se detuvo y no quedó proceso ni grabación nueva.
- `launcher_refuses_9042.txt`: `CB_CASSANDRA_HOSTS=127.0.0.1:9042 bash scripts/dashboard.sh grabar` sale con 2 sin arrancar Streamlit (la revisión solo valida texto, no conecta).
