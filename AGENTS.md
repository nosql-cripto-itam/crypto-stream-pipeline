# AGENTS.md

Proyecto final de Bases de Datos No Relacionales (ITAM, COM-22102-001, otoño 2026): monitor de mercado cripto en tiempo real.
Flujo: **Coinbase Exchange WebSocket `ticker` → colector Python → Cassandra (3 nodos, RF=3) → Spark 3.5 → Parquet → análisis**.
El enunciado vigente está en `Proyecto Final.pdf` (5 etapas; repositorio 40 %, README 30 %, presentación 30 %).

## Límites del repositorio

- Alcance de escritura: **solo este directorio**. `../labs-setup`, `../homework` y `../hadoop-validation` son de solo lectura: no modificarlos, no reiniciar ni recrear sus contenedores, no borrar sus volúmenes ni sus carpetas `mount/`.
- La infraestructura propia vive en `compose.yaml` (proyecto `coinbase-pipeline`, contenedores `cb-*`, puertos 19xxx en 127.0.0.1). No reutilizar nombres ni puertos del curso (`cassandra-node-*`, 9041–9043).
- `origin` = `nosql-cripto-itam/crypto-stream-pipeline` (destino confirmado por el usuario; la cuenta local tiene solo lectura). Sin `git push`, sin forks ni PRs, sin cambiar permisos del repo y sin `docker compose down -v` / `docker volume rm` salvo autorización explícita. No reescribir historial ya publicado.
- Commits: identidad solo del usuario local; sin `Co-Authored-By` ni atribución a IA.
- No versionar secretos (`.env`), capturas crudas (`data/`) ni JARs (`*.jar`).

## Convenciones

- Python 3.12 con `uv`. Código en `src/coinbase_pipeline/`; trabajos Spark en `spark_jobs/` (sintaxis compatible con Python 3.10 de la imagen Spark; se ejecutan solo en el contenedor).
- Comentarios, docstrings y documentación en **español**; identificadores, nombres de campos de Coinbase y términos técnicos en inglés. Los comentarios explican el porqué, no repiten el código.
- Identidad de evento: `(product_id, trade_id)`. Preservar el payload crudo del proveedor tal cual; la procedencia (`received_at`, conexión, corrida) va en campos aparte. Nunca inventar campos ni rellenar faltantes con cero.
- Dinero y volumen en `Decimal` / `decimal`, nunca `float` (excepto cálculos de retornos en Spark). `volume_24h` es una métrica móvil: no se suma entre ticks.
- Diseño KISS/YAGNI: sin frameworks de repositorio, inyección de dependencias ni servicios extra (Kafka, Redis, etc.).
- No afirmar «exactamente una vez» ni «sin pérdida» sin acotar el alcance y haber ejecutado la prueba. Cada requisito se registra en `docs/VERIFICATION.md` como passed / failed / blocked / unverified, con comando y evidencia.

## Comandos

```bash
uv sync                                         # entorno reproducible (uv.lock)
uv run ruff check . && uv run ruff format --check .
uv run pytest -m "not integration and not spark"   # pruebas unitarias, de propiedades y de contrato
docker compose up -d --wait                     # clúster Cassandra propio (a partir del paso 4)
uv run pytest -m integration                    # requiere el clúster
uv run cb --help                                # probe, setup-db, collect, replay, reconcile, ...
bash scripts/dashboard.sh                       # tablero de demo en 127.0.0.1:8501 (grupo uv `dashboard`, solo lectura)
uv run --group dashboard pytest tests/dashboard # pruebas del tablero (sin el grupo se omiten)
```

## Documentación detallada

`MEMORY.md` estado actual y siguiente paso · `LESSONS.md` lecciones con evidencia · `docs/ARCHITECTURE.md` · `docs/DECISIONS.md` · `docs/VERIFICATION.md` · `docs/DATA_DICTIONARY.md` · `docs/provenance/STARTER.md`.
