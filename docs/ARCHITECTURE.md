# Arquitectura

Monitor de mercado cripto: **Coinbase Exchange WebSocket → colector Python → Cassandra (3 nodos, RF=3) → Spark 3.5 → Parquet → análisis**. Este documento describe componentes y responsabilidades; las cifras verificadas están en [`VERIFICATION.md`](VERIFICATION.md) y el resumen general en el [`README.md`](../README.md).

## Vista general

```mermaid
flowchart LR
    subgraph Fuente
        CB["Coinbase Exchange<br/>wss://ws-feed.exchange.coinbase.com<br/>ticker + heartbeat"]
    end
    subgraph Host["Host: uv run cb ..."]
        FEED["feed.py<br/>lector WebSocket, reconexión"]
        VAL["ticker.py / continuity.py<br/>validación, huecos de trade_id"]
        JR[("journal.py<br/>diario NDJSON")]
        Q["cola asyncio acotada"]
        ST["store.py<br/>escritor async, INSERT preparado"]
        OPS["ops.py<br/>replay · reconcile · export · latest"]
    end
    subgraph Compose["compose.yaml: coinbase-pipeline"]
        C1[("cb-cassandra-1<br/>:19041")]
        C2[("cb-cassandra-2<br/>:19042")]
        C3[("cb-cassandra-3<br/>:19043")]
    end
    subgraph Spark["compose.spark.yaml: un solo uso"]
        ETL["spark_jobs/etl.py<br/>bronze → silver → gold"]
        AN["spark_jobs/analytics.py<br/>Q1–Q5"]
    end
    CB --> FEED --> VAL
    VAL -->|"primero"| JR
    VAL -->|"después"| Q --> ST
    ST -->|"LOCAL_QUORUM"| C1
    C1 <--> C2 <--> C3 <--> C1
    JR --> OPS --> C1
    C1 -->|"SCC 3.5.1"| ETL --> LAKE[("data/lake/<br/>Parquet")] --> AN
    AN --> RES["results/*.csv"] --> PLOT["scripts/plot_results.py"] --> IMG["docs/img/*.png"]
```

## Componentes y responsabilidades

| Componente | Archivo(s) | Responsabilidad | No hace |
|---|---|---|---|
| Lector del feed | `src/coinbase_pipeline/feed.py` | Conecta, se suscribe a `ticker` + `heartbeat`, reconecta con *backoff* exponencial con *jitter* | No espera a la base: Coinbase desconecta a los consumidores lentos |
| Validación | `ticker.py`, `continuity.py` | Valida campos requeridos, decimales estrictos y tiempo con zona; mide huecos, duplicados y desorden de `trade_id` por producto, contrastados con `heartbeat.last_trade_id` | No rellena faltantes con cero ni inventa campos |
| Diario | `journal.py` | Escribe cada frame (`received_at`, `connection`, `raw`) antes de encolarlo; fuente de verdad de lo recibido | No transforma el payload |
| Escritor | `store.py`, `collector.py` | Cola acotada → `execute_async` con sentencia preparada idempotente a `LOCAL_QUORUM`; actualiza `collector_status` | No descarta en silencio: si falla, el frame queda pendiente en el diario |
| Operación | `ops.py`, `cli.py` | `cb replay` (reenvío idempotente), `cb reconcile` (diario vs Cassandra), `cb export` (respaldo NDJSON), `cb latest` (≤2 lecturas puntuales), `cb setup-db` (roles y esquema) | — |
| Cassandra | `compose.yaml`, `docker/cassandra/`, `cql/schema.cql` | 3 nodos 5.0.9 en `dc1`, keyspace `crypto` con NTS `dc1:3`, `PasswordAuthenticator` + `CassandraAuthorizer` | No usa la infraestructura del curso (`labs-setup`) |
| ETL | `spark_jobs/etl.py`, `common.py` | Lee con el Spark Cassandra Connector 3.5.1 (rol `cb_analytics`), escribe bronze, silver, quarantine y gold (barras de 10 s) | No hace *forward fill* ni suma `volume_24h` |
| Análisis | `spark_jobs/analytics.py`, `scripts/plot_results.py` | Q1 volatilidad, Q2 correlación, Q3 movimientos abruptos, Q4 spread relativo, Q5 cruce SMA/EMA → CSV y PNG | — |

## Modelo de datos

```mermaid
erDiagram
    TICKS_BY_PRODUCT_BUCKET {
        text product_id PK "partición"
        timestamp bucket_start PK "partición, cubeta de 15 min"
        timestamp event_time PK "agrupamiento DESC"
        bigint trade_id PK "agrupamiento DESC"
        bigint event_time_us
        decimal price
        decimal best_bid
        decimal best_ask
        text raw_json "payload exacto"
        timestamp received_at "procedencia"
        text ingest_run_id "procedencia"
    }
    COLLECTOR_STATUS {
        text collector_id PK
        bigint received
        bigint written
        bigint pending
        int reconnects
    }
```

- Identidad del evento `(product_id, trade_id)`; la escritura es idempotente.
- Último precio: cubeta actual `LIMIT 1` y, si está vacía, la anterior (≤2 lecturas puntuales).
- Esquema completo en [`cql/schema.cql`](../cql/schema.cql).

## Escritura con un nodo caído y recuperación por diario

Nota: los 3 nodos comparten un host Docker, así que la prueba demuestra el comportamiento del quórum, no tolerancia a fallas de hardware.

```mermaid
stateDiagram-v2
    [*] --> Recibido: frame del WebSocket
    Recibido --> EnDiario: append NDJSON
    EnDiario --> Encolado: hay espacio en la cola
    EnDiario --> Pendiente: cola llena
    Encolado --> Escrito: QUORUM confirma (2 de 3)
    Encolado --> Pendiente: Cassandra no responde
    Pendiente --> Escrito: cb replay (idempotente)
    Escrito --> Conciliado: cb reconcile
    Conciliado --> [*]
```

## Consistencia por operación

| Operación | Rol | Consistencia | Razón |
|---|---|---|---|
| INSERT de ticks | `cb_ingest` | `LOCAL_QUORUM` | tolera un nodo caído; ante partición, la minoría rechaza (consistencia) |
| `cb latest` | `cb_analytics` | `LOCAL_QUORUM` (o `LOCAL_ONE` para comparar) | W + R = 4 > 3: lectura de la última escritura confirmada |
| Lectura de Spark | `cb_analytics` | `LOCAL_QUORUM` | no perder filas si un nodo no recibió *hints* |
| Estado del colector | `cb_monitor` | — | solo `SELECT` sobre `collector_status` |

## Capas del lago

```mermaid
flowchart LR
    B["bronze<br/>tal cual"] --> S["silver<br/>decimal, UTC, dedup, banderas, assets.csv"]
    S --> Q["quarantine<br/>fila + motivo"]
    S --> G["gold<br/>barras de 10 s, rejilla completa"]
    G --> R["Q1–Q5"]
```

## Decisiones de infraestructura

- Proyecto Compose propio (`coinbase-pipeline`), contenedores `cb-*`, puertos 19041–19043 solo en `127.0.0.1`; no comparte nombres ni puertos con el curso.
- Spark 3.5 (no 4.x) porque el conector oficial de Cassandra no tiene versión para Spark 4; el JAR *assembly* se verifica por SHA-256 y no hay resolución Maven en tiempo de ejecución.
- Spark corre en modo `local[*]` con red del host, porque los nodos anuncian `127.0.0.1:<puerto>`.
- Sin Kafka, Redis ni servicios extra: el diario NDJSON cumple el papel de búfer durable (KISS).
