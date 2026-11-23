> **Documento histórico (superado).** Este plan del 19 de noviembre de 2026 registra la migración de Binance a Coinbase y se conserva sin cambios como antecedente. El diseño vigente está en [`README.md`](../README.md) y [`docs/ARCHITECTURE.md`](ARCHITECTURE.md); el estado verificado, en [`docs/VERIFICATION.md`](VERIFICATION.md). Donde este documento contradiga a esos, prevalecen ellos.

# Plan técnico · Binance → Coinbase Exchange · 19 noviembre 2026

## Alcance comprobado vs pendiente

**Comprobado en documentación oficial:** el WebSocket público Coinbase Exchange `ticker`, 17 campos en el ejemplo oficial, conexión sin API key, suscripción por `product_ids`, actualizaciones por actividad de trading. `ticker_batch` emite a intervalos de 5 segundos cuando hay cambios. La documentación advierte que el feed puede tener mensajes perdidos o fuera de orden.

**No comprobado por este paquete:** caudal real en la ubicación del equipo, disponibilidad de cada par, conectividad de WSL/campus, estado de los contenedores Docker, permisos del repo privado, funcionamiento de Cassandra/Spark, y pruebas de falla. No fabricar tasas ni evidencias.

## Qué cambia respecto del entregable anterior

| Aspecto | Antes | Después |
|---|---|---|
| Proveedor | Binance spot | Coinbase Exchange public feed |
| Endpoint | `stream.binance.com` | `wss://ws-feed.exchange.coinbase.com` |
| Suscripción | `<símbolo>@ticker` en URL | JSON `{"type":"subscribe", "product_ids":["BTC-USD"], "channels":["ticker"]}` |
| Identificador | `BTCUSDT` | `BTC-USD` (cotización USD, no USDT) |
| Timestamp | E/O/C epoch ms | `time` ISO 8601 UTC + `received_at_utc` para latencia |
| Volumen | volumen base / quote, 24 h | `volume_24h` (base), `volume_30d`, `last_size` |
| Dedupe | Por timestamp+símbolo, ajustar por formato | `product_id` + `trade_id` para ticker, conservar `sequence` informativo |
| Fuente del spread | bid/ask del ticker | `best_ask - best_bid` |
| Frecuencia | Intervalo programado (según handoff) | Impulsada por operaciones del mercado; validar empiricamente |

## Modelo CQL preliminar (sujeto a revisión del clúster)

Usar `NetworkTopologyStrategy` con RF 3 si los 3 nodos están en el mismo datacenter declarado. No aplicar sin confirmar `DESCRIBE CLUSTER`, topología y roles habilitados.

```sql
CREATE KEYSPACE crypto_stream
WITH replication = {'class': 'NetworkTopologyStrategy', 'datacenter1': 3};

CREATE TABLE crypto_stream.ticker_by_product_hour (
  product_id text,
  event_day date,
  event_hour tinyint,
  event_time timestamp,
  trade_id bigint,
  sequence_id bigint,
  price decimal,
  open_24h decimal,
  volume_24h decimal,
  low_24h decimal,
  high_24h decimal,
  volume_30d decimal,
  best_bid decimal,
  best_bid_size decimal,
  best_ask decimal,
  best_ask_size decimal,
  last_size decimal,
  side text,
  received_at timestamp,
  raw_json text,
  PRIMARY KEY ((product_id, event_day, event_hour), event_time, trade_id)
) WITH CLUSTERING ORDER BY (event_time DESC, trade_id DESC);
```

La partición por **producto + día + hora** evita particiones gigantes si el ticker se acelera. La consulta 'último precio' usa la partición UTC actual y `LIMIT 1`, y si está vacía busca la hora anterior; **no** se hace un scan global. El ID de operación permite idempotencia de escrituras repetidas del mismo ticker. Para datos en los que falte `trade_id`, se debe registrar incidente de validación, no inventar el identificador.

## Arquitectura mínima defendible

```mermaid
flowchart LR
    A[Coinbase Exchange WS ticker] --> B[Python collector + validate]
    B --> C[(Cassandra x3: datos crudos + consulta operativa)]
    C --> D[Spark distributed jobs]
    E[Metadata estática de activos] --> D
    D --> F[(Parquet / Lakehouse analítico)]
    F --> G[5 consultas y visualizaciones]
```

Se debe comprobar la integración Spark↔Cassandra (jar/connector y compatibilidad con Spark 3.5 / Scala 2.12) antes de elegir el mecanismo definitivo de lectura. Alternativamente se puede exportar a Parquet, pero el origen auditable sigue siendo Cassandra. Evitar construir Kafka, Redis y un dashboard si no los pide el profesor.

**CAP:** Cassandra admite niveles ajustables de consistencia. Una escritura con `LOCAL_ONE` favorece disponibilidad frente a la partición, a costa de exposición a lecturas antiguas y de menor confirmación de réplicas. `LOCAL_QUORUM` con RF=3 soporta falla de un nodo, pero no mantiene operaciones en una partición minoritaria. Documentar y probar la configuración elegida; no afirmar que Cassandra es 'AP' sin calificar nivel de consistencia y comportamiento bajo particiones.

## Etapas de implementación

1. **Validar stream y cambiar etapa 1:** correr la prueba de 2 y 5 minutos, guardar evidencias reales, revisar schema, actualizar README y reemplazar la presentación de Binance. Comprobar acceso del profesor y permisos.
2. **Infraestructura:** verificar clúster existente del curso antes de iniciar/recrear. Crear keyspace y tablas, validar NTS/RF, roles de mínima autorización para escritura y lectura, capturar `nodetool status` y diagrama.
3. **Consumidor:** flujo WebSocket → cola acotada → inserción idempotente a Cassandra, reconexión, observabilidad y retención/replay local **si se implementa** (spool durable). Capturar contadores received, attempted, acknowledged, failed, retried y pendientes; no prometer 0 pérdida sin prueba de fallos. `ticker` no es un historial completo de todos los trades.
4. **Analytics:** limpieza de registros inválidos, casting decimal/UTC, deduplicación por `(product_id, trade_id)`, join metadata, velas OHLC por minuto/hora y materialización Parquet. Las velas son **muestreadas del ticker**, no necesariamente candlesticks oficiales completos si Coinbase agrupa o pierde trades.
5. **Cinco consultas:** volatilidad realizada por ventana; correlación de rendimientos alineados temporalmente contra BTC; volumen de `last_size` por categoría (definir si representa operaciones agregadas); alertas de cambios porcentuales; spread relativo y distribución temporal. Un sixth: tendencia usando medias móviles. Evitar sumar `volume_24h` en cada tick (es una métrica móvil acumulada y generaría doble conteo).
6. **Resiliencia y presentación:** prueba controlada apagando un nodo, capturar tiempos/contador de errores y recuperación, usar casos con métricas reales y diagramas + traza crudo → normalizado → enriquecido → agregado → decisión.

## Criterios de salida para dar por lista cada etapa

- **Fuente:** >= 1 evento/s medido durante una ventana identificada; >= 10 campos **reales** por evento; conexión estable o fallas cuantificadas.
- **Operativa:** escritura/lectura comprobada, evidencia de RF/particiones y control de accesos.
- **Carga:** demostrar numéricamente `recibidos`, `acknowledged`, `pendientes`, `fallidos`, `duplicados` tras un ciclo completo y definir el alcance de 'sin pérdida'.
- **Falla:** verificar continuidad/recuperación y registrar degradación sin ocultarla.
- **Analytics:** resultados reproducibles a partir de capturas reales, sin duplicar volumen 24h ni usar ejemplos sintéticos como hallazgos.

## Fuentes

- Profesor, `Proyecto Final(1).pdf`, páginas 1 a 4, entregado por el equipo.
- Handoff, `handoff.md`, estado al 12 octubre 2026.
- https://docs.cdp.coinbase.com/exchange/websocket-feed/overview
- https://docs.cdp.coinbase.com/exchange/websocket-feed/channels
- https://docs.cdp.coinbase.com/exchange/websocket-feed/best-practices
- https://docs.bitso.com/bitso-api/docs/general
- https://docs.bitso.com/bitso-api/docs/trades-channel
