# Modo grabado en un checkout limpio, sin red (2026-12-12 UTC)

Prueba de que el tablero funciona desde un `git clone` nuevo, sin Cassandra, Docker, `.env`, diario, Parquet ni cachés, y de que no lee nada del directorio original.

## Procedimiento

1. **Instalación (fase separada):** `git clone --no-hardlinks <repo> clean` en el scratchpad de la sesión, `git remote remove origin` y `uv sync --locked --group dashboard`. El clon no tiene `data/`, `presentation/`, `.env` ni `.venv` heredados. El `.pth` del paquete editable apunta a `clean/src`.
2. **Operación sin red:** `UV_OFFLINE=1 CB_DASHBOARD_RECORDED=1 .venv/bin/python -m streamlit run dashboard/app.py --server.address 127.0.0.1 --server.port 8520`, con `audit_hook_sitecustomize.py` cargado por `PYTHONPATH`. El gancho de auditoría de Python registra cada `open`, `socket.connect` y `socket.bind` del proceso del servidor.
3. **Navegador:** `offline_browse.py` recorre las 4 vistas en Chromium (Playwright 1.60) y **aborta toda petición que no vaya a 127.0.0.1**.
4. **Arranque en frío:** `coldstart.py` lanza 3 veces un proceso nuevo del servidor y mide hasta que la página tiene cabecera, una gráfica Plotly dibujada y Streamlit dejó de ejecutar.
5. **Pruebas en el clon:** `UV_OFFLINE=1 .venv/bin/python -m pytest -q` (sin `.env` ni `data/`).

## Resultados

| Comprobación | Resultado |
|---|---|
| Aperturas de archivos bajo el directorio original | **0** de 3 399 registradas (`audit_summary.txt`) |
| Sockets del servidor | solo `bind 127.0.0.1:8520`; ningún `connect` |
| Archivos fuera del clon | `~/.streamlit/secrets.toml` (Streamlit lo busca; no existe) y el propio gancho |
| Peticiones del navegador fuera de 127.0.0.1 | **0** (ni fuentes ni CDN): Source Sans y Source Code las sirve Streamlit |
| Las 4 vistas | GRABADO / HISTÓRICO, 0 paneles «no disponible», sin trazas; la traza verificada (trade_id 1144508450) se muestra con VERIFICADO |
| Arranque en frío (proceso nuevo → página lista) | 4.01 s, 3.85 s, 4.03 s (servidor sano a los 0.58–0.93 s) |
| Pruebas en el clon | 252 passed, 2 skipped (`pyspark` no instalado; la prueba que exige `data/journal`), 6 deselected (integración y lectura del clúster) |

Dos peticiones de `PlotlyChart.*.js` aparecieron como fallidas en el navegador: son descargas canceladas al navegar a la vista siguiente. Las gráficas de las 4 vistas se dibujaron en las capturas.

## Evidencia faltante, corrupta o vacía

La cubren pruebas versionadas, no esta corrida: `tests/dashboard/test_preflight.py` (reporte del colector faltante, corrupto y vacío: la revisión previa falla y nombra la fuente) y `tests/dashboard/test_dashboard.py::test_missing_evidence_degrades_only_its_panel` (sin `evidence/`, solo los paneles afectados dicen «no disponible» y las demás vistas siguen).

## Alcance

- El gancho de auditoría ve lo que pasa por Python (`open`, `socket`). Una biblioteca nativa que abriera archivos por su cuenta no quedaría registrada; pandas y Streamlit abren sus archivos desde Python.
- No se usó `strace` (no está instalado en el equipo).
- Las horas son del equipo del autor (WSL2); el arranque en frío variará en otro equipo.
