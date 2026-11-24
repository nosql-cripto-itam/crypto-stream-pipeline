# Matriz de verificación

Cada requisito tiene un estado: **passed**, **failed**, **blocked** o **unverified**. Junto al estado van el comando y la evidencia. Se registra solo lo ejecutado.

Entorno: un solo host WSL2 (Ubuntu 24.04, 12 CPU, 15 GiB) con Docker. Por eso los tres nodos comparten hardware y **no** son dominios de falla reales.

| # | Requisito del enunciado | Estado | Comando | Evidencia |
|---|---|---|---|---|
| 1 | Stream real, ≥10 atributos y ≥1 evento/s | **passed** | `uv run cb probe --seconds 600` | `evidence/probe_20261123T163130Z.json` |
| 2 | BD NoSQL distribuida, con replicación y particionamiento | **passed** | `docker compose up -d --wait`; `nodetool status / describecluster / getendpoints` | `evidence/cassandra_distribution.txt` |
| 3 | Procesamiento OLAP | **passed** | `docker compose -f compose.spark.yaml run --rm spark …` | `results/etl_summary.json` |
| 4 | Controles de acceso | **passed** | `uv run cb setup-db`; `uv run pytest -m integration` | `evidence/cassandra_setup_db.json`, `tests/integration/test_cassandra.py` |
| 5 | Ingesta directa del stream | **passed** | `uv run cb collect --seconds 720` | `evidence/collect_<ts>.json` (captura real) |
| 6 | Consultas operativas | **passed** | `uv run cb latest --bench 200` | `evidence/cassandra_latest_latency.json` |
| 7 | Throughput y resiliencia medidos | **passed** (alcance acotado) | node-down durante la captura; `cb replay` a `crypto_load`; `cb reconcile` | `evidence/cassandra_node_down.txt`, `evidence/cassandra_load_replay.json`, `evidence/reconcile_capture.json` |
| 8 | Limpieza, enriquecimiento y transformación | **passed** | `spark_jobs/etl.py` | `results/etl_summary.json` |
| 9 | ≥5 consultas analíticas complejas | **passed** (ventana de 12 min) | `spark_jobs/analytics.py` | `results/`, `docs/img/` |
| 10 | Trazabilidad de evento crudo a información estratégica | **passed** | `spark_jobs/trace.py` | `docs/TRACE.md` |
| 11 | Extra (no exigido): tablero de demostración de solo lectura | **passed** (alcance acotado) | `bash scripts/dashboard.sh`; `uv run --group dashboard pytest tests/dashboard` | `docs/DASHBOARD.md`, `docs/img/dashboard_*.png` |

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
- Resultado: `uv run pytest -m integration` → 5 passed.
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
- `uv run ruff check . && uv run ruff format --check .`: limpio.
- `uv run pytest -m "not integration and not spark"`: 153 passed.
- `uv run pytest -m integration`: 5 passed, con el clúster arriba.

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
  3. **Movimientos abruptos** (z contra hasta 30 retornos previos, mínimo 20; umbral |z|>3): **ninguno** en la ventana. El máximo fue |z|=2.58 (XRP).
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
- **Pruebas automatizadas:** `uv run --group dashboard pytest -m "not integration and not spark"` → 197 passed (153 previas + 44 del tablero). `-m integration` → 6 passed (5 previas + modo conectado contra el clúster real). En el entorno base exacto, sin Streamlit, las 153 previas pasan y las del tablero se omiten.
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
  - **EN VIVO** con una corrida real de `cb collect --seconds 100` (`collect-20261124T000432Z`, 1 944 tickers, 0 pendientes; diario y reporte en `data/demo-dashboard/`, no versionados). La cabecera pasó de EN VIVO a «CONECTADO · COLECTOR DETENIDO» al terminar la corrida.
- **Acceso desde Windows:** `powershell.exe Invoke-WebRequest http://localhost:8501/_stcore/health` → `ok`, 200.
- **Revisión independiente:** 3 lentes con verificación adversarial; 26 de 29 hallazgos confirmados y corregidos. Los principales:
  - la gráfica viva se truncaba por `LIMIT`;
  - la etiqueta del modo no nombraba la señal que fallaba;
  - las bandas Q5 omitían regímenes de una barra;
  - el conteo de barras vacías era incorrecto.
- **Problema de infraestructura observado** (`LESSONS.md` L14): `cb-cassandra-3`, reiniciado a las 23:12 UTC, aceptaba TCP pero colgaba de forma intermitente el saludo CQL (4/4 fallos y luego 8/8 éxitos). No se tocó el clúster. El tablero lo rodea con ejecución especulativa y lo muestra como «TCP sí, CQL no».
- **Límites:** la salud por nodo es un sondeo TCP más la vista del driver, no `nodetool`. No se probó con un navegador de Windows real más allá del chequeo HTTP.

