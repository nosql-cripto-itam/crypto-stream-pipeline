# MEMORY.md — estado del proyecto (handoff)

Actualizado: 2026-12-12 07:50 UTC, al cerrar la ronda de correcciones de la re-revisión. Es un registro de estado, no un diario: reescribir, no acumular.

## Estado actual
- **Correcciones previas a la fusión (revisión de Codex: CHANGES REQUIRED, F01–F14 aceptados): hechas y verificadas; rama `feat/demo-reliability-sprint`, sin publicar.**
  - Base de la ronda `b747007`; **código final `7dbfbfe`**; después solo evidencia y documentación (ver `git log`).
  - Commits: A `1bb96bf` (F01 envoltorio `scripts/disposable_cluster.py`, F02 identidad con reintento), D `626c445` (F10–F13), B+C `88010c3` (F03–F09, F14; comparten `dashboard/live.py`), `707a54c` (regresión del lanzador grabado hallada en Chromium); tras una revisión independiente de solo lectura (5 revisores): `2209197` (A), `b744c99` (B+C), `7dbfbfe` (D).
  - Brief de re-revisión: `docs/review/demo_reliability_brief.md` §«Re-revisión». Matriz: `docs/VERIFICATION.md` §11c. Evidencia: `evidence/review_fixes_20261212/README.md`.
  - Pruebas (2026-12-12, código final): `uv run --locked --group dashboard pytest` → 352 passed, 1 skipped, 6 deselected; integración con el envoltorio → 5 passed; `live_readonly` → 1 passed; ruff limpio; clon limpio sin red OK (351 en el clon).
  - Arranque en frío del grabado: 3.39–4.51 s (6 corridas, código final), pero 5.11 s en una de `707a54c`: «≤5 s» queda failed en lectura estricta (VERIFICATION §11b).
  - Sobre el código final también: estrés 3 × 200 refrescos 600/600 (una corrida previa, clúster recién creado: 1/200 con OperationTimedOut del servidor), latencia con nodos mudos 12.01 s → 1.00 s / ≤0.01 s, Chromium (procedencia, transiciones, nodos mudos). La revisión independiente fue sobre `90e6c37`; los 3 commits siguientes no tuvieron otra revisión.
  - Nuevo: `dashboard/shell.py` (`page_top`: un fragmento por página, una observación por ciclo), `runtime.observation`, `live.tick_status`, `tests/dashboard/conftest.py` (fuera de `live_readonly`, hosts al puerto 9).
  - Incidente sin escritura: un doble incompleto abrió `cb_analytics` contra el clúster académico con una contraseña falsa (AuthenticationFailed). Corregido con la guardia de `conftest.py`.
  - WSL2: el reloj de pared salta +3.58 s cada ~36 s respecto al monotónico (`wsl_clock_out.txt`); las duraciones medidas aquí son relativas.
  - El clúster desechable quedó abajo (`disposable_cluster.py down`). Contenedores académicos: mismo Id y `StartedAt` (01:47:29Z) antes y después.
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
- **Pruebas:** ver el bloque de correcciones arriba (352 + 5 de integración en el clúster desechable + 1 `live_readonly`). `tests/spark/test_etl.py` corre solo en el contenedor. Integración: solo con `scripts/disposable_cluster.py`.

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
1. Usuario: pasar `docs/review/demo_reliability_brief.md` §«Re-revisión» a Codex (solo lectura) para la re-revisión de F01–F14. Publicar solo si el usuario lo decide.
2. Equipo: decidir si se hace un reinicio escalonado del clúster académico antes de la demo (L14); no se ejecutó.
3. Ambos: dos ensayos cronometrados (meta 11:00 ± 1 min) con la lista de `docs/DEMO_DASHBOARD.md`; respaldo `data/render/deck.pdf`.
