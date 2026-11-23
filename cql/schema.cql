-- Esquema del keyspace operativo. Lo aplica `cb setup-db` (idempotente: IF NOT EXISTS).
-- RF=3 en dc1: cada fila vive en los tres nodos; LOCAL_QUORUM (2 de 3) tolera un nodo caído.
CREATE KEYSPACE IF NOT EXISTS crypto
  WITH replication = {'class': 'NetworkTopologyStrategy', 'dc1': 3};

-- Consulta principal: «ticks de un producto en una ventana de tiempo», más reciente primero.
-- La partición (product_id, bucket_start de 15 min) reparte la escritura entre nodos y acota el
-- tamaño de cada partición; trade_id en la clave hace la escritura idempotente: reenviar el mismo
-- evento (replay, ticker repetido tras reconexión) sobrescribe la misma fila con los mismos valores.
CREATE TABLE IF NOT EXISTS crypto.ticks_by_product_bucket (
  product_id     text,
  bucket_start   timestamp,
  event_time     timestamp,
  trade_id       bigint,
  event_time_us  bigint,      -- `timestamp` de Cassandra solo guarda milisegundos
  sequence       bigint,
  price          decimal,
  best_bid       decimal,
  best_ask       decimal,
  best_bid_size  decimal,
  best_ask_size  decimal,
  last_size      decimal,
  side           text,
  open_24h       decimal,
  volume_24h     decimal,     -- métrica móvil de 24 h: nunca se suma entre ticks
  low_24h        decimal,
  high_24h       decimal,
  volume_30d     decimal,
  raw_json       text,        -- payload exacto de Coinbase
  received_at    timestamp,   -- procedencia: hora local de recepción
  connection     int,
  ingest_run_id  text,
  PRIMARY KEY ((product_id, bucket_start), event_time, trade_id)
) WITH CLUSTERING ORDER BY (event_time DESC, trade_id DESC);

-- Estado vivo del colector; `cb_monitor` solo puede leer esta tabla.
CREATE TABLE IF NOT EXISTS crypto.collector_status (
  collector_id  text PRIMARY KEY,
  run_id        text,
  updated_at    timestamp,
  received      bigint,
  valid         bigint,
  rejected      bigint,
  written       bigint,
  pending       bigint,
  queue_depth   int,
  reconnects    int
);
