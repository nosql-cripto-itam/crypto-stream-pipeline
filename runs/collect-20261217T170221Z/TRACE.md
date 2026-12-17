# Traza de linaje de un evento (BTC-USD, trade_id 1191506581)

Generado por `spark_jobs/trace.py` sobre el lago `data/runs/collect-20261217T170221Z/lake` (fuente: **cassandra**,
Spark 3.5.8). La operación elegida es la que fija el **cierre** de la barra
mediana (en el tiempo) de BTC-USD que tiene retorno y SMA lenta definidos, para no escoger un caso a mano.

## 1. Payload crudo de Coinbase (`raw_json`, guardado tal cual en Cassandra)

```json
{"type":"ticker","sequence":142147637404,"product_id":"BTC-USD","price":"46228.83","open_24h":"42642.37","volume_24h":"17037.90903836","low_24h":"42450","high_24h":"46350.48","volume_30d":"606818.18280866","best_bid":"46228.82","best_bid_size":"0.00022284","best_ask":"46228.83","best_ask_size":"0.46220988","side":"buy","time":"2026-12-17T17:34:29.981829Z","trade_id":1191506581,"last_size":"0.00005298"}
```

## 2. Fila en Cassandra / bronze (`crypto.ticks_by_product_bucket`)

Clave primaria `((product_id, bucket_start), event_time, trade_id)`; bronze es la lectura del
conector sin transformar.

| columna | valor |
|---|---|
| `product_id` | `BTC-USD` |
| `bucket_start` | `2026-12-17T17:30:00` |
| `event_time` | `2026-12-17T17:34:29.981000` |
| `trade_id` | `1191506581` |
| `event_time_us` | `1797528869981829` |
| `price` | `46228.830000000000000000` |
| `received_at` | `2026-12-17T17:34:29.643000` |
| `connection` | `2` |
| `ingest_run_id` | `collect-20261217T170221Z` |

## 3. Silver (tipos explícitos, deduplicado, banderas y enriquecimiento)

`price` del payload `46228.83` → silver `decimal(38,18)` `46228.830000000000000000` (mismo valor, sin pasar por float).
`event_time` se reconstruye desde `event_time_us` porque `timestamp` de Cassandra solo guarda milisegundos;
el campo `time` del payload es `2026-12-17T17:34:29.981829Z`.

| columna | valor |
|---|---|
| `product_id` | `BTC-USD` |
| `trade_id` | `1191506581` |
| `event_time` | `2026-12-17T17:34:29.981829` |
| `event_time_us` | `1797528869981829` |
| `sequence` | `142147637404` |
| `price` | `46228.830000000000000000` |
| `best_bid` | `46228.820000000000000000` |
| `best_ask` | `46228.830000000000000000` |
| `last_size` | `0.000052980000000000` |
| `side` | `buy` |
| `mid` | `46228.825000000000000000` |
| `rel_spread_bps` | `0.0021631525352418107` |
| `flag_crossed_quote` | `False` |
| `flag_price_outside_24h` | `False` |
| `flag_nonpositive_quote` | `False` |
| `asset_name` | `Bitcoin` |
| `category` | `store of value` |
| `received_at` | `2026-12-17T17:34:29.643000` |
| `connection` | `2` |
| `ingest_run_id` | `collect-20261217T170221Z` |

## 4. Gold: su barra de 10 s

La operación es la última de la barra por `(event_time_us, trade_id)`, así que su precio es el `close`.

| columna | valor |
|---|---|
| `bar_start` | `2026-12-17T17:34:20` |
| `open` | `46249.570000000000000000` |
| `high_sampled` | `46249.570000000000000000` |
| `low_sampled` | `46215.230000000000000000` |
| `close` | `46228.830000000000000000` |
| `n_ticks` | `236` |
| `first_trade_id` | `1191506346` |
| `last_trade_id` | `1191506581` |
| `trades_spanned` | `236` |
| `coverage` | `1.0` |
| `mean_rel_spread_bps` | `0.9023031165939386` |
| `log_return` | `-0.0004669155598089822` |

`log_return = ln(close / close_barra_anterior)` = `-0.0004669156`.

## 5. Contribución a las métricas

**Q1 (volatilidad de BTC-USD):** la desviación estándar de los 367 retornos de 10 s es
`0.0004500906` (CSV: `0.00045009061277454383`). Este retorno aporta el 0.32% de la varianza
muestral y el 0.29% de la suma de cuadrados (volatilidad realizada).

**Q5 (cruces SMA):** en esta barra `SMA6 = 46227.6933` y `SMA18 = 46230.3133`;
el cierre `46228.830000000000000000` entra con peso 1/6 en la SMA rápida y 1/18 en la lenta. Régimen SMA en la barra:
`-1` (1 = alcista, -1 = bajista).
