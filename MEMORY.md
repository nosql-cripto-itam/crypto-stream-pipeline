# MEMORY.md — estado del proyecto (handoff)

Actualizado: 2026-11-23, sprint de entrega (12:30–14:00 CST). Es un registro de estado, no un diario: reescribir, no acumular.

## Estado actual
- **Rama:** `entrega-final`, derivada de `main@6587d73`. No hay nada publicado; el push lo hace el usuario: `git push -u origin entrega-final`.
- **Cassandra:** **hecho y verificado.**
  - `compose.yaml` levanta 3 nodos (`cb-cassandra-1..3`, 5.0.9, dc1, CQL en 127.0.0.1:19041–19043), con auth activa.
  - `cb setup-db` es idempotente: deja `system_auth` en dc1:3, crea `cb_admin`, elimina `cassandra` y crea los roles ingest, analytics y monitor.
  - Evidencia: `evidence/cassandra_*`.
- **Colector:** **hecho y verificado.**
  - Comandos: `cb collect`, `replay`, `reconcile`, `latest [--bench]`, `export`.
  - Captura real de 12 min: ver `evidence/collect_*.json` y `evidence/reconcile_capture*.json`.
  - Se probó con 1 nodo caído (0 pendientes entre diario y Cassandra durante ~70 s, en un solo host) y con 2 nodos caídos (pendientes recuperados con replay).
- **Spark:** hecho y verificado.
  - Spark 3.5.8 + SCC 3.5.1 leen de Cassandra (`compose.spark.yaml`, `spark_jobs/`).
  - Silver = 16 266 filas, igual a la captura; gold de 366 barras de 10 s.
  - 5 análisis en `results/` y `docs/img/`; traza en `docs/TRACE.md`.
- **Documentación y presentación:**
  - Archivos: `README.md`, `docs/ARCHITECTURE.md`, `docs/VERIFICATION.md` (10/10 passed con alcance acotado), `presentation/coinbase_monitor.pptx` (12 diapositivas con notas) y `presentation/GUION.md`.
  - Para reconstruir el deck: `uv run --with python-pptx python presentation/build_deck.py`. Los números salen de `presentation/numbers.json`.
  - La presentación no se renderizó con PowerPoint ni LibreOffice; solo con un render aproximado en Pillow.
- **Pruebas:** `uv run pytest` → 158 passed: 153 unitarias, de propiedades y de contrato, más 5 de integración. `tests/spark/test_etl.py` corre solo en el contenedor y pasa ahí.

## Decisiones (2026-11-23)
1. Se usa un compose propio. `labs-setup` no se toca.
2. Spark 3.5 con SCC 3.5.1 en modo `local[*]`, en un contenedor con `network_mode: host`.
3. La captura larga de 6 h se canceló por el plazo. Se hizo una real de 12 min, y las barras son de 10 s.
4. Ticks de prueba con el producto ficticio `ZZTEST-USD`, en la misma tabla. Spark filtra por `ingest_run_id` de la captura.

## Problemas abiertos / limitaciones
- Un solo host Docker: no hay dominios de falla reales, y no hay TLS de cliente.
- Ventana de 12 min: las métricas anualizadas son ilustrativas.
- `cb setup-db` no rota contraseñas de roles ya existentes (Cassandra limita los cambios de contraseña a uno cada 5 s).

## Siguiente acción
1. Usuario: `git push -u origin entrega-final` y abrir el PR o hacer el merge a `main` cuando lo decida.
2. Opcional: una captura más larga para tener estacionalidad intradía real.
