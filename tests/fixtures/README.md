# Fixture de frames reales

`real_frames.ndjson`: frames de texto EXACTOS recibidos del WebSocket público de Coinbase Exchange
(`wss://ws-feed.exchange.coinbase.com`, canales `ticker` + `heartbeat`), uno por línea, sin editar.

- Captura: 2026-11-23, ~16:16 UTC, ventana de 20 s con `uv run cb probe --seconds 20`.
- Selección: la confirmación de suscripción, los primeros 10 tickers de cada uno de los 5 productos
  (consecutivos en `trade_id` dentro de la captura) y 3 heartbeats. No se modificó ningún campo.
- Uso: pruebas de contrato (el esquema documentado coincide con la realidad) y datos de entrada
  realistas para las pruebas del probe y del transporte. No es una muestra estadística.
