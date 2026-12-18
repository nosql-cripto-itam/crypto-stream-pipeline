# Tablero de demostración: Monitor de mercado cripto

Interfaz local para presentar el pipeline en clase: de **solo lectura** por omisión; solo el modo `grabar` (opt-in) puede lanzar una grabación real con `cb collect`. Es un complemento: no cambia el esquema, el colector, Spark, `evidence/`, `results/` ni la presentación. Guion de la demo, respaldo y ensayo: `docs/DEMO_DASHBOARD.md`.

## Arranque

```bash
bash scripts/dashboard.sh                # modo grabado (por omisión): no toca la red ni Cassandra
bash scripts/dashboard.sh vivo           # intenta Cassandra con cb_monitor / cb_analytics de .env
bash scripts/dashboard.sh revisar        # revisión previa del modo grabado (no arranca nada)
bash scripts/dashboard.sh revisar --vivo # además, una observación de solo lectura del clúster
bash scripts/dashboard.sh grabar         # como vivo + control de grabación en Mercado (CB_DASHBOARD_RECORDING=1)
bash scripts/dashboard.sh [modo] --corrida collect-20261217T170221Z   # abre cada sesión en esa corrida
```

- Abrir **http://localhost:8501**. El servidor escucha solo en `127.0.0.1` (`.streamlit/config.toml`). Desde el navegador de Windows, WSL reenvía `localhost` (comprobado a mano con `Invoke-WebRequest` el 2026-11-24; no hay salida versionada).
- Dependencias en el grupo `dashboard` de `uv` (`streamlit`, `plotly`); el lanzador usa `uv run --locked`.
- En modo grabado, «Forzar modo grabado» arranca activo y se puede apagar en la barra lateral.
- Para el modo vivo: el clúster arriba (`docker compose up -d --wait`) y un `.env` con `CB_MONITOR_PASSWORD` y `CB_ANALYTICS_PASSWORD`.
- Sin fuentes remotas: Source Serif, Source Sans y Source Code (licencia OFL) las sirve el propio Streamlit. El modo grabado funciona sin red desde un clon limpio (`evidence/dashboard_clean_checkout_20261212/`; repetido tras el rediseño en `evidence/dashboard_redesign_20261215/`).
- Navegación arriba, numerada en el orden de la demo (01 Mercado · 02 Resiliencia · 03 Spark · 04 Trazabilidad). La barra lateral arranca colapsada: se abre con el chevron `»` de la esquina superior izquierda y conserva «Forzar modo grabado», la leyenda de etiquetas y la nota de roles.

## Modos: qué es vivo y qué es histórico

| Modo (cabecera) | Cuándo | Qué se muestra |
|---|---|---|
| **EN VIVO** | La lectura de **este** ciclo tuvo éxito, `collector_status.updated_at` tiene ≤15 s, y hay un tick de ≤30 s cuyo `ingest_run_id` es el de una corrida con estado reciente (un `ingest_run_id` nulo no cuenta) | Estado del colector, último precio por activo (cada tarjeta con su corrida: solo las de esa corrida dicen EN VIVO; las demás, ALMACENADO con el motivo) y los ticks de los últimos 15 min del activo elegido (los de otra corrida o sin corrida, en gris) |
| **CONECTADO · …** | Cassandra responde, pero falta una señal | Lo almacenado, con su edad; nunca se rotula como vivo. El sufijo nombra lo que falta: `SIN ESTADO RECIENTE DEL COLECTOR` (último estado con >15 s; no prueba que el proceso se haya detenido), `SIN TICKS RECIENTES`, `TICKS DE OTRA CORRIDA`, `LECTURA DE PRECIOS FALLÓ`, `LECTURA ACTUAL FALLÓ` (se muestra la última lectura válida, ≤30 s, con su edad) o `SIN COLECTOR` |
| **GRABADO** | Cassandra no responde, faltan credenciales, la sesión se está abriendo (`GRABADO · CONECTANDO`) o el modo está forzado | Evidencia versionada, rotulada **HISTÓRICO**. El modo forzado no toca la red |

La regla vive en `dashboard/data.py` (`classify_freshness`, `overall_mode`) y `dashboard/live.py` (`snapshot_mode`). Una marca de tiempo más de 5 s en el futuro no cuenta como viva (se toleran 5 s de desfase de reloj). Cada panel lleva un pie con su fuente y una etiqueta: **HISTÓRICO**, **EN VIVO**, **ÚLTIMO CONOCIDO**, **VERIFICADO** o, en el diagnóstico de nodos, **SONDEO ACTUAL** (infraestructura, nunca EN VIVO: dice si hubo TCP DISPONIBLE · CQL SIN VERIFICAR o LECTURA CQL CONFIRMADA).

Una observación por ciclo: cada página dibuja primero `shell.page_top`, un único fragmento que cada 5 s observa una vez y comparte esa foto y esa hora de decisión entre la cabecera y los paneles vivos (atributo `data-cycle` en ambos). El resto de la página lee la misma observación guardada en la sesión del navegador. La lectura de ticks recientes tiene un plazo de 2 s de punta a punta; si se agota, solo la gráfica se degrada.

Las cifras con texto (por ejemplo «960 pendientes → 0 tras replay» o «BTC–ETH es el par más correlacionado») se arman en `dashboard/claims.py` desde `results/` y `evidence/`; una igualdad solo se afirma si los datos la cumplen (`tests/dashboard/test_claims.py`).

## Grabaciones y selector de corrida (2026-12-17)

- Cada corrida procesada tiene un bundle versionado en `runs/<run_id>/` (`results/` de Spark, `TRACE.md` si existe, informe del colector, `reconcile.json`) y un `manifest.json` con status, ventana, conteos, rutas y el sha256 de cada archivo. `scripts/build_manifest.py` lo escribe al final y `dashboard/runs.py` solo ofrece corridas `ready` cuyos hashes, `run_id`, lago, ventana gold, reconciliación y extras coinciden; lo demás se omite con su motivo (`revisar` lo lista).
- La corrida del 23 nov conserva sus rutas (`results/`, `docs/TRACE.md`, `evidence/`) y es la de por omisión; sus extras están en `runs/collect-20261123T184518Z/extra/`.
- El selector (arriba a la derecha) vive en la sesión del navegador; todas las cachés llevan la clave del bundle, así que dos pestañas con corridas distintas no comparten datos. Mercado, Spark y Trazabilidad siguen la corrida elegida; Resiliencia siempre muestra su experimento histórico.
- Procesar una corrida nueva: `bash scripts/process_run.sh <run_id>` (sin colector vivo; marca el manifiesto `processing`, reconcilia y reenvía con replay solo si falta algo, corre `etl.py --ingest-run-id`, `analytics.py`, `analytics_extra.py` y `trace.py` en el contenedor Spark y escribe el manifiesto al final). Spark nunca se ejecuta desde el tablero.

## Grabación desde el tablero (solo `grabar`)

- Franja compacta en 01 Mercado: duración 2/5/15/60 min, «Grabar» → confirmación «Iniciar». Fases: Iniciando, Grabando, Sin estado reciente (proceso vivo, `collector_status` viejo), Terminando, Completada (30 min en pantalla) y Falló. Recibidos · escritos · pendientes salen de `collector_status` de esa corrida con ≤15 s; si no, «sin dato».
- `dashboard/recording.py` decide (candado `data/recordings/active.lock` con `O_EXCL`, `threading.Lock` + `fcntl.flock`, escaneo de `/proc`, `collector_status` <30 s bloquea, sin foto viva no arranca); `src/coinbase_pipeline/recording.py` lanza `python -m coinbase_pipeline.recording --minutes N --run-id <id>` con lista de argumentos fija, sin shell, en su propia sesión, y escribe `state.json` en `finally`. Solo el hijo se autentica con `cb_ingest`; el tablero usa `cb_monitor` y `cb_analytics`. Es separación de roles de Cassandra, no de credenciales: el tablero carga el `.env` completo (incluida la contraseña de ingesta) y el hijo hereda ese entorno. Registro y errores se sanean.
- Antes de arrancar, `grabar` corre `python -m dashboard.launch_check`: la dirección es fija (127.0.0.1; se rechaza `--server.address` en cualquier forma y no se hereda `STREAMLIT_SERVER_ADDRESS`, y la dirección efectiva se calcula con el cargador de Streamlit) y `CB_CASSANDRA_HOSTS` (entorno + `.env`) debe ser uno o varios de 127.0.0.1:19041–19043. Dentro de la app se vuelve a comprobar: con otra dirección o destino, «Grabar» queda deshabilitado con el motivo, y `rec.start` lo rechaza. El hijo recibe el destino validado fijado en su entorno y lo valida otra vez antes de conectar. El destino que valida `launch_check` (lo único que imprime en stdout) se le pasa a Streamlit en `CB_CASSANDRA_HOSTS`, y al arrancar con la grabación habilitada `data.load_env` lo fija en el entorno: un `.env` que cambie después ya no lo mueve. Además, con `CB_DASHBOARD_RECORDING=1` y un destino no aprobado (también con un `streamlit run` directo, sin el lanzador), ni el sondeo TCP ni las sesiones de `cb_monitor`/`cb_analytics` tocan la red (`data.recording_destination_block`, consultado en `live.probe_nodes`, `LiveClient._connect` y `runtime._live_snapshot`): el tablero queda en GRABADO con el motivo y las corridas grabadas se siguen viendo.
- Una captura que termina con código 0 pero sin ningún ticker válido queda como **Falló** («captura vacía»), con su informe y su diario intactos, y no se ofrece para procesar; `process_run.sh` también la rechaza.
- No hay botón de detener: el colector no maneja SIGTERM y no se puede verificar el vaciado del diario.
- Verificación: `docs/VERIFICATION.md` §11h y `evidence/recording_analytics_20261217/`.

## Vistas

Cada página responde una pregunta en serif, con una frase de respuesta armada en `dashboard/claims.py`. Lo principal cabe en 1920 × 1080 sin desplazarse (medido en modo grabado: el borde del bloque principal queda a 972, 987, 1025 y 722 px). Lo técnico va en expansores o pestañas, que siguen disponibles y probados.

| Página (ruta) | Pregunta | Principal | Técnico (bajo demanda) | Fuentes en grabado | En vivo (opcional, solo lectura) |
|---|---|---|---|---|---|
| 01 Mercado (`/mercado`, por omisión) | ¿Qué datos estamos capturando? | Los 5 activos indexados a su primer cierre (bps, con el cambio de la ventana como etiqueta directa al final de cada línea) y debajo los ticks por barra de 10 s apilados por activo; riel con 16 266 eventos válidos, ventana de 12 min 12 s, 22.6 ev/s (sobre los 12 min observados por el colector), huecos y duplicados, y por activo último cierre y parte de los eventos | «Explorar un activo»: cierre por barra con banda máx./mín. muestreada, spread medio y la tabla del activo | `results/bars_10s.csv`, `results/etl_summary.json`, `evidence/collect_20261123T184518Z.json` | Con Cassandra respondiendo, «Ahora» abre la vista: `crypto.collector_status` (`cb_monitor`), último tick con ≤2 lecturas puntuales por activo y, en EN VIVO, ticks de los últimos 15 min (`cb_analytics`) del activo elegido en «Explorar un activo». La línea se corta donde no hubo ticks por más de 60 s |
| 02 Resiliencia (`/resiliencia`) | ¿Qué pasa cuando falla Cassandra? | Tres escenarios registrados (3, 2 y 1 nodos arriba; «detenido 70 s / 41 s» = de `docker stop` a `docker start`), la clave RF=3 / LOCAL_QUORUM, la cifra 960 → 0 con Diario → cb replay → cb reconcile y la línea de tiempo de los dos experimentos. Línea HISTÓRICO con la advertencia de un solo host Docker, siempre visible | «Paso a paso: los dos experimentos» (anillo, contadores y evidencia por paso; mueve el cursor de la línea de tiempo) y «Por producto y flujo de ingesta» (faltantes por producto y los 6 pasos de la ingesta) | `evidence/cassandra_node_down.txt`, `evidence/cassandra_two_nodes_down.txt`, `evidence/reconcile_capture*.json`, `evidence/collect_*.json` | Franja «Ahora · SONDEO ACTUAL» arriba: por nodo, TCP, un `SELECT` de `system.local` coordinado por ese nodo y las conexiones autenticadas del pool. El veredicto de quórum sale **solo** de una lectura `LOCAL_QUORUM` real de esa observación; nunca se dice «sin quórum» a partir de lo que el cliente ve de cada nodo. En grabado forzado, una línea al final y un expansor con la topología |
| 03 Spark (`/analitica`) | ¿Cómo convertimos datos crudos en información? | Diagrama de capas Cassandra 16 504 → bronze 16 266 → silver 16 266 → gold 366, con la transformación en cada conector; dos hallazgos: spread mediano (Q4) contra σ de 10 s (Q1, n = 5, descriptivo) y z de Q3 con «0» eventos sobre |z| > 3 y su alcance (217 de 317 retornos evaluados) | «Explorar las cinco consultas»: pestañas Q1 · Volatilidad … Q5 · Regímenes con sus notas completas | `results/etl_summary.json`, `results/q1…q5*.csv`, `results/analytics_meta.json` | — |
| 04 Trazabilidad (`/traza`) | ¿Podemos seguir un evento de punta a punta? | VERIFICADO y el recorrido Coinbase → Colector → Cassandra → Spark (silver, gold) → Resultado del trade 1144508450: el mismo precio cambia de forma en cada estación | Selector de estación con su detalle (gráficas de la barra gold y de SMA6/SMA18), «Ver registro completo» y «Rastrear otro evento» | `docs/TRACE.md` (traza verificada) | Explorador: diario local → lectura puntual en Cassandra → silver (`data/lake`) → `results/` |

Las cifras de los escenarios salen de los pasos registrados (`claims.scenario_cards`): el peor paso de cada experimento, no un estado supuesto. Si un paso no tiene `nodetool status`, el pie lo dice. Entre experimentos no hay registro y la línea de tiempo lo rotula; `cb replay` no va en el eje de tiempo («después, sin hora»).

## Presupuestos de latencia

Lo único que puede bloquear la página son las lecturas del fragmento de cabecera, cada una acotada: la observación (`LiveClient.observe`, ≤ `OBSERVE_BUDGET_S`) y, solo en la vista Mercado en EN VIVO, los ticks recientes (≤ `RECENT_BUDGET_S`). Un ciclo puede tardar entonces hasta ~4 s en el peor caso:

| Constante (`dashboard/live.py`) | Valor | Para qué |
|---|---|---|
| `OBSERVE_BUDGET_S` | 2.0 s | Tope total de una observación |
| `RECENT_BUDGET_S` | 2.0 s | Tope de punta a punta de los ticks recientes (sesión, consultas y armado); si se agota, solo cae la gráfica |
| `POINT_READ_S` | 2.0 s | Plazo de la lectura puntual del explorador de trazas |
| `CONNECT_WAIT_S` | 1.0 s | Espera a una sesión nueva, **solo** si esta observación inició el intento y no hubo un fallo previo |
| `CONNECT_TIMEOUT_S` | 2.0 s | Plazo del driver por intento de conexión, en un hilo de fondo |
| `SPECULATIVE_DELAY_S` | 0.3 s | Tras 300 ms sin respuesta, la misma lectura idempotente va a otro coordinador |
| `RETRY_COOLDOWN_S` | 5 s | Tras una apertura fallida no se reintenta antes |
| `GRACE_S` | 30 s | Edad máxima de una lectura válida que se reutiliza (y entonces el modo deja de ser EN VIVO) |
| `PROBE_TIMEOUT_S` | 0.5 s | Sondeo TCP de los nodos, en paralelo |

Mediciones (2026-12-12, este equipo):
- Clúster académico sano, 30 rondas: cliente anterior p50 87 ms / p95 93 ms / máx 481 ms; actual p50 21 ms / p95 25 ms / máx 223 ms, incluida una lectura por nodo (`evidence/diag_20261212/dashboard_observe_latency_academic.ndjson`).
- Nodos que aceptan TCP pero nunca responden CQL (sockets reales): el cliente anterior bloqueaba 12.01 s cada refresco; el actual, 1.00 s el primero y 0.00–0.01 s los siguientes, rotulado `GRABADO · CONECTANDO` (`evidence/dashboard_latency_20261212/`; las cotas se prueban en `tests/dashboard/test_live.py`).
- Arranque en frío del modo grabado (proceso nuevo → página con gráfica): 3.85–4.03 s al cerrar el sprint (`evidence/dashboard_clean_checkout_20261212/`). En la ronda de correcciones: 4.15 / 5.11 / 4.00 s en `707a54c` y 3.39–4.51 s en 6 corridas del código final (`evidence/review_fixes_20261212/clean_checkout_out.txt`). Una corrida de 9 pasó de 5 s. Todas son del reloj monotónico de esta VM, que aquí se queda ~10 % corto.

## Robustez

- Archivos: `st.cache_data` con la fecha de modificación en la clave. Cassandra: una observación cada 5 s compartida por todas las vistas.
- Nunca se escanea la tabla: lecturas puntuales y un rango acotado por `event_time` en ≤2 particiones de 15 min (`LIMIT 30000` como tope; si se alcanza, el título lo dice).
- Si ningún puerto CQL acepta TCP, no se intenta conectar; el mensaje nombra los hosts configurados.
- Cada panel está aislado (`components.guard`): si falta su fuente, dice «no disponible: motivo» y el resto sigue. Sin trazas en la interfaz.
- Nunca se usa `cb_admin` (`LiveClient` rechaza otros roles). No hay botones que escriban, detengan contenedores ni ejecuten replay; una prueba verifica que `dashboard/` no contenga `subprocess`, Docker ni CQL de escritura.

## Pruebas

```bash
env -u PYTHONPATH uv run --locked --group dashboard pytest tests/dashboard           # sin clúster
env -u PYTHONPATH uv run --locked --group dashboard pytest -m live_readonly          # lee el clúster académico (.env)
```

Cubren: analizadores de evidencia, la regla de modos en sus bordes, la procedencia por corrida, una observación por ciclo, el ciclo de vida del cliente (cierre, retiro sin bloqueo, plazo único) con dobles del driver, cada frase con cifras contra su fuente, la línea de tiempo, la traza contra `TRACE.md`, presupuestos contra sockets que aceptan y callan, recursos acotados tras fallos repetidos, la revisión previa con evidencia faltante, corrupta o vacía, y cada página completa con `streamlit.testing.AppTest`. Sin el grupo `dashboard` se omiten.

## Limitaciones

- La salud por nodo es lo que ve este cliente; no sustituye a `nodetool status` (el tablero no ejecuta Docker).
- Justo después de abrir la sesión, el driver tarda ~0.5 s en abrir el pool de cada nodo: el primer ciclo puede mostrar un nodo como «TCP sí · CQL no desde el tablero» (medido; se corrige en el siguiente ciclo de 5 s).
- Del colector solo se observa cuándo publicó estado: «sin estado reciente» no afirma que el proceso se detuvo.
- El tablero no recalcula Spark; si cambian `results/`, muestra los archivos nuevos al recargar.
- Capturas vigentes: `docs/img/dashboard_v3_*.png` (Chromium headless, 1920×1080, 2026-12-15, modo grabado forzado). Las `dashboard_v2_*.png` muestran el diseño anterior al rediseño de presentación.
- Los modos EN VIVO, CONECTADO y GRABADO sin forzar se comprobaron con dobles: AppTest y capturas de Mercado y Resiliencia en Chromium con un arnés que reemplaza el cliente vivo (`evidence/dashboard_redesign_20261215/live_shots.py`, `after/modos/`), sin Cassandra. En EN VIVO y CONECTADO, la franja «Ahora» empuja lo histórico por debajo de 1080 px.
