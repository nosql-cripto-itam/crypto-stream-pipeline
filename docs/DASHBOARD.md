# Tablero de demostración: Monitor de mercado cripto

Interfaz local de **solo lectura** para presentar el pipeline en clase. Es un complemento: no cambia el esquema, el colector, Spark, `evidence/`, `results/` ni la presentación. Guion de la demo, respaldo y ensayo: `docs/DEMO_DASHBOARD.md`.

## Arranque

```bash
bash scripts/dashboard.sh                # modo grabado (por omisión): no toca la red ni Cassandra
bash scripts/dashboard.sh vivo           # intenta Cassandra con cb_monitor / cb_analytics de .env
bash scripts/dashboard.sh revisar        # revisión previa del modo grabado (no arranca nada)
bash scripts/dashboard.sh revisar --vivo # además, una observación de solo lectura del clúster
```

- Abrir **http://localhost:8501**. El servidor escucha solo en `127.0.0.1` (`.streamlit/config.toml`). Desde el navegador de Windows, WSL reenvía `localhost` (comprobado a mano con `Invoke-WebRequest` el 2026-11-24; no hay salida versionada).
- Dependencias en el grupo `dashboard` de `uv` (`streamlit`, `plotly`); el lanzador usa `uv run --locked`.
- En modo grabado, «Forzar modo grabado» arranca activo y se puede apagar en la barra lateral.
- Para el modo vivo: el clúster arriba (`docker compose up -d --wait`) y un `.env` con `CB_MONITOR_PASSWORD` y `CB_ANALYTICS_PASSWORD`.
- Sin fuentes remotas: Source Sans y Source Code (licencia OFL) las sirve el propio Streamlit. El modo grabado funciona sin red desde un clon limpio (`evidence/dashboard_clean_checkout_20261212/`).

## Modos: qué es vivo y qué es histórico

| Modo (cabecera) | Cuándo | Qué se muestra |
|---|---|---|
| **EN VIVO** | La lectura de **este** ciclo tuvo éxito, `collector_status.updated_at` tiene ≤15 s, y hay un tick de ≤30 s cuyo `ingest_run_id` es el de una corrida con estado reciente (un `ingest_run_id` nulo no cuenta) | Estado del colector, último precio por activo (cada tarjeta con su corrida: solo las de esa corrida dicen EN VIVO; las demás, ALMACENADO con el motivo) y los ticks de los últimos 15 min del activo elegido (los de otra corrida o sin corrida, en gris) |
| **CONECTADO · …** | Cassandra responde, pero falta una señal | Lo almacenado, con su edad; nunca se rotula como vivo. El sufijo nombra lo que falta: `SIN ESTADO RECIENTE DEL COLECTOR` (último estado con >15 s; no prueba que el proceso se haya detenido), `SIN TICKS RECIENTES`, `TICKS DE OTRA CORRIDA`, `LECTURA DE PRECIOS FALLÓ`, `LECTURA ACTUAL FALLÓ` (se muestra la última lectura válida, ≤30 s, con su edad) o `SIN COLECTOR` |
| **GRABADO** | Cassandra no responde, faltan credenciales, la sesión se está abriendo (`GRABADO · CONECTANDO`) o el modo está forzado | Evidencia versionada, rotulada **HISTÓRICO**. El modo forzado no toca la red |

La regla vive en `dashboard/data.py` (`classify_freshness`, `overall_mode`) y `dashboard/live.py` (`snapshot_mode`). Una marca de tiempo más de 5 s en el futuro no cuenta como viva (se toleran 5 s de desfase de reloj). Cada panel lleva un pie con su fuente y una etiqueta: **HISTÓRICO**, **EN VIVO**, **ÚLTIMO CONOCIDO**, **VERIFICADO** o, en el diagnóstico de nodos, **SONDEO ACTUAL** (infraestructura, nunca EN VIVO: dice si hubo TCP DISPONIBLE · CQL SIN VERIFICAR o LECTURA CQL CONFIRMADA).

Una observación por ciclo: cada página dibuja primero `shell.page_top`, un único fragmento que cada 5 s observa una vez y comparte esa foto y esa hora de decisión entre la cabecera y los paneles vivos (atributo `data-cycle` en ambos). El resto de la página lee la misma observación guardada en la sesión del navegador. La lectura de ticks recientes tiene un plazo de 2 s de punta a punta; si se agota, solo la gráfica se degrada.

Las cifras con texto (por ejemplo «960 pendientes → 0 tras replay» o «BTC–ETH es el par más correlacionado») se arman en `dashboard/claims.py` desde `results/` y `evidence/`; una igualdad solo se afirma si los datos la cumplen (`tests/dashboard/test_claims.py`).

## Vistas

| Vista | Grabado (siempre disponible, versionado) | En vivo (opcional, solo lectura) |
|---|---|---|
| Mercado | `results/bars_10s.csv`, `results/q4_spread_vs_vol.csv`, `results/etl_summary.json`, `evidence/collect_20261123T184518Z.json` | Con Cassandra respondiendo, el estado vivo abre la vista: `crypto.collector_status` (`cb_monitor`), último tick con ≤2 lecturas puntuales por activo y, en EN VIVO, ticks de los últimos 15 min (`cb_analytics`). La línea se corta donde no hubo ticks por más de 60 s |
| Cassandra ante fallas | `evidence/cassandra_node_down.txt`, `evidence/cassandra_two_nodes_down.txt`, `evidence/reconcile_capture*.json`, `evidence/collect_*.json` | Por nodo: TCP, un `SELECT` de `system.local` coordinado por ese nodo y las conexiones autenticadas del pool. El veredicto de quórum sale **solo** de una lectura `LOCAL_QUORUM` real de esa observación (con su hora); una falla posterior de los metadatos no lo borra, y nunca se dice «sin quórum» a partir de lo que el cliente ve de cada nodo |
| Analítica Spark | `results/etl_summary.json`, `results/q1…q5*.csv`, `results/analytics_meta.json` | — |
| Traza | `docs/TRACE.md` (traza verificada) | Explorador: diario local → lectura puntual en Cassandra → silver (`data/lake`) → `results/` |

La vista de fallas abre con una frase derivada de la evidencia y **una sola línea de tiempo** de los dos experimentos: un carril por nodo (arriba, detenido, arrancando, según las acciones registradas), los pendientes del diario (los contadores registrados como puntos) y, al final, `960 → 0` faltantes tras `cb replay`. Entre experimentos no hay registro y así se rotula. Debajo, el paso a paso con el anillo, los contadores y las líneas de evidencia. Si un paso no tiene `nodetool status`, el pie lo dice («estado supuesto a partir del paso anterior»). En modo grabado el estado actual del clúster va al final; con Cassandra respondiendo, al principio.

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
- Las capturas `docs/img/dashboard_v2_*.png` son anteriores a las correcciones de `docs/VERIFICATION.md` §11c: la leyenda lateral cambió de redacción («estado del colector ≤15 s, ticks ≤30 s que declaran esa corrida…»); el resto de lo que muestran en modo grabado no cambió.
- El tablero no recalcula Spark; si cambian `results/`, muestra los archivos nuevos al recargar.
- Capturas en `docs/img/dashboard_v2_*.png` (Chromium headless, 1920×1080, 2026-12-12, modo grabado).
