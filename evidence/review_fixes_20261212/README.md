# Correcciones previas a la fusión (revisión de Codex, F01–F14), 2026-12-12 UTC

Evidencia de la ronda de correcciones sobre `feat/demo-reliability-sprint` (base `b747007`). El resumen por hallazgo está en `docs/review/demo_reliability_brief.md` §«Re-revisión» y en `docs/VERIFICATION.md` §11c. Aquí: qué se corrió, sobre qué código y qué salió. Las rutas personales se reemplazaron por `~`.

**Código final de la ronda: `7dbfbfe`.** Los archivos marcados «final» se corrieron sobre ese código. Los demás llevan en su encabezado el commit o estado sobre el que corrieron.

## Qué tocó cada cosa

- El clúster académico (`cb-cassandra-1..3`) solo lo tocó `pytest -m live_readonly`, que lee con el `.env` y no escribe.
- Lo que escribió fue al clúster **desechable** (`coinbase-pipeline-test`, `cb-test-cluster`, 127.0.0.1:19141):
  - `scripts/disposable_cluster.py` lo levanta y lo baja, y verifica la configuración Compose resuelta y el daemon antes de cada acción;
  - las pruebas de integración y `seed_disposable.py` escriben solo después de confirmar `cluster_name = cb-test-cluster`.
- `identity_wait.py` usó un contenedor aparte (`docker run --rm`, 127.0.0.1:19142, mismo nombre de clúster) y lo borró al terminar.
- `academic_containers.txt`: los tres contenedores académicos tienen el mismo Id y el mismo `StartedAt` al empezar y al terminar la ronda. Eso prueba que no se reiniciaron ni se recrearon. No prueba por sí mismo que nadie escribiera; para eso está el diseño de arriba.

## Archivos

| Archivo | Código | Qué prueba |
|---|---|---|
| `identity_wait.py` / `identity_wait_out.txt` | `1bb96bf` | F02. Superusuario retrasado 45 s: 33 reintentos (12 «servidor no disponible», 21 «autenticación aún sin inicializar») y luego `cb-test-cluster` a los 108.7 s. |
| `coldstart_compose_out.txt` | `1bb96bf` | F01 + F02 en frío con el envoltorio. El rol `cassandra` apareció 9 s después de «healthy». `test` → 5 passed. |
| `integration_out.txt` | final | El envoltorio rechaza `-m live_readonly`, `--noconftest` y `tests/dashboard` (exit 2, sin tocar Docker). `test` → 5 passed. |
| `live_readonly_out.txt` | final | `pytest -m live_readonly` contra el clúster académico (solo lectura): 1 passed. |
| `lifecycle_old_vs_new.py` / `_out.txt` | final vs `b747007` | F03/F04/F05 con la API común, sin red. Anterior: conexión publicada tras `close()`, 350 ms bloqueado, 3.63 s. Final: cerrada sin publicar, 0 ms, 2.00 s. |
| `old_code_tests_out.txt` | pruebas de `707a54c` sobre `b747007` | 43 failed y 2 errores de colección, separando lo que es solo de interfaz. |
| `new_tests_vs_90e6c37_out.txt` | pruebas finales sobre `90e6c37` | Las 28 pruebas añadidas tras la revisión independiente: 25 fallan; las 3 que pasan son 2 casos de control de F09 y la de `on_release`, que ya existía (sin él, falla). |
| `stress_disposable.py` / `_out.txt` | final (y `036785a`) | 200 refrescos con el driver real, `reset()` cada 10. Código final, 3 corridas con datos: 600 de 600 ciclos correctos; observe p95 0.158–0.189 s; `recent_ticks` p95 0.010–0.012 s; hilos máx. 10 → 2; `close(wait_s=5)` True. Una corrida anterior del código final, recién creado el clúster y sin datos, tuvo 1 ciclo de 200 con `OperationTimedOut` del servidor (sin bloqueo: observe máx. 0.205 s). |
| `latency_silent_rerun_out.txt` | final | Misma medición que `evidence/dashboard_latency_20261212/`: 12.01 s por refresco (anterior) frente a 1.00 s y luego 0.00–0.01 s. Igual a la corrida a `036785a`. |
| `seed_disposable.py` | — | Escritor sintético solo para el clúster desechable. `seed-A` publica estado; BTC es de `seed-A`, ETH de `seed-B` (sin estado) y SOL sin `ingest_run_id`. |
| `silent_nodes.py` | — | Tres sockets que aceptan TCP y nunca responden CQL. |
| `browser_states.py` | — | Chromium real (Playwright 1.60). `sample` compara el `data-cycle` de cabecera y panel; cuenta aparte las muestras sin panel vivo. `text` busca textos y lee el modo de la cabecera. |
| `browser_live_provenance_final_out.txt` | final | F06/F07/F08. 16 de 16 muestras con cabecera = panel. BTC EN VIVO; ETH «ALMACENADO · corrida sin estado reciente (seed-B)»; SOL «sin corrida registrada»; resiliencia con SONDEO ACTUAL, LECTURA CQL CONFIRMADA y el flujo con hora absoluta. |
| `browser_transitions_final_out.txt` | final | El escritor termina → `CONECTADO · SIN ESTADO RECIENTE DEL COLECTOR` → `down` → `GRABADO`. 42 de 42 muestras comparables iguales; 31 en GRABADO sin panel vivo. |
| `browser_silent_nodes_out.txt` | final | F08 con nodos mudos: «SONDEO ACTUAL · TCP DISPONIBLE en 3 de 3 nodos · CQL SIN VERIFICAR»; ningún «EN VIVO» en la sección; cabecera `GRABADO · CONECTANDO`. |
| `browser_live_provenance_out.txt`, `browser_transitions_out.txt` | estado intermedio sin commit | Las primeras corridas: igual a `88010c3` salvo el texto de la tarjeta («de otra corrida»). Por ellas se cambió ese texto. Se conservan como se obtuvieron, sin poder reproducirse desde un commit. Su conteo «94 iguales» incluía 36 muestras sin panel. La versión de `browser_live_provenance_final_out.txt` sobre `036785a` sigue en el historial (`bdea07c`). |
| `clean_checkout_out.txt` | final | Clon limpio sin red, `.env` ni `data/`: 4 vistas GRABADO con 0 «no disponible»; 0 peticiones fuera de 127.0.0.1; 0 aperturas bajo el directorio original; ningún `connect`. Q3 acotado; 960 → 0 sin el registro del experimento 2, con revisión previa FALLA y exit 1 (completa: exit 0). Arranque en frío 3.39–4.51 s en 6 corridas (en `707a54c`: 4.15 / **5.11** / 4.00). pytest en el clon: 351 passed, 2 skipped. |
| `academic_containers.txt` | — | `docker inspect` de los contenedores académicos antes y después. |
| `wsl_clock.py` / `_out.txt` | — | El reloj de pared de esta VM salta +3.58 s cada ~36 s respecto al monotónico (≈ +10 %). |

## Hallazgos de esta ronda que no venían de la revisión de Codex

- **Lanzador grabado (regresión de F07, `707a54c`).** El toggle se creaba antes de fijar su valor inicial, y `CB_DASHBOARD_RECORDED=1` dejó de surtir efecto. Lo mostró Chromium sobre el clon limpio. La prueba falla en `88010c3` y pasa con el arreglo.
- **Texto de la tarjeta.** «de otra corrida» también aparecía en la corrida que acababa de dejar de publicar. Ahora dice «corrida sin estado reciente (X)».
- **Doble de `ResponseFuture`.** El plazo corría desde `result()` y no desde el envío. Se corrigió, y se añadió el caso «solo la cubeta anterior lenta».
- **Intervalos de 8.57 s entre ciclos.** Son saltos del reloj de pared, no latencia (`wsl_clock_out.txt`).
- **Revisión independiente de solo lectura** (5 revisores, sin Docker, sobre `90e6c37`; los tres commits de corrección que siguieron no tuvieron otra revisión, solo las pruebas y la evidencia de aquí). Lo que se corrigió en `2209197`, `b744c99` y `7dbfbfe`:
  - `test` aceptaba argumentos de pytest que lo sacaban del clúster desechable;
  - un contenedor sin etiqueta de proyecto pasaba como propio, y `test` salía con 0 con el clúster abajo;
  - un `Unavailable` real llega envuelto en `NoHostAvailable`: no daba veredicto negativo y retiraba la sesión;
  - `close()` podía decir «cerrado» antes de terminar un shutdown tardío;
  - el pie del colector decía EN VIVO con la cabecera en CONECTADO;
  - el flujo de ingesta mostraba «hace N s» congelado fuera del fragmento;
  - un sondeo fallido se rotulaba «modo grabado»;
  - la revisión previa no cubría todas las columnas y activos que leen las vistas, ni cruzaba Q3 con Q1;
  - quedaba texto de Q3 sin acotar;
  - además, varias cifras de esta documentación.

## Límites

- Las duraciones se midieron con el reloj monotónico de esta VM, que aquí avanza ~10 % más lento que el de pared. Comparan bien entre sí; en términos absolutos pueden quedarse cortas.
- Las pruebas del navegador con datos vivos usan un clúster de un nodo y filas sintéticas. Prueban la lógica de modo y procedencia, no la disponibilidad del clúster académico.
- Los dobles del driver cubren el ciclo de vida en las pruebas unitarias. El driver real se ejercitó en `stress_disposable.py` y en las corridas de Chromium, ambos sobre el código final.
- `browser_states.py sample` lee cada 1.5 s. No encontró ninguna lectura cruzada, pero un muestreo no demuestra que no pueda ocurrir.

## Espacios al final de línea (sin corregir a propósito)

`git diff --check 34d7fd6..HEAD` informa 16 líneas con espacios al final, todas en salidas crudas que se guardan tal cual:

- 6 en `evidence/diag_20261212/nodetool_0445Z.txt` (líneas 3, 4, 6, 9, 10 y 27: así imprime las tablas `nodetool`);
- 10 en `evidence/review_fixes_20261212/coldstart_compose_out.txt` (progreso de `docker compose`).
