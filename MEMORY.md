# MEMORY.md — estado del proyecto (handoff)

Actualizado: 2026-11-23. Es un registro de estado, no un diario: reescribir, no acumular.

## Estado actual

- **Hecho:** repositorio git local (rama `main`) integrado con el historial de `nosql-cripto-itam/crypto-stream-pipeline` (remoto `origin`, destino confirmado por el usuario el 2026-11-23; merge local `7090030`, README remoto conservado tal cual; **nada publicado**); starter incorporado y etiquetado `starter-baseline`; `docs/provenance/STARTER.md`; proyecto `uv` con `uv.lock` (Python 3.12, websockets 16.1.1, cassandra-driver 3.30.1, ruff 0.17.6, pytest 9.2.0); `AGENTS.md`, `CLAUDE.md`, `LESSONS.md`.
- **En curso:** paso 3 (refactor del probe): módulos `ticker`, `continuity`, `feed`, `journal`, `probe`, `cli` escritos y validados con una ventana real de 20 s (1389 tickers, 16 atributos sin `type`, 0 huecos); **faltan pruebas** (unitarias, propiedades, contrato, transporte con servidor falso), retirar `scripts/`, `tests/test_probe.py` y `requirements.txt` del starter, y la captura real de 10 min.
- **Plan aprobado:** `/home/fvillalobos/.claude/plans/pasted-content-id-e470-coinba-unified-flame-of-70136212-41c7-4799-a499-2d0b7951bdc4.md`.

## Decisiones confirmadas (del usuario, 2026-11-23)

1. Cassandra en **compose propio** (`cb-cassandra-1..3`, CQL 19041–19043); no se toca `labs-setup`.
2. **Spark 3.5 + Spark Cassandra Connector 3.5.1** (assembly JAR verificado por SHA-256, sin Maven en tiempo de ejecución).
3. Captura real larga de **hasta ~6 h** en segundo plano, cuando el colector pase sus pruebas.

## Hechos verificados

- Coinbase `ticker` (medición real 2026-11-23 15:51–15:53 UTC, 5 productos): 50.9 ev/s, 17 claves en los 6 108 eventos, 0 huecos de `trade_id`. Cumple ≥10 atributos y ≥1 ev/s.
- Pruebas del starter: 5/5 OK desde la raíz; fallan desde otro cwd (ver `docs/provenance/STARTER.md`).
- Cassandra del curso: 5.0.9, 3 nodos, `dc1`, auth activa, datos en bind mounts de `labs-setup/cassandra/mount/` (contiene `blog_red`; `START_FROM_SCRATCH=True` los borra). Contenedores detenidos.
- Spark del curso: 4.1.2 / Scala 2.13, sin conector Cassandra; el conector oficial no tiene versión para Spark 4.x (último 3.5.1).
- Carga de instrucciones (Claude Code 2.1.330, `claude -p`, herramientas desactivadas): con `CLAUDE.md` que importa `@AGENTS.md` y `@MEMORY.md`, ambos se cargan; un directorio con solo `AGENTS.md` (marcador secreto) **no** se cargó, así que el import es necesario.
- Host: Python 3.12.3, Java 21 (no sirve para Spark 3.5), 12 CPU, 15 GiB RAM.

## Supuestos / no verificados

- Tag exacto de la imagen `apache/spark:3.5.x-scala2.12-java17-python3-ubuntu` y su versión de Python.
- Comportamiento de SCC con `host:port` de contacto y descubrimiento de pares (`peers_v2`): probar en el paso 4.

## Bloqueos

- **Sin permiso de escritura** en `nosql-cripto-itam/crypto-stream-pipeline` (verificado 2026-11-23: `push:false`). Publicar requiere que Tamara/admin otorguen Write, o un fork + PR (que el usuario debe autorizar). Hasta entonces, todo queda local; un push a `main` sería fast-forward.
- El README de ese repositorio es solo de Binance y no tiene redactadas las 8 preguntas de la etapa 1 como tales; hay que reescribirlo para Coinbase (commit visible, sin perder los 8 temas).

## Siguiente acción

Paso 3: refactor del probe (`src/coinbase_pipeline/{ticker,feed,probe}.py`), pruebas unitarias/propiedades/contrato con un fixture de eventos reales, y una captura de 10 minutos con evidencia en `evidence/`.
