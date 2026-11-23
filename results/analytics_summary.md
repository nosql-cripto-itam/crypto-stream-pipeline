# Resumen analítico (Q1–Q5)

Generado por `scripts/plot_results.py` a partir de `results/*.csv` (salida de `spark_jobs/analytics.py`).
Fuente del ETL: **cassandra** (ingest_run_id `collect-20261123T184518Z`) · Spark 3.5.8 · conector Cassandra 3.5.1.
Ventana de eventos: 2026-11-23T18:45:07.220176 → 2026-11-23T18:57:18.768758 UTC. Barras de 10 s.

## Datos

| capa | filas |
|---|---|
| bronze (toda la fuente, todas las corridas) | 16504 |
| bronze (corrida analizada) | 16266 |
| silver | 16266 |
| quarantine | 0 |
| duplicados eliminados `(product_id, trade_id)` | 0 |
| barras gold (rejilla completa) | 366 (vacías: 29) |

Ticks por producto en silver: BTC-USD 10915, DOGE-USD 121, ETH-USD 1486, SOL-USD 1930, XRP-USD 1814.
Banderas de calidad: flag_crossed_quote = 0, flag_price_outside_24h = 0, flag_nonpositive_quote = 0.

## Q1 · Volatilidad realizada (retornos log de 10 s)

| product_id | n_returns | std_10s_bps | realized_vol_window | annualized_illustrative |
|---|---|---|---|---|
| DOGE-USD | 29 | 4.875 | 0.002609 | 0.866 |
| SOL-USD | 72 | 3.914 | 0.003299 | 0.6953 |
| XRP-USD | 72 | 3.619 | 0.003064 | 0.6428 |
| ETH-USD | 72 | 3.006 | 0.002536 | 0.5339 |
| BTC-USD | 72 | 2.311 | 0.001953 | 0.4105 |

`annualized_illustrative` = std × √(segundos por año / 10) = std × 1776.4. Es **solo
ilustrativa**: extrapola minutos a un año suponiendo retornos independientes e idénticamente distribuidos.

## Q2 · Correlación de retornos alineados

Correlación **por pares**: cada celda usa las barras donde ambos activos tienen retorno
(inner join por par, sin forward fill). Barras con retorno en los cinco activos a la vez:
29 (por eso no se usa un join de los cinco). n por par:

| product_id | BTC-USD | ETH-USD | XRP-USD | SOL-USD | DOGE-USD |
|---|---|---|---|---|---|
| BTC-USD | 72 | 72 | 72 | 72 | 29 |
| ETH-USD | 72 | 72 | 72 | 72 | 29 |
| XRP-USD | 72 | 72 | 72 | 72 | 29 |
| SOL-USD | 72 | 72 | 72 | 72 | 29 |
| DOGE-USD | 29 | 29 | 29 | 29 | 29 |

Correlaciones:

| product_id | BTC-USD | ETH-USD | XRP-USD | SOL-USD | DOGE-USD |
|---|---|---|---|---|---|
| BTC-USD | 1.000 | 0.828 | 0.710 | 0.719 | 0.548 |
| ETH-USD | 0.828 | 1.000 | 0.740 | 0.715 | 0.599 |
| XRP-USD | 0.710 | 0.740 | 1.000 | 0.682 | 0.536 |
| SOL-USD | 0.719 | 0.715 | 0.682 | 1.000 | 0.466 |
| DOGE-USD | 0.548 | 0.599 | 0.536 | 0.466 | 1.000 |

## Q3 · Movimientos abruptos (|z| > 3.0, ventana de 30 retornos previos, mínimo 20)

Retornos con |z| > umbral: **0**. Los 10 mayores |z| (para contexto):

| rank | product_id | bar_start | log_return | z | exceeds_threshold |
|---|---|---|---|---|---|
| 1 | XRP-USD | 2026-11-23T18:52:40 | -0.000843 | -2.575 | False |
| 2 | BTC-USD | 2026-11-23T18:56:00 | 0.0005066 | 2.55 | False |
| 3 | XRP-USD | 2026-11-23T18:54:00 | 0.0008432 | 2.506 | False |
| 4 | ETH-USD | 2026-11-23T18:51:50 | 0.0007244 | 2.476 | False |
| 5 | BTC-USD | 2026-11-23T18:48:40 | -0.0004014 | -2.403 | False |
| 6 | BTC-USD | 2026-11-23T18:54:50 | 0.0004202 | 2.342 | False |
| 7 | SOL-USD | 2026-11-23T18:55:10 | -0.0006827 | -2.318 | False |
| 8 | SOL-USD | 2026-11-23T18:56:10 | -0.0008193 | -2.273 | False |
| 9 | BTC-USD | 2026-11-23T18:56:50 | 0.0005229 | 2.272 | False |
| 10 | XRP-USD | 2026-11-23T18:56:00 | 0.000842 | 2.234 | False |

Por producto:

| product_id | n_scored | n_abs_z_gt_3 | max_abs_z |
|---|---|---|---|
| BTC-USD | 52 | 0 | 2.55 |
| DOGE-USD | 9 | 0 | 2.212 |
| ETH-USD | 52 | 0 | 2.476 |
| SOL-USD | 52 | 0 | 2.318 |
| XRP-USD | 52 | 0 | 2.575 |

## Q4 · Spread relativo bid-ask vs. volatilidad

| product_id | n_quotes | mean_bps | median_bps | p95_bps | std_10s_bps |
|---|---|---|---|---|---|
| BTC-USD | 10915 | 0.1681 | 0.003261 | 0.6831 | 2.311 |
| ETH-USD | 1486 | 0.7861 | 0.6904 | 1.841 | 3.006 |
| XRP-USD | 1814 | 1.688 | 1.055 | 3.162 | 3.619 |
| SOL-USD | 1930 | 1.918 | 1.366 | 4.095 | 3.914 |
| DOGE-USD | 121 | 3.865 | 3.504 | 5.258 | 4.875 |

Correlación (entre los 5 activos) de spread medio y volatilidad de 10 s: 0.984 (n = 5: descriptiva, no inferencial).

## Q5 · Cruces de medias móviles (SMA 6 vs 18 barras; EMA con los mismos periodos)

| product_id | n_bars | n_regime_bars | sma_crossovers | sma_up | sma_down | ema_crossovers | bull_bars | bear_bars |
|---|---|---|---|---|---|---|---|---|
| BTC-USD | 73 | 56 | 7 | 3 | 4 | 4 | 26 | 30 |
| ETH-USD | 73 | 56 | 5 | 2 | 3 | 3 | 32 | 24 |
| XRP-USD | 73 | 56 | 2 | 1 | 1 | 2 | 42 | 14 |
| SOL-USD | 73 | 56 | 3 | 1 | 2 | 5 | 18 | 38 |
| DOGE-USD | 45 | 28 | 3 | 1 | 2 | 3 | 19 | 9 |

## Advertencias

- **Ventana corta:** son minutos de mercado; ninguna cifra describe el comportamiento habitual de estos activos.
- **Precios muestreados:** `high_sampled`/`low_sampled` y los cierres salen de mensajes del canal `ticker`,
  no del libro completo ni de todas las operaciones; `coverage` en gold mide qué fracción de los `trade_id`
  se observó en cada barra.
- **Efecto Epps:** a frecuencias de 10 s las correlaciones entre activos tienden a subestimarse porque las
  operaciones no son sincrónicas y los activos menos líquidos (p. ej. DOGE-USD) tienen barras sin operaciones.
- **Sin relleno:** las barras sin ticks quedan nulas; un retorno solo existe si la barra y la anterior tienen cierre.
- **Muestra desigual:** el activo con menos retornos es DOGE-USD
  (n = 29 frente a 72 del más líquido); sus cifras de Q1, Q2 y Q5
  descansan en pocas observaciones y deben leerse como indicativas.
- **Spread en ticks:** un spread mediano cercano a 0 bps (BTC-USD) no significa spread nulo: en esta
  captura cerca de la mitad de las cotizaciones de BTC-USD (5 415 de 10 915) tenían ask - bid = 0.01 USD,
  un tick de precio; la media la elevan episodios de spread de ~1-2 USD.
- `volume_24h` es una métrica móvil del proveedor y no se suma entre ticks en ningún cálculo.
