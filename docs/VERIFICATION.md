# Matriz de verificación

Cada requisito tiene un estado: **passed**, **failed**, **blocked** o **unverified**. Junto al estado van el comando y la evidencia. Se registra solo lo ejecutado.

Entorno: un solo host WSL2 (Ubuntu 24.04, 12 CPU, 15 GiB) con Docker. Por eso los tres nodos comparten hardware y **no** son dominios de falla reales.

| # | Requisito del enunciado | Estado | Comando | Evidencia |
|---|---|---|---|---|
| 1 | Stream real, ≥10 atributos y ≥1 evento/s | **passed** | `uv run cb probe --seconds 600` | `evidence/probe_20261123T163130Z.json` |
| 2 | BD NoSQL distribuida, con replicación y particionamiento | **passed** | `docker compose up -d --wait`; `nodetool status / describecluster / getendpoints` | `evidence/cassandra_distribution.txt` |
| 3 | Procesamiento OLAP | **passed** | `docker compose -f compose.spark.yaml run --rm spark …` | `results/etl_summary.json` |
| 4 | Controles de acceso | **passed** | `uv run cb setup-db`; `uv run python scripts/disposable_cluster.py up && uv run python scripts/disposable_cluster.py test` (desde 2026-12-12, en el clúster desechable de `compose.test.yaml`) | `evidence/cassandra_setup_db.json`, `tests/integration/test_cassandra.py` |
| 5 | Ingesta directa del stream | **passed** | `uv run cb collect --seconds 720` | `evidence/collect_<ts>.json` (captura real) |
| 6 | Consultas operativas | **passed** | `uv run cb latest --bench 200` | `evidence/cassandra_latest_latency.json` |
| 7 | Throughput y resiliencia medidos | **passed** (alcance acotado) | node-down durante la captura; `cb replay` a `crypto_load`; `cb reconcile` | `evidence/cassandra_node_down.txt`, `evidence/cassandra_load_replay.json`, `evidence/reconcile_capture.json` |
| 8 | Limpieza, enriquecimiento y transformación | **passed** | `spark_jobs/etl.py` | `results/etl_summary.json` |
| 9 | ≥5 consultas analíticas complejas | **passed** (ventana de 12 min) | `spark_jobs/analytics.py` | `results/`, `docs/img/` |
| 10 | Trazabilidad de evento crudo a información estratégica | **passed** | `spark_jobs/trace.py` | `docs/TRACE.md` |
| 11 | Extra (no exigido): tablero de demostración (solo lectura por omisión; grabación opt-in desde 2026-12-17, §11h) | **passed** (alcance acotado) | `bash scripts/dashboard.sh [revisar]`; `uv run --locked --group dashboard pytest` | `docs/DASHBOARD.md`, `docs/img/dashboard_v3_*.png` (v2: diseño anterior), `evidence/dashboard_clean_checkout_20261212/`, `evidence/dashboard_latency_20261212/`, `evidence/review_fixes_20261212/`, `evidence/dashboard_redesign_20261215/` |

## Detalle

### 1. Stream (probe de 10 min, 2026-11-23 16:31–16:41 UTC)
- Resultado: 25 260 tickers válidos, 42.1 ev/s y 16 atributos por ticker sin contar `type`.
- Continuidad: 0 huecos de `trade_id`, 1 conexión.
- Alcance: el probe mide la entrega a este cliente, no la ausencia de pérdida aguas arriba.

### 2. Distribución
- Nodos: 3, todos UN en `dc1`. Cassandra 5.0.9, Murmur3Partitioner, 16 vnodes por nodo.
- Replicación: `crypto`, `crypto_load` y `system_auth` usan NTS `dc1:3`.
- `getendpoints`: cada partición `(product_id, bucket_start)` tiene 3 réplicas. El orden de réplicas, y con él la primaria, cambia por producto; eso muestra el reparto por token.
- Con RF=3 sobre 3 nodos, cada nodo guarda todo, así que "Owns 100 %" es lo esperado. El sharding se ve en la propiedad primaria de los rangos de token, no en el volumen almacenado.
- **Problema encontrado y corregido:** en el primer arranque, el healthcheck basado solo en `statusbinary` dio "sano" antes de que terminara el bootstrap. El nodo 3 arrancó en paralelo con el 2 y el anillo se partió.
  - Corrección: el healthcheck ahora exige que el nodo esté en estado `UN` en el anillo.
  - Se recreó el clúster sobre volúmenes nuevos (`cb-data-*`). No se borró ningún volumen.

### 4. Seguridad
- Autenticación y autorización: `PasswordAuthenticator` y `CassandraAuthorizer`.
- Rol por defecto: `cassandra` se eliminó. El login con `cassandra/cassandra` es rechazado (prueba de integración).
- Pruebas negativas, todas pasan:
  - `cb_analytics` no puede hacer INSERT ni DROP.
  - `cb_monitor` no puede leer los ticks.
  - `cb_ingest` no puede leer los ticks.
  - Un usuario con contraseña incorrecta es rechazado.
- Resultado: `uv run pytest -m integration` → 5 passed (2026-11-23, contra el clúster académico; 2026-12-12, contra el clúster desechable `cb-test-cassandra`, después de `cb setup-db` en él). Desde §11c se corre solo con `uv run python scripts/disposable_cluster.py test`: 5 passed sobre el código final.
- Limitación: no hay TLS de cliente. Los puertos solo escuchan en 127.0.0.1.

### 5–7. Ingesta, resiliencia y throughput
- **Captura real** (`evidence/collect_20261123T184518Z.json`):
  - Ventana: 2026-11-23 18:45:18Z–18:57:18Z (720 s), 1 conexión, 0 reconexiones.
  - Diario: 19 862 líneas; 16 266 tickers válidos (22.6 ev/s).
  - Continuidad: 0 huecos y 0 duplicados de `trade_id` en los 5 productos.
  - Latencia de escritura en vivo a LOCAL_QUORUM: p50 7.1 ms, p99 55.4 ms. Profundidad máxima de la cola: 346 (límite 10 000).
- **Un nodo caído** (`evidence/cassandra_node_down.txt`):
  - `docker stop cb-cassandra-3` durante ~70 s.
  - La ingesta siguió a LOCAL_QUORUM: de 1 305 a 3 010 escritos, con 0 reintentos y 0 pendientes.
  - Después: `nodetool repair --full crypto` OK.
- **Dos nodos caídos** (`evidence/cassandra_two_nodes_down.txt`), ~40 s:
  - Sin quórum, las escrituras fallaron tras reintentos; incluso la autorización del rol falló por quórum.
  - El lector no se bloqueó: siguió recibiendo y escribiendo al diario. Quedaron 960 tickers pendientes.
  - Reconcile antes del replay: 16 266 en el diario contra 15 306 en Cassandra; faltaban 960, justo los pendientes (`evidence/reconcile_capture_before_replay.json`).
  - Tras `cb replay`: 16 266 = 16 266, con 0 faltantes, también por producto (`evidence/reconcile_capture.json`).
- **Idempotencia:** dos replays completos dejan 16 266 filas bajo el `ingest_run_id` de la captura (`evidence/capture_row_counts.json`).
- **Throughput** (`evidence/cassandra_load_replay.json`):
  - Replay del diario del probe (25 260 tickers) a `crypto_load`.
  - Resultado: 1 096.6 escrituras/s a LOCAL_QUORUM, desde un solo cliente Python con concurrencia 128. p50 91 ms, p99 273 ms, 0 fallos.
  - Es prueba de carga con datos reales del probe, no con la captura. Comparación con datos distintos: el replay de la captura, con concurrencia 64, dio 1 051/s y p50 49 ms (`evidence/replay_capture.json`); este, con 128, dio 1 097/s y p50 91 ms. Duplicar la concurrencia casi no subió el throughput y duplicó la latencia, lo que indica saturación. No se aisló si fue del cliente o del host compartido.
- **Consulta operativa** (`evidence/cassandra_latest_latency.json`): precio más reciente con a lo sumo 2 lecturas puntuales, n = 1000 por nivel.
  - LOCAL_ONE: p50 5.5 ms, p99 21.3 ms.
  - LOCAL_QUORUM: p50 7.1 ms, p99 19.9 ms.
- **Alcance de "sin pérdida":** solo entre el diario y Cassandra, para esta captura, verificado con reconcile. No cubre:
  - lo que Coinbase no entregó (se midieron 0 huecos de `trade_id`, pero el canal `ticker` puede agrupar operaciones);
  - la cola no sincronizada del diario ante `kill -9` (~1 s, no probado aquí).

### Pruebas automatizadas
- `uv run ruff check . && uv run ruff format --check .`: limpio (2026-12-12; `evidence/` se excluye para conservar los scripts tal como se ejecutaron).
- `uv run --locked --group dashboard pytest`: 489 passed, 1 skipped (`pyspark` solo existe en el contenedor), 7 deselected (2026-12-15, con el rediseño de §11g; 466 en §11f). `pytest.ini_options` excluye por omisión `integration`, `live_readonly`, `spark` y `docker_daemon`. No necesita daemon Docker: con `DOCKER_HOST` hacia un socket inexistente, mismo resultado (§11e; en §11d, sobre `ec9d9fa`, también 418 + 2 saltadas sin `docker` en `PATH`, R09). Una sesión que mezcla pruebas con conexión real (`integration`, `live_readonly`) con simuladas se aborta (R08).
- `uv run python scripts/disposable_cluster.py up && uv run python scripts/disposable_cluster.py test`: 5 passed contra el clúster desechable (`evidence/review_fixes_20261212/integration_out.txt`). El envoltorio fija el proyecto Compose (`coinbase-pipeline-test`), ignora `COMPOSE_*` heredadas y `.env`, y verifica la configuración resuelta y el daemon antes de mutar (F01). Antes de escribir, `tests/integration/conftest.py` espera la identidad con reintento acotado y exige `cb-test-cluster`; si no, la sesión termina con código 3 (F02). Desde §11d (R01, R02): el envoltorio solo habla con el daemon local `unix:///var/run/docker.sock` (`--host` fijo en cada llamada; `DOCKER_HOST`/`DOCKER_CONTEXT`/TLS heredados distintos se rechazan antes de llamar a Docker), comprueba que el contenedor verificado publique solo 127.0.0.1:19141 y que el puerto responda, y declara éxito solo con pruebas ejecutadas y ninguna saltada (JUnit): «integración OK: 5 ejecutadas, 5 pasaron, 0 saltadas» (`evidence/review_closure_20261212/infra_out.txt`). Desde §11e (C01): `test` no acepta argumentos y el éxito exige exactamente las cinco identidades esperadas en el JUnit («… son exactamente las 5 esperadas», `evidence/final_corrections_20261213/04_test.txt`). Desde §11f: además, el informe tiene que tener la forma que escribe esa invocación de pytest y totales coherentes con los casos (`evidence/residual_corrections_20261213/07_test.txt`).
- `uv run --group dashboard pytest -m live_readonly`: 1 passed contra el clúster académico, solo lectura (`.env`).
- Historial: el 2026-11-23 eran 153 passed y 5 de integración contra el clúster académico; al cerrar §11b, 266 passed.

### Spark (3, 8, 9, 10)
- **Fuente:** Cassandra, vía Spark Cassandra Connector 3.5.1 (assembly verificado por SHA-1 de Maven y SHA-256 fijado), en `apache/spark:3.5.8-scala2.12-java17-python3-ubuntu`. Lectura a LOCAL_QUORUM como `cb_analytics`.
  - Se filtra a `ingest_run_id = collect-20261123T184518Z`; quedan fuera la fila de prueba `ZZTEST-USD` y la corrida de humo de 237 filas.
  - El respaldo NDJSON (`cb export`) existe pero **no se usó** ni se probó contra Spark.
- **ETL** (`results/etl_summary.json`):
  - Bronze 16 266 y silver 16 266, igual que los tickers únicos del diario.
  - Cuarentena 0 y duplicados removidos 0, porque la clave primaria ya es idempotente.
  - Banderas de calidad: 0 cotizaciones cruzadas, 0 precios fuera del rango de 24 h, 0 valores no positivos.
  - Enriquecimiento: precio medio, spread relativo en bps y `reference/assets.csv` (categoría, consenso y fuente).
  - Gold: 366 barras de 10 s; 29 vacías quedan en null, sin relleno.
  - La deduplicación y las banderas también se prueban con datos sintéticos inyectados: `tests/spark/test_etl.py` se ejecuta dentro del contenedor e imprime `OK test_silver_dedup_and_flags`.
- **5 análisis** (`results/analytics_summary.md`, `results/q*.csv`, `docs/img/q*.png`):
  1. **Volatilidad realizada:** desviación estándar de los retornos logarítmicos de 10 s. BTC 2.31 bps, ETH 3.01, XRP 3.62, SOL 3.91 (n=72), DOGE 4.88 (n=29).
  2. **Correlación por pares** sobre barras alineadas, sin forward-fill: BTC–ETH 0.83 y el resto entre 0.68 y 0.74 (n=72). Los pares con DOGE dan 0.47–0.60 con n=29.
  3. **Movimientos abruptos** (z contra hasta 30 retornos previos, mínimo 20; umbral |z|>3): **ninguno** entre los 217 retornos evaluados de 317 (los otros 100 no tenían 20 previos y no se evaluaron). El máximo fue |z|=2.58 (XRP).
  4. **Spread relativo (bps), mediana:** BTC 0.0033 (la mitad de las cotizaciones con spread de un tick), ETH 0.69, XRP 1.05, SOL 1.37, DOGE 3.50. Correlación entre spread y volatilidad de 0.984 entre los 5 activos: descriptiva, con n=5.
  5. **Cruces SMA 6/18:** BTC 7, ETH 5, SOL 3, DOGE 3, XRP 2.
- **Traza** (`docs/TRACE.md`): BTC-USD `trade_id` 1144508450.
  - Recorrido: línea del diario → fila de Cassandra (el `raw` del diario y el `raw_json` almacenado son idénticos carácter por carácter) → silver → barra de 10 s → aporte a Q1 y Q5.
  - El heartbeat confirma el `last_trade_id`.
- **Límites:**
  - 12 minutos de un solo día. Las cifras anualizadas son ilustrativas.
  - El canal `ticker` puede agrupar operaciones, así que el máximo y el mínimo de cada barra son muestreados.
  - Las correlaciones con n=72 tienen error amplio, y hay efecto Epps a 10 s.

### 11. Tablero de demostración (2026-11-23/24, extra)
- **Qué es:** Streamlit + Plotly, solo lectura, en `127.0.0.1:8501`. Usa `cb_monitor` y `cb_analytics`, nunca `cb_admin`. Detalle en `docs/DASHBOARD.md`.
- **Pruebas automatizadas (2026-11-24):** `uv run --group dashboard pytest -m "not integration and not spark"` → 197 passed (153 previas + 44 del tablero). `-m integration` → 6 passed (5 previas + modo conectado contra el clúster real; desde 2026-12-12 esa prueba es `-m live_readonly`). Cifras actuales en «Pruebas automatizadas». En el entorno base exacto, sin Streamlit, las 153 previas pasan y las del tablero se omiten.
- **Fidelidad comprobada por pruebas:**
  - Q1–Q5 se leen tal cual de los CSV.
  - Las bandas de régimen reproducen `sma_crossovers` de `q5_crossovers.csv` en los 5 activos.
  - Las 29 barras vacías coinciden con `gold_empty_bars`.
  - Los pasos de los experimentos dan 1 305 → 3 010 escritos con 0 pendientes, y 675 → 960 pendientes.
  - Reconcile: 960 → 0.
  - El motor de trazas reproduce `docs/TRACE.md`: misma barra, `log_return`, 6.19 % de la varianza, SMA, `raw` idéntico al diario y 47.5 ms.
- **Modos probados en navegador real** (Chromium headless con Playwright, capturas revisadas):
  - grabado forzado;
  - Cassandra inalcanzable (AppTest);
  - conectado con el colector detenido;
  - **EN VIVO** con una corrida real de `cb collect --seconds 100` (`collect-20261124T000432Z`, 1 944 tickers, 0 pendientes; diario y reporte en `data/demo-dashboard/`, no versionados). La cabecera pasó de EN VIVO a «CONECTADO · COLECTOR DETENIDO» al terminar la corrida (etiqueta de entonces; desde §11c dice «CONECTADO · SIN ESTADO RECIENTE DEL COLECTOR»).
- **Acceso desde Windows:** `powershell.exe Invoke-WebRequest http://localhost:8501/_stcore/health` → `ok`, 200 (comprobación manual del 2026-11-23/24; la salida no se versionó).
- **Revisión independiente:** 3 lentes con verificación adversarial (los conteos de hallazgos de esa revisión no tienen salida versionada). Los principales corregidos:
  - la gráfica viva se truncaba por `LIMIT`;
  - la etiqueta del modo no nombraba la señal que fallaba;
  - las bandas Q5 omitían regímenes de una barra;
  - el conteo de barras vacías era incorrecto.
- **Problema de infraestructura observado** (`LESSONS.md` L14): `cb-cassandra-3`, reiniciado a las 23:12 UTC, aceptaba TCP pero colgaba de forma intermitente el saludo CQL (4/4 fallos y luego 8/8 éxitos). No se tocó el clúster. El tablero lo rodea con ejecución especulativa y lo muestra como «TCP sí, CQL no».
- **Límites:** la salud por nodo es un sondeo TCP más la vista del driver, no `nodetool`. No se probó con un navegador de Windows real más allá del chequeo HTTP.

### 11b. Confiabilidad de la demo (2026-12-12, rama `feat/demo-reliability-sprint`)
Cada punto lista comando y evidencia. Las capturas de pantalla no son evidencia de conteos; las cifras salen de los archivos citados.

| Requisito | Estado | Comando | Evidencia |
|---|---|---|---|
| Una lectura reutilizada o degradada no se rotula EN VIVO | **passed** | `pytest tests/dashboard/test_live.py` | pruebas de `snapshot_mode` (lectura actual fallida → `CONECTADO · LECTURA ACTUAL FALLÓ`) |
| La página no espera a nodos que aceptan TCP y no responden CQL | **passed** | `evidence/dashboard_latency_20261212/latency_silent.py` | 12.01 s por refresco antes; 1.00 s el primero y ≤0.01 s después |
| Modo grabado listo en ≤5 s desde un proceso nuevo | **failed** (estricto: 1 de 9 corridas de la ronda §11c pasó de 5 s) | `evidence/dashboard_clean_checkout_20261212/coldstart.py` | al cerrar §11b: 3.85–4.03 s en 3 corridas. En §11c: 4.15 / **5.11** / 4.00 s en `707a54c` y 3.39–4.51 s en 6 corridas del código final (`evidence/review_fixes_20261212/clean_checkout_out.txt`). Reloj monotónico de WSL2, ~10 % corto |
| El veredicto de quórum sale solo de una lectura real | **passed** | `pytest tests/dashboard` | `dashboard/live.py` (`QuorumRead`, `LiveSnapshot.quorum`); nunca «sin quórum» por señales del cliente |
| Recursos acotados tras aperturas fallidas repetidas | **passed** | `pytest tests/dashboard/test_live.py` | hilos y descriptores medidos antes y después |
| Cada frase con cifras se deriva de su fuente | **passed** | `pytest tests/dashboard/test_claims.py` | `dashboard/claims.py`; `evidence/` y `results/` sin cambios (`git diff --diff-filter=MDR 34d7fd6..HEAD -- evidence results` vacío) |
| Modo grabado en un clon limpio, sin red, sin `.env` ni `data/` | **passed** | clon + `uv sync --locked --group dashboard`; servidor con gancho de auditoría | `evidence/dashboard_clean_checkout_20261212/` (0 aperturas del directorio original, 0 peticiones fuera de 127.0.0.1, 252 pruebas en el clon) |
| Evidencia faltante, corrupta o vacía degrada solo su panel | **passed** | `pytest tests/dashboard/test_preflight.py tests/dashboard/test_dashboard.py` | revisión previa falla y nombra la fuente; `test_broken_evidence_never_kills_a_page`: las 4 vistas con reporte de captura y registros de falla vacíos, inválidos o de forma equivocada (esta prueba encontró y corrigió una caída de la vista Mercado) |
| Las pruebas que escriben no tocan el clúster académico | **passed** | `uv run python scripts/disposable_cluster.py up` / `test` (hasta §11c: `docker compose -f compose.test.yaml …`, sin proyecto fijo: ver F01) | barrera `cb-test-cluster` (`tests/unit/test_integration_guard.py`, `tests/unit/test_disposable_cluster.py`) |
| Diagnóstico acotado del fallo de autenticación (L14) | **unverified** (causa) | lecturas y conexiones de solo lectura | `evidence/diag_20261212/README.md`: hechos confirmados e hipótesis sin confirmar; sin reinicios |
| Lanzador grabado primero y revisión previa | **passed** | `bash scripts/dashboard.sh revisar [--vivo]` | `tests/dashboard/test_preflight.py`; prueba manual con el clúster académico: `CONECTADO · COLECTOR DETENIDO` (etiqueta de entonces), 3 nodos con CQL |
| Rediseño para proyector, sin fuentes remotas | **passed** (revisión visual) | Playwright 1.60, 1920×1080 | `docs/img/dashboard_v2_*.png` (modo grabado); capturas antes/después fuera del repositorio |

Límites: un solo equipo (WSL2) y un solo navegador (Chromium headless); el modo EN VIVO del diseño nuevo se vio solo contra el clúster desechable con un colector escribiendo (capturas no versionadas); `COLECTOR DETENIDO` era una inferencia por edad del estado (por eso §11c lo cambió a «sin estado reciente»).

### 11c. Correcciones previas a la fusión (revisión de Codex, F01–F14; 2026-12-12)
La revisión dio CHANGES REQUIRED y se aceptaron los 14 hallazgos. Commits:
- primera ronda: `1bb96bf` (A), `626c445` (D), `88010c3` (B y C, que comparten `dashboard/live.py`) y `707a54c` (regresión hallada en la verificación);
- después de una revisión independiente de solo lectura sobre `90e6c37` (5 revisores, sin Docker): `2209197` (A), `b744c99` (B y C) y `7dbfbfe` (D), que no tuvieron otra revisión;
- evidencia y documentación en commits aparte (`036785a`, `bdea07c` y los posteriores).

Detalle por hallazgo (falla, causa, arreglo, prueba, verificación y límite) en `docs/review/demo_reliability_brief.md`; evidencia en `evidence/review_fixes_20261212/README.md`.

| # | Requisito | Estado | Comando | Evidencia |
|---|---|---|---|---|
| F01 | El flujo de integración no puede apuntar al proyecto académico | **passed** | `pytest tests/unit/test_disposable_cluster.py` (incluye `docker compose config` real con entorno hostil y `main()` con dobles) | proyecto, archivo, directorio, `.env` y huérfanos fijados; configuración y daemon verificados antes de mutar; `test` rechaza `-m`, `--noconftest`, `-p`, rutas fuera de `tests/integration` (exit 2), corre sin `PYTEST_*` y exige el contenedor sano (exit 3 si no). `integration_out.txt`. Sin intentos destructivos contra el proyecto académico |
| F02 | Arranque en frío sin carrera con la autenticación | **passed** | `evidence/review_fixes_20261212/identity_wait.py`; envoltorio `up` + `test` en frío | 33 reintentos (servidor no disponible → autenticación sin inicializar) y luego identidad confirmada; una identidad inesperada aborta sin reintento (`test_integration_guard.py`) |
| F03 | Una conexión que termina después de `close()` no se publica | **passed** | `pytest tests/dashboard/test_live.py`; `lifecycle_old_vs_new.py` | anterior: publicada y viva; ahora: cerrada y no publicada; `close()` no informa «cerrado» mientras ese shutdown sigue |
| F04 | Retirar una sesión no espera al shutdown del driver | **passed** | ídem; `stress_disposable.py` | anterior: 350 ms bloqueado; ahora 0 ms, cierre en el executor (máx. una tarea por rol); `on_release` probado |
| F05 | `recent_ticks` respeta un plazo total | **passed** | ídem | anterior: 3.63 s con páginas lentas; ahora 2.00 s y solo cae la gráfica |
| F06 | EN VIVO exige un tick de la corrida con estado reciente | **passed** | `pytest tests/dashboard`; Chromium sobre el clúster desechable | `browser_live_provenance_final_out.txt`: ETH «corrida sin estado reciente (seed-B)» y SOL «sin corrida registrada», ALMACENADO |
| F07 | Cabecera y paneles: una observación por ciclo | **passed** (muestreo) | `test_observation_is_reused_within_a_cycle…`; Chromium `sample` | código final: 16 de 16 y 42 de 42 muestras comparables con `data-cycle` igual (31 en GRABADO, sin panel vivo, no cuentan) |
| F08 | Un sondeo TCP no se rotula EN VIVO | **passed** | `test_infrastructure_probe_without_cql_is_never_labeled_live`, `test_live_footers_never_say_en_vivo_when_the_header_does_not`; Chromium con nodos mudos | `browser_silent_nodes_out.txt`: SONDEO ACTUAL · TCP DISPONIBLE en 3 de 3 · CQL SIN VERIFICAR, sin EN VIVO en la sección |
| F09 | Una lectura LOCAL_QUORUM sobrevive a una falla de metadatos posterior | **passed** | `test_quorum_read_survives_a_later_metadata_failure`, `test_unavailable_on_the_replicated_read_is_a_negative_quorum_verdict` | `Unavailable`, también envuelto en `NoHostAvailable` como lo entrega el driver, es un veredicto negativo y no retira la sesión |
| F10 | La reconciliación no depende de los registros de falla | **passed** | `test_reconciliation_survives_a_missing_or_invalid_fault_log`; clon limpio | 960 → 0 visible sin `cassandra_two_nodes_down.txt` |
| F11 | La revisión previa valida contratos y su veredicto coincide con el código de salida | **passed** | `pytest tests/dashboard/test_preflight.py`; clon limpio | columnas y activos que leen las vistas; Q3 cruzado con Q1; movimientos vacíos solo sin evaluados; FALLA (falta / inválida / no se pudo leer) → exit 1 |
| F12 | El explorador de trazas no depende de `TRACE.md` | **passed** | `test_trace_explorer_works_without_the_verified_trace` | sugiere un evento de Q3 o no preselecciona |
| F13 | El texto de Q3 queda acotado a la muestra evaluada | **passed** | `pytest tests/dashboard/test_claims.py`; Chromium en el clon limpio | 317 retornos, 217 evaluados (ventana de hasta 30, mínimo 20), 100 sin evaluar, 0 sobre el umbral, derivados de `results/`; también en la pestaña, el README y §Spark de este archivo |
| F14 | La prueba de sondeo en paralelo demuestra la superposición | **passed** | `test_probe_runs_in_parallel` | barrera de 3 hilos; pico 3 |

Verificación adicional, sobre el código final:
- clon limpio sin red: 4 vistas en GRABADO con 0 paneles «no disponible»; 351 pruebas pasan en el clon;
- integración: 5 passed; `live_readonly`: 1 passed;
- la re-medición de latencia con nodos mudos da las mismas cifras que §11b;
- estrés con el driver real: 3 × 200 refrescos, 600 de 600 correctos, hilos 10 → 2 (en una corrida previa con el clúster recién creado, 1 de 200 con `OperationTimedOut` del servidor);
- las pruebas nuevas contra el código anterior fallan: contra `b747007`, 43 failed y 2 errores de colección; las 28 añadidas después, contra `90e6c37`, 25 fallan y 3 son casos de control. La parte que es solo de interfaz va separada (`old_code_tests_out.txt`, `new_tests_vs_90e6c37_out.txt`, `lifecycle_old_vs_new_out.txt`).

Los contenedores académicos tienen el mismo Id y `StartedAt` antes y después (`academic_containers.txt`): no se reiniciaron ni se recrearon.

Límites de §11c:
- Un solo equipo WSL2, cuyo reloj monotónico avanza ~10 % más lento que el de pared (`wsl_clock_out.txt`); las duraciones son relativas a ese reloj.
- Los datos vivos del navegador vienen de un clúster desechable de un nodo con filas sintéticas: no prueban la disponibilidad del clúster académico.
- El muestreo de F07 no demuestra que una lectura cruzada sea imposible.
- La causa de L14 sigue sin confirmar y no se reparó.

### 11d. Cierre de la re-revisión (Codex sobre `012b075`, R01–R10; 2026-12-12)
CHANGES REQUIRED; se aceptaron los diez. Commits: `538f795`, `878aa7e`, `3a6b99c`, `ea29ba9`; después de una revisión de solo lectura propia sobre `ea29ba9` (10 de 11 hallazgos confirmados; no es una aprobación independiente): `bc0a421`, `b11689a`, `bcc328f`, `ec9d9fa`. **Código final `ec9d9fa`**; la segunda tanda no tuvo otra revisión. Detalle en `docs/review/demo_reliability_brief.md` §«Cierre R01–R10»; evidencia en `evidence/review_closure_20261212/README.md`.

| # | Requisito | Estado | Comando | Evidencia |
|---|---|---|---|---|
| R01 | El envoltorio no puede redirigirse a otro daemon Docker | **passed** (simulado + real local) | `pytest tests/unit/test_disposable_cluster.py`; `DOCKER_HOST=tcp://192.0.2.10:2376 … up` | `wrapper_old_vs_new_out.txt`; `infra_out.txt`: exit 1 antes de llamar a Docker con `DOCKER_HOST`, `DOCKER_CONTEXT` o `DOCKER_TLS_VERIFY` heredados. Sin contactar un daemon remoto real. |
| R02 | Éxito de integración solo con pruebas ejecutadas | **passed** | `disposable_cluster.py test` | Sin contenedor o puerto mudo → 3; 0 ejecutadas o alguna saltada → 4; real: 5 ejecutadas, exit 0 |
| R03 | Plazo de identidad absoluto | **passed** | `pytest tests/unit/test_integration_guard.py` (reloj falso y `Cluster` doble) | identidad a los 14 s con plazo de 10 s: aceptada antes, rechazada ahora. `connect()`/`shutdown()` del driver pueden pasarse (declarado). |
| R04 | Una apertura encolada no conecta tras `close()` | **passed** | `test_open_queued_before_close_never_connects_after_it` (ejecutor controlado) | falla contra `012b075` |
| R05 | Cierre del driver retenido: degradación acotada y honesta | **passed** (dobles) | `test_held_driver_shutdown…`, `test_stalled_driver_shutdown…`, `test_stalled_opening_cleanup…` | Pasados 15 s el rol se informa deshabilitado con instrucción de reinicio (medida: `streamlit_stall/`); se recupera solo si el driver termina; a lo sumo un hilo por rol. Un `shutdown()` real colgado no se pudo provocar. |
| R06 | Conversión y orden de la gráfica dentro del plazo | **passed** | `test_slow_chart_transformation…`, `test_two_sessions_asking_for_charts_at_once…`; estrés 2 × 200 | 400 de 400 ciclos; `recent_ticks` p95 0.015 s |
| R07 | La revisión previa valida los metadatos anidados que leen las vistas | **passed** | `pytest tests/dashboard/test_preflight.py` | 8 daños distintos → exit 1; la evidencia versionada pasa; Q3 vacío sigue válido |
| R08 | Pruebas simuladas sin conexiones reales | **passed** | `pytest tests/unit/test_connection_guard.py` | bloqueo en el acto + fallo al terminar; intentos entre pruebas fallan la sesión; sesión mezclada → exit 4 |
| R09 | La suite por omisión no necesita daemon Docker | **passed** | `r09_no_daemon_out.txt` | 420 passed sin daemon; `-m docker_daemon` aparte |
| R10 | `test` solo recoge `tests/integration` | **passed** | `disposable_cluster.py test tests/integration/../dashboard` → exit 2 | rutas, nodos y `--lf` rechazados (desde §11e, C01: cualquier argumento) |

Verificación adicional, sobre el código final: Chromium con `dashboard.sh vivo` contra el clúster desechable (EN VIVO, 11 de 11 muestras cabecera = panel, 0 paneles «no disponible» en Mercado y Analítica); `live_readonly` 1 passed; contenedores académicos con el mismo Id y `StartedAt`.

Comandos históricos que mezclan pruebas reales y simuladas (p. ej. `pytest -m "not integration"`, que incluye `live_readonly`) se abortan ahora con exit 4, a propósito (R08).

Incidente sin escritura: una versión intermedia de la prueba de la barrera, corrida contra `012b075`, intentó un inicio de sesión rechazado en el clúster académico (127.0.0.1:19041). Detalle en el README de la evidencia.

### 11e. Tres correcciones finales (verificación de cierre de Codex sobre `d419e0d`, C01–C03; 2026-12-13)

Codex verificó el cierre R01–R10: modo grabado verificado de forma independiente; quedaron tres defectos. Código final `ec2102f` (`dcbab36` C01, `d3aa6c2` C02, `ec2102f` C03). Evidencia: `evidence/final_corrections_20261213/README.md`. Las pruebas nuevas se corrieron también contra el código anterior (`ec9d9fa`), en una copia y solo con dobles (`regressions_vs_old.sh`): fallan ahí y pasan ahora.

| # | Requisito | Estado | Comando | Evidencia |
|---|---|---|---|---|
| C01 | `test` es la suite de integración completa: sin argumentos y con las cinco identidades exactas | **passed** | `pytest tests/unit/test_disposable_cluster.py`; `disposable_cluster.py test -k roundtrip` → exit 2; `up`/`test`/`down` | Antes: JUnit con 1 prueba, con otras 5 identidades o con duplicadas → exit 0; ahora → 4. Real: «5 ejecutadas, 5 pasaron, 0 saltadas, 0 fallaron, 0 con error; son exactamente las 5 esperadas», exit 0 |
| C02 | La barrera de conexiones dura todo el proceso de pytest | **passed** (driver doble) | `pytest tests/unit/test_connection_guard.py` (subproceso con paquete `cassandra` doble y ganchos `pytest_sessionfinish`/`pytest_unconfigure`) | Antes: el doble recibió los intentos tardíos (en `pytest_sessionfinish` y al salir el intérprete). Ahora: ambos bloqueados, el doble no recibió nada y la sesión termina con 1. `integration` conserva su ventana (fixture de sesión + prueba) y la integración real pasó; `live_readonly` 1 passed |
| C03 | Un pedido de gráfica vencido no envía trabajo | **passed** (reloj falso) | `pytest tests/dashboard/test_live.py -k "expired_waiting or after_its_deadline"` | Repro de Codex: antes, trabajo nuevo encolado y 2 consultas CQL; ahora, ninguno y 0 |

Además, sobre `ec2102f`: ruff limpio; suite por omisión 437 passed, 1 skipped, 7 deselected; AppTest del modo grabado y revisión previa 103 passed; `dashboard.sh revisar` exit 0; `-m docker_daemon` 1 passed; contenedores académicos con el mismo Id y `StartedAt`. No se repitieron el benchmark de latencia, la auditoría con navegador ni el diagnóstico de Cassandra (ninguna corrección los invalida).

Límites: después de `pytest_sessionfinish` un intento sigue bloqueado pero solo se avisa por stderr (pytest ya no puede cambiar el código de salida); la política sigue siendo la de la ventana en curso. Una prueba de integración nueva o renombrada hace fallar `test` hasta actualizar `EXPECTED_TESTS`. `evidence/review_closure_20261212/wrapper_old_vs_new.py` ya no corre contra el código actual (usa `check_test_args`, eliminado en C01). Sin revisión independiente todavía.

### 11f. Residuos de C01–C03 (revisión de Codex sobre `f12cde7`; 2026-12-13)

Codex revisó `f12cde7` y reprodujo tres defectos acotados. Los corrigen dos commits sobre `f12cde7`: `412dafc` y el siguiente, que además exige los atributos exactos de cada nivel del JUnit (ni totales en la raíz ni atributos ajenos) y compara los totales como texto. Evidencia: `evidence/residual_corrections_20261213/README.md`. Las pruebas nuevas se corrieron también contra `f12cde7`, en una copia y solo con dobles (`regressions_vs_old.sh`): fallan ahí y pasan ahora.

| # | Requisito | Estado | Comando | Evidencia |
|---|---|---|---|---|
| C01 | El veredicto de `test` exige la forma del informe de pytest y totales coherentes | **passed** | `pytest tests/unit/test_disposable_cluster.py -k "contradictory or unexpected_report or malformed or supported_pytest"`; `up`/`test`/`down` | Antes: otra raíz, dos testsuites, casos anidados, atributos ajenos (también totales en la raíz) o totales contradictorios (`failures`, `errors`, `skipped`, `tests`) con cinco casos aprobados → exit 0; ahora → 4 «informe JUnit no válido». Un informe escrito por este pytest con la misma invocación se acepta; la corrida real dio «… son exactamente las 5 esperadas», exit 0 |
| C02 | Un `connect` detenido resolviendo destinos no usa una autorización vencida | **passed** (driver doble) | `pytest tests/unit/test_connection_guard.py -k resumed_after_its_window` | Antes: liberado después de cerrarse la ventana, el doble recibió el intento (`PERMITIDA`). Ahora: bloqueado, el doble no lo recibió, se informa en `pytest_sessionfinish` (código 1). Control en la misma corrida: liberado con la ventana abierta, llega |
| C03 | Un pedido que vence mientras se mira la gráfica anterior no encola trabajo | **passed** (reloj falso) | `pytest tests/dashboard/test_live.py -k inspecting_the_previous` | Antes: trabajo nuevo encolado (el control del trabajador lo detenía: 0 CQL). Ahora: ningún trabajo, 0 CQL y la gráfica degrada sola («Ticks recientes» no disponible) |

Además: ruff limpio; suite por omisión 466 passed, 1 skipped, 7 deselected; la integración real se corrió con cada versión del validador (`03_test.txt`, `07_test.txt`); contenedores académicos con el mismo Id y `StartedAt`. No se repitieron el benchmark, la auditoría visual, el diagnóstico de Cassandra, el estudio de checkout limpio ni el modo grabado (ninguna corrección toca esos caminos).

Límites: la autorización se decide al despachar; una conexión que el driver ya está abriendo no se revoca si la ventana se cierra después. El validador de JUnit acepta solo la forma de pytest 9 sin `junit_logging` ni `record_property`: si cambia la versión de pytest o su configuración, `test` falla cerrado hasta ajustar `junit_report`. `evidence/final_corrections_20261213/regressions_vs_old.sh` ya no corre completo con las pruebas actuales (su parte C01 falla al recoger: el armador de informes usa `dc.JUNIT_OUTCOMES`, que `ec9d9fa` no tiene) (no se tocó). Sin revisión independiente todavía.

### 11g. Rediseño de presentación del tablero (2026-12-15, rama `feat/dashboard-presentation-design`)

Desde `06cdc17`. Cambia diseño, jerarquía y redacción: cada página responde una pregunta, con lo principal en una pantalla de 1920×1080 y lo técnico en expansores. No toca el colector, Cassandra, Spark, `results/`, la evidencia previa, `docs/GUION.md` ni el .pptx (`git diff 06cdc17..HEAD` vacío en esas rutas y en `src/`, `spark_jobs/`, `scripts/`). Evidencia: `evidence/dashboard_redesign_20261215/README.md`.

| # | Requisito | Estado | Comando | Evidencia |
|---|---|---|---|---|
| G1 | Lo principal de cada página cabe en 1920×1080 en modo grabado | **passed** (grabado forzado) | `shots.py after` | Borde del bloque principal: 972 / 987 / 1025 / 722 px; alto total antes → después: 1423 → 1080, 2758 → 1263, 1080 → 1127, 1233 → 1238 px |
| G2 | El modo grabado funciona sin red desde un clon limpio | **passed** | `offline_browse.py` con gancho de auditoría | `offline_out.txt`: 0 peticiones fuera de loopback, 0 aperturas bajo el directorio original, solo `bind 127.0.0.1`, fuentes Source Serif / Sans / Code Pro |
| G3 | Contrato del sprint de confiabilidad intacto | **passed** | `uv run --locked --group dashboard pytest` | 489 passed, 1 skipped, 7 deselected; ningún archivo de prueba previo cambió (`git diff 06cdc17 -- tests/` solo agrega `test_visuals.py`) |
| G4 | Las frases nuevas con cifras salen de `claims.py`/`data.py` con prueba, y la revisión previa las ejercita | **passed** (alcance acotado) | `tests/dashboard/test_visuals.py`; `bash scripts/dashboard.sh revisar` | «el modo grabado está listo». Respuestas, escenarios, capas, recorrido, alcance de Q3, participación por activo e integridad salen de `claims.py`. Siguen compuestas en las vistas, de las mismas fuentes y sin prueba propia: las etiquetas finales de la gráfica de Mercado (bps), la etiqueta de ev/s, las cifras de Gold y Métricas en `trace.py` y los subtítulos de los hallazgos de Spark |
| G5 | Revisión adversaria de cifras, contrato y capturas | **passed** (alcance acotado) | 3 revisores + 3 verificadores, solo lectura | README §«Revisión adversaria»: 17 confirmadas, de las que 15 se corrigieron, 1 en parte (V13: separadores de miles distintos en precios y conteos) y 1 no se aplicó (V08: cadena fijada por una prueba). El resto, refutadas o decisiones de diseño |
| G6 | Arranque en frío ≤5 s | **failed** (lectura estricta; igual que antes) | `coldstart.py`, corridas intercaladas con `06cdc17` | `coldstart_out.txt`: `06cdc17` 3.86–5.03 s, rediseño 3.92–5.42 s, medianas ≈4.8 / ≈4.9 s; sin costo medible del rediseño |
| G7 | EN VIVO, CONECTADO y GRABADO sin forzar con el diseño nuevo | **passed** (solo dobles) | AppTest en `tests/dashboard/`; `live_shots.py` | `after/modos/`: Mercado y Resiliencia en los 3 modos, en Chromium y sin Cassandra. Etiquetas correctas y sin trazas; se corrigieron dos defectos de diseño que solo aparecían ahí. En EN VIVO y CONECTADO, la franja «Ahora» empuja lo histórico por debajo de 1080 px |

Límites: los modos no forzados se capturaron solo con dobles. Las horas son de esta VM (L15). Sin revisión independiente externa.

### 11h. Captura de 1 h, grabación desde el tablero y analítica restaurada (2026-12-17, rama `feat/recording-analytics`)

Desde `9169138`. No cambian el colector (`collector.py`, `store.py`, `journal.py`, `feed.py`, `ticker.py`, `ops.py`), ni `etl.py`/`analytics.py`/`trace.py`, ni `results/`, `docs/TRACE.md`, el .pptx o la evidencia previa (`git diff 9169138` vacío en esas rutas; `results/` verificado byte a byte con sha256 antes y después de generar los extras del 23 nov). `cb collect` solo gana `--run-id` (validado, sin reutilizar una corrida existente). Evidencia: `evidence/recording_analytics_20261217/README.md`.

| # | Requisito | Estado | Comando | Evidencia |
|---|---|---|---|---|
| H1 | Captura real de 1 h de los 5 activos | **passed** | `setsid -w nohup uv run cb collect --seconds 3600` | `evidence/collect_20261217T170221Z.json`: duración real ≈61 min 12 s (primera → última recepción 3 672.5 s; el reloj del host sigue a Coinbase con una diferencia de ≈50 ms). El informe dice 3600.1 s porque el reloj monotónico se quedó corto (L15), así que su tasa de 39.4 ev/s sale ≈2 % alta; 141 828 válidos = 141 828 escritos a LOCAL_QUORUM, 0 pendientes, 1 reconexión (1001 going away); 4 huecos de `trade_id` que suman 33 ids (BTC 8, ETH 1, SOL 19, XRP 5), todos en el primer ticker tras la reconexión (17:31:01–02Z): tickers que el colector no recibió durante el corte, no pérdida confirmada en el origen; 1 duplicado (DOGE) |
| H2 | Diario ↔ Cassandra | **passed** | `cb reconcile` (en `scripts/process_run.sh`) | `runs/collect-20261217T170221Z/reconcile.json`: 141 827 únicos, 141 827 encontrados, 0 faltantes; sin replay |
| H3 | Spark con `--ingest-run-id` explícito y bundle aislado | **passed** | `bash scripts/process_run.sh collect-20261217T170221Z` | `runs/collect-20261217T170221Z/results/etl_summary.json`: 160 876 filas en la tabla (6 corridas) → bronze = silver = 141 827, 0 cuarentena, 1 842 barras gold; lago en `data/runs/…/lake`; manifiesto ready con 22 sha256, escrito al final |
| H4 | Las 5 consultas originales sobre la corrida nueva | **passed** | `spark_jobs/analytics.py` (sin cambios) | `runs/collect-20261217T170221Z/results/q1…q5*.csv`, `analytics_meta.json` |
| H5 | Analítica adicional en Spark (índice 100, correlación y volatilidad móviles por tiempo, correlación 10/30/60 s, actividad vs volatilidad, drawdown) | **passed** | `spark_jobs/analytics_extra.py`; pruebas en el contenedor `tests/spark/test_analytics_extra.py` | 6 «OK» en el contenedor; x4 a 10 s = Q2: máx \|Δρ\| 4.4e-16 (23 nov) y 1.1e-15 (1 h), mismo n; nulos bajo el mínimo (n_obs ≥ 20), sin forward fill, `volume_24h` nunca sumado («actividad» = mensajes ticker por barra) |
| H6 | Traza de la corrida nueva | **passed** (alcance acotado) | `spark_jobs/trace.py --lake … --results … --out runs/…/TRACE.md` | Traza de BTC `trade_id` 1191506581; sin la sección 0 (línea del diario), que en `docs/TRACE.md` es manual: la estación Diario dice «sin dato» y la respuesta lo aclara |
| H7 | Selector de grabaciones sin mezclar corridas | **passed** | `tests/dashboard/test_runs.py`, `test_run_binding.py`, `test_run_preselect.py`; `bash scripts/dashboard.sh revisar` | Manifiestos con sha256, `run_id` coherente (ETL, informe del colector, extras), lago y ventana gold atados, reconcile del propio diario; selección por sesión en todas las claves de caché; Resiliencia conserva su evidencia histórica; `revisar`: 4 corridas, 37 frases por corrida, «el modo grabado está listo» con 3 avisos de traza |
| H8 | Grabación desde el tablero: arranque, progreso, fin y falla | **passed** | `bash scripts/dashboard.sh grabar [--corrida …]`; `live_recording.py`; pruebas con dobles | Dos grabaciones reales de 2 min:
  - `collect-20261217T192618Z` sobre `9a5bee0`: 4 208 = 4 208, reconcile 4 208/4 208.
  - `collect-20261217T211945Z` sobre `ec86f25`, con el comando de la demo: iniciando → grabando → terminando → completada; 2 912 = 2 912, 0 pendientes; reconcile 2 912/2 912 (README §3b). Falla, STALE y candado viejo: solo con dobles (`test_recording_control.py`, `test_market_recording.py`, `test_recording_followups.py`) |
| H9 | Una sola grabación activa (reruns, pestañas, doble clic) | **passed** (dobles + 1 observación real) | `tests/dashboard/test_recording_control.py` (interfoliado forzado), `test_market_recording.py` | Candado `O_EXCL` + `threading.Lock` + `fcntl.flock`, segundo escaneo de `/proc` tras tomar el candado, `collector_status` <30 s bloquea; en la segunda grabación real, desde el código final, el navegador registró `«Grabar» habilitado=False` mientras grababa |
| H10 | Seguridad del control | **passed** (alcance acotado) | lectura de código + pruebas | Opt-in (`CB_DASHBOARD_RECORDING=1`), lista de argumentos fija sin shell, duración ∈ {2,5,15,60}, solo el colector hijo se autentica en Cassandra con `cb_ingest` (el tablero usa `cb_monitor` y `cb_analytics`): separación de roles de Cassandra, no aislamiento de credenciales por proceso, porque el tablero carga el `.env` completo y el hijo hereda su entorno (corregido en la ronda de Codex); log y error saneados, sin controles de Docker ni de BD; la prueba previa `test_no_destructive_code_in_dashboard` sigue en verde (el `Popen` vive en `src/coinbase_pipeline/recording.py`). No hay botón de detener: el colector no maneja SIGTERM y no se puede verificar el vaciado del diario |
| H11 | Modo grabado sin Coinbase ni Cassandra | **passed** | clon limpio de `53bb9f9`, `offline_browse.py` + gancho de auditoría | `offline_out.txt`: corrida por omisión y de 1 h, 0 `connect`, un solo `bind 127.0.0.1`, 0 aperturas fuera del clon, 0 peticiones fuera de loopback |
| H12 | Concordancia tablero ↔ Spark | **passed** | `tests/dashboard/test_analytics_view.py`, `test_claims_extra.py` | Celdas y texto del mapa = CSV; cifras de la conclusión = misma celda; matriz por frecuencia = x4; huecos de x2 conservados; no evaluados = Q1 − Q3; cruces = Q5 |
| H13 | 1920×1080 en Chromium | **passed** (grabado forzado) | `evidence/recording_analytics_20261217/shots.py` | `final/`: 37 capturas (4 páginas × 3 corridas, 7 preguntas, 3 modos de correlación), 0 errores, borde del bloque principal ≤1032 px |
| H14 | Pruebas y ruff | **passed** | `uv run --group dashboard pytest`; `ruff check . && ruff format --check .`; `revisar [--vivo]` | 910 passed, 2 skipped (pyspark), 7 deselected, con las 4 corridas. `revisar`: «listo», 3 avisos de traza. `--vivo`: lectura CQL confirmada en los 3 nodos; ninguna prueba que existía en `9169138` cambió |

Incidentes y límites:
- El commit `a1b9f3a` (bundle de 2 min) se hizo sin correr la suite y dejó 18 pruebas fallando (Q3 vacío de una corrida corta); se corrigió en el código en `53bb9f9` sin tocar `runs/` (L18).
- Un servidor de capturas leyó el clúster del proyecto con los roles de solo lectura del tablero tras una recarga de módulos de Streamlit (≈18:16:50Z); sin escrituras (README §5, L17).
- STALE, falla y candado viejo no se ejercitaron con un colector real. Las horas son de esta VM (L15). Una hora de datos: las cifras anualizadas son ilustrativas y los hallazgos, descriptivos. Revisión adversaria interna (3 lentes, 13 hallazgos, todos corregidos), sin revisión externa.


### 11i. Correcciones F01–F06 (revisión independiente de Codex sobre `ac511ce`; 2026-12-17)

Solo las seis correcciones pedidas, sin rediseño. Sin grabaciones reales nuevas y sin escrituras en Cassandra. `runs/`, `results/`, `docs/TRACE.md`, el deck y la evidencia previa sin cambios (`git diff ac511ce` vacío en esas rutas), salvo dos frases corregidas por F05 en `evidence/recording_analytics_20261217/README.md`. Cada defecto se reprodujo primero: las 80 pruebas nuevas, corridas contra una copia limpia de `ac511ce` (sin `.env`, sin `data/`, `CB_CASSANDRA_HOSTS` en un puerto cerrado), dan 74 fallas, 2 errores de preparación (el fixture usa una constante nueva) y 4 controles que pasan. Evidencia: `evidence/codex_corrections_20261217/README.md`.

| # | Requisito | Estado | Comando | Evidencia |
|---|---|---|---|---|
| I1 (F01) | Una captura con código 0 y 0 tickers válidos no es «completada» | **passed** (dobles) | `pytest tests/unit/test_empty_recording.py tests/dashboard/test_empty_recording_view.py` | Antes: `phase: done`, exit 0, «Completada» y oferta de `process_run.sh`. Ahora: `failed`, `failure: empty`, `exit_code: 0` tal cual, motivo «captura vacía: 0 tickers válidos», sale con 1; diario e informe intactos; franja «Falló» sin `process_run.sh`; un conteo ausente, ilegible, no entero o ≤ 0 también falla; `process_run.sh` la rechaza antes de escribir (exit 1, sin `runs/<id>`) |
| I2 (F02) | Con `grabar`, el servidor escucha solo en 127.0.0.1 | **passed** (sin servidor) | `pytest tests/dashboard/test_launcher_binding.py` (doble de `uv` en el PATH) | Antes: `grabar --server.address 0.0.0.0` (y `=`, `::`, tras `--corrida`, tras `--`) arrancaba con esa dirección. Ahora: exit 2 sin arrancar; con `STREAMLIT_SERVER_ADDRESS=0.0.0.0` y `~/.streamlit/config.toml` con `0.0.0.0`, la dirección efectiva calculada con el cargador de Streamlit es 127.0.0.1; `--server.port` y `--server.fileWatcherType` siguen pasando; dentro de la app «Grabar» se deshabilita si `server.address` ≠ 127.0.0.1 |
| I3 (F03) | Una grabación solo escribe en 127.0.0.1:19041–19043 | **passed** (dobles) | `pytest tests/unit/test_recording_destinations.py tests/dashboard/test_start_destinations.py` | 17 destinos rechazados (curso 9041–9043, remotos, otro puerto local, `localhost`, `0.0.0.0`, IPv6, mezcla, vacío, mal formado) en `config.recording_hosts`; `rec.start` rechaza antes del candado y sin lanzar; el envoltorio rechaza un destino heredado o del `.env` sin llamar a la CLI; el hijo recibe el destino validado fijado y un `.env` que cambia después no lo mueve; `grabar` no arranca con un destino no aprobado |
| I4 (F04) | Un activo con retornos pero sin z sigue elegible | **passed** | `pytest tests/dashboard/test_abrupt_mixed_coverage.py` | Corrida mixta (la de 1 h sin z de DOGE): antes, 4 opciones, `KeyError` e `InvalidSource`. Ahora 5 opciones; DOGE: 0 evaluados, observados = no evaluados = n_returns de Q1, eventos «sin dato», máximo «—»; se siguen rechazando más evaluados que retornos y un activo de Q3 ausente en Q1; la revisión de frases pasa |
| I5 (F05) | Correlación por frecuencia y huecos, con las cifras de los artefactos | **passed** | lectura de `x4_corr_by_freq.csv` y del diario | El par más alto cambia: BTC–ETH 0.83 (n = 367) a 10 s, BTC–SOL 0.82 (n = 123) a 30 s, BTC–ETH 0.84 (n = 61) a 60 s; 4 huecos = 33 ids (BTC 8, ETH 1, SOL 19, XRP 5), todos tras la reconexión de 17:31Z, sin afirmar pérdida en el origen (`docs/DEMO_DASHBOARD.md`, H1, README de la evidencia) |
| I6 (F06) | Redacción de credenciales | **passed** | lectura | H10 y `docs/DASHBOARD.md`: separación de roles de Cassandra (solo el colector usa `cb_ingest`); el tablero carga el `.env` completo y el hijo hereda su entorno |
| I7 | Suite, ruff, revisión previa y arranque de la demo | **passed** | `uv run --group dashboard pytest`; `ruff check . && ruff format --check .`; `bash scripts/dashboard.sh revisar`; `grabar --corrida collect-20261217T170221Z` + `demo_launch_check.py` | suite por omisión 990 passed, 2 skipped (pyspark), 7 deselected (910 previas + 80 nuevas); ruff limpio; `revisar`: 4 corridas, «listo» con 3 avisos de traza (las dos principales cargan); con el `.env` real, `launch_check` aceptó 127.0.0.1 y los 3 nodos, Streamlit escuchó solo en 127.0.0.1:8501, la franja quedó inactiva con «Grabar» habilitado en CONECTADO y 0 peticiones fuera de loopback; no se hizo clic; 5 · Movimientos abruptos con la cifra nueva sigue en 1920×1080 (borde 996 px, pies en una línea, `abrupt_fold_check.py`) |

Ajustes a pruebas existentes de esta rama: el informe `{}` de `test_wrapper_done_when_exit_zero_and_report_exists` ahora trae `valid: 1`; dos pruebas de `test_recording_control.py` que exigían que el hijo no recibiera `env` ahora exigen exactamente el entorno del tablero más el destino validado; las pruebas de arranque usan el fixture `approved_destination` (no cambia `CB_CASSANDRA_HOSTS`, que sigue en un puerto cerrado).

Límites: los destinos prohibidos y la captura vacía solo se probaron con dobles (no hubo grabación real en esta ronda). La validación es de configuración: los pares que el driver descubre en `system.peers` del clúster validado no se vuelven a validar. El arranque de la demo se comprobó con `--server.fileWatcherType none` añadido (L17). Sin revisión externa de esta corrección; la siguiente es la re-revisión de Codex de este diff.

### 11j. Residuos de F03 y F05 (re-revisión de Codex sobre `2d15287`; 2026-12-17)

F01, F02, F04 y F06 pasaron la re-revisión. Solo estas dos correcciones, sin rediseño, sin grabaciones ni escrituras en Cassandra; `runs/`, `results/`, `docs/TRACE.md`, el deck y la evidencia previa sin cambios. Evidencia: `evidence/codex_residuals_20261217/`.

| # | Requisito | Estado | Comando | Evidencia |
|---|---|---|---|---|
| J1 (F03) | El destino que validó el lanzador es el que usa Streamlit; un `.env` que cambie después no lo mueve | **passed** (espía de red) | `pytest tests/dashboard/test_launcher_binding.py::test_grabar_passes_the_validated_destination_and_a_later_dotenv_cannot_move_it tests/dashboard/test_recording_destination_pin.py` | `launch_check` imprime en stdout solo el destino validado y `dashboard.sh grabar` lo pasa como `CB_CASSANDRA_HOSTS` a Streamlit; al arrancar con la grabación habilitada `data.load_env` lo fija (también el de por omisión). Con un `.env` cambiado a 127.0.0.1:9042 (después de la revisión previa, o después del arranque, antes de `LiveClient`), solo hay intentos a 19041–19043, rechazados por el espía. En `2d15287`: 3 y 2 intentos a 127.0.0.1:9042 |
| J2 (F03) | Al grabar, nada toca un destino no aprobado, tampoco con `streamlit run` directo | **passed** (espía de red) | `pytest tests/dashboard/test_recording_destination_pin.py` | `data.recording_destination_block` se consulta en `live.probe_nodes`, `LiveClient._connect` (antes del `Cluster`) y `runtime._live_snapshot`. Con `CB_DASHBOARD_RECORDING=1` y 127.0.0.1:9042: cero intentos (sondeo, `cb_monitor`, `cb_analytics`; app completa con AppTest en modo vivo), la sesión dice por qué, la corrida de 1 h se sigue viendo y «Grabar» queda deshabilitado con el motivo. En `2d15287`: 2 intentos (proceso) y 1 (app) a 127.0.0.1:9042. Sin grabación (`vivo`) no cambia nada |
| J3 (F05) | Interpretación descriptiva de la correlación por frecuencia | **passed** | lectura de `runs/collect-20261217T170221Z/results/x4_corr_by_freq.csv` | `docs/DEMO_DASHBOARD.md`: el texto de Codex tal cual; máximos 0.8296 (BTC–ETH, n = 367), 0.8171 (BTC–SOL, n = 123), 0.8374 (BTC–ETH, n = 61); mínimos 0.676 / 0.623 / 0.677 (todas positivas). Se quitó «las diferencias entre pares son chicas frente al error» |
| J4 | Suite, ruff, revisión previa y arranque de la demo | **passed** | `uv run --group dashboard pytest`; `ruff check . && ruff format --check .`; `bash scripts/dashboard.sh revisar`; `grabar --corrida collect-20261217T170221Z` + `demo_launch_check.py` | suite por omisión 998 passed, 2 skipped (pyspark), 7 deselected (990 + 8 nuevas); pruebas relacionadas 217 passed (antes de la prueba de nombre de la bandera); ruff limpio; `revisar` «listo» con 3 avisos de traza (las dos corridas principales cargan); con el `.env` real, el proceso de Streamlit tiene `CB_CASSANDRA_HOSTS=127.0.0.1:19041,127.0.0.1:19042,127.0.0.1:19043`, escucha solo en 127.0.0.1:8501, cabecera CONECTADO · SIN ESTADO RECIENTE DEL COLECTOR, «Grabar» habilitado, 0 peticiones fuera de loopback, sin clic; `CB_CASSANDRA_HOSTS=127.0.0.1:9042 … grabar` sale con 2 sin arrancar |

Antes del arreglo (`before_2d15287.txt`, copia limpia de `2d15287` sin `.env` ni `data/`): son 9 pruebas nuevas o cambiadas (8 nuevas y `test_check_accepts_the_fixed_binding`, cambiada por el stdout nuevo de `launch_check`); 8 fallan y 1 pasa. De las 8: cuatro por el espía (intentos a 127.0.0.1:9042, la reproducción del defecto), tres por `AttributeError` (prueban directamente los nombres nuevos `data.recording_destination_block` y `data.RECORDING_FLAG`; no reproducen el defecto) y una por el formato nuevo de stdout. La que pasa, «el destino fijado sobrevive a un `.env` cambiado», es un control (en `2d15287` una variable ya puesta se respetaba; faltaba ponerla). Las otras 16 que pasan son pruebas del lanzador sin cambios.

Límites: los destinos prohibidos solo con el espía (ninguna conexión real). Los nodos que el driver descubre en `system.peers` del clúster validado no se revalidan. El arranque de la demo se comprobó con `--server.fileWatcherType none --server.headless true` añadidos y leyó el clúster del proyecto con `cb_monitor`/`cb_analytics`, como en la ronda anterior.
