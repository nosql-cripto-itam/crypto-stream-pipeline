# Traza de linaje de un evento (BTC-USD, trade_id 1144508450)

Generado por `spark_jobs/trace.py` sobre el lago `data/lake` (fuente: **cassandra**,
Spark 3.5.8). La operación elegida es la que fija el **cierre** de la barra
mediana (en el tiempo) de BTC-USD que tiene retorno y SMA lenta definidos, para no escoger un caso a mano.

## 0. Línea del diario durable del colector (lo «recibido»)

Archivo `data/journal/capture-*/20261123T18.ndjson`, línea 12354 (no versionado, porque `data/` está en `.gitignore`). La procedencia (`received_at`, `connection`) va aparte del payload. `raw` es el texto exacto de Coinbase, y al compararlo carácter por carácter con el `raw_json` leído de Cassandra (sección 1) resultó **idéntico**. Llegó 47.5 ms después del `time` del evento.

```json
{"received_at":"2026-11-23T18:52:49.984971+00:00","connection":1,"raw":"{\"type\":\"ticker\",\"sequence\":140116589279,\"product_id\":\"BTC-USD\",\"price\":\"61285.26\",\"open_24h\":\"60667.55\",\"volume_24h\":\"16014.77465566\",\"low_24h\":\"60286.92\",\"high_24h\":\"64533.96\",\"volume_30d\":\"307430.45785062\",\"best_bid\":\"61285.25\",\"best_bid_size\":\"0.00032678\",\"best_ask\":\"61285.26\",\"best_ask_size\":\"0.19221200\",\"side\":\"buy\",\"time\":\"2026-11-23T18:52:49.937467Z\",\"trade_id\":1144508450,\"last_size\":\"0.00001899\"}"}
```

En la línea 12359 del mismo diario, el `heartbeat` de BTC-USD a las 18:52:50Z trae `last_trade_id` = 1144508450, lo que confirma que esta era la última operación de Coinbase en ese instante. Que no falten operaciones intermedias se sostiene en otra evidencia: la cobertura de 1.0 de su barra (§4) y los 0 huecos de `trade_id` del colector (`evidence/collect_20261123T184518Z.json`). Ambas se limitan a lo que Coinbase entregó por el canal `ticker`.

## 1. Payload crudo de Coinbase (`raw_json`, guardado tal cual en Cassandra)

```json
{"type":"ticker","sequence":140116589279,"product_id":"BTC-USD","price":"61285.26","open_24h":"60667.55","volume_24h":"16014.77465566","low_24h":"60286.92","high_24h":"64533.96","volume_30d":"307430.45785062","best_bid":"61285.25","best_bid_size":"0.00032678","best_ask":"61285.26","best_ask_size":"0.19221200","side":"buy","time":"2026-11-23T18:52:49.937467Z","trade_id":1144508450,"last_size":"0.00001899"}
```

## 2. Fila en Cassandra / bronze (`crypto.ticks_by_product_bucket`)

Clave primaria `((product_id, bucket_start), event_time, trade_id)`; bronze es la lectura del
conector sin transformar.

| columna | valor |
|---|---|
| `product_id` | `BTC-USD` |
| `bucket_start` | `2026-11-23T18:45:00` |
| `event_time` | `2026-11-23T18:52:49.937000` |
| `trade_id` | `1144508450` |
| `event_time_us` | `1795459969937467` |
| `price` | `61285.260000000000000000` |
| `received_at` | `2026-11-23T18:52:49.984000` |
| `connection` | `1` |
| `ingest_run_id` | `collect-20261123T184518Z` |

## 3. Silver (tipos explícitos, deduplicado, banderas y enriquecimiento)

`price` del payload `61285.26` → silver `decimal(38,18)` `61285.260000000000000000` (mismo valor, sin pasar por float).
`event_time` se reconstruye desde `event_time_us` porque `timestamp` de Cassandra solo guarda milisegundos;
el campo `time` del payload es `2026-11-23T18:52:49.937467Z`.

| columna | valor |
|---|---|
| `product_id` | `BTC-USD` |
| `trade_id` | `1144508450` |
| `event_time` | `2026-11-23T18:52:49.937467` |
| `event_time_us` | `1795459969937467` |
| `sequence` | `140116589279` |
| `price` | `61285.260000000000000000` |
| `best_bid` | `61285.250000000000000000` |
| `best_ask` | `61285.260000000000000000` |
| `last_size` | `0.000018990000000000` |
| `side` | `buy` |
| `mid` | `61285.255000000000000000` |
| `rel_spread_bps` | `0.00163171386004676` |
| `flag_crossed_quote` | `False` |
| `flag_price_outside_24h` | `False` |
| `flag_nonpositive_quote` | `False` |
| `asset_name` | `Bitcoin` |
| `category` | `store of value` |
| `received_at` | `2026-11-23T18:52:49.984000` |
| `connection` | `1` |
| `ingest_run_id` | `collect-20261123T184518Z` |

## 4. Gold: su barra de 10 s

La operación es la última de la barra por `(event_time_us, trade_id)`, así que su precio es el `close`.

| columna | valor |
|---|---|
| `bar_start` | `2026-11-23T18:52:40` |
| `open` | `61313.900000000000000000` |
| `high_sampled` | `61319.700000000000000000` |
| `low_sampled` | `61282.790000000000000000` |
| `close` | `61285.260000000000000000` |
| `n_ticks` | `253` |
| `first_trade_id` | `1144508198` |
| `last_trade_id` | `1144508450` |
| `trades_spanned` | `253` |
| `coverage` | `1.0` |
| `mean_rel_spread_bps` | `0.12557842114599455` |
| `log_return` | `-0.0004672136500932504` |

`log_return = ln(close / close_barra_anterior)` = `-0.0004672137`.

## 5. Contribución a las métricas

**Q1 (volatilidad de BTC-USD):** la desviación estándar de los 72 retornos de 10 s es
`0.0002310835` (CSV: `0.0002310834593774169`). Este retorno aporta el 6.19% de la varianza
muestral y el 5.73% de la suma de cuadrados (volatilidad realizada).

**Q5 (cruces SMA):** en esta barra `SMA6 = 61318.2733` y `SMA18 = 61340.3378`;
el cierre `61285.260000000000000000` entra con peso 1/6 en la SMA rápida y 1/18 en la lenta. Régimen SMA en la barra:
`-1` (1 = alcista, -1 = bajista).
