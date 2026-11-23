# MEMORY.md — estado del proyecto (handoff)

Actualizado: 2026-11-23, tras la reforma de la presentación. Es un registro de estado, no un diario: reescribir, no acumular.

## Estado actual
- **Rama:** `presentacion-pulida`, derivada de `main@b04aef3` (`entrega-final` ya se fusionó en el PR #1). Sin push; el push lo hace el usuario: `git push -u origin presentacion-pulida`.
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
  - Archivos versionados: `README.md`, `docs/ARCHITECTURE.md`, `docs/VERIFICATION.md` (10/10 passed con alcance acotado).
  - `presentation/` **ya no se versiona** (`.gitignore`; decisión del usuario, 2026-11-23): el deck y el guion se comparten por fuera del repo. Sigue completo en el disco local: `coinbase_monitor.pptx` (12 diapositivas con notas), `GUION.md`, `CHECKLIST.md`, `build_deck.py`, `numbers.json` y `render_powerpoint.sh`. Los commits anteriores de GitHub todavía lo contienen; el historial no se reescribió.
  - Para reconstruir el deck: `uv run --with python-pptx python presentation/build_deck.py`. Los números salen de `presentation/numbers.json`; el mismo comando regenera la sección de notas de `GUION.md`.
  - El build imprime revisiones automáticas: títulos en una línea, ajuste de texto, procedencia de cifras, cifras de títulos contra los CSV, escala de gráficas, usos del oro y tiempo por diapositiva. Quedan 2 avisos aceptados: las diapositivas 6 y 12 tienen 122 y 127 palabras (objetivo 120).
  - Render real con PowerPoint de Windows desde WSL: `bash presentation/render_powerpoint.sh` → `data/render/` (PNG por diapositiva + PDF). Las 12 diapositivas se revisaron ahí (L13).
  - Las gráficas (`docs/img/`) se regeneraron a escala 1:1 desde los mismos CSV; `results/` quedó byte a byte igual.
  - Una revisión independiente (hechos, código, visual) encontró errores que ya se corrigieron. Los principales: bronze es la corrida filtrada (16,266 de 16,504); no existe la prueba de «login anónimo»; el título de la diapositiva 6 sobreafirmaba.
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
1. Usuario: revisar el deck en `data/render/` o abriendo el .pptx, y luego `git push -u origin presentacion-pulida` y el PR.
2. Ambos: dos ensayos cronometrados (meta 11:00 ± 1 min) y decidir la demo (propuesta en `GUION.md`). Llevar el PDF de `data/render/deck.pdf` como respaldo.
3. Opcional: una captura más larga para tener estacionalidad intradía real.
