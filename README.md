# Coinbase Exchange · Stream probe (inicio de migración)

Este módulo comprueba, con datos **reales** recibidos durante la ejecución, los dos requisitos mínimos del proyecto final ITAM: **al menos 10 atributos por evento** y **al menos 1 evento por segundo en promedio**. No reemplaza todavía el consumidor Cassandra.

## Fuente y alcance

- Fuente: **Coinbase Exchange**, no Coinbase Advanced Trade (son APIs diferentes).
- WebSocket público: `wss://ws-feed.exchange.coinbase.com`
- Canal: `ticker` (NO `ticker_batch`, que publica como máximo un ticker actualizado por producto aproximadamente cada 5 segundos).
- Esquema: 17 claves en el ejemplo publicado por Coinbase. El script verifica el número de claves de **cada evento real** y campos necesarios para la analítica.
- Producto inicial: BTC-USD, ETH-USD, SOL-USD, XRP-USD y DOGE-USD. La plataforma puede dar de baja o suspender pares; si una suscripción falla, ajustar productos y volver a ejecutar.

Referencias oficiales:
- https://docs.cdp.coinbase.com/exchange/websocket-feed/overview
- https://docs.cdp.coinbase.com/exchange/websocket-feed/channels
- https://docs.cdp.coinbase.com/exchange/websocket-feed/best-practices

## Ejecución

En Linux / WSL, desde esta carpeta:

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python -m unittest discover -s tests -v
python scripts/probe_coinbase.py --seconds 120
```

Para varios productos:

```bash
python scripts/probe_coinbase.py --seconds 300 --products BTC-USD ETH-USD SOL-USD XRP-USD DOGE-USD ADA-USD LINK-USD AVAX-USD
```

Los resultados aparecen en una carpeta única `data/probe/<fecha-UTC>/`, con archivos `ticker_events.ndjson` y `probe_report.json`. Cada nueva prueba genera otra carpeta para no sobrescribir evidencias anteriores. El archivo NDJSON guarda por separado las claves originales del exchange (objeto `event`) y las de procedencia (`exchange`, `channel`, `received_at_utc`). No edites una captura y la presentes como real sin conservar su procedencia.

**Criterio de aprobación:** tasa observada >= 1 evento/s, todos los mensajes ticker con >= 10 claves y sin problemas de validación. Ejecuta en casa y en la red ITAM, idealmente en franjas de distinta actividad.

**Importante:** cero problemas de validación **no demuestra** ausencia de mensajes perdidos por Coinbase o por el WebSocket. El canal puede agrupar operaciones y perder mensajes aguas arriba; nunca afirmar entrega exactamente una vez. La garantía de la etapa 3 debe definir alcance y probar recepción → persistencia en Cassandra, con métricas por etapa, backpressure, reintentos y recuperación.

## Etapa siguiente

Ver `docs/plan_de_migracion.md` para modelo de datos, arquitectura propuesta, fases y riesgos. Antes de cambiar archivos del repo original, inspeccionar su estado y su README. El handoff proviene del 12-10-2026 y puede estar desactualizado.
