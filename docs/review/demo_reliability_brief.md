# Brief de revisión (solo lectura): sprint «Demo Excellence & Reliability»

Para un revisor independiente (Codex). Revisar sin modificar nada: ni archivos, ni Docker, ni el clúster académico más allá de lecturas.

## Origen del alcance

El sprint se ejecutó a partir del texto pegado «Gate 0 Accepted — Begin Implementation». Ese texto menciona un «prompt original del sprint» que **no está disponible** en ninguna transcripción; no se reconstruyó ni se supuso. Todo requisito citado aquí viene del texto pegado.

## Residuos de C01–C03 (2026-12-13)

**Esto es lo que hay que revisar ahora.** Codex revisó `f12cde7` (código `ec2102f`) y reprodujo tres defectos acotados en C01–C03. Los corrigen dos commits sobre `f12cde7` (cada uno con código, pruebas, evidencia y documentación): `412dafc` y el siguiente, que endurece C01 (atributos exactos en cada nivel del JUnit, totales comparados como texto) tras una comprobación propia antes de cerrar. Sin revisión independiente ni interna de esta corrección. Evidencia: `evidence/residual_corrections_20261213/README.md`; matriz: `docs/VERIFICATION.md` §11f.

| # | Disposición | Arreglo | Prueba que lo fija |
|---|---|---|---|
| C01 | corregido | `scripts/disposable_cluster.py`: `junit_report` (reemplaza a `junit_cases`) exige `<testsuites name="pytest tests">` con un único `<testsuite name="pytest">`, solo `<testcase>` directos, en cada uno a lo sumo un `skipped`/`failure`/`error`, y los atributos exactos de cada nivel (`JUNIT_ATTRS`: raíz `name`; testsuite `name`, los cuatro totales, `time`, `timestamp`, `hostname`; testcase `classname`, `name`, `time`), así que no hay totales en la raíz ni marcas ajenas; `tests`, `failures`, `errors` y `skipped` iguales, como texto, al conteo de los casos (por presencia, como pytest). Si no: exit 4 «informe JUnit no válido». `integration_verdict` conserva el orden: código de pytest ≠ 0 primero, luego la forma, luego las cinco identidades exactas. | `test_disposable_cluster.py`: `test_contradictory_suite_totals_are_rejected` (11, incluidos `²`, `٥` y `05`), `test_unexpected_report_structure_is_rejected` (13: otra raíz, testsuite como raíz, testsuites sin nombre, dos testsuites, otro nombre, casos anidados, elemento ajeno, hijo ajeno, totales en la raíz, atributo ajeno en raíz/testsuite/caso, caso sin `time`), `test_pytest_failure_still_propagates_with_a_malformed_report`, `test_report_written_by_the_supported_pytest_invocation_is_accepted` (este pytest escribe el informe con la misma invocación; todas aprobadas → 0, una saltada → 4 sin problema de forma) |
| C02 | corregido | `tests/conftest.py`, `guarded_connect`: primero `_targets(self)` (puede bloquear), después una sola lectura de la tupla `state` y el `connect` real sin nada en medio. Sin candado nuevo: la tupla que se reemplaza entera es la sincronización existente; un candado soltado antes de despachar no agrega nada y retenerlo durante `connect` está prohibido. Lo ya despachado no se revoca. | `test_connection_guard.py`: `test_connect_resumed_after_its_window_closed_never_reaches_the_driver` (subproceso, paquete `cassandra` doble, contact point cuya `address` avisa y espera un evento; liberado en `pytest_sessionfinish` → bloqueado y el doble no lo recibe; control liberado con la ventana abierta → llega) |
| C03 | corregido | `dashboard/live.py`, `recent_ticks`: dentro de la rama `current is None or current.done()`, el plazo otra vez justo antes de `submit`. Los demás controles (incluido el del trabajador) sin cambios; ejecutor sin cambios. | `test_live.py`: `test_chart_request_that_expired_inspecting_the_previous_chart_sends_no_cql` (reloj falso; `Future` terminado cuyo `done()` adelanta el reloj; sin trabajo nuevo, 0 CQL y `guard("Ticks recientes")` muestra la gráfica no disponible) |

Comandos (resultados en la evidencia):
```
uv run --locked ruff check . && uv run --locked ruff format --check .
uv run --locked --group dashboard pytest                                   # 466 passed, 1 skipped, 7 deselected
uv run --locked --group dashboard pytest tests/unit/test_disposable_cluster.py tests/unit/test_connection_guard.py tests/dashboard/test_live.py   # 169 passed, 1 deselected
bash evidence/residual_corrections_20261213/regressions_vs_old.sh          # pruebas nuevas contra f12cde7, solo dobles
# Con infraestructura (solo el clúster desechable; una vez con cada versión del validador):
uv run python scripts/disposable_cluster.py up && uv run python scripts/disposable_cluster.py test && uv run python scripts/disposable_cluster.py down
```

Dónde mirar con más cuidado:
- `scripts/disposable_cluster.py`: `junit_report` (qué forma acepta) y el orden de `integration_verdict`.
- `tests/conftest.py`: `guarded_connect` (orden destinos → política → despacho).
- `dashboard/live.py`: `recent_ticks`, la rama que encola.

Límites declarados: la autorización se decide al despachar (lo ya despachado no se revoca); el validador acepta solo la forma de pytest 9 sin `junit_logging` ni `record_property` (otra versión o configuración hace fallar `test` hasta ajustarlo); en la repro de C03 el código anterior ya enviaba 0 CQL (lo detenía el control del trabajador): el defecto era encolar; `evidence/final_corrections_20261213/regressions_vs_old.sh` ya no corre completo con las pruebas actuales (su parte C01 falla al recoger: el armador de informes usa `dc.JUNIT_OUTCOMES`, que `ec9d9fa` no tiene); no se tocó.

## Correcciones finales C01–C03 (2026-12-13, historia)

Codex verificó el cierre R01–R10 sobre `d419e0d`: el modo grabado quedó verificado de forma independiente y quedaron tres defectos. Rango: `d419e0d..ec2102f` (código) y el commit de evidencia/documentación posterior. **Código final `ec2102f`.** Sin revisión independiente ni interna de estas correcciones (se pidió no hacer otra revisión amplia). Evidencia: `evidence/final_corrections_20261213/README.md`; matriz: `docs/VERIFICATION.md` §11e.

| # | Disposición | Arreglo | Prueba que lo fija |
|---|---|---|---|
| C01 | corregido | `scripts/disposable_cluster.py`: `test` con cualquier argumento → exit 2 (se eliminaron `TEST_FLAGS` y `check_test_args`); siempre `pytest -m integration tests/integration --junitxml`. `junit_cases` lee cada `<testcase>` (desde los residuos: `junit_report`, que además exige la forma de pytest); `integration_verdict` propaga primero un código de pytest ≠ 0 y luego exige exactamente `EXPECTED_TESTS` (5 pares `classname`/`name`, tomados de un JUnit real): faltantes, ajenas, duplicadas, saltadas, fallidas o con error → 4. Destino Docker, contenedor, CQL y autenticación sin cambios. | `test_disposable_cluster.py`: `test_success_requires_exactly_the_five_expected_identities` (1 prueba, 5 identidades incorrectas, otro módulo, duplicadas, ajena), `test_the_complete_suite_is_the_only_success`, `test_main_rejects_arguments_that_could_retarget` (+ `-k`, `-q`, `-x`, `-v`) |
| C02 | corregido | `tests/conftest.py`: `Cluster.connect` se reemplaza al importar el conftest y nunca se restaura (marca `_cb_connection_guard` contra doble envoltura). Estado `(política, etiqueta, destino)` en una tupla que se reemplaza entera. Fuera de una ventana: bloqueado. Ventanas: `real_driver` (loopback fuera de puertos conocidos) y `live_readonly` durante la prueba, como antes; `integration` durante su `pytest_runtest_protocol` (su barrera de identidad es un fixture de sesión). Lo bloqueado entre pruebas falla la sesión al cerrar sus fixtures; antes de la primera o después de la última, en `pytest_sessionfinish` (código 1); después, bloqueado y aviso por stderr. | `test_connection_guard.py`: `test_late_thread_after_session_teardown_never_reaches_the_driver`, `test_integration_keeps_its_window_and_late_work_after_it_is_blocked` (subproceso, paquete `cassandra` doble que registra lo recibido, hilos no demonio que conectan en `pytest_sessionfinish` y tras `pytest_unconfigure`) |
| C03 | corregido | `dashboard/live.py`, `recent_ticks`: plazo vencido → `SourceMissing` al volver de `wait()` y bajo el candado justo antes de encolar; `_recent_ticks`: `check()` al empezar (antes de pedir la sesión) y después de obtenerla (antes del CQL). Sin cambios en el trabajador único, la degradación solo de la gráfica ni los controles de plazo del resultado. | `test_live.py`: `test_chart_request_that_expired_waiting_for_another_session_sends_no_cql` (reloj falso; vence durante la espera o al retomar el candado), `test_chart_job_that_starts_after_its_deadline_sends_no_cql` (`ManualExecutor`) |

Comandos (código final; resultados en la evidencia):
```
uv run --locked ruff check . && uv run --locked ruff format --check .
uv run --locked --group dashboard pytest                                   # 437 passed, 1 skipped, 7 deselected
uv run --locked --group dashboard pytest tests/unit/test_disposable_cluster.py tests/unit/test_connection_guard.py tests/dashboard/test_live.py
bash evidence/final_corrections_20261213/regressions_vs_old.sh             # pruebas nuevas contra ec9d9fa, solo dobles
# Con infraestructura (solo el clúster desechable):
uv run python scripts/disposable_cluster.py up && uv run python scripts/disposable_cluster.py test && uv run python scripts/disposable_cluster.py down
```

Dónde mirar con más cuidado:
- `tests/conftest.py`: el orden entre `pytest_runtest_protocol`, el fixture de sesión y el de cada prueba (quién deja qué política al salir), y `pytest_sessionfinish` con `trylast`.
- `scripts/disposable_cluster.py`: `integration_verdict` y `EXPECTED_TESTS`.
- `dashboard/live.py`: `recent_ticks` (los dos controles nuevos) y el comienzo de `_recent_ticks`.

Límites declarados: después de `pytest_sessionfinish` un intento queda bloqueado pero la sesión no puede fallar por él; la política sigue siendo la de la ventana en curso (no la del creador del hilo); la prueba de C02 usa 127.0.0.1:9042 y un driver doble (el aislamiento no depende de ese puerto); `EXPECTED_TESTS` exige actualización si cambia la suite de integración (falla cerrado).

## Cierre R01–R10: re-revisión focalizada (2026-12-12, historia)

Codex re-revisó `012b075` (CHANGES REQUIRED, R01–R10) y se aceptaron los diez. Rango: `012b075..ec9d9fa` (código) y los commits de evidencia/documentación posteriores. **Código final `ec9d9fa`.** No hay aprobación independiente: hubo una revisión automatizada de solo lectura sobre `ea29ba9` (4 revisores + 4 verificadores; 10 de 11 hallazgos confirmados, 1 refutado por ser previo) y la segunda tanda (`bc0a421`, `b11689a`, `bcc328f`, `ec9d9fa`) no tuvo otra revisión. Evidencia: `evidence/review_closure_20261212/README.md`; matriz: `docs/VERIFICATION.md` §11d.

| # | Disposición | Arreglo | Prueba que lo fija |
|---|---|---|---|
| R01 | corregido | `scripts/disposable_cluster.py`: `docker --host unix:///var/run/docker.sock` en cada llamada (Compose incluido) y `DOCKER_HOST` igual en el entorno de Docker y de pytest (`setup_db` hace `docker exec`); `DOCKER_HOST` distinto, `DOCKER_CONTEXT` distinto de `default` o variables TLS heredadas → ABORTADO antes de cualquier llamada; antes de mutar: socket presente, contexto `default` con ese endpoint e ID del daemon; `test`: el contenedor de ese daemon, `healthy`, con la etiqueta del proyecto y publicando solo `127.0.0.1:19141`. Cualquier error al establecerlo → aborta. Sin soporte de daemons remotos. | `tests/unit/test_disposable_cluster.py` (corredores controlados, sin llamar a Docker; el script real con un `PATH` sin `docker`) |
| R02 | corregido | Puerto mudo → exit 3 antes de pytest; `CB_INTEGRATION_STRICT=1` convierte el «saltar» de conftest en `pytest.exit` (3); el envoltorio lee el JUnit y exige ≥1 ejecutada y ninguna saltada, fallida ni con error (si no, 4); imprime los conteos. | ídem + `test_integration_guard.py` |
| R03 | corregido | `wait_for_identity`: plazo absoluto (ningún intento empieza sin tiempo, esperas recortadas, cada intento recibe el tiempo restante y una respuesta tardía se rechaza); `_attempt_identity`: `connect_timeout`/`control_connection_timeout` = min(10, restante), consulta con el restante, sin segunda credencial sin tiempo. Declarado: el driver puede pasarse en `connect()`/`shutdown()`. Una identidad ajena sigue siendo terminal en el acto. | `test_integration_guard.py` (reloj falso; `Cluster` doble) |
| R04 | corregido | `LiveClient._open` mira `_closed` bajo el candado antes de conectar. | `test_open_queued_before_close_never_connects_after_it` (`ManualExecutor`) |
| R05 | corregido, con compromiso | Cierres y aperturas llevan hora de inicio. Un cierre pasa a «bloqueado» a los 15 s (`DISPOSE_STALL_S`) y una apertura a los 3 × `connect_timeout` + 15 s. Desde ahí el rol se informa deshabilitado, con la instrucción de reinicio, y no como «se reabre en el próximo ciclo». Se recupera solo si el driver termina. No se lanzan reemplazos: hay a lo sumo una tarea por rol y el modo grabado no cambia. Python no puede cancelar el `shutdown()` en curso. La instrucción se midió con Streamlit: Ctrl+C no basta, cerrar la terminal sí (`streamlit_stall/`). | `test_held_driver_shutdown…`, `test_stalled_driver_shutdown…`, `test_stalled_opening_cleanup…` |
| R06 | corregido | `recent_ticks` corre en un hilo propio de un trabajador. La página espera como mucho el presupuesto, y el plazo se controla después de armar la tabla, de convertir las horas y de ordenar. Hay una gráfica a la vez: si otra sesión tiene una dentro de su plazo, se la espera dentro del propio; si la otra ya pasó el suyo, se falla en el acto sin encolar. Un resultado tardío se descarta, y una cancelación por `close()` se informa como cliente cerrado. | `test_slow_chart_transformation…`, `test_two_sessions_asking_for_charts_at_once…`, `test_chart_cancelled_by_close…` |
| R07 | corregido | `data.JSON_CONTRACT`: las rutas anidadas que leen las vistas, con tipo (bool no cuenta como número). La revisión previa usa `load_checked_json` y además ejecuta lo que Capas y la tarjeta de activo leen dentro de `counts.silver_by_product` (los 5 activos, enteros) y de `rows_by_ingest_run_in_source` (enteros, `claims.outside_rows`). Las vistas no cambiaron: cada panel sigue cayendo solo. | `test_preflight.py` (8 casos), `test_broken_metadata_takes_down_only_its_panel` |
| R08 | corregido | `tests/conftest.py`: `Cluster.connect` reemplazado en toda la sesión. La política sale de la prueba en curso: bloquear por omisión; `real_driver`, solo 127.0.0.1 fuera de los puertos de clústeres conocidos (incluye 9041–9043 del curso); `live_readonly`/`integration`, permitido. El bloqueo es inmediato y con diagnóstico, y la prueba falla al terminar aunque el error quede absorbido en un hilo. Los intentos entre pruebas hacen fallar la sesión. Una sesión que mezcla pruebas reales y simuladas se aborta (exit 4). | `tests/unit/test_connection_guard.py` (pytester en subproceso) |
| R09 | corregido | Marcador `docker_daemon`, excluido por omisión. Las pruebas de CLI que no necesitan daemon usan un `DOCKER_HOST` inexistente. | `r09_no_daemon_out.txt` |
| R10 | corregido | `test` ya no acepta rutas, nodos, `--lf`, `--rootdir`, `--pyargs` ni `-k` que empiece con `-`; siempre `pytest -m integration tests/integration`. Desde C01, `test` no acepta ningún argumento. | `test_disposable_cluster.py` |

Compromiso de R05: se eligió degradar con instrucción de reinicio, no reemplazar el trabajador. Un reemplazo deja un hilo colgado más cada vez y no se puede acotar sin un supervisor de procesos, que el alcance excluye. El costo es que un cierre colgado para siempre deja ese rol sin lectura en vivo hasta reiniciar.

Comandos (código final; resultados en la evidencia):
```
env -u PYTHONPATH uv run --locked ruff check . && env -u PYTHONPATH uv run --locked ruff format --check .
env -u PYTHONPATH uv run --locked --group dashboard pytest                 # 420 passed, 1 skipped, 7 deselected
DOCKER_HOST=unix:///nonexistent.sock env -u PYTHONPATH uv run --locked --group dashboard pytest   # 420 passed
env -u PYTHONPATH uv run --locked --group dashboard pytest -m docker_daemon   # 1 passed (lee el daemon local)
python evidence/review_closure_20261212/wrapper_old_vs_new.py <copia de 012b075 | raíz>   # sin Docker real
# Con infraestructura (solo el clúster desechable):
uv run python scripts/disposable_cluster.py up && uv run python scripts/disposable_cluster.py test && uv run python scripts/disposable_cluster.py down
```

Dónde mirar con más cuidado:
- `scripts/disposable_cluster.py`: `check_docker_env`, `verify_endpoint`, `container_problems`, `integration_verdict`, y el orden de `main`.
- `dashboard/live.py`: el bucle de `recent_ticks`, `_start` con `_opening_at` y `_disposing`, y `close()` con la gráfica cancelada.
- `tests/conftest.py`: la política por prueba y su límite declarado (un hilo tardío se juzga por la prueba en curso: falla si es simulada; si es `real_driver`, pasa hacia 127.0.0.1 fuera de los puertos prohibidos). Comandos viejos que mezclan pruebas reales y simuladas (`pytest -m "not integration"`) ahora salen con 4, a propósito.

Sin verificar: el rechazo frente a un daemon remoto real; un `Cluster.shutdown()` real colgado. `evidence/review_fixes_20261212/identity_wait.py` corresponde a `1bb96bf` y no corre con la firma nueva (no se modificó). Incidente sin escritura: ver el README de la evidencia.

## Re-revisión: correcciones previas a la fusión (2026-12-12; historia)

La revisión anterior dio **CHANGES REQUIRED** y se aceptaron los 14 hallazgos. Esta sección era lo que había que revisar en la ronda anterior. Las secciones siguientes («Rango» en adelante) describen el sprint original y se conservan como historia. No hay aprobación independiente de esta ronda: solo una revisión automatizada de solo lectura, descrita abajo.

| | |
|---|---|
| Base de la ronda | `b7470078b79e1e7f615cedf9bcdb58447f39acea` (último commit de la revisión anterior) |
| Fin del código | `7dbfbfe` (ver `git log`; SHA completo con `git rev-parse 7dbfbfe`) |
| Después | commits de evidencia y documentación únicamente |

```bash
git log --oneline b747007..HEAD
git diff --stat b747007..7dbfbfe -- dashboard scripts tests compose.test.yaml AGENTS.md
git diff --diff-filter=MDR --stat 34d7fd6..HEAD -- evidence results docs/GUION.md docs/coinbase_monitor.pptx   # vacío
```

Commits de código:
- primera ronda: A `1bb96bf` (F01, F02), D `626c445` (F10–F13), B+C `88010c3` (F03–F09, F14; comparten `dashboard/live.py`), y `707a54c` (regresión hallada en la verificación);
- tras la revisión independiente: A `2209197`, B+C `b744c99`, D `7dbfbfe`.

| # | Falla original | Causa | Arreglo | Prueba de regresión | Verificación | Límite que queda |
|---|---|---|---|---|---|---|
| F01 | `docker compose -f compose.test.yaml` con `COMPOSE_PROJECT_NAME=coinbase-pipeline` heredado resolvía al proyecto académico (reproducido con `config`) | El nombre del proyecto dependía del entorno, de `.env` y del directorio | `scripts/disposable_cluster.py`: proyecto, directorio, archivo y `--env-file /dev/null` fijos; sin `COMPOSE_*`; `COMPOSE_REMOVE_ORPHANS=false`; configuración resuelta y daemon verificados antes de `up`, `test` y `down` (un contenedor con el nombre fijo y sin etiqueta de proyecto cuenta como ajeno). `test` solo acepta `-k/-x/-q/-v/--tb`, `-p no:cacheprovider` y rutas `tests/integration` (rechaza `-m`, `--noconftest`, `-p`, `-c`, `-o`), corre sin `PYTEST_*` y exige el contenedor sano | `tests/unit/test_disposable_cluster.py` (30, incluye `docker compose config` real con entorno hostil y `main()` con dobles) | `integration_out.txt`: argumentos rechazados con exit 2; 5 passed. Con el clúster abajo, `test` da exit 3 | `up` se ejecutó solo con el entorno normal; la hostilidad se probó con `config` y con dobles, sin intentos destructivos |
| F02 | La barrera de identidad fallaba si el rol `cassandra` aún no existía (aparece ~10 s después del puerto) | Un solo intento; no distinguía «auth sin inicializar» de «identidad equivocada» | `wait_for_identity`: reintento acotado (120 s) solo de `NotReady`; una identidad inesperada aborta de inmediato | 4 pruebas en `test_integration_guard.py` | `identity_wait_out.txt` (33 reintentos con superusuario retrasado 45 s); `coldstart_compose_out.txt` | — |
| F03 | Una conexión que terminaba de abrir después de `close()` quedaba publicada y viva | `_open` publicaba sin mirar si el cliente estaba cerrado | `_closed`; `_start` rechaza trabajo; `_open` cierra el resultado tardío en su hilo, y el rol sigue en `_opening` hasta que el shutdown termina, así que `close()` no informa «cerrado» antes de tiempo | `test_connection_opened_after_close_is_shut_down_not_published`, `test_close_is_not_done_while_a_late_connection_is_still_shutting_down` | `lifecycle_old_vs_new_out.txt` | dobles del driver |
| F04 | Retirar una sesión rota bloqueaba el refresco durante `shutdown()` (350 ms medidos) | `reset()` cerraba en línea | `_retire`: se quita bajo el candado y se cierra en el mismo executor (máx. una tarea por rol); una falla tardía no retira a la sesión nueva; `cache_resource(on_release=close)` (no garantizado al apagar el servidor) | `test_failed_read_does_not_wait_for_driver_shutdown`, `…late_failure…spares_its_replacement`, `test_repeated_refresh_stress_keeps_work_bounded`, `test_releasing_the_cached_client_closes_it` | 0 ms; `stress_disposable_out.txt` (driver real, 200 refrescos) | si el executor ya está cerrado, el cierre cae a un hilo daemon |
| F05 | `recent_ticks` podía tardar 3 s por cubeta, y más con paginación | `timeout=3.0` por consulta; el driver reinicia el plazo por página | Plazo de 2 s de punta a punta (sesión, las dos cubetas a la vez, materialización revisada cada 100 filas); `fetch_size=None`; si se agota, solo cae la gráfica y la sesión se conserva | `test_recent_ticks_respects_one_end_to_end_deadline` (3 casos) | anterior 3.63 s, ahora 2.00 s | sin paginación, una partición grande llega entera (tope `LIMIT 30000`); en Mercado EN VIVO, un ciclo puede sumar observación + ticks (~4 s peor caso) |
| F06 | Un tick reciente de otra corrida, o sin `ingest_run_id`, podía sostener EN VIVO | El modo miraba el tick más reciente y el colector por separado | `newest_tick(..., runs)` y `tick_status`; nulo no es evidencia; tarjetas con su corrida; gráfica con otras corridas en gris | 5 pruebas F06 + AppTest | `browser_live_provenance_final_out.txt` | — |
| F07 | Cabecera y panel de mercado podían mostrar fotos u horas distintas | Dos fragmentos con temporizador propio | `shell.page_top` (un fragmento por página) + `runtime.observation`; `data-cycle` en ambos. Lo que queda fuera del fragmento (flujo de ingesta) usa hora absoluta | `test_observation_is_reused_within_a_cycle…`, `test_header_and_market_panel_share_one_observation`, `test_flow_note_uses_absolute_time_not_a_relative_age` | código final: 16/16 y 42/42 muestras comparables (31 en GRABADO, sin panel, no cuentan) | es un muestreo |
| F08 | Un sondeo TCP decía EN VIVO; el colector, «activo/detenido» | Etiquetas de mercado aplicadas a infraestructura | SONDEO ACTUAL / TCP DISPONIBLE · CQL SIN VERIFICAR / LECTURA CQL CONFIRMADA; ESTADO RECIENTE / SIN ESTADO RECIENTE DEL COLECTOR; ningún pie dice EN VIVO si la cabecera no (pie LECTURA ACTUAL); un sondeo fallido no se rotula «modo grabado» | `test_infrastructure_probe_without_cql_is_never_labeled_live`, `test_live_footers_never_say_en_vivo_when_the_header_does_not`, `test_cluster_panel_does_not_claim_recorded_mode_when_the_probe_failed` | `browser_silent_nodes_out.txt` | `VERIFICATION.md` §11 conserva las etiquetas de entonces, anotadas |
| F09 | Una falla de `system.local`/`peers_v2` posterior a una lectura LOCAL_QUORUM correcta descartaba el quórum | Las tres consultas compartían un `try` | El veredicto sale solo de la lectura de estado (con su hora); metadatos fallidos → «sin dato»; `Unavailable`, también envuelto en `NoHostAvailable` como lo entrega el driver real con su política de reintento, es veredicto negativo y no retira la sesión | `test_quorum_read_survives_a_later_metadata_failure` (4), `test_unavailable_on_the_replicated_read_is_a_negative_quorum_verdict` (3) | — (no se provocó una pérdida de quórum real) | una lectura confirmada no garantiza las siguientes |
| F10 | Sin un registro de falla desaparecía la reconciliación 960 → 0 | `_reconcile` dependía de `runtime.experiments()` | `_exp2_pending()` tolera la falla | `test_reconciliation_survives_a_missing_or_invalid_fault_log` (6) | clon limpio sin `cassandra_two_nodes_down.txt` | — |
| F11 | La revisión previa daba OK con CSV sin columnas o registros sin pasos | Solo comprobaba existencia | `CSV_CONTRACT` con las columnas que leen las vistas; todos los activos en los CSV por activo; Q3 cruzado con Q1; movimientos Q3 vacíos solo si no hubo evaluados; `validate_experiment`; `InvalidSource` (captura de otra corrida o sin forma esperada → «inválida»); exit 1 solo con FALLA | `test_preflight.py` (contratos, Q3, clases de falla) | clon limpio: FALLA y exit 1 sin el registro; exit 0 completo | la traza (`TRACE.md`) se valida por secciones, no celda por celda |
| F12 | El explorador exigía `docs/TRACE.md` para preseleccionar | Valor inicial leído de la traza verificada | Sugerencia desde Q3, o sin preselección y aviso | `test_trace_explorer_works_without_the_verified_trace` | — | — |
| F13 | «Ningún movimiento abrupto» sin decir sobre qué muestra | Texto fijo | `q3_counts` (317 / 217 / 100 / 0, derivados de `results/`, y cruzados por activo); también la introducción de la pestaña, el README, §Spark de `VERIFICATION.md` y el guion de demo (no `docs/GUION.md`) | `test_q3_counts_…`, `test_q3_negative_result_is_scoped_…` | Chromium en el clon limpio | — |
| F14 | La prueba de sondeo en paralelo pasaba aunque fuera secuencial | Medía tiempos, no superposición | `threading.Barrier(3)`; pico 3 | `test_probe_runs_in_parallel` | — | — |

**Encontrado durante la verificación:** al mover la cabecera, el toggle «Forzar modo grabado» se creaba antes de fijar su valor inicial y el lanzador grabado dejó de arrancar en grabado. Lo mostró Chromium sobre el clon limpio. Se corrigió en `707a54c`, con una prueba que falla en `88010c3`.

**Revisión independiente de solo lectura:** sobre `90e6c37`, 5 revisores por frente, sin Docker. Los tres commits que siguieron (`2209197`, `b744c99`, `7dbfbfe`) no tuvieron otra revisión: solo sus pruebas y la evidencia. No hubo hallazgos altos. Los medios y bajos verificados se corrigieron en `2209197`, `b744c99` y `7dbfbfe` y quedan en la tabla. También se corrigieron cifras de esta documentación: «94/94» incluía 36 muestras sin panel; las corridas intermedias de Chromium no eran de un commit; F08 con nodos mudos no estaba versionado. De las 28 pruebas añadidas, 25 fallan contra `90e6c37` (`new_tests_vs_90e6c37_out.txt`; las 3 restantes son casos de control).

**Incidente de seguridad durante el desarrollo (sin escritura):** un doble de prueba incompleto hizo que `observe` abriera `cb_analytics` contra el clúster académico con una contraseña falsa: `AuthenticationFailed`, solo lectura. Desde entonces `tests/dashboard/conftest.py` apunta `CB_CASSANDRA_HOSTS` al puerto 9 en toda prueba que no sea `live_readonly`.

### Resultados (código final `7dbfbfe`)

- `ruff check .` y `ruff format --check .`: limpio.
- `uv run --locked --group dashboard pytest`: 352 passed, 1 skipped, 6 deselected (tres corridas seguidas).
- Integración (envoltorio, clúster desechable): 5 passed. `live_readonly`: 1 passed.
- Clon limpio sin red: 4 vistas en GRABADO con 0 paneles «no disponible»; 351 pruebas pasan en el clon.
- **Arranque en frío:** 3.39–4.51 s en 6 corridas; en `707a54c`, una de 3 tardó 5.11 s. El requisito «≤5 s» queda **failed** en lectura estricta (1 de 9 corridas).
- Latencia con nodos mudos: igual que antes (12.01 s → 1.00 s y luego 0.00–0.01 s).
- Estrés con el driver real (clúster desechable): 3 × 200 refrescos, 600 de 600 correctos, observe p95 ≤ 0.189 s, hilos 10 → 2, `close` True. En otra corrida, con el clúster recién creado y sin datos, 1 ciclo de 200 recibió `OperationTimedOut` del servidor (sin bloqueo).
- Contenedores académicos: mismo Id y `StartedAt` antes y después (`academic_containers.txt`).

### Dónde mirar en esta ronda

- `dashboard/live.py`: `_open` / `_retire` / `close` (carreras), `_unwrap_unavailable`, `recent_ticks` (plazo), `_collect_status` (quórum separado de metadatos), `tick_status` / `snapshot_mode` (procedencia).
- `dashboard/shell.py` y `dashboard/runtime.py` (`observation`): que ningún panel vivo observe por su cuenta, que el grabado forzado no toque la red, y el orden toggle / valor inicial en `app.py`.
- `scripts/disposable_cluster.py`: que ninguna ruta llegue a `docker compose` o a pytest sin `preflight` y sin el filtro de argumentos.
- `dashboard/preflight.py` y `CSV_CONTRACT`: que el código de salida coincida con el veredicto y que el contrato cubra lo que leen las vistas.
- Mediciones: el reloj monotónico de esta VM avanza ~10 % más lento que el de pared (`wsl_clock_out.txt`).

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
uv run --locked --group dashboard pytest                    # esperado tras la re-revisión: 352 passed, 1 skipped, 6 deselected (266 en 72b995a)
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
