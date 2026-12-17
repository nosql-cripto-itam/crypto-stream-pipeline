# Captura de 1 h, grabación desde el tablero y analítica restaurada (2026-12-17)

Rama `feat/recording-analytics`, desde `9169138`. Matriz: `docs/VERIFICATION.md` §11h. Guía de demo: `docs/DEMO_DASHBOARD.md` §«Demo del 18 dic».

## 1. Captura de 1 h (`collect-20261217T170221Z`)

- Revisión previa (solo lectura): 3 nodos `UN` (`nodetool status`), login CQL con `cb_analytics` y `cb_monitor`, `cb probe --seconds 10 --evidence-dir ""` aprobado, sin colector vivo (escaneo de `/proc`) y `collector_status` sin actualizar desde el 2026-11-24.
- Comando: `setsid -w nohup uv run cb collect --seconds 3600`, iniciado a las 17:02:21Z (PID 2180897). Registro en `data/runs/_launch_20261217T170221Z/` (no versionado).
- Informe del colector: `evidence/collect_20261217T170221Z.json` (copia en `runs/collect-20261217T170221Z/collect_report.json`).
  - Duración real ≈61 min 12 s. `observed_duration_s` = 3600.1 s en el reloj monotónico, que se quedó corto: el reloj del host sigue a Coinbase (último `received_at` 18:03:34.903 frente al último `time` 18:03:34.952, ≈50 ms), y entre la primera y la última recepción pasaron 3 672.5 s (≈61 min 12 s). Por eso los 39.4 ev/s del informe (÷ 3600.1) quedan ≈2 % altos (≈38.6 ev/s); L15. Los `time` de Coinbase cubren 17:02:14–18:03:34 (61 min 20 s; el primero es el snapshot de la suscripción).
  - 160 180 líneas de diario; 141 828 tickers válidos, todos escritos a LOCAL_QUORUM; 0 reintentos, 0 fallas, 0 pendientes. Cola máxima 435; latencia de escritura p50/p95/p99 = 4.5/20.3/38.2 ms.
  - 1 reconexión: Coinbase cerró a las 17:31:00Z con «1001 going away». BTC, ETH, SOL y XRP muestran un hueco de `trade_id` cada uno (8, 1, 19 y 5 ids: 33 en total), los cuatro en el primer ticker de cada activo después de reconectar (17:31:01–02Z); DOGE, un duplicado. Son operaciones cuyo ticker el colector no recibió durante el corte; no se confirmó que sea pérdida en el origen (el canal `ticker` puede agrupar operaciones y no se consultó la API REST de trades). Hubo 16 s sin ningún ticker válido.
- Procesamiento: `bash scripts/process_run.sh collect-20261217T170221Z --label "Captura de 1 h · 17 dic 2026"`, exit 0.
  - `cb reconcile`: 141 827 tickers únicos en el diario; 141 827 encontrados en Cassandra; 0 faltantes. No hizo falta replay. Los 141 828 válidos menos el duplicado de DOGE dan 141 827.
  - Spark ETL con `--ingest-run-id collect-20261217T170221Z` explícito: 160 876 filas en la tabla (6 corridas), 141 827 de esta corrida en bronze y silver; 0 en cuarentena, 0 duplicados. Gold: 1 842 barras de 10 s, 111 vacías (sin forward fill).
  - Q1–Q5 (`analytics.py`, sin cambios), x1–x6 (`analytics_extra.py`) y traza (`trace.py`) en `runs/collect-20261217T170221Z/`. El lago está en `data/runs/collect-20261217T170221Z/lake` (no versionado).
  - El manifiesto `runs/collect-20261217T170221Z/manifest.json` tiene status ready, 22 artefactos con sha256 y se escribió al final.
- La traza de esa corrida no tiene la sección 0 (la línea del diario). En `docs/TRACE.md` esa sección se agregó a mano, así que la estación «Diario» aparece como «sin dato» y la página lo dice. En su tabla, `received_at` queda 338 ms antes de `event_time`. Es el reloj del host (L15), y el explorador lo marca como no fiable.

## 2. Hallazgos de la captura de 1 h (descriptivos, una sola hora)

Salen de `runs/collect-20261217T170221Z/results/` y la página 03 Spark los muestra tal cual.

- **Correlación** (retornos log de 10 s alineados por par, sin forward fill): todos los pares son positivos, de 0.68 a 0.83. El más alto es BTC–ETH, ρ = 0.83 (n = 367); el más bajo, XRP–DOGE, ρ = 0.68 (n = 193). A 30 s y 60 s todas siguen positivas, pero el orden no es estable: el par más alto es BTC–ETH a 10 s (0.83, n = 367), BTC–SOL a 30 s (0.82, n = 123; BTC–ETH queda segundo con 0.80) y otra vez BTC–ETH a 60 s (0.84, n = 61). Los más bajos también cambian: XRP–DOGE a 10 s (0.68, n = 193), BTC–DOGE a 30 s (0.62, n = 112), ETH–DOGE a 60 s (0.68, n = 61). (Corregido en la ronda de Codex; antes decía «el orden cambia poco».) x4 a 10 s coincide con Q2 con una diferencia máxima de 1.1e-15.
- **Volatilidad** (σ de retornos de 10 s): DOGE 7.73 bps (n = 195), ETH 6.64, SOL 5.10, XRP 4.65 y BTC 4.50 bps (n = 367). La σ móvil de 5 min fue alta al inicio (hasta 17:10) y después bajó.
- **Rendimiento** (base 100 en el primer cierre): SOL cerró en 101.21 y ETH en 100.30. La caída máxima fue de −1.03 % en ETH (de 17:08 a 17:58).
- **Liquidez** (spread relativo, mediana): BTC 0.05 bps, ETH 0.80, XRP 1.29, SOL 1.72 y DOGE 6.27 bps.
- **Movimientos abruptos** (|z| > 3 contra hasta 30 retornos previos, mínimo 20): 11 de 1 562 retornos evaluados; el mayor fue |z| = 5.05 en BTC. Otros 100 retornos no se evaluaron.
- **Tendencias** (SMA 6/18 barras): entre 18 (DOGE) y 30 (SOL) cruces por activo.
- **Actividad** (mensajes ticker por barra, no volumen) contra |retorno|: correlación entre 0.52 y 0.68 por activo.

## 3. Grabación real de 2 min iniciada desde el tablero (`collect-20261217T192618Z`)

- Se hizo después de la captura de 1 h y sin otro colector vivo. Los destinos se comprobaron antes: `config.hosts()` = 127.0.0.1:19041–19043.
- Tablero: `bash scripts/dashboard.sh grabar --server.port 8601 --server.fileWatcherType none`. Navegador: `live_recording.py`, que solo navega a loopback y bloqueó 0 peticiones.
- Clics: 2 min → «Grabar» → «Iniciar» a las 19:26:18Z. Capturas en `live_recording/`:
  - 00: franja inactiva;
  - 01: confirmación;
  - 05: GRABANDO 1:01/2:00, 1 536 recibidos = 1 536 escritos, 0 pendientes. La cabecera y las tarjetas dicen EN VIVO con la corrida nueva, y «Grabar» queda deshabilitado;
  - 12: COMPLETADA, 2 min 4 s, 4 208 = 4 208, 0 pendientes, junto con el comando para procesarla.
- El detector de fase del arnés no reconoció el texto porque el CSS lo pone en mayúsculas. Se corrigió después en `live_recording.py`; las fases se leyeron en las capturas.
- Estado del envoltorio: `live_recording/state.json` (`done`, exit 0).
- Procesada con `process_run.sh`: reconcile 4 208/4 208; 63 barras gold. No hay traza: con 12 barras no se alcanza la SMA de 18. El manifiesto es ready y queda sin traza; la página 04 lo dice.

## 3b. Segunda grabación real desde el tablero, con el código final y el comando de la demo (`collect-20261217T211945Z`)

- Sobre `ec86f25`, después de que `53bb9f9` cambiara el camino de arranque (verificación de run_id reutilizado, rutas resueltas al llamar, fase STALE, una sola llamada a `rec.current`).
- Precondiciones: ningún colector (escaneo de `/proc`), sin candado, `collector_status` sin actualizar desde las 19:28Z y destinos 127.0.0.1:19041–19043.
- Comando: `bash scripts/dashboard.sh grabar --corrida collect-20261217T170221Z` en 127.0.0.1:8501 (el de mañana). El selector abrió en la captura de 1 h.
- `live_recording.py` (ya corregido) registró en `live_recording_head/browser_log.txt`:
  - 21:19:45Z clic en Iniciar;
  - iniciando, y en ese momento `botón «Grabar» habilitado=False`;
  - grabando ×6, terminando y completada;
  - 0 peticiones fuera de loopback.
- Captura 10: COMPLETADA, 2 min 4 s, 2 912 recibidos = 2 912 escritos, 0 pendientes. Aparece el aviso «No se puede grabar otra: collector_status se actualizó hace 13 s…». Cabecera y tarjetas en EN VIVO con la corrida nueva.
- `live_recording_head/state.json`: `done`, exit 0.
- `process_run.sh`: reconcile 2 912/2 912. Sin traza por la ventana corta. Manifiesto ready.
- Después: la suite da 910 passed, 2 skipped, 7 deselected. `revisar` ve 4 corridas, «listo», con 3 avisos de traza. `revisar --vivo` confirmó lectura CQL en los 3 nodos.

## 4. Capturas finales (`final/`, `shots.py`)

- `env -u PYTHONPATH uv run --group dashboard --with playwright python evidence/recording_analytics_20261217/shots.py evidence/recording_analytics_20261217/final --port-base 8641`, sobre el código de `53bb9f9`.
- 37 capturas a 1920×1080 en grabado forzado:
  - las 4 páginas de cada una de las 3 corridas;
  - las 7 preguntas de Spark y los 3 modos de correlación de cada corrida;
  - la estación Diario de la corrida de 1 h.
- `report.json`: 0 cajas de error y 0 trazas de Python. No hubo peticiones fuera de loopback, no quedaron puertos abiertos y las fuentes son Source Serif / Sans / Code. El borde del bloque principal llega a 996–1032 px en Spark.

## 5. Incidente (solo lectura)

Mientras el agente de Mercado preparaba sus capturas, Streamlit recargó los módulos de `dashboard/` porque otro agente los estaba editando. Con eso se perdieron los dobles del arnés, y un servidor en 127.0.0.1:8612 leyó el clúster del proyecto con los roles de solo lectura del tablero (`collector_status` y últimos precios), alrededor de las 18:16:50Z. No se pulsó «Iniciar», no se escribió nada y la captura contaminada se sobrescribió. Desde entonces todo arnés arranca con `--server.fileWatcherType none` y los dobles bloquean los puertos CQL dentro del proceso (L17).
