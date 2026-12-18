# MEMORY.md — estado del proyecto (handoff)

Actualizado: 2026-12-17, al cerrar los residuos F03/F05 de la re-revisión de Codex sobre `2d15287`. Es un registro de estado, no un diario: reescribir, no acumular.

## Estado actual
- **Residuos F03/F05 (re-revisión de Codex sobre `2d15287`; F01, F02, F04 y F06 pasaron): hechos y verificados, un commit sobre `2d15287`. Sin publicar. Siguiente: lo que diga Codex.**
  - F03: `launch_check` imprime en stdout solo el destino validado y `dashboard.sh grabar` lo pasa a Streamlit en `CB_CASSANDRA_HOSTS`; `data.load_env` (antes, código de importación) lo fija al grabar; `data.recording_destination_block` bloquea sondeo (`live.probe_nodes`), sesiones (`LiveClient._connect`) y foto (`runtime._live_snapshot`) al grabar con destino no aprobado, también con `streamlit run` directo. Pruebas con `network_spy` (conftest del tablero): registra y rechaza toda conexión.
  - F05: `docs/DEMO_DASHBOARD.md` con el texto descriptivo de Codex (sin «chicas frente al error»). Queda `claims.q2_note` («A 10 s el efecto Epps tiende a subestimar…; no se midió a otras frecuencias»): no se muestra en la app (solo `preflight` la arma como comprobación) y contradice que x4 sí midió 30/60 s; sin tocar.
  - Pruebas: 9 nuevas o cambiadas; en `2d15287` 8 fallan (4 por intentos a 127.0.0.1:9042, 3 `AttributeError` de nombres nuevos, 1 stdout) y 1 control pasa; ahora suite 998 passed, 2 skipped (pyspark), 7 deselected; ruff limpio; `revisar` «listo»; arranque real de la demo con «Grabar» habilitado y el destino fijado en el entorno de Streamlit. Matriz §11j; evidencia `evidence/codex_residuals_20261217/`.
- **Correcciones F01–F06 (Codex sobre `ac511ce`): hechas y verificadas (`67ebf09`, `2d15287`); re-revisadas: quedaron los residuos de arriba.**
  - F01: captura con código 0 y 0 tickers válidos → `failed`/`failure: empty` (diario e informe intactos), franja «Falló» sin oferta de procesar; `process_run.sh` la rechaza antes de escribir. Regla única: `coinbase_pipeline.recording.empty_capture_reason`.
  - F02: `grabar` fija `--server.address 127.0.0.1` justo después del script, rechaza cualquier `--server.address`, quita `STREAMLIT_SERVER_ADDRESS` y corre `python -m dashboard.launch_check` (click + cargador de config de Streamlit, sin servidor). En la app, `views.market.loopback_problem` deshabilita «Grabar».
  - F03: `config.recording_hosts()` solo acepta 127.0.0.1:19041–19043 literales; se valida en `launch_check` (con `.env`), `rec.start`/`start_blocked` y el envoltorio; el hijo recibe el destino validado fijado en su `env`. Pruebas de interfaz: fixture `approved_destination` (no cambia `CB_CASSANDRA_HOSTS`).
  - F04: los activos de 5 · Movimientos abruptos salen de `q3_zscore_series.csv`; un activo de Q1 sin fila en Q3 = 0 evaluados.
  - F05/F06: el orden por frecuencia cambia (30 s: BTC–SOL 0.82 > BTC–ETH 0.80); 4 huecos = 33 ids tras la reconexión, sin afirmar pérdida en origen; credenciales = separación de roles, no aislamiento (el tablero carga el `.env`).
  - Pruebas: de las 80 nuevas, contra `ac511ce` 74 fallan, 2 dan error de preparación y 4 controles pasan (el mensaje de `67ebf09` dice 75, de un borrador); ahora suite por omisión 990 passed, 2 skipped (pyspark), 7 deselected (910 previas + 80 nuevas), ruff limpio, `revisar` «listo» (3 avisos de traza). Arranque real de la demo con `.env` real: «Grabar» habilitado en CONECTADO, sin clic. Matriz: `docs/VERIFICATION.md` §11i; evidencia: `evidence/codex_corrections_20261217/`.
  - Arneses viejos que arrancan `grabar` con `CB_CASSANDRA_HOSTS` en un puerto cerrado ahora ven el bloqueo de destino (F03), no la franja habilitada. F02 cubre solo `grabar`: `vivo` y `grabado` siguen aceptando `--server.address` de quien llama.
  - Cuidado: Streamlit lee `.streamlit/config.toml` relativo al cwd la primera vez y lo guarda para el proceso; una prueba que hace `chdir` antes del primer AppTest deja `server.address` vacío y bloquea la grabación en las siguientes.
- **Captura de 1 h, grabación desde el tablero y analítica restaurada: hecho y verificado. Rama `feat/recording-analytics` desde `9169138` (hasta `53bb9f9`, más un commit final de documentación). Sin publicar ni PR.**
  - Captura `collect-20261217T170221Z` (17:02–18:03Z): duración real ≈61 min 12 s. El informe dice 3600.1 s porque el reloj monotónico se quedó corto (L15); el reloj del host sigue a Coinbase con ≈50 ms de diferencia. 141 828 válidos = escritos a LOCAL_QUORUM, 0 pendientes, 1 reconexión. Reconcile 141 827/141 827, sin replay. Bundle en `runs/collect-20261217T170221Z/` (Q1–Q5, x1–x6, TRACE.md sin la sección 0); lago en `data/runs/…/lake`.
  - Dos grabaciones reales de 2 min desde el tablero:
    - `collect-20261217T192618Z`: 4 208 = 4 208.
    - `collect-20261217T211945Z`: 2 912 = 2 912, con el código final y `grabar --corrida collect-20261217T170221Z`; «Grabar» quedó deshabilitado mientras grababa.
    - Las dos reconcilian y no tienen traza (ventana corta).
  - Nuevos: `dashboard/runs.py` (manifiestos con sha256 + selector por sesión), `dashboard/recording.py` + `src/coinbase_pipeline/recording.py` (grabación opt-in, candado, fases), `spark_jobs/analytics_extra.py` (x1–x6), `scripts/build_manifest.py`, `scripts/process_run.sh`, y `cb collect --run-id` (no reutiliza una corrida existente). Lanzador: `bash scripts/dashboard.sh [grabado|vivo|grabar|revisar] [--corrida <run_id>]`.
  - La página 03 Spark muestra una pregunta a la vez (1 Correlación … 7 Capas). Las conclusiones salen de `claims.py`, con pruebas de concordancia contra los CSV.
  - Pruebas: suite por omisión 910 passed, 2 skipped, 7 deselected (con 4 corridas en `runs/`); `revisar --vivo` confirmó CQL en los 3 nodos. En el contenedor, `tests/spark/test_analytics_extra.py` da 6 OK. `revisar`: «listo» con 3 avisos de traza. Matriz: `docs/VERIFICATION.md` §11h. Evidencia: `evidence/recording_analytics_20261217/` (README, `final/` con 37 capturas, `live_recording/`, `offline_out.txt`). Guía: `docs/DEMO_DASHBOARD.md` §«Demo del 18 dic».
  - Incidentes: un servidor de capturas leyó el clúster del proyecto, sin escribir (L17). El commit `a1b9f3a` dejó 18 pruebas en rojo hasta `53bb9f9` (L18).
  - Abierto:
    - STALE, falla y candado viejo solo se probaron con dobles; no se probó que una grabación en curso siga si el tablero muere.
    - No hay botón de detener (el colector no maneja SIGTERM).
    - Los Q1–Q5 no llevan `ingest_run_id` (`analytics.py` no cambió); el manifiesto los ata por lago y ventana.
    - La traza nueva no tiene la sección 0.
    - `evidence/dashboard_redesign_20261215/shots.py` ya no captura bien `analitica` (no se tocó).
    - `presentation/` y el deck siguen con las cifras del 23 nov.
- **Rediseño de presentación del tablero: hecho y verificado; rama `feat/dashboard-presentation-design` desde `06cdc17` (commits `87179e5`, `40aad39`, `65aa377`, `24a651e` y uno final de correcciones de documentación y modos vivos), sin publicar ni PR.**
  - Cada página responde una pregunta; lo principal cabe en 1920×1080 (borde 972/987/1025/722 px en grabado forzado); lo técnico en expansores. Navegación arriba numerada, barra lateral colapsada (chevron `»`), identidad del deck (fondo #0B0C0F, bermellón = falla/pendiente, Source Serif/Sans/Code).
  - Nuevos: `dashboard/visuals.py` (SVG puros: `journey_svg`, `layers_svg`), `tests/dashboard/test_visuals.py`; frases con cifras en `claims.py` (`market_answer`, `scenario_cards`, `trace_stations`, `layer_cards`, `spark_answer`…), llamadas también desde `preflight`.
  - ETH pasó a violeta `#9e5cad` (el naranja se confundía con el acento). Las familias tipográficas del SVG van entre comillas (sin comillas el SVG caía a la fuente por omisión).
  - Evidencia: `evidence/dashboard_redesign_20261215/README.md` (antes/iteraciones/después, comparaciones, sin red en clon limpio, arranque en frío intercalado). Matriz: `docs/VERIFICATION.md` §11g. Capturas vigentes: `docs/img/dashboard_v3_*.png`. Narrativa de 3–5 min: `docs/DEMO_DASHBOARD.md`.
  - Pruebas: suite por omisión 489 passed, 1 skipped, 7 deselected; ningún archivo de prueba previo cambió. Arranque en frío ≤5 s sigue **failed** en lectura estricta (rediseño 3.92–5.42 s vs `06cdc17` 3.86–5.03 s intercalados; sin costo medible).
  - EN VIVO, CONECTADO y GRABADO sin forzar: capturados con dobles (`evidence/dashboard_redesign_20261215/live_shots.py` + `live_doubles/sitecustomize.py`, sin Cassandra) en `after/modos/`; nunca contra el clúster académico.
  - Abierto: «70 s con 1 caído · 0 pendientes» sigue en tinta de falla (la cadena la fija una prueba); separadores de miles distintos en precios (coma) y conteos (espacio); en el paso 1 del «Paso a paso» el pie aún dice «estado supuesto a partir del paso anterior» (frase previa de `claims.step_basis`).
- **Residuos de C01–C03 (revisión de Codex sobre `f12cde7`): corregidos y verificados en dos commits sobre `f12cde7` (`412dafc` y el siguiente, que endurece C01); rama `feat/demo-reliability-sprint`, sin publicar.** Sin revisión de esta corrección.
  - C01: `junit_report` exige la forma del JUnit de pytest 9 (`<testsuites name="pytest tests">`, un `<testsuite name="pytest">`, `<testcase>` directos, atributos exactos de cada nivel en `JUNIT_ATTRS`) y totales iguales al conteo; si no, exit 4. Si cambia la versión o configuración de pytest, `test` falla cerrado hasta ajustarlo.
  - C02: `guarded_connect` resuelve destinos y DESPUÉS lee la política, justo antes del `connect` real (sin candado nuevo; lo ya despachado no se revoca).
  - C03: `recent_ticks` mira el plazo después de `current.done()` y justo antes de `submit`.
  - Brief: `docs/review/demo_reliability_brief.md` §«Residuos de C01–C03». Matriz: `docs/VERIFICATION.md` §11f. Evidencia: `evidence/residual_corrections_20261213/README.md`.
  - Pruebas: ruff limpio; suite por omisión 466 passed, 1 skipped, 7 deselected; los tres archivos de prueba 169 passed; integración real con cada versión del validador «… son exactamente las 5 esperadas», exit 0. De las 29 pruebas nuevas, 26 fallan contra `f12cde7`; las 3 que pasan comprueban que se conserva lo correcto (propagación de un código ≠ 0 e informes genuinos aceptados) (`regressions_vs_old.sh`, solo dobles).
  - Clúster desechable abajo; contenedores académicos con el mismo Id y `StartedAt` (01:47:29Z).
- **Correcciones finales C01–C03 (Codex sobre `d419e0d`): hechas; código `ec2102f` (`dcbab36` C01, `d3aa6c2` C02).** Detalle en `docs/VERIFICATION.md` §11e y `evidence/final_corrections_20261213/README.md`.
  - Sigue vigente: `disposable_cluster.py test` no acepta argumentos y exige exactamente las 5 identidades de `EXPECTED_TESTS` (si cambia la suite, actualizar la lista); `Cluster.connect` queda reemplazado todo el proceso; `integration` autorizada durante su protocolo; lo tardío se informa en `pytest_sessionfinish` (código 1), después solo stderr.
  - `evidence/review_closure_20261212/wrapper_old_vs_new.py` ya no corre con el código actual (usa `check_test_args`, eliminado); no se tocó.
  - `evidence/final_corrections_20261213/regressions_vs_old.sh` ya no corre completo con las pruebas actuales (su parte C01 falla al recoger: el armador de informes usa `dc.JUNIT_OUTCOMES`, que `ec9d9fa` no tiene); no se tocó.
- **Cierre R01–R10 (Codex sobre `012b075`): hecho; código final `ec9d9fa`.** Detalle en `docs/VERIFICATION.md` §11d y `evidence/review_closure_20261212/README.md`.
  - Sigue vigente: una sesión que mezcla pruebas reales y simuladas se aborta (no usar `pytest -m ""`); marcadores `docker_daemon`, `real_driver`; el envoltorio solo habla con `unix:///var/run/docker.sock`; un driver colgado deshabilita el rol con instrucción de reinicio (cerrar la terminal; Ctrl+C no basta) — L16.
  - Incidente sin escritura de esa ronda: una prueba intermedia intentó un login rechazado en el clúster académico (L16). `evidence/review_fixes_20261212/identity_wait.py` ya no corre con la firma nueva (no se tocó).
- **Correcciones previas a la fusión (F01–F14): hechas; base `b747007`, código final `7dbfbfe`.** Detalle en `docs/VERIFICATION.md` §11c y `evidence/review_fixes_20261212/README.md`. Quedan de esa ronda: «arranque en frío ≤5 s» failed en lectura estricta (5.11 s en una corrida; §11b); el reloj de WSL2 salta respecto al monotónico (L15), así que las duraciones son relativas.
- **Sprint «Demo Excellence & Reliability»: hecho; base `34d7fd6`, cierre `72b995a`/`b747007`.**
  - Especificación: el texto pegado «Gate 0 Accepted — Begin Implementation»; el prompt original que menciona no está disponible.
  - Tablero: `dashboard/live.py`, `claims.py`, `preflight.py`; vista «Cassandra ante fallas» con línea de tiempo; lanzador `scripts/dashboard.sh [vivo|revisar]`, grabado por omisión. Guías en `docs/DEMO_DASHBOARD.md`.
  - Evidencia: `evidence/diag_20261212/` (L14), `evidence/dashboard_clean_checkout_20261212/`, `evidence/dashboard_latency_20261212/` (12.01 s → 1.00 s / ≤0.01 s; re-medido igual en la ronda de correcciones).
  - Sin CI (opcional; no se puede ejercitar sin publicar).
- **Rediseño del deck «Dark Editorial» (2026-11-23): hecho y verificado; rama `feat/deck-dark-editorial`, PR a `main`.**
  - `docs/coinbase_monitor.pptx` tiene las 12 diapositivas nuevas. Render real en `data/render/` (12 PNG + `deck.pdf`), revisado uno por uno.
  - **Guion y notas:** el usuario reescribió `docs/GUION.md` (formato nuevo: `## Diapositiva N. …`, sin marcadores `notas:inicio`) y pegó ese texto a mano en las notas del .pptx, que quedó guardado por PowerPoint. Revisado: las 12 notas coinciden con el guion y lo visible es idéntico a la construcción del generador (mismos PNG).
  - **Cuidado:** `presentation/build_deck.py` todavía espera el formato viejo de `GUION.md` y hoy falla al leerlo (`ValueError: substring not found`). No reconstruir el deck sin adaptar antes `load_guion()` al formato nuevo; una reconstrucción reemplaza las notas pegadas a mano.
  - Generador: una función por diapositiva; las cifras en pantalla se leen de `results/`, `evidence/`, `docs/TRACE.md` y `docs/VERIFICATION.md` y se registran con `cite()`. `presentation/numbers.json` ya solo aporta equipo, curso y profesor. El anterior quedó en `presentation/v1/`. La serie de BTC de la 10 se genera en `presentation/img/`; `docs/img/` no se tocó.
  - Detalles menores avisados al usuario, sin corregir: asteriscos literales en «*replay*» (notas de la 6); las notas de la 2 dicen «tres cosas» y la pantalla lista cuatro; el spread medio 0.17 / 3.87 que se dice en la 10 solo está en `results/q4_spread_vs_vol.csv`.
- **Tablero de demostración:** hecho y verificado (`docs/VERIFICATION.md` #11).
  - Archivos: `dashboard/` (Streamlit + Plotly, solo lectura), `scripts/dashboard.sh`, `.streamlit/config.toml`, grupo uv `dashboard`, `tests/dashboard/`.
  - Documentación: `docs/DASHBOARD.md`, `docs/DEMO_DASHBOARD.md` y capturas en `docs/img/dashboard_*.png`.
  - Modos: EN VIVO, CONECTADO · <señal> y GRABADO; la regla está en `data.classify_freshness`/`overall_mode`. «Forzar modo grabado» sirve de respaldo para la clase.
  - Una corrida real de 100 s (`collect-20261124T000432Z`) quedó en `data/demo-dashboard/`, no en `evidence/`.
  - Fallo intermitente de autenticación en el clúster académico (L14, diagnóstico en `evidence/diag_20261212/`). El tablero lo rodea; el clúster no se tocó.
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
  - Archivos versionados: `README.md`, `docs/ARCHITECTURE.md`, `docs/VERIFICATION.md` (10/10 passed con alcance acotado), `docs/coinbase_monitor.pptx` (12 diapositivas con notas) y `docs/GUION.md`. Tamara quiso el deck y el guion en git.
  - `presentation/` **no se versiona** (`.gitignore`) y vive solo en el disco local: `build_deck.py`, `numbers.json`, `CHECKLIST.md`, `render_powerpoint.sh`, `img/` y `v1/`.
  - Para reconstruir el deck, ver «Rediseño del deck» arriba: `uv run --with python-pptx --with matplotlib python presentation/build_deck.py`, solo después de adaptarlo al `GUION.md` nuevo.
  - **Cuidado:** no hacer checkout de commits anteriores a `122f7cd` con `presentation/` local, porque git sobrescribe los archivos ignorados (pasó el 2026-11-23; se recuperaron de `b15499a`, que no está en GitHub).
  - El build imprime revisiones automáticas: títulos en una línea, ajuste de texto, mínimo de 15 pt y procedencia de cada cifra.
  - Render real con PowerPoint de Windows desde WSL: `bash presentation/render_powerpoint.sh` → `data/render/` (PNG por diapositiva + PDF). Las 12 diapositivas se revisaron ahí (L13).
  - Las gráficas (`docs/img/`) se regeneraron a escala 1:1 desde los mismos CSV; `results/` quedó byte a byte igual.
  - Una revisión independiente (hechos, código, visual) encontró errores que ya se corrigieron. Los principales: bronze es la corrida filtrada (16,266 de 16,504); no existe la prueba de «login anónimo»; el título de la diapositiva 6 sobreafirmaba.
- **Pruebas:** ver el bloque de residuos arriba (466 + 5 de integración en el clúster desechable + 1 `live_readonly`). `tests/spark/test_etl.py` corre solo en el contenedor. Integración: solo con `scripts/disposable_cluster.py`.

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
1. Codex: verificar los residuos F03/F05 (`2d15287..HEAD`). Usuario: revisar la rama `feat/recording-analytics` (capturas `evidence/recording_analytics_20261217/final/`, guía `docs/DEMO_DASHBOARD.md` §«Demo del 18 dic») y decidir si se fusiona con `feat/dashboard-presentation-design` / `main` (no se hizo push ni PR).
2. Mañana antes de la demo: `bash scripts/dashboard.sh revisar` y `revisar --vivo`; arrancar `bash scripts/dashboard.sh grabar --corrida collect-20261217T170221Z`; ensayar una grabación de 2 min.
3. Equipo: decidir si se hace un reinicio escalonado del clúster antes de la demo (L14); no se ejecutó.
4. Opcional: pasar `docs/review/demo_reliability_brief.md` §«Residuos de C01–C03» a Codex.
