# Monitor de mercado cripto en tiempo real

Proyecto final · Bases de Datos No Relacionales (COM-22102-001) · ITAM, otoño 2026

**Equipo:** Tamara Terroba Schnaas, Fernando Villalobos Betancourt
**Profesor:** Marco Vasquez Bletran

> **Flujo:** Coinbase Exchange WebSocket (`ticker` + `heartbeat`) → colector Python (diario NDJSON primero) → Cassandra 5.0 (3 nodos, RF=3) → Spark 3.5 + Spark Cassandra Connector 3.5.1 → Parquet (bronze / silver / quarantine / gold) → 5 consultas analíticas → CSV en `results/` y gráficas en `docs/img/`.

Convención de este documento: una cifra aparece solo si tiene evidencia en `evidence/` o en [`docs/VERIFICATION.md`](docs/VERIFICATION.md). Lo que aún no se ha ejecutado se marca **pendiente**, y los comandos no comprobados de extremo a extremo se marcan *a confirmar*.

## Contenido

1. [Objetivo y problema de negocio](#objetivo-y-problema-de-negocio)
2. [Etapa 1: el stream de datos y el diseño NoSQL](#etapa-1-el-stream-de-datos-y-el-diseño-nosql)
3. [Arquitectura](#arquitectura)
4. [Modelo de datos (CQL)](#modelo-de-datos-cql)
5. [Ingesta y confiabilidad](#ingesta-y-confiabilidad)
6. [Seguridad y control de acceso](#seguridad-y-control-de-acceso)
7. [Procesamiento con Spark](#procesamiento-con-spark)
8. [Análisis](#análisis)
9. [Trazabilidad](#trazabilidad)
10. [Tablero de demostración](#tablero-de-demostración)
11. [Reproducción](#reproducción)
12. [Matriz requisito → evidencia](#matriz-requisito--evidencia)
13. [Limitaciones](#limitaciones)
14. [Estructura del repositorio](#estructura-del-repositorio)
15. [Créditos](#créditos)

---

## Objetivo y problema de negocio

**Objetivo.** Construir un sistema que capture en tiempo real el mercado de cinco criptomonedas, lo almacene en una base NoSQL distribuida y replicada (tolera la caída de un nodo; aquí los 3 nodos comparten un host), y lo transforme en información para decidir, de modo que cualquier cifra final pueda rastrearse hasta el evento crudo que la originó.

**Problema de negocio.** El mercado cripto opera 24/7 y su precio cambia varias veces por segundo. Una mesa de riesgo o un analista necesita responder, con datos propios y verificables:

| Pregunta | Uso | Análisis |
|---|---|---|
| ¿Qué activo es más volátil? | dimensionar posiciones y límites de riesgo | volatilidad realizada |
| ¿Los activos se mueven juntos? | diversificación | correlación de retornos alineados |
| ¿Cuándo hay un salto anómalo? | alertas | movimientos abruptos (z-score) |
| ¿Cuánto cuesta operar? | costo de ejecución y liquidez | spread relativo bid-ask |
| ¿En qué régimen está el precio? | contexto de tendencia | cruce de medias SMA/EMA |

Para responderlas hace falta ingesta continua **sin pérdida silenciosa**, una base optimizada para **escrituras de series de tiempo** y un procesamiento analítico **reproducible**.

---

## Etapa 1: el stream de datos y el diseño NoSQL

### 1.1 Fuente, enlaces y autoría

- **Proveedor:** Coinbase Exchange. Los datos salen de su motor de emparejamiento: reflejan operaciones reales dentro de Coinbase.
- **Acceso:** WebSocket público, sin autenticación ni costo: `wss://ws-feed.exchange.coinbase.com`.
- **Canales:** `ticker` (una actualización por operación ejecutada, con el mejor bid/ask del libro) y `heartbeat` (un latido por segundo y producto con el último `trade_id`, que usamos para detectar huecos).
- **Documentación:** [Exchange WebSocket overview](https://docs.cdp.coinbase.com/exchange/websocket-feed/overview) y [canales `ticker` / `heartbeat`](https://docs.cdp.coinbase.com/exchange/websocket-feed/channels).
- **Productos suscritos:** `BTC-USD`, `ETH-USD`, `XRP-USD`, `SOL-USD`, `DOGE-USD` (Bitcoin, Ethereum, XRP, Solana y Dogecoin, cotizados en dólares estadounidenses). La metadata de cada activo (categoría, consenso, fuente) está en [`reference/assets.csv`](reference/assets.csv).

> Historia: la versión anterior del proyecto usaba Binance (`<símbolo>@ticker`). Se migró a Coinbase; el plan histórico está en [`docs/plan_de_migracion.md`](docs/plan_de_migracion.md).

### 1.2 Atributos: diccionario de datos

Cada mensaje `ticker` trae **17 claves: `type` más 16 atributos** (medido en los 25,260 tickers de la sonda: mínimo = máximo = 16 atributos sin contar `type`). Coinbase envía precios y cantidades como **texto** para no perder precisión; el colector los convierte a `Decimal` y Cassandra los guarda como `decimal`, nunca `float`. El payload original se conserva sin cambios en `raw_json`.

| Campo | Tipo original | Tipo en Cassandra | Descripción | Clase de variable |
|---|---|---|---|---|
| `type` | string | (no se guarda aparte; está en `raw_json`) | Siempre `ticker`; valida el tipo de mensaje | cualitativa |
| `sequence` | int64 | `bigint` | Secuencia del feed por producto; solo informativa | identificador |
| `product_id` | string | `text` (clave de partición) | Par negociado, p. ej. `BTC-USD` | cualitativa, agrupación |
| `price` | string → decimal | `decimal` | Precio de la última operación | cuantitativa |
| `open_24h` | string → decimal | `decimal` | Precio de apertura de la ventana móvil de 24 h | cuantitativa |
| `volume_24h` | string → decimal | `decimal` | Volumen en moneda base de las últimas 24 h; **métrica móvil, nunca se suma entre ticks** | cuantitativa |
| `low_24h` | string → decimal | `decimal` | Mínimo de 24 h | cuantitativa |
| `high_24h` | string → decimal | `decimal` | Máximo de 24 h | cuantitativa |
| `volume_30d` | string → decimal | `decimal` | Volumen de 30 días | cuantitativa |
| `best_bid` | string → decimal | `decimal` | Mejor precio de compra del libro | cuantitativa |
| `best_bid_size` | string → decimal | `decimal` | Cantidad al mejor bid | cuantitativa |
| `best_ask` | string → decimal | `decimal` | Mejor precio de venta del libro | cuantitativa |
| `best_ask_size` | string → decimal | `decimal` | Cantidad al mejor ask | cuantitativa |
| `side` | string | `text` | `buy` / `sell`, según Coinbase; no verificamos empíricamente si equivale al lado agresor, así que no se usa en el análisis | cualitativa |
| `time` | string ISO-8601 UTC (µs) | `event_time timestamp` + `event_time_us bigint` | Momento de la operación; eje de la serie de tiempo | temporal |
| `trade_id` | int64 | `bigint` (clave de agrupamiento) | Identificador de la operación; con `product_id` forma la **identidad del evento** | identificador |
| `last_size` | string → decimal | `decimal` | Cantidad de la última operación | cuantitativa |

Columnas de **procedencia** que añade el colector, separadas del payload: `received_at` (hora local de recepción), `connection` (número de conexión), `ingest_run_id` (corrida) y `bucket_start` (cubeta de 15 min derivada de `time`).

- **Cuantitativas:** precios (`price`, `open_24h`, `low_24h`, `high_24h`, `best_bid`, `best_ask`), cantidades y volúmenes (`last_size`, `best_bid_size`, `best_ask_size`, `volume_24h`, `volume_30d`).
- **Cualitativas:** `product_id` (de él se separan moneda base y de cotización), `side`, `type`.
- **Texto no estructurado:** no hay; el feed no trae texto libre.
- **Series temporales:** `time` es el eje; cada producto forma su propia serie irregular (una observación por operación, no por segundo).
- **Identificadores:** `trade_id` y `sequence` son números, pero no medidas. La continuidad de `trade_id` por producto sirve para medir huecos.

### 1.3 Frecuencia y volumen medidos

Sonda real de 10 minutos con `uv run cb probe` ([`evidence/probe_20261123T163130Z.json`](evidence/probe_20261123T163130Z.json)):

| Métrica | Valor |
|---|---|
| Ventana | 2026-11-23 16:31:31 – 16:41:31 UTC (600.1 s) |
| Tickers válidos / recibidos | 25,260 / 25,260 (0 inválidos) |
| Heartbeats | 2,995 |
| **Tasa total** | **42.1 eventos/s** (mínimo pedido: 1 ev/s) |
| Atributos por ticker | 16 + `type` (mínimo pedido: 10) |
| Conexiones / reconexiones | 1 / 0 |
| Huecos de `trade_id` (5 productos) | 0 |
| Latencia recepción − evento | p50 104.6 ms, p95 237.3 ms (incluye el desfase del reloj local; no se comparó contra NTP) |
| Segundos sin ningún ticker válido | 10 |

| Producto | ev/s | Tickers | Huecos |
|---|---:|---:|---:|
| BTC-USD | 29.55 | 17,733 | 0 |
| ETH-USD | 5.88 | 3,530 | 0 |
| XRP-USD | 3.35 | 2,011 | 0 |
| SOL-USD | 2.72 | 1,633 | 0 |
| DOGE-USD | 0.59 | 353 | 0 |

Una medición corta previa (≈2 min, 2026-11-23 15:51–15:53 UTC) dio 50.9 ev/s y la captura de 12 min (18:45Z) dio 22.6 ev/s: la tasa varía con la actividad del mercado. **Alcance:** la sonda mide la entrega a nuestro cliente en una ventana acotada; no certifica ausencia de pérdida aguas arriba.

Volumen esperado: a ~42 ev/s son ~3.6 millones de filas por día. Con la tasa de BTC-USD de la sonda, una partición de 15 minutos tendría del orden de 26,600 filas (estimación; no se midió con `nodetool tablehistograms`). En la captura real, BTC-USD acumuló 10,915 tickers en 12 minutos.

### 1.4 Casos de uso

1. **Operativo (OLTP):** «¿cuál es el último precio de BTC-USD?», en milisegundos y aun con un nodo caído → `cb latest` (p50 7.1 ms a `LOCAL_QUORUM`, ver [Modelo de datos](#modelo-de-datos-cql)).
2. **Monitoreo:** estado vivo del colector (recibidos, escritos, pendientes, reconexiones) en `crypto.collector_status`.
3. **Analítico (OLAP):** volatilidad, correlación, saltos, spread y tendencia sobre la historia capturada, con Spark.
4. **Auditoría:** reconstruir cualquier cifra desde el evento crudo (diario → Cassandra → Parquet).

### 1.5 Por qué Cassandra

- La carga es **casi pura escritura** de series de tiempo con una consulta operativa conocida de antemano («los ticks más recientes de un producto»). Cassandra escribe en memtable + commit log (sin leer antes de escribir) y su modelo por consulta encaja con esa forma de acceso.
- **Sin punto único de falla a nivel de nodo Cassandra (no de host):** todos los nodos aceptan lecturas y escrituras; con RF=3 y QUORUM se tolera un nodo caído. En este despliegue los 3 nodos comparten un host, así que no hay dominios de falla reales.
- **Escalado horizontal:** agregar nodos redistribuye rangos de tokens sin rediseñar el esquema.
- Escrituras **idempotentes** por clave primaria: reenviar un evento sobrescribe la misma fila con los mismos valores, así que el reintento y el *replay* no duplican.
- Descartamos un documental (MongoDB) porque no necesitamos consultas *ad hoc* sobre documentos anidados, y un almacén clave-valor (Redis) porque no ofrece historia durable ni rangos ordenados por tiempo.

### 1.6 Distribución, replicación y sharding

- **Clúster propio** en Docker Compose: `cb-cassandra-1..3`, un centro de datos lógico `dc1`, puertos CQL 19041–19043 publicados solo en `127.0.0.1`.
- **Replicación:** keyspace `crypto` con `NetworkTopologyStrategy {'dc1': 3}`: cada fila vive en los tres nodos.
- **Sharding:** la clave de partición `(product_id, bucket_start)` se *hashea* (Murmur3) a un token del anillo; cada cubeta de 15 minutos de cada producto cae en un rango distinto, así que la escritura se reparte y ninguna partición crece sin límite.
- **Orden dentro de la partición:** `event_time DESC, trade_id DESC`: el tick más reciente es la primera fila.
- **Evidencia** ([`evidence/cassandra_distribution.txt`](evidence/cassandra_distribution.txt), 2026-11-23 18:45Z): `nodetool status` muestra los 3 nodos **UN** en `dc1` con 16 tokens cada uno; `describecluster`: Cassandra 5.0.9, `Murmur3Partitioner`, una sola versión de esquema, `crypto`, `crypto_load` y `system_auth` con `NetworkTopologyStrategy {dc1=3}`; `getendpoints` de una partición de cada producto (misma cubeta) devuelve réplicas en los 3 nodos, con una réplica primaria distinta según el token de la partición.
- **Matiz:** con RF igual al número de nodos (3 = 3), cada nodo guarda el 100 % de los datos («Owns 100.0 %»). El sharding por rangos de tokens existe y se ve en `getendpoints`, pero solo reduce el almacenamiento por nodo cuando hay más nodos que réplicas.
- Clientes del host: cada nodo anuncia `broadcast_rpc_address 127.0.0.1` con un puerto nativo distinto (19041/19042/19043), así el driver alcanza los tres nodos desde fuera de Docker.

### 1.7 Consistencia y CAP

El análisis se hace **por operación**, no por sistema:

| Operación | Nivel | Consecuencia |
|---|---|---|
| Escritura del colector | `LOCAL_QUORUM` (2 de 3) | tolera un nodo caído; ante una partición de red, el lado minoritario **rechaza** la escritura: se elige consistencia (CP) |
| Disponibilidad de la ingesta | diario + `cb replay` | el colector sigue recibiendo aunque Cassandra rechace; los frames quedan pendientes y se reenvían después |
| Último precio (`cb latest`) | `LOCAL_QUORUM` (o `LOCAL_ONE` para comparar) | con W + R = 2 + 2 = 4 > 3 una lectura QUORUM ve la última escritura confirmada |
| Lectura de Spark | `LOCAL_QUORUM` | evita perder filas en silencio si un nodo no recibió *hints* |

### 1.8 Seguridad

`PasswordAuthenticator` + `CassandraAuthorizer`, superusuario propio `cb_admin` (se elimina el rol por defecto `cassandra`), un rol por componente con mínimo privilegio, contraseñas en `.env` (no versionado; ver `.env.example`) y puertos solo en `127.0.0.1`. Detalle en [Seguridad y control de acceso](#seguridad-y-control-de-acceso).

### 1.9 Consideraciones éticas

- **Privacidad:** el feed no contiene datos de usuarios ni cuentas; son agregados de mercado públicos.
- **Sesgo de fuente:** precios y volúmenes son solo de Coinbase, no del mercado global.
- **Calidad del volumen:** el mercado cripto tiene prácticas como el *wash trading*; el volumen reportado puede no reflejar actividad económica real.
- **Uso:** los resultados son descriptivos y de una ventana corta; no son recomendación de inversión.

---

## Arquitectura

Más detalle de componentes en [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md).

```mermaid
flowchart LR
    CB["Coinbase Exchange<br/>WebSocket ticker + heartbeat"] --> COL["Colector Python 3.12<br/>asyncio"]
    COL -->|"1. append (fsync cada ~1 s)"| J[("Diario NDJSON<br/>data/journal/")]
    COL -->|"2. cola acotada"| WR["Escritor async<br/>INSERT preparado, idempotente"]
    WR -->|"LOCAL_QUORUM"| CASS[("Cassandra 5.0<br/>3 nodos, RF=3")]
    J -->|"cb replay"| CASS
    J -.->|"cb reconcile"| CASS
    CASS -->|"cb latest (≤2 lecturas)"| OPS["Consulta operativa"]
    CASS -->|"SCC 3.5.1"| SP["Spark 3.5<br/>spark_jobs/etl.py"]
    SP --> LAKE[("Parquet<br/>bronze · silver · quarantine · gold")]
    LAKE --> AN["spark_jobs/analytics.py<br/>5 consultas"]
    AN --> OUT["results/*.csv<br/>docs/img/*.png"]
```

Flujo de un evento, de extremo a extremo:

```mermaid
sequenceDiagram
    participant C as Coinbase
    participant L as Colector
    participant J as Diario NDJSON
    participant Q as Cola acotada
    participant K as Cassandra (RF=3)
    participant S as Spark
    C->>L: frame ticker (JSON)
    L->>J: línea {received_at, connection, raw}
    L->>Q: encolar (nunca bloquea al lector)
    Q->>K: INSERT preparado a LOCAL_QUORUM
    alt Cassandra no responde o la cola está llena
        L-->>J: el frame queda pendiente en el diario
        J->>K: cb replay (idempotente)
    end
    K->>S: lectura con SCC (LOCAL_QUORUM)
    S->>S: bronze → silver → gold (barras de 10 s)
```

---

## Modelo de datos (CQL)

Fuente: [`cql/schema.cql`](cql/schema.cql) (lo aplica `cb setup-db`; es idempotente).

```sql
CREATE KEYSPACE IF NOT EXISTS crypto
  WITH replication = {'class': 'NetworkTopologyStrategy', 'dc1': 3};

CREATE TABLE IF NOT EXISTS crypto.ticks_by_product_bucket (
  product_id text, bucket_start timestamp,          -- partición: producto + cubeta de 15 min
  event_time timestamp, trade_id bigint,            -- agrupamiento: más reciente primero
  event_time_us bigint, sequence bigint,
  price decimal, best_bid decimal, best_ask decimal,
  best_bid_size decimal, best_ask_size decimal, last_size decimal, side text,
  open_24h decimal, volume_24h decimal, low_24h decimal, high_24h decimal, volume_30d decimal,
  raw_json text,                                    -- payload exacto de Coinbase
  received_at timestamp, connection int, ingest_run_id text,   -- procedencia
  PRIMARY KEY ((product_id, bucket_start), event_time, trade_id)
) WITH CLUSTERING ORDER BY (event_time DESC, trade_id DESC);

CREATE TABLE IF NOT EXISTS crypto.collector_status (
  collector_id text PRIMARY KEY, run_id text, updated_at timestamp,
  received bigint, valid bigint, rejected bigint, written bigint, pending bigint,
  queue_depth int, reconnects int
);
```

Decisiones:

- **Identidad del evento:** `(product_id, trade_id)`. `trade_id` en la clave hace que reinsertar sea idempotente (reintentos, *replay* y el ticker repetido que Coinbase reenvía tras cada reconexión).
- **Cubeta de 15 min:** acota el tamaño de partición y reparte la escritura sin perder la localidad temporal.
- **Último precio:** `SELECT … WHERE product_id = ? AND bucket_start = <actual> LIMIT 1` y, si está vacía, la cubeta anterior: **como máximo 2 lecturas puntuales**. No hay tabla desnormalizada de «último precio»: con marcas de tiempo de escritura iguales, Cassandra fusiona celda por celda y podría mezclar valores de operaciones distintas.
- **Latencia medida del último precio** ([`evidence/cassandra_latest_latency.json`](evidence/cassandra_latest_latency.json); 200 consultas por producto, n = 1,000 por nivel; incluye `prepare()` por llamada):

  | Consistencia | p50 | p95 | p99 |
  |---|---:|---:|---:|
  | `LOCAL_ONE` | 5.5 ms | 11.9 ms | 21.3 ms |
  | `LOCAL_QUORUM` | 7.1 ms | 14.8 ms | 19.9 ms |

- **`event_time_us`:** el `timestamp` de Cassandra solo guarda milisegundos; los microsegundos de Coinbase se conservan aparte.

---

## Ingesta y confiabilidad

Principio **journal-first**: cada frame se anexa primero al diario NDJSON y solo después se encola para Cassandra. El diario se sincroniza a disco (fsync) cada ~1 s, así que un `kill -9` puede perder como máximo ~1 s de diario (no probado aquí).

1. **Lector WebSocket** (asyncio): nunca espera a la base, porque Coinbase desconecta a los consumidores lentos. Reconexión con *backoff* exponencial acotado y *jitter*.
2. **Diario NDJSON:** una línea por frame con `received_at` y `connection` separados del payload crudo (`raw`). Es la fuente de verdad de «lo recibido».
3. **Cola `asyncio` acotada:** si se llena, el frame queda pendiente (sigue en el diario); nada se descarta en silencio.
4. **Escritor asíncrono:** `execute_async` con sentencia preparada marcada idempotente, `LOCAL_QUORUM`, reintentos con *backoff*.
5. **Recuperación:** `cb replay --journal …` reenvía el diario (idempotente); `cb reconcile --journal …` comprueba que **todo ticker válido del diario está en Cassandra**.
6. **Validación:** cada ticker se valida (campos requeridos, decimales estrictos, tiempo con zona horaria); los inválidos se cuentan por motivo. Se miden huecos, duplicados y desorden de `trade_id` por producto, contrastados con `heartbeat.last_trade_id`.

Prueba de humo con el stream real ([`evidence/collect_20261123T184440Z.json`](evidence/collect_20261123T184440Z.json), 2026-11-23 18:44:40Z, 20.1 s): 237 tickers válidos → 237 escritos a `LOCAL_QUORUM`, 0 reintentos, 0 pendientes, 0 huecos de `trade_id`; latencia de escritura p50 17.3 ms, p95 68.7 ms, p99 93.3 ms; profundidad máxima de cola 16. Después, `cb latest --products BTC-USD` leyó de vuelta el último tick de BTC-USD (`trade_id` 1144501541, igual al último `trade_id` de BTC-USD en esa evidencia). La salida se vio en consola y no se archivó.

Resultados de la captura real ([`evidence/collect_20261123T184518Z.json`](evidence/collect_20261123T184518Z.json), corrida `collect-20261123T184518Z`, 2026-11-23 18:45:18Z–18:57:18Z, 720.1 s):

| Métrica | Valor |
|---|---|
| Duración | 12 min (720.1 s), 1 conexión, 0 reconexiones |
| Líneas del diario / tickers válidos | 19,862 / 16,266 (0 inválidos) |
| Rendimiento del stream | 22.6 tickers/s (BTC-USD 15.2, SOL-USD 2.7, XRP-USD 2.5, ETH-USD 2.1, DOGE-USD 0.17) |
| Huecos / duplicados de `trade_id` | 0 / 0 en los 5 productos |
| Escritos en vivo a `LOCAL_QUORUM` | 15,306; 960 rechazados tras reintentos (los dos nodos caídos) y marcados pendientes |
| Latencia de escritura en vivo | p50 7.1 ms, p95 35.5 ms, p99 55.4 ms; profundidad máxima de cola 346 |
| `cb reconcile` antes del replay | 15,306 de 16,266 en Cassandra, **960 faltantes** ([`evidence/reconcile_capture_before_replay.json`](evidence/reconcile_capture_before_replay.json)) |
| `cb replay` (idempotente, concurrencia 64) | 16,266 filas reenviadas en 15.5 s (≈1,051 escrituras/s), 0 fallos. Es el segundo replay; el primero, de ≈1,162/s, no quedó archivado porque su evidencia se sobrescribió. ([`evidence/replay_capture.json`](evidence/replay_capture.json)) |
| `cb reconcile` después del replay | **16,266 de 16,266, 0 faltantes**, coincide por producto ([`evidence/reconcile_capture.json`](evidence/reconcile_capture.json)) |
| Idempotencia | tras dos *replays* completos, la corrida sigue con 16,266 filas = tickers únicos del diario ([`evidence/capture_row_counts.json`](evidence/capture_row_counts.json)) |
| Un nodo detenido | `cb-cassandra-3` detenido ~70 s (18:46:17.9Z–18:47:28.3Z): los contadores del colector pasaron de 1,305 a 3,010 recibidos, todos escritos, 0 pendientes, 0 reintentos ([`evidence/cassandra_node_down.txt`](evidence/cassandra_node_down.txt)) |
| Dos nodos detenidos | `cb-cassandra-2` y `-3` detenidos ~40 s (18:49:59.7Z–18:50:40.5Z): QUORUM inalcanzable; el colector siguió recibiendo y las 960 escrituras rechazadas quedaron en el diario; tras reiniciar, `nodetool repair --full crypto` y `cb replay` ([`evidence/cassandra_two_nodes_down.txt`](evidence/cassandra_two_nodes_down.txt)) |

**Prueba de carga** ([`evidence/cassandra_load_replay.json`](evidence/cassandra_load_replay.json)): `cb replay` del diario de la sonda de 10 min (25,260 tickers) hacia el keyspace separado `crypto_load` a `LOCAL_QUORUM`, desde un solo cliente Python con concurrencia 128: **1,096.6 escrituras/s**, p50 91 ms, p99 273 ms, 0 fallos, unas 26 veces la tasa de la sonda (42.1 ev/s). Es una prueba de carga con datos de la sonda, no la captura.

**CAP en la práctica:** ante la pérdida de quórum, la escritura en la base eligió consistencia (rechazo) y la ingesta conservó la disponibilidad gracias al diario durable y al *replay*: los 960 faltantes antes del replay coinciden exactamente con los pendientes.

Hallazgo de la prueba de dos nodos: el error final fue `Unauthorized … Cannot achieve consistency level LOCAL_QUORUM`. Con autenticación activa, Cassandra también necesita quórum en `system_auth` para autorizar, así que sin quórum fallan incluso las comprobaciones de permisos, no solo la escritura de datos.

**Alcance de la garantía:** cubre del diario a Cassandra. Una caída abrupta puede perder la cola del diario aún no sincronizada, y la pérdida aguas arriba (Coinbase o red) se mide con la continuidad de `trade_id`; no se afirma «exactamente una vez» ni «sin pérdida» fuera de ese alcance.

---

## Seguridad y control de acceso

| Rol | `crypto` (todas las tablas) | `crypto.collector_status` | Lo usa |
|---|---|---|---|
| `cb_admin` | superusuario | superusuario | `cb setup-db` (esquema, roles) |
| `cb_ingest` | `MODIFY` | `MODIFY` | colector, `cb replay` |
| `cb_analytics` | `SELECT` | `SELECT` | Spark, `cb latest`, `cb reconcile` |
| `cb_monitor` | — | `SELECT` (permiso a nivel de tabla) | monitoreo |

- `cb setup-db` es idempotente: replica `system_auth` a NTS `dc1:3` (con `nodetool repair --full system_auth` en los 3 nodos), crea `cb_admin`, elimina el rol `cassandra`, aplica el esquema y otorga los permisos.
- `cb_ingest` también tiene `MODIFY` sobre `crypto_load`, un keyspace con el mismo esquema reservado para pruebas de carga, para no mezclarlas con la captura real.
- **Verificado:** [`evidence/cassandra_setup_db.json`](evidence/cassandra_setup_db.json) es una re-ejecución idempotente como `cb_admin` y muestra `system_auth` en NTS `dc1:3` y los permisos otorgados. Que el rol por defecto `cassandra` se eliminó, y que su inicio de sesión es **rechazado**, lo verificaron las pruebas de integración contra el clúster académico el 2026-11-23. Desde el 2026-12-12 esas pruebas corren en un clúster desechable (`compose.test.yaml`) con el mismo `cb setup-db`, para que nada que escriba toque los datos académicos.
- **Pruebas negativas** (`uv run python scripts/disposable_cluster.py test`, en el clúster desechable: 5 pasan, 4 negativas de permisos y 1 de ida y vuelta con idempotencia; detalle en [`docs/VERIFICATION.md`](docs/VERIFICATION.md)): `cb_analytics` no puede hacer `INSERT` ni `DROP`; `cb_monitor` y `cb_ingest` no pueden leer los ticks; `cassandra/cassandra` y una contraseña incorrecta son rechazados.
- Sin TLS de cliente (limitación documentada); mitigación: puertos solo en `127.0.0.1`.

---

## Procesamiento con Spark

Spark 3.5 (`apache/spark:3.5.8-scala2.12-java17-python3-ubuntu`, modo `local[*]` en un contenedor de un solo uso) con el **Spark Cassandra Connector 3.5.1** (JAR *assembly* descargado por `scripts/fetch_spark_jars.py` y verificado por SHA-256; sin resolución Maven en tiempo de ejecución).

| Capa | Ruta | Qué hace |
|---|---|---|
| bronze | `data/lake/bronze/` | lectura de `crypto.ticks_by_product_bucket` a `LOCAL_QUORUM`, tal cual |
| silver | `data/lake/silver/` | tipos explícitos (`decimal(38,18)`, timestamps UTC), deduplicación por `(product_id, trade_id)`, banderas de calidad (libro cruzado, precio fuera de `[low_24h, high_24h]`, valores no positivos), enriquecimiento con `reference/assets.csv` |
| quarantine | `data/lake/quarantine/` | filas inutilizables con su motivo; nada se «corrige» inventando valores |
| gold | `data/lake/gold/bars_10s/` | barras de 10 s por producto sobre una rejilla completa: apertura/cierre por operación, máximo/mínimo **muestreados**, número de operaciones, spread relativo; barras sin ticks quedan nulas (sin *forward fill*) |

Conteos de la corrida analizada `collect-20261123T184518Z` ([`results/etl_summary.json`](results/etl_summary.json); Spark 3.5.8, SCC 3.5.1, lectura desde Cassandra, generado 2026-11-23 19:01:50Z): bronze 16,266 (= los 16,266 tickers de la captura) · silver 16,266 · quarantine 0 · duplicados eliminados 0 · banderas de calidad 0 (libro cruzado, precio fuera de 24 h, no positivos) · 366 barras gold de 10 s, 29 vacías (nulas, sin relleno). Silver por producto: BTC-USD 10,915, SOL-USD 1,930, XRP-USD 1,814, ETH-USD 1,486, DOGE-USD 121. Ventana de eventos: 18:45:07Z–18:57:18Z.

`volume_24h` nunca se suma. Respaldo si el conector fallara: `cb export` vuelca la tabla a NDJSON y `etl.py --source ndjson` la procesa con las mismas columnas.

---

## Análisis

`spark_jobs/analytics.py` escribe un CSV por consulta en `results/`; `scripts/plot_results.py` dibuja las gráficas en `docs/img/`. Ventana analizada: 2026-11-23 18:45–18:57 UTC (barras de 10 s; resumen completo en [`results/analytics_summary.md`](results/analytics_summary.md)). Por lo corto de la ventana, toda anualización es ilustrativa y ninguna cifra describe el comportamiento habitual de estos activos.

| # | Consulta | Técnica | Resultado | Hallazgo |
|---|---|---|---|---|
| 1 | Volatilidad realizada | desviación estándar de retornos logarítmicos de 10 s por producto | [`results/q1_volatility.csv`](results/q1_volatility.csv) · [gráfica](docs/img/q1_volatility.png) | BTC-USD el menos volátil (2.31 pb por barra de 10 s; 41 % anualizada ilustrativa) y DOGE-USD el más (4.88 pb; 87 %, con solo 29 retornos); orden: DOGE > SOL (3.91) > XRP (3.62) > ETH (3.01) > BTC; n = 72 retornos salvo DOGE |
| 2 | Correlación de retornos | correlación por pares: cada par usa las barras en que ambos tienen retorno (*inner join* por par, sin *forward fill*) | [`results/q2_correlation.csv`](results/q2_correlation.csv) · [gráfica](docs/img/q2_correlation.png) | co-movimiento alto: BTC–ETH 0.83, ETH–XRP 0.74, BTC–SOL 0.72, ETH–SOL 0.72, BTC–XRP 0.71, XRP–SOL 0.68 (n = 72 por par); pares con DOGE 0.47–0.60 (n = 29). Descriptivo; a 10 s el efecto Epps tiende a subestimar la correlación |
| 3 | Movimientos abruptos | z-score de cada retorno contra la ventana previa (funciones de ventana), ranking | [`results/q3_abrupt_moves.csv`](results/q3_abrupt_moves.csv) · [gráfica](docs/img/q3_abrupt_moves.png) | **0 movimientos abruptos** con el umbral \|z\| > 3 entre los 217 retornos evaluados (de 317: los primeros 20 retornos de cada activo, 100 en total, no tenían historia mínima y no se evaluaron; ventana de hasta 30 previos). Los mayores: XRP-USD \|z\| 2.58 (18:52:40Z) y BTC-USD 2.55 (18:56:00Z); el CSV lista los 10 mayores como contexto |
| 4 | Spread relativo bid-ask | `(best_ask − best_bid) / mid` en puntos base, contra volatilidad | [`results/q4_spread_vs_vol.csv`](results/q4_spread_vs_vol.csv) · [gráfica](docs/img/q4_spread_vs_vol.png) | media / mediana / p95 en pb: BTC 0.168 / 0.003 / 0.68, ETH 0.79 / 0.69 / 1.84, XRP 1.69 / 1.05 / 3.16, SOL 1.92 / 1.37 / 4.09, DOGE 3.87 / 3.50 / 5.26. Spread medio y volatilidad correlacionan 0.984 entre los 5 activos (n = 5, descriptivo). La mediana de BTC es casi 0 porque 5,415 de 10,915 cotizaciones tenían un spread de un tick (0.01 USD) |
| 5 | Tendencia SMA/EMA | cruces de media móvil simple y exponencial; regímenes alcista/bajista | [`results/q5_crossovers.csv`](results/q5_crossovers.csv) · [gráfica](docs/img/q5_sma_crossover.png) | cruces SMA 6 vs 18 barras: BTC 7 (3 al alza, 4 a la baja), ETH 5, SOL 3, DOGE 3, XRP 2. XRP-USD estuvo en régimen alcista 42 de 56 barras y SOL-USD bajista 38 de 56; BTC-USD, sin tendencia clara |

---

## Trazabilidad

Un evento real se sigue de punta a punta: línea del diario NDJSON (payload exacto) → fila en Cassandra (`product_id`, `bucket_start`, `trade_id`, `raw_json` intacto) → fila silver (tipada, con banderas) → barra gold de 10 s → métrica analítica → interpretación. El recorrido con un evento concreto, elegido de forma reproducible por `spark_jobs/trace.py` (la operación que fija el cierre de la barra mediana de BTC-USD), está en [`docs/TRACE.md`](docs/TRACE.md):

| Paso | Evidencia para BTC-USD, `trade_id` 1144508450 |
|---|---|
| Diario NDJSON | línea 12354 del diario de la captura (`received_at` 18:52:49.984971Z, `connection` 1); su `raw` es idéntico, carácter por carácter, al `raw_json` de Cassandra; llegó 47.5 ms después del `time` del evento. El `heartbeat` de la línea 12359 trae `last_trade_id` = 1144508450 |
| Payload crudo | `price` "61285.26", `time` 2026-11-23T18:52:49.937467Z, guardado tal cual en `raw_json` |
| Cassandra / bronze | partición `(BTC-USD, 18:45:00)`, `received_at` 18:52:49.984Z, `ingest_run_id` `collect-20261123T184518Z` |
| Silver | `decimal(38,18)` 61285.26 sin pasar por `float`; `event_time` con µs desde `event_time_us`; 0 banderas; enriquecido como Bitcoin, *store of value* |
| Gold | es el `close` de la barra 18:52:40 (253 ticks, cobertura 1.0); log-retorno −0.000467 |
| Métrica | aporta el 6.19 % de la varianza muestral de los 72 retornos de BTC-USD (Q1) |
| Interpretación | en esa barra SMA6 61318.27 < SMA18 61340.34: régimen bajista (Q5) |

---

## Tablero de demostración

`bash scripts/dashboard.sh` abre un tablero local (de **solo lectura** salvo en el modo opt-in `grabar`, que puede lanzar una grabación real de 2–60 min) en http://localhost:8501, en **modo grabado** por omisión (no usa la red; funciona desde un clon limpio). `bash scripts/dashboard.sh vivo` intenta Cassandra y `bash scripts/dashboard.sh revisar` hace la revisión previa. Cuatro páginas, una pregunta cada una, con lo principal en una pantalla de 1920 × 1080 y lo técnico en expansores:

- **01 Mercado** («¿Qué datos estamos capturando?»): los 5 activos indexados a su primer cierre, los ticks por barra y un riel con eventos, ventana y parte de cada activo; si Cassandra responde, el estado vivo primero.
- **02 Resiliencia** («¿Qué pasa cuando falla Cassandra?»): tres escenarios registrados (3, 2 y 1 nodos arriba), `960 → 0` tras replay y la línea de tiempo de los dos experimentos; el paso a paso y la reconciliación por producto, bajo demanda.
- **03 Spark** («¿Cómo convertimos datos crudos en información?»): las capas bronze → silver → gold, dos hallazgos (spread contra volatilidad; Q3 con su alcance) y Q1–Q5 en pestañas.
- **04 Trazabilidad** («¿Podemos seguir un evento de punta a punta?»): el recorrido de la operación verificada, de Coinbase a dos métricas de Spark, y un explorador para otros eventos.

La cabecera distingue **EN VIVO**, **CONECTADO · <señal que falta>** y **GRABADO**. Sin `.env`, todo es histórico salvo el sondeo TCP de los nodos; en modo grabado no se toca la red. Cada frase con cifras se deriva de `results/` y `evidence/` (`dashboard/claims.py`). Detalles, fuentes, presupuestos de latencia y límites: [`docs/DASHBOARD.md`](docs/DASHBOARD.md). Narrativa de 3–5 min, respaldo y lista de ensayo: [`docs/DEMO_DASHBOARD.md`](docs/DEMO_DASHBOARD.md). Desde el 2026-12-17 hay un selector de corrida: la captura de 12 min del 23 nov, una captura de 1 h del 17 dic (`collect-20261217T170221Z`, 141 828 tickers, reconcile 141 827/141 827) y dos grabaciones de 2 min hechas desde el tablero; cada una con su bundle de Spark en `runs/` (ver `docs/VERIFICATION.md` §11h).

![Tablero en modo grabado, página 02 Resiliencia (captura del 2026-12-15)](docs/img/dashboard_v3_resiliencia.png)

---

## Reproducción

Requisitos: Docker con Compose v2, [`uv`](https://docs.astral.sh/uv/) y memoria suficiente para tres nodos Cassandra. Todo se ejecuta desde la raíz del repositorio.

| Paso | Comando | Estado |
|---|---|---|
| Entorno Python reproducible | `uv sync` | verificado |
| Pruebas sin infraestructura | `uv run pytest` (por omisión excluye `integration`, `live_readonly` y `spark`) | verificado el 2026-12-13: 466 pasan con `--group dashboard`, sin necesitar daemon Docker (ver `docs/VERIFICATION.md`) |
| Pruebas de integración (escriben) | `uv run python scripts/disposable_cluster.py up`, luego `uv run python scripts/disposable_cluster.py test` y al final `… down` (nunca `docker compose -f compose.test.yaml` a mano: sin el proyecto fijo, un `COMPOSE_PROJECT_NAME` heredado lo apuntaría al clúster académico) | verificado el 2026-12-12: 5 pasan en el clúster desechable `cb-test-cassandra` (127.0.0.1:19141, datos en tmpfs). Antes del 2026-12-12 corrían contra el clúster académico |
| Medir el stream | `uv run cb probe --seconds 600` | verificado |
| Contraseñas | `cp .env.example .env` y editar (o generar valores aleatorios) | verificado: en esta entrega se usaron contraseñas aleatorias, en un `.env` no versionado |
| Clúster Cassandra | `docker compose up -d --wait` | verificado |
| Roles y esquema | `uv run cb setup-db` | verificado |
| Captura real (12 min) | `uv run cb collect --seconds 720` | verificado |
| Respaldo NDJSON para Spark | `uv run cb export` | verificado: 16 505 filas de todas las corridas (`evidence/export_check.json`): 16 266 de la captura, 237 de la prueba de humo y 2 filas `ZZTEST-USD` de dos ejecuciones de las pruebas de integración. Spark no lo usó: leyó vía SCC. |
| Reenviar pendientes | `uv run cb replay --journal data/journal/<corrida>` | verificado |
| Conciliar diario vs Cassandra | `uv run cb reconcile --journal data/journal/<corrida>` | verificado |
| Último precio | `uv run cb latest --products BTC-USD` | verificado |
| Latencia del último precio | `uv run cb latest --bench 200` | verificado |
| Estado del clúster | `docker exec cb-cassandra-1 nodetool status` | verificado |
| JAR del conector | `uv run python scripts/fetch_spark_jars.py` | verificado |
| ETL | `CB_UID=$(id -u) CB_GID=$(id -g) docker compose -f compose.spark.yaml run --rm spark /opt/spark/bin/spark-submit --driver-memory 2g --jars jars/spark-cassandra-connector-assembly_2.12-3.5.1.jar spark_jobs/etl.py` | verificado |
| Análisis | igual que el ETL, con `spark_jobs/analytics.py` | verificado |
| Traza | igual que el ETL, con `spark_jobs/trace.py` | verificado |
| Gráficas | `uv run --with matplotlib --with pandas python scripts/plot_results.py --results results --img docs/img` | verificado |
| Tablero de demostración | `bash scripts/dashboard.sh` (grupo uv `dashboard`) | verificado (ver `docs/VERIFICATION.md` #11) |

---

## Matriz requisito → evidencia

El estado vigente y los comandos con su salida están en [`docs/VERIFICATION.md`](docs/VERIFICATION.md); esta tabla resume.

| # | Requisito | Evidencia | Estado |
|---|---|---|---|
| 1 | Stream real, ≥10 atributos, ≥1 ev/s | [`evidence/probe_20261123T163130Z.json`](evidence/probe_20261123T163130Z.json): 16 atributos + `type`, 42.1 ev/s | passed |
| 2 | NoSQL distribuida con replicación y sharding | [`evidence/cassandra_distribution.txt`](evidence/cassandra_distribution.txt): 3 nodos UN, NTS `dc1:3`, réplicas en 3 nodos; [`evidence/cassandra_node_down.txt`](evidence/cassandra_node_down.txt): escrituras a QUORUM sin pendientes con un nodo DN | passed |
| 3 | Procesamiento OLAP | [`results/etl_summary.json`](results/etl_summary.json): Spark 3.5.8 + SCC 3.5.1 leyó Cassandra y escribió Parquet bronze/silver/gold | passed |
| 4 | Controles de acceso | [`evidence/cassandra_setup_db.json`](evidence/cassandra_setup_db.json): roles y permisos; login de `cassandra` rechazado; `uv run python scripts/disposable_cluster.py test`: 5 pruebas pasan (4 negativas de permisos) | passed |
| 5 | Ingesta directa del stream | [`evidence/collect_20261123T184518Z.json`](evidence/collect_20261123T184518Z.json): 12 min del WebSocket en vivo, 16,266 tickers válidos escritos a `LOCAL_QUORUM` (tras *replay*, [`evidence/reconcile_capture.json`](evidence/reconcile_capture.json)) | passed |
| 6 | Consultas operativas | [`evidence/cassandra_latest_latency.json`](evidence/cassandra_latest_latency.json): último precio p50 7.1 ms / p99 19.9 ms a `LOCAL_QUORUM` (n = 1,000) | passed |
| 7 | Rendimiento medido y resiliencia | sonda 42.1 ev/s; captura de 12 min 22.6 ev/s con escritura p50 7.1 ms; carga 1,096.6 escrituras/s ([`evidence/cassandra_load_replay.json`](evidence/cassandra_load_replay.json)); un nodo caído sin pendientes; dos nodos caídos → 960 pendientes recuperados por `cb replay`; `cb reconcile` 0 faltantes | passed |
| 8 | Limpieza, enriquecimiento, transformación | silver tipado y deduplicado (16,266 filas, 0 duplicados, 0 en cuarentena), enriquecido con `reference/assets.csv`; 366 barras gold | passed |
| 9 | ≥5 consultas analíticas complejas | `results/q1…q5*.csv`, `docs/img/q*.png`, [`results/analytics_summary.md`](results/analytics_summary.md) | passed |
| 10 | Trazabilidad evento crudo → información | [`docs/TRACE.md`](docs/TRACE.md): `trade_id` 1144508450 de `raw_json` a Q1 y Q5 | passed |

---

## Limitaciones

- **Ventana de captura corta** (12 min, 16,266 tickers): volatilidades anualizadas y correlaciones son ilustrativas, no estimaciones estables; no hay conclusiones de estacionalidad.
- **Tickers muestreados:** el canal `ticker` puede agrupar operaciones en cascada; por eso máximo y mínimo de las barras se etiquetan como *muestreados* y no publicamos VWAP como dato exacto.
- **Un solo host Docker:** los 3 nodos comparten máquina, disco y red; no son dominios de falla reales. La prueba de nodo caído demuestra el quórum, no tolerancia a fallas de hardware.
- **Arranque del clúster:** en el primer arranque, un *healthcheck* basado solo en `nodetool statusbinary` dejó que los nodos se unieran a la vez y el anillo se partió; se corrigió exigiendo que cada nodo esté **UN** antes de arrancar el siguiente. El arranque en frío depende de ese orden.
- **RF = número de nodos:** cada nodo guarda todo; el sharding no reduce almacenamiento por nodo con 3 nodos.
- **Sin TLS de cliente** ni cifrado en reposo; mitigado solo con puertos en `127.0.0.1`.
- **Muestra desigual:** DOGE-USD tuvo 121 tickers y solo 29 retornos de 10 s (frente a 72 de los demás); sus cifras de Q1, Q2 y Q5 son indicativas.
- **Latencia con reloj local:** incluye el desfase del reloj del host; no se sincronizó contra NTP.
- **Una sola fuente:** precios de Coinbase, no del mercado global.
- **`side`** no se usa en el análisis: su significado como lado agresor no se verificó.
- **Spark en modo `local[*]`:** un contenedor, no un clúster Spark; el conector sí lee la tabla en paralelo por rangos de tokens.

---

## Estructura del repositorio

```
├── README.md                  este documento
├── compose.yaml               clúster Cassandra propio (cb-cassandra-1..3)
├── compose.spark.yaml         contenedor Spark 3.5 de un solo uso
├── docker/cassandra/          imagen Cassandra 5.0.9 con autenticación y autorización
├── cql/schema.cql             keyspace y tablas
├── src/coinbase_pipeline/     colector y CLI `cb` (probe, setup-db, collect, replay, reconcile, export, latest)
├── spark_jobs/                etl.py (bronze → silver → gold), analytics.py (Q1–Q5), common.py
├── dashboard/                 tablero Streamlit de solo lectura (app, data, runtime, components, views/)
├── scripts/                   fetch_spark_jars.py, plot_results.py, dashboard.sh
├── reference/assets.csv       metadata de los activos (con fuente por fila)
├── tests/                     pruebas unitarias, de propiedades, de contrato y del tablero
├── evidence/                  JSON/TXT pequeños de corridas reales
├── results/                   CSV de los análisis
├── docs/                      ARCHITECTURE, VERIFICATION, TRACE, DASHBOARD, img/, provenance/,
│                              coinbase_monitor.pptx (presentación) y GUION.md (guion)
└── data/                      diario y lago Parquet (no versionado)
```

---

## Créditos

- **Equipo:** Tamara Terroba Schnaas y Fernando Villalobos Betancourt.
- **Curso:** Bases de Datos No Relacionales, ITAM, otoño 2026; profesor Marco Vasquez Bletran.
- **Datos:** Coinbase Exchange, feed público de mercado.
- **Software:** Apache Cassandra, Apache Spark, Spark Cassandra Connector (DataStax), DataStax Python Driver, `websockets`, `uv`.
- **Punto de partida:** el código inicial proporcionado se documenta en [`docs/provenance/STARTER.md`](docs/provenance/STARTER.md).
