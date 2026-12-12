# Brief de revisión (solo lectura): sprint «Demo Excellence & Reliability»

Para un revisor independiente (Codex). Revisar sin modificar nada: ni archivos, ni Docker, ni el clúster académico más allá de lecturas.

## Origen del alcance

El sprint se ejecutó a partir del texto pegado «Gate 0 Accepted — Begin Implementation». Ese texto menciona un «prompt original del sprint» que **no está disponible** en ninguna transcripción; no se reconstruyó ni se supuso. Todo requisito citado aquí viene del texto pegado.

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
uv run --locked --group dashboard pytest                    # esperado: 266 passed, 1 skipped, 6 deselected
bash scripts/dashboard.sh revisar                           # esperado: termina en «el modo grabado está listo»
# Opcionales, con infraestructura:
docker compose -f compose.test.yaml up -d --wait && uv run pytest -m integration   # 5 passed en 72b995a; escribe SOLO en el clúster desechable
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
2. `CONECTADO · COLECTOR DETENIDO` es una inferencia (sin estado en >15 s), no una observación del proceso. La etiqueta se mantuvo por ser contrato probado.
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
