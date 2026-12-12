# Brief de revisión (solo lectura): sprint «Demo Excellence & Reliability»

Para un revisor independiente (Codex). Revisar sin modificar nada: ni archivos, ni Docker, ni el clúster académico más allá de lecturas.

## Origen del alcance

El sprint se ejecutó a partir del texto pegado «Gate 0 Accepted — Begin Implementation». Ese texto menciona un «prompt original del sprint» que **no está disponible** en ninguna transcripción; no se reconstruyó ni se supuso. Todo requisito citado aquí viene del texto pegado.

## Re-revisión: correcciones previas a la fusión (2026-12-12)

La revisión anterior dio **CHANGES REQUIRED** y se aceptaron los 14 hallazgos. Esta sección es lo que hay que revisar ahora. Las secciones siguientes («Rango» en adelante) describen el sprint original y se conservan como historia.

| | |
|---|---|
| Base de la ronda | `b7470078b79e1e7f615cedf9bcdb58447f39acea` (último commit de la revisión anterior) |
| Fin del código | `707a54c2d4d3dffafd123d4d00df6a3997ed89fd` |
| Fin de la evidencia | `bdea07cc94c90fa1e62710d0f16b03c569cdba93` |
| Después | un commit de documentación (este brief, `VERIFICATION.md` §11c, `README.md`, `DASHBOARD.md`, `DEMO_DASHBOARD.md`, `MEMORY.md`) |

```bash
git log --oneline b747007..HEAD
git diff --stat b747007..707a54c -- dashboard scripts tests compose.test.yaml AGENTS.md
git diff --diff-filter=MDR --stat 34d7fd6..HEAD -- evidence results docs/GUION.md docs/coinbase_monitor.pptx   # vacío
```

Commits por frente: A `1bb96bf` (F01, F02), D `626c445` (F10–F13), B+C `88010c3` (F03–F09, F14; comparten `dashboard/live.py`, por eso van juntos), regresión hallada en la verificación `707a54c`, evidencia `036785a` y `bdea07c`.

| # | Falla original | Causa | Arreglo | Prueba de regresión | Verificación | Límite que queda |
|---|---|---|---|---|---|---|
| F01 | `docker compose -f compose.test.yaml` con `COMPOSE_PROJECT_NAME=coinbase-pipeline` heredado resolvía al proyecto académico (reproducido con `config`) | El nombre del proyecto dependía del entorno, de `.env` y del directorio | `scripts/disposable_cluster.py`: `--project-name`, `--project-directory`, `--file` y `--env-file /dev/null` fijos; descarta `COMPOSE_*`; `COMPOSE_REMOVE_ORPHANS=false`; verifica la configuración resuelta (nombre, servicio, contenedor, clúster, puerto, sin volúmenes) y el daemon antes de `up`, `test` y `down` | `tests/unit/test_disposable_cluster.py` (16, incluye `docker compose config` real con entorno hostil) | arranque en frío y `test` con el envoltorio (5 passed) | `up` se ejecutó solo con el entorno normal; la hostilidad se probó con `config` y con dobles del daemon, sin intentos destructivos |
| F02 | La barrera de identidad fallaba si el rol `cassandra` aún no existía (se crea ~10 s después del puerto) | Un solo intento, que no distinguía «auth sin inicializar» de «identidad equivocada» | `wait_for_identity`: reintento acotado (120 s) solo de `NotReady` (servidor no disponible / autenticación sin inicializar); una identidad inesperada aborta de inmediato | 4 pruebas nuevas en `test_integration_guard.py` | `identity_wait_out.txt`: 33 reintentos con superusuario retrasado 45 s; `coldstart_compose_out.txt` | — |
| F03 | Una conexión que terminaba de abrir después de `close()` quedaba publicada y viva | `_open` publicaba sin mirar si el cliente se había cerrado | Estado `_closed`; `_start` rechaza trabajo; `_open` cierra el resultado tardío en su hilo; `close()`/`reset()` repetibles | `test_connection_opened_after_close_is_shut_down_not_published` | `lifecycle_old_vs_new_out.txt` (anterior: publicada, 0 shutdown; ahora: no publicada, cerrada) | dobles del driver |
| F04 | Retirar una sesión rota bloqueaba el refresco durante el `shutdown()` del driver (351 ms medidos) | `reset()` cerraba en línea | `_retire`: se quita bajo el candado y el cierre va al mismo executor, máx. una tarea por rol; una falla tardía de una sesión ya retirada no retira a la nueva; `cache_resource(on_release=close)` | `test_failed_read_does_not_wait_for_driver_shutdown`, `test_late_failure_of_a_retired_session_spares_its_replacement`, `test_repeated_refresh_stress_keeps_work_bounded` | 0 ms; `stress_disposable_out.txt` (driver real, 200 refrescos, hilos 10 → 2, `close` True) | si el executor ya está cerrado, el cierre cae a un hilo daemon |
| F05 | `recent_ticks` podía tardar 3 s por cubeta y más con paginación | `timeout=3.0` por consulta; el driver reinicia el plazo en cada página | Un plazo de 2 s de punta a punta (sesión, las dos cubetas a la vez, materialización revisada cada 100 filas); `fetch_size=None`; al agotarse, `SourceMissing` y solo la gráfica se degrada, sin retirar la sesión | `test_recent_ticks_respects_one_end_to_end_deadline` (consulta lenta, solo la cubeta anterior lenta, tabla lenta) | anterior 3.64 s, ahora 2.00 s (`lifecycle_old_vs_new_out.txt`) | sin paginación, una partición enorme llega entera (tope `LIMIT 30000`) |
| F06 | Un tick reciente de otra corrida, o sin `ingest_run_id`, podía sostener EN VIVO | El modo miraba el tick más reciente y el colector por separado | `newest_tick(..., runs)` y `tick_status`: EN VIVO exige un tick de ≤30 s que declare una corrida con estado reciente; nulo no es evidencia; tarjetas con su corrida; gráfica con otras corridas en gris | 5 pruebas F06 en `test_live.py` + AppTest | Chromium: BTC EN VIVO, ETH «corrida sin estado reciente (seed-B)», SOL «sin corrida registrada» | — |
| F07 | Cabecera y panel de mercado podían mostrar fotos u horas distintas | Dos fragmentos con temporizador propio, cada uno con su `now` | `shell.page_top`: un fragmento por página con cabecera, título y paneles vivos; `runtime.observation` guarda la observación de la sesión; `data-cycle` en ambos | `test_observation_is_reused_within_a_cycle…`, `test_header_and_market_panel_share_one_observation` | 17/17 y 94/94 muestras en Chromium | es un muestreo; no demuestra que una lectura cruzada sea imposible |
| F08 | Un sondeo TCP del diagnóstico decía EN VIVO; el colector decía «activo/detenido» | Etiquetas de dato de mercado aplicadas a infraestructura | SONDEO ACTUAL / TCP DISPONIBLE · CQL SIN VERIFICAR / LECTURA CQL CONFIRMADA; ESTADO RECIENTE / SIN ESTADO RECIENTE DEL COLECTOR | `test_infrastructure_probe_without_cql_is_never_labeled_live` y pruebas de etiquetas | Chromium con nodos mudos (`tcp_sin_cql`) y con CQL | `VERIFICATION.md` §11 conserva las etiquetas de entonces, anotadas |
| F09 | Una falla de `system.local`/`peers_v2` después de una lectura LOCAL_QUORUM correcta descartaba el quórum | Las tres consultas compartían un `try` | El veredicto sale solo de la lectura de estado (con su hora); los metadatos fallidos quedan «sin dato» en `meta_error`; `Unavailable` en la lectura replicada es un veredicto negativo | `test_quorum_read_survives_a_later_metadata_failure` (4), `test_unavailable_on_the_replicated_read_is_a_negative_quorum_verdict` | — | una lectura confirmada no garantiza las siguientes |
| F10 | Sin un registro de falla, la reconciliación 960 → 0 desaparecía | `_reconcile` dependía de `runtime.experiments()` | `_exp2_pending()` tolera la falla | `test_reconciliation_survives_a_missing_or_invalid_fault_log` (2 registros × ausente/vacío/inválido) | clon limpio sin `cassandra_two_nodes_down.txt` | — |
| F11 | La revisión previa daba OK con CSV sin columnas o registros sin pasos | Solo comprobaba existencia | Contratos por CSV (`CSV_CONTRACT`), `validate_experiment`, `InvalidSource`; FALLA (falta / inválida / no se pudo leer), AVISO para opcionales; exit 1 solo con FALLA | 8 pruebas nuevas en `test_preflight.py` | clon limpio: FALLA y exit 1 sin el registro; exit 0 completo | — |
| F12 | El explorador exigía `docs/TRACE.md` para preseleccionar | Valor inicial leído de la traza verificada | Sugerencia desde Q3, o sin preselección y aviso | `test_trace_explorer_works_without_the_verified_trace` | — | (también se corrigió `parse_trace_md`, cuyo argumento por omisión se fijaba al importar) |
| F13 | «Ningún movimiento abrupto» sin decir sobre qué muestra | Texto fijo | `q3_counts`: 317 retornos (Q1), 217 evaluados (ventana de hasta 30, mínimo 20), 100 sin evaluar, 0 sobre \|z\| > 3; también el guion de demo | `test_q3_counts_…`, `test_q3_negative_result_is_scoped_…` | Chromium en el clon limpio | — |
| F14 | La prueba de sondeo en paralelo pasaba aunque fuera secuencial | Medía tiempos, no superposición | `threading.Barrier(3)` en `create_connection`; pico 3 | `test_probe_runs_in_parallel` | — | — |

**Encontrado durante la verificación (no estaba en la revisión):** al mover la cabecera, el toggle «Forzar modo grabado» se creaba antes de fijar su valor inicial y `scripts/dashboard.sh` (grabado) dejó de arrancar en grabado. Lo mostró Chromium sobre el clon limpio. Se corrigió en `707a54c`, con `test_recorded_launcher_starts_each_session_in_forced_recorded_mode`, que falla sin el arreglo.

**Incidente de seguridad durante el desarrollo (sin escritura):** un doble de prueba incompleto hizo que `observe` abriera `cb_analytics` contra el clúster académico con una contraseña falsa: `AuthenticationFailed`, solo lectura. Desde entonces `tests/dashboard/conftest.py` apunta `CB_CASSANDRA_HOSTS` al puerto 9 en toda prueba que no sea `live_readonly`, y `_client_with` reemplaza `_connect`.

### Resultados

- `uv run --locked ruff check .` y `ruff format --check .`: limpio.
- `uv run --locked --group dashboard pytest`: 325 passed, 1 skipped, 6 deselected.
- Integración (envoltorio, clúster desechable): 5 passed. `live_readonly`: 1 passed.
- Pruebas nuevas contra `b747007`: 43 failed y 2 errores de colección; parte son solo de interfaz (`old_code_tests_out.txt` lo separa). F03/F04/F05 se mostraron con la API común (`lifecycle_old_vs_new_out.txt`).
- Clon limpio de `707a54c` sin red: 4 vistas en GRABADO con 0 paneles «no disponible»; arranque en frío 4.15 / 5.11 / 4.00 s (antes 4.01 / 3.85 / 4.03); 324 pruebas pasan en el clon.
- Latencia con nodos mudos, re-medida: 12.01 s (anterior) contra 1.00 s y luego 0.00 s, igual que antes.
- Los contenedores académicos tienen el mismo Id y `StartedAt` antes y después; nada escribió en ellos.

### Dónde mirar en esta ronda

- `dashboard/live.py`: `_open` / `_retire` / `close` (carreras entre el hilo de apertura, el retiro y el cierre), `recent_ticks` (plazo), `_collect_status` (quórum separado de los metadatos), `tick_status` / `snapshot_mode` (procedencia).
- `dashboard/shell.py` y `dashboard/runtime.py` (`observation`): que ningún panel vivo observe por su cuenta, y que el grabado forzado no toque la red.
- `scripts/disposable_cluster.py`: que ninguna ruta llegue a `docker compose` sin `preflight`.
- `dashboard/preflight.py`: que el código de salida coincida siempre con el veredicto.
- Mediciones: el reloj monotónico de esta VM avanza ~10 % más lento que el de pared (`evidence/review_fixes_20261212/wsl_clock_out.txt`); los «intervalos de 8.57 s» del navegador eran saltos del reloj de pared.

## Rango

| | |
|---|---|
| Rama | `feat/demo-reliability-sprint` (no publicada; sin push ni PR) |
| Inicio | `34d7fd6ce0312ae4fef005f3c03952b06dec07a7` |
| Fin (código, pruebas y documentación) | `72b995a8a929d3896f84105815d04f1319cbf152` |
| Después del fin | un commit que solo actualiza este brief, `VERIFICATION.md`, `README.md` y `MEMORY.md` con el SHA y los conteos finales |

```bash
git log --oneline 34d7fd6..72b995a          # 20 commits
git diff --stat 34d7fd6..72b995a            # 55 archivos, +3771 / −855
git diff --diff-filter=MDR --stat 34d7fd6..72b995a -- evidence results docs/GUION.md docs/coinbase_monitor.pptx   # debe salir vacío
```

`a695f6d` introdujo una regresión de prueba que `07240bd` corrige (no se pudo enmendar el commit). `2467df8` excluye `evidence/` de ruff para conservar los scripts de diagnóstico tal como se ejecutaron.

## Rutas cambiadas

- **Tablero:** `dashboard/live.py` (nuevo: observación acotada en tiempo), `dashboard/claims.py` (nuevo: frases con cifras derivadas de su fuente), `dashboard/preflight.py` (nuevo), `dashboard/{app,components,data,runtime}.py`, `dashboard/views/{market,resilience,analytics,trace}.py`, `scripts/dashboard.sh`.
- **Paquete:** `src/coinbase_pipeline/config.py` (`replication_factor()`, `node_containers()`), `src/coinbase_pipeline/ops.py` (`setup_db` y `schema_statements` aceptan RF ≠ 3 solo para el clúster de pruebas de un nodo). Con las variables sin definir, el comportamiento es el de antes (RF 3, `cb-cassandra-1..3`).
- **Pruebas:** `compose.test.yaml`, `tests/integration/conftest.py` (nuevo), `tests/integration/test_cassandra.py`, `tests/unit/test_integration_guard.py`, `tests/unit/test_feed.py`, `tests/unit/test_store.py`, `tests/dashboard/{test_live,test_claims,test_preflight}.py` (nuevos), `tests/dashboard/test_dashboard.py`, `pyproject.toml` (marcadores `integration`, `live_readonly`; `addopts`).
- **Evidencia nueva** (nada existente se modificó): `evidence/diag_20261212/`, `evidence/dashboard_clean_checkout_20261212/`, `evidence/dashboard_latency_20261212/`.
- **Documentación:** `docs/DASHBOARD.md`, `docs/DEMO_DASHBOARD.md`, `docs/VERIFICATION.md` (§11 fechada, §11b nueva), `README.md`, `AGENTS.md`, `LESSONS.md` (L14), `MEMORY.md`, `docs/img/dashboard_v2_*.png` (nuevas; las capturas anteriores siguen sin cambios), este brief (`docs/review/`).

## Defectos reproducidos y su prueba de regresión

| # | Defecto (cómo se reprodujo) | Corrección | Prueba |
|---|---|---|---|
| 1 | Las pruebas del feed suponían que `ws://127.0.0.1:1` se rechaza al instante; en WSL2 *mirrored* tarda ~6 s | Fallo inyectado en `feed.connect`; servidor TCP local que acepta y calla | `tests/unit/test_feed.py::test_open_timeout_against_a_server_that_accepts_tcp_but_never_answers`, `::test_cancelling_a_hung_connect_unwinds_cleanly` |
| 2 | Con nodos que aceptan TCP y no responden CQL, el cliente anterior bloqueaba la página 12.01 s en cada refresco | `LiveClient.observe` con presupuesto de 2 s; apertura en segundo plano | `test_live.py::test_observation_respects_its_budget_when_cql_never_answers`; `evidence/dashboard_latency_20261212/` |
| 3 | Una lectura fallida que reutilizaba la foto anterior seguía rotulada EN VIVO | `snapshot_mode`: datos reutilizados → `CONECTADO · LECTURA ACTUAL FALLÓ`; tras 30 s → GRABADO | `test_failed_read_reusing_recent_data_is_not_live`, `test_reused_data_expires_after_grace_and_mode_becomes_recorded` |
| 4 | El anillo decía «sin quórum» a partir de señales del cliente | Veredicto solo desde una lectura `LOCAL_QUORUM` real (`QuorumRead`) | `test_quorum_verdict_comes_only_from_a_real_read`, `test_ring_never_claims_impossible_quorum_from_client_signals` |
| 5 | Aperturas fallidas repetidas podían acumular hilos o descriptores | Un solo intento en curso por rol, enfriamiento de 5 s, cierre del `Cluster` en fallo | `test_repeated_failed_connections_keep_resources_bounded` |
| 6 | Las pruebas de integración escribían en el clúster académico | Clúster desechable (`cb-test-cassandra`, 127.0.0.1:19141, tmpfs) y barrera por nombre de clúster | `tests/unit/test_integration_guard.py` (3 pruebas, sin clúster) |
| 7 | Frases con cifras escritas a mano en las vistas (p. ej., «tres nodos arriba» en pasos sin `nodetool`) | `dashboard/claims.py`; una igualdad solo se afirma si los datos la cumplen | `tests/dashboard/test_claims.py` (16 pruebas contra `results/` y `evidence/`) |
| 8 | Un reporte de captura de otra corrida se mezclaba con el ETL sin aviso | `load_capture` exige el mismo `run_id` | `test_dashboard.py::test_capture_report_from_another_run_is_rejected` (agregada al final del sprint) |
| 9 | La gráfica de ticks recientes unía con una recta los huecos del colector | `gap_broken` corta la línea a partir de 60 s sin ticks | `test_recent_ticks_line_breaks_across_collector_gaps` |
| 10 | Mensajes con puertos 19041–19043 fijos aunque `CB_CASSANDRA_HOSTS` apuntara a otro lado | `hosts_text()` | `test_unreachable_message_names_the_configured_hosts` |
| 11 | En un clon limpio sin `.env`, una prueba de presupuesto fallaba antes de tocar la red | Credenciales falsas explícitas en esas pruebas | corrida completa en el clon limpio (252 passed en `07240bd`) |
| 12 | El tablero cargaba fuentes de Google (falla sin red) | Source Sans y Source Code servidas por Streamlit | `evidence/dashboard_clean_checkout_20261212/` (0 peticiones fuera de 127.0.0.1) |
| 13 | Con el reporte de captura vacío, inválido o sin `stream`, la vista Mercado entera fallaba (el aviso de modo grabado leía la fecha fuera de un panel aislado). Encontrado al cerrar el sprint | La fecha se lee con respaldo, como en la barra lateral | `test_dashboard.py::test_broken_evidence_never_kills_a_page` (4 vistas × 3 daños) |

## Comandos

```bash
uv sync --locked --group dashboard
uv run ruff check . && uv run ruff format --check .
uv run --locked --group dashboard pytest                    # esperado tras la re-revisión: 325 passed, 1 skipped, 6 deselected (266 en 72b995a)
bash scripts/dashboard.sh revisar                           # esperado: termina en «el modo grabado está listo»
# Opcionales, con infraestructura:
uv run python scripts/disposable_cluster.py up && uv run python scripts/disposable_cluster.py test   # 5 passed; escribe SOLO en el clúster desechable (antes de F01: docker compose -f compose.test.yaml …, sin proyecto fijo)
uv run --group dashboard pytest -m live_readonly            # 1 passed en 72b995a; lee el clúster académico con .env
```

No ejecutar `pytest -m integration` con `CB_CASSANDRA_HOSTS` apuntando a 19041–19043: la barrera debe abortar (código 3), y eso es lo único que conviene comprobar ahí.

## Mediciones

| Qué | Resultado | Fuente |
|---|---|---|
| Arranque en frío del modo grabado (proceso nuevo → página con gráfica) | 4.01 / 3.85 / 4.03 s | `evidence/dashboard_clean_checkout_20261212/` |
| Nodos mudos: cliente anterior vs actual | 12.01 s por refresco vs 1.00 s y luego ≤0.01 s | `evidence/dashboard_latency_20261212/` |
| Clúster académico sano, 30 rondas | anterior p50 87 / p95 93 / máx 481 ms; actual p50 21 / p95 25 / máx 223 ms | `evidence/diag_20261212/dashboard_observe_latency_academic.ndjson` |
| Clon limpio | 0 aperturas del directorio original de 3 399; solo `bind 127.0.0.1` | `evidence/dashboard_clean_checkout_20261212/audit_summary.txt` |

## Riesgos y límites que siguen abiertos

1. **L14 sin causa confirmada.** La autenticación a `LOCAL_QUORUM` falla de forma intermitente porque se descartan lecturas entre réplicas (`evidence/diag_20261212/README.md`). La hipótesis de relojes no está confirmada. Hubo ventanas sanas, no recuperación demostrada. No se reinició nada: un reinicio escalonado es decisión del equipo.
2. `CONECTADO · COLECTOR DETENIDO` era una inferencia (sin estado en >15 s), no una observación del proceso. Desde F08 dice `SIN ESTADO RECIENTE DEL COLECTOR`.
3. El primer ciclo tras abrir la sesión puede mostrar un nodo como «TCP sí · CQL no» mientras el driver abre su pool (~0.5 s, medido). La revisión previa espera 1 s; el tablero se corrige en el siguiente ciclo.
4. Un solo equipo (WSL2) y un solo navegador (Chromium headless). El modo EN VIVO del diseño nuevo se vio solo contra el clúster desechable con un colector escribiendo; esas capturas no se versionaron.
5. El gancho de auditoría del clon limpio ve aperturas hechas desde Python, no las de bibliotecas nativas.
6. Sin flujo de CI: era opcional y no se puede ejercitar sin publicar la rama.
7. Previo al sprint y sin tocar: `presentation/build_deck.py` no lee el formato nuevo de `docs/GUION.md`.
8. Las filas sintéticas `ZZTEST-USD` siguen en el keyspace académico; no se borraron, conforme a las instrucciones.

## Dónde mirar con más cuidado

- `dashboard/live.py`, `observe()`: concurrencia entre el hilo de apertura y el ciclo de 5 s; que ninguna ruta espere más que `OBSERVE_BUDGET_S`.
- `dashboard/data.py`, `overall_mode` y `snapshot_mode`: que ningún camino rotule EN VIVO sin una lectura correcta en este ciclo.
- `dashboard/claims.py`: que cada frase siga siendo verdadera si cambian los archivos de origen.
- `tests/integration/conftest.py`: que la barrera corra antes de cualquier escritura.
