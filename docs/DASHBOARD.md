# Tablero de demostración: Crypto Market Command Center

Interfaz local de **solo lectura** para presentar el pipeline en clase. Es un complemento: no cambia el esquema, el colector, Spark, `evidence/`, `results/` ni la presentación.

## Arranque

```bash
bash scripts/dashboard.sh        # = env -u PYTHONPATH uv run --group dashboard streamlit run dashboard/app.py
```

- Abrir **http://localhost:8501**. Desde el navegador de Windows también funciona: WSL reenvía `localhost` (verificado con `Invoke-WebRequest`).
- El servidor escucha solo en `127.0.0.1` (`.streamlit/config.toml`).
- Las dependencias (`streamlit`, `plotly`) están en el grupo `dashboard` de `uv`. `uv sync` sin ese grupo deja el entorno base como estaba.
- Para el modo conectado: el clúster arriba (`docker compose up -d --wait`) y un `.env` con `CB_MONITOR_PASSWORD` y `CB_ANALYTICS_PASSWORD`. Sin eso, el tablero arranca en modo grabado.

## Modos: qué es vivo y qué es histórico

| Modo (cabecera) | Cuándo | Qué se muestra |
|---|---|---|
| **EN VIVO** | `collector_status.updated_at` tiene ≤15 s **y** el tick más reciente en Cassandra tiene ≤30 s | Estado del colector, último precio por activo y los ticks de los últimos 15 min del activo elegido |
| **CONECTADO · …** | Cassandra responde, pero falta alguna señal | El último estado y el último precio almacenados, con su edad («hace 25 min»). Nunca se rotulan como vivos. El sufijo nombra la señal que falta: `COLECTOR DETENIDO` (estado con >15 s), `SIN TICKS RECIENTES` (colector vivo, tick con >30 s), `LECTURA DE PRECIOS FALLÓ` o `SIN COLECTOR` (`collector_status` vacío). El último precio solo aparece si cae en la cubeta de 15 min actual o en la anterior (≤2 lecturas puntuales); si no, dice «sin ticks» |
| **GRABADO** | Cassandra no responde, faltan credenciales o se activó «Forzar modo grabado» | Evidencia versionada, rotulada **HISTÓRICO**. Si la causa son las credenciales, la vista de infraestructura sigue mostrando el sondeo TCP, con los nodos «sin verificar» porque no hay sesión CQL. El modo forzado no toca la red |

La regla vive en un solo lugar: `dashboard/data.py`, funciones `classify_freshness` y `overall_mode`. Una marca de tiempo en el futuro (reloj desfasado) tampoco cuenta como viva. Cada panel lleva un pie con su fuente (archivo o consulta) y una etiqueta: **HISTÓRICO**, **EN VIVO**, **ÚLTIMO CONOCIDO** o **VERIFICADO**.

La sección «Análisis» y la captura son siempre históricas. Lo único que puede estar vivo es el estado del colector, el último precio, los ticks recientes y el sondeo de nodos.

## Fuentes por vista

| Vista | Grabado (siempre disponible, versionado) | En vivo (opcional, solo lectura) |
|---|---|---|
| Mercado | `results/bars_10s.csv` (cierres, banda máx./mín. muestreada y spread por barra), `results/q4_spread_vs_vol.csv`, `evidence/collect_20261123T184518Z.json` | `crypto.collector_status` como `cb_monitor`. Como `cb_analytics`: último tick con ≤2 lecturas puntuales por activo (la consulta de `cb latest`) y, en EN VIVO, un rango `event_time ≥ ahora − 15 min` en ≤2 particiones del activo elegido |
| Infraestructura y resiliencia | `evidence/cassandra_node_down.txt`, `evidence/cassandra_two_nodes_down.txt`, `evidence/reconcile_capture*.json`, `evidence/collect_*.json` | Sondeo TCP de 127.0.0.1:19041–19043, `system.local` y conexiones CQL abiertas por nodo según el driver. Un nodo con TCP pero sin conexión CQL se marca «TCP sí, CQL no». Se refresca cada 5 s. El veredicto en vivo dice «quórum posible»; no afirma que una escritura funcione |
| Analítica Spark | `results/etl_summary.json`, `results/q1…q5*.csv`, `results/analytics_meta.json` | — |
| Traza | `docs/TRACE.md` (traza verificada) | Explorador: diario local (`data/journal`) → lectura puntual en Cassandra con la clave primaria completa → silver (`data/lake`) → `results/` |

Los experimentos de falla se reconstruyen paso a paso desde los registros de texto. El estado de cada nodo (arriba, detenido, arrancando) sale de las acciones registradas (`docker stop`/`docker start`/«sano»). Las líneas de `nodetool status` se muestran como confirmación. Los contadores del colector están en hora local en el registro y se convierten a UTC.

## Rendimiento y robustez

- Archivos: `st.cache_data`, con la fecha de modificación en la clave.
- Cassandra: una foto cada 5 s compartida por todas las vistas (`runtime.live_snapshot`). El refresco automático es por fragmentos y solo cuando no está forzado el modo grabado.
- No se escanea la tabla en ningún caso. Se hacen lecturas puntuales y, para la gráfica viva, un rango acotado por `event_time` en a lo sumo dos particiones de 15 min. `LIMIT 30000` es solo un tope de seguridad; si se alcanza, el título lo dice.
- Las lecturas del tablero usan round-robin con ejecución especulativa a 300 ms sobre SELECT idempotentes: un nodo lento se rodea, no se espera (`LESSONS.md` L14). La consistencia sigue siendo LOCAL_QUORUM.
- Si ningún puerto CQL responde, no se intenta conectar.
- Un timeout aislado se reintenta una vez. Si aun así falla, se reutiliza la última foto válida durante ≤30 s y se avisa en la cabecera. La frescura se sigue calculando contra el reloj actual.
- Cada panel está aislado (`components.guard`): si falta su fuente, muestra «no disponible: motivo» y el resto del tablero sigue.
- Sin trazas en la interfaz (`client.showErrorDetails = "none"`). Los errores del driver se resumen (`describe_error`), y el detalle va solo al registro del servidor.
- Nunca se usa `cb_admin` (`LiveClient` rechaza cualquier rol que no sea `monitor` o `analytics`). No hay botones que escriban, detengan contenedores ni ejecuten replay. Una prueba verifica que `dashboard/` no contenga `subprocess`, Docker ni CQL de escritura.

## Explorador de trazas: alcance

- Acepta un producto y un `trade_id` dentro del rango de la captura `collect-20261123T184518Z` (`evidence/collect_*.json`). Fuera de ese rango, lo rechaza.
- Gold y métricas siempre están disponibles desde `results/`. Diario y silver requieren `data/` local, que no se versiona. Cassandra requiere el modo conectado y la línea del diario, porque `event_time` es parte de la clave primaria y sin él no hay lectura puntual.
- Q1 y Q5 usan el `close` de la barra. Solo la última operación de cada barra tiene aporte individual a esas métricas, y la interfaz lo dice.
- Es un cálculo del tablero, no evidencia verificada. Su exactitud se comprueba contra `docs/TRACE.md` en `tests/dashboard/test_dashboard.py`: misma barra, mismo `log_return`, 6.19 % de la varianza, mismas SMA y un `raw` idéntico al del diario.

## Pruebas

```bash
env -u PYTHONPATH uv run --group dashboard pytest tests/dashboard -m "not integration"   # sin clúster
env -u PYTHONPATH uv run --group dashboard pytest tests/dashboard -m integration         # con clúster y .env
```

Las pruebas cubren:
- los analizadores de evidencia;
- la regla de frescura, en sus bordes;
- la fidelidad de las tablas Q1–Q5 contra los CSV;
- la traza contra `TRACE.md`;
- el modo grabado con Cassandra inalcanzable y con evidencia faltante;
- la falta de credenciales y el rechazo del rol `admin`;
- cada página completa con `streamlit.testing.AppTest`, en modo grabado forzado y con Cassandra inalcanzable;
- el modo conectado contra el clúster real, sin que aparezcan secretos del `.env` en el texto renderizado.

Sin el grupo `dashboard`, estas pruebas se omiten (`importorskip`).

## Limitaciones

- La señal de salud por nodo es un sondeo TCP del puerto CQL más la vista del driver; no sustituye a `nodetool status` (no se ejecuta Docker desde el tablero).
- El estado vivo depende de que el colector esté corriendo (`uv run cb collect --seconds N`). `collector_status` guarda la última corrida, que puede no ser la captura analizada; se muestra su `run_id`.
- El tablero no recalcula Spark. Si se regeneran `results/`, el tablero muestra los archivos nuevos al recargar.
- Capturas de pantalla: `docs/img/dashboard_*.png`, generadas con Chromium headless (Playwright).
