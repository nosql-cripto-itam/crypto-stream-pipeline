# Monitor de mercado cripto en tiempo real

Proyecto final · Bases de Datos No Relacionales (COM-22102-001) · ITAM, Otoño 2026

**Equipo:** Tamara Terroba Schnaas, Fernando Villalobos Betancourt
**Profesor:** Marco Vasquez Bletran
---

## 1. Stream de datos

### Enlaces

- Documentación de los WebSocket Market Streams de Binance (Spot): https://developers.binance.com/docs/binance-spot-api-docs/web-socket-streams
- Stream utilizado: `<símbolo>@ticker` (Individual Symbol Ticker Stream)
- Endpoint: `wss://stream.binance.com:9443`
- Conexión combinada (varios símbolos en una sola conexión):
  `wss://stream.binance.com:9443/stream?streams=btcusdt@ticker/ethusdt@ticker/...`

### Símbolos suscritos

| Símbolo | Moneda |
|---|---|
| `btcusdt` | Bitcoin |
| `ethusdt` | Ethereum |
| `bnbusdt` | BNB |
| `solusdt` | Solana |
| `xrpusdt` | XRP |
| `adausdt` | Cardano |
| `dogeusdt` | Dogecoin |
| `avaxusdt` | Avalanche |
| `linkusdt` | Chainlink |
| `usdcusdt` | USD Coin |

Todos los pares cotizan contra USDT (una stablecoin ligada al dólar), así que los precios quedan expresados en dólares.

### Resumen

El stream publica, para cada par de criptomonedas, las estadísticas de mercado de las últimas 24 horas (contadas desde el momento del evento, no desde la medianoche): último precio, precio de apertura, máximo, mínimo, volumen operado, número de operaciones y las mejores ofertas de compra y venta del libro de órdenes. Binance envía una actualización por moneda cada segundo; con 10 monedas el sistema recibe alrededor de 10 eventos por segundo.

El equipo eligió este stream porque el mercado de criptomonedas es un tema que nos interesa y que sigue muy presente. A diferencia de los mercados tradicionales, opera 24 horas, los 7 días de la semana, y sus precios cambian cada segundo, lo que lo vuelve un caso ideal para un sistema de ingesta en tiempo real con alto volumen de escritura. Además, nos permite responder preguntas concretas con los datos que capturemos, por ejemplo qué monedas son más volátiles, en qué horas se concentra la actividad y cómo cambia la liquidez del mercado a lo largo del día.

### Origen y autoría

Los datos los genera y publica **Binance**, el exchange de criptomonedas con mayor volumen operado a nivel mundial. Las cifras salen directamente de su motor de emparejamiento de órdenes, es decir, reflejan las operaciones reales que ocurren dentro de Binance. El acceso a los streams de datos de mercado es público y gratuito.

### Diccionario de datos

Cada evento tiene 23 atributos. Todos los precios y cantidades llegan como **texto** (para no perder precisión decimal) y deben convertirse a número en la capa de procesamiento.

| Campo | Nombre propuesto | Tipo original | Descripción |
|---|---|---|---|
| `e` | `event_type` | string | Tipo de evento; siempre `24hrTicker` |
| `E` | `event_time` | int64 (ms epoch) | Momento en que Binance generó el evento |
| `s` | `symbol` | string | Par de monedas, p. ej. `BTCUSDT` |
| `p` | `price_change` | string → decimal | Cambio absoluto del precio en las últimas 24 h |
| `P` | `price_change_pct` | string → decimal | Cambio porcentual del precio en las últimas 24 h |
| `w` | `weighted_avg_price` | string → decimal | Precio promedio ponderado por volumen en 24 h |
| `x` | `prev_close_price` | string → decimal | Precio de la última operación antes de que iniciara la ventana de 24 h |
| `c` | `last_price` | string → decimal | Precio de la operación más reciente |
| `Q` | `last_qty` | string → decimal | Cantidad operada en la operación más reciente |
| `b` | `best_bid_price` | string → decimal | Mejor precio de compra en el libro de órdenes |
| `B` | `best_bid_qty` | string → decimal | Cantidad disponible al mejor precio de compra |
| `a` | `best_ask_price` | string → decimal | Mejor precio de venta en el libro de órdenes |
| `A` | `best_ask_qty` | string → decimal | Cantidad disponible al mejor precio de venta |
| `o` | `open_price` | string → decimal | Precio al inicio de la ventana de 24 h |
| `h` | `high_price` | string → decimal | Precio máximo en la ventana de 24 h |
| `l` | `low_price` | string → decimal | Precio mínimo en la ventana de 24 h |
| `v` | `base_volume` | string → decimal | Volumen operado en la moneda base (p. ej. BTC) en 24 h |
| `q` | `quote_volume` | string → decimal | Volumen operado en la moneda de cotización (USDT) en 24 h |
| `O` | `stats_open_time` | int64 (ms epoch) | Inicio de la ventana de estadísticas |
| `C` | `stats_close_time` | int64 (ms epoch) | Fin de la ventana de estadísticas |
| `F` | `first_trade_id` | int64 | ID de la primera operación dentro de la ventana |
| `L` | `last_trade_id` | int64 | ID de la última operación dentro de la ventana |
| `n` | `trade_count` | int64 | Número total de operaciones en la ventana |

### Variables cuantitativas

Son numéricas todas las de precio (`p`, `P`, `w`, `x`, `c`, `o`, `h`, `l`, `b`, `a`), las de cantidad y volumen (`Q`, `B`, `A`, `v`, `q`) y el conteo de operaciones (`n`). 
`F` y `L` son números, pero son identificadores de operaciones, no medidas. Su diferencia (`L - F + 1`) sí es una medida y coincide con el número de operaciones `n`.

### Variables cualitativas

- `s` (símbolo): identifica la moneda y es la variable principal de agrupación. De él se pueden separar la moneda base (`BTC`) y la de cotización (`USDT`).
- `e` (tipo de evento): constante en este stream, pero sirve para validar que el mensaje es del tipo esperado.

### Texto no estructurado

No hay, el stream no contiene descripciones ni texto libre.

### Series temporales

- `E`: marca de tiempo del evento; es el eje temporal principal de la serie.
- `O` y `C`: inicio y fin de la ventana de 24 h a la que corresponden las estadísticas.

Las fechas llegan como un número (milisegundos desde el 1 de enero de 1970, UTC) y se convertirán a fecha y hora en la etapa de limpieza. Como cada moneda envía un evento por segundo, cada una forma su propia serie de tiempo.

### Consideraciones éticas

- **Datos personales:** el stream no contiene información de usuarios ni de cuentas; los datos son agregados de mercado. El riesgo de privacidad es mínimo.
- **Sesgo de fuente:** los precios y volúmenes son solo los de Binance, no los del mercado global. Otros exchanges pueden tener precios distintos, y Binance no opera en todos los países, así que los resultados no representan el mercado completo.
- **Calidad del volumen:** en el mercado cripto existen prácticas como el wash trading (operaciones ficticias para inflar el volumen), por lo que el volumen reportado puede no reflejar actividad económica real.
