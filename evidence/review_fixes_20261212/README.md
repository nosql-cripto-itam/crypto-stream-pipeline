# Correcciones previas a la fusión (revisión de Codex, F01–F14), 2026-12-12 UTC

Evidencia de la ronda de correcciones sobre `feat/demo-reliability-sprint` (base `b747007`). El resumen por hallazgo está en `docs/review/demo_reliability_brief.md` §«Correcciones» y en `docs/VERIFICATION.md` §11c. Aquí: qué se corrió, con qué y qué salió. Las rutas personales se reemplazaron por `~`.

Nada de esto tocó el clúster académico salvo `live_readonly` (solo lectura). Lo que escribe va al clúster **desechable** (`coinbase-pipeline-test`, `cb-test-cluster`, 127.0.0.1:19141), y siempre a través de `scripts/disposable_cluster.py`, que verifica la identidad antes de mutar. Los contenedores académicos `cb-cassandra-1..3` mantienen el mismo Id y el mismo `StartedAt` (2026-12-12T01:47:29Z) antes y después.

## Archivos

| Archivo | Qué prueba |
|---|---|
| `identity_wait.py` / `identity_wait_out.txt` | F02. Cassandra desechable (`docker run --rm`, 127.0.0.1:19142) con `-Dcassandra.superuser_setup_delay_ms=45000`. `wait_for_identity` reintentó 33 veces (12 «servidor no disponible», 21 «autenticación aún sin inicializar») y confirmó `cb-test-cluster` a los 108.7 s. |
| `coldstart_compose_out.txt` | F01 + F02 en frío con el envoltorio: `up` (sano 05:49:24); el rol `cassandra` apareció a las 05:49:33, 9 s después de «healthy». `test` → 5 passed. |
| `integration_out.txt` | `scripts/disposable_cluster.py test` sobre el código final: 5 passed. |
| `live_readonly_out.txt` | `pytest -m live_readonly` contra el clúster académico (solo lectura): 1 passed. |
| `lifecycle_old_vs_new.py` / `_out.txt` | F03, F04 y F05 con la API que comparten `b747007` y el código final (sin red). Anterior: conexión publicada tras `close()`, lectura fallida bloqueada 351 ms por el shutdown, `recent_ticks` 3.64 s. Final: no publicada y cerrada, 0 ms, 2.00 s. |
| `old_code_tests_out.txt` | Las pruebas nuevas contra `b747007`: 43 failed, 2 errores de colección. Incluye la lectura honesta de cuáles son solo de interfaz. |
| `stress_disposable.py` / `_out.txt` | 200 refrescos con el driver real (clúster desechable), `reset()` cada 10. observe p95 0.180 s, `recent_ticks` p95 0.011 s, hilos máx. 10 → 2 tras `close(wait_s=5)` (True). |
| `latency_silent_rerun_out.txt` | Re-medición, en las mismas condiciones, de `evidence/dashboard_latency_20261212/`: anterior 12.01 s por refresco; final 1.00 s en el primero y 0.00 s después (igual que antes de las correcciones). |
| `seed_disposable.py` | Escritor sintético solo para el clúster desechable (verifica `cb-test-cluster` antes de escribir): `seed-A` publica estado; BTC de `seed-A`, ETH de `seed-B` (sin estado) y SOL sin `ingest_run_id`. |
| `browser_states.py` | Chromium real (Playwright 1.60). `sample`: cabecera y panel (`data-cycle`, la hora de decisión) leídos cada 1.5 s. `text`: textos esperados y modo de la cabecera. |
| `browser_live_provenance_final_out.txt` | F06/F07/F08 con el código final: 17 de 17 muestras con cabecera = panel en 6 ciclos. BTC EN VIVO; ETH «ALMACENADO · corrida sin estado reciente (seed-B)»; SOL «sin corrida registrada»; resiliencia con SONDEO ACTUAL y LECTURA CQL CONFIRMADA. |
| `browser_live_provenance_out.txt` | La misma prueba un commit antes: decía «de otra corrida (seed-A)» también para la corrida que acababa de parar, y por eso se cambió el texto (abajo). |
| `browser_transitions_out.txt` | Transiciones: el escritor termina → `CONECTADO · SIN ESTADO RECIENTE DEL COLECTOR`. Luego `disposable_cluster.py down` → `CONECTADO · LECTURA ACTUAL FALLÓ` → `GRABADO`. Las 94 muestras tienen cabecera = panel. |
| `clean_checkout_out.txt` | Clon limpio de `707a54c`, sin red, `.env` ni `data/`: 4 vistas en GRABADO con 0 paneles «no disponible»; 0 peticiones fuera de 127.0.0.1; 0 aperturas bajo el directorio original; ningún `connect`. Q3 acotado; 960 → 0 sin el registro del experimento 2 (la revisión previa da FALLA, exit 1; completa, exit 0). Arranque en frío 4.15/5.11/4.00 s; pytest en el clon 324 passed, 2 skipped. |
| `wsl_clock.py` / `_out.txt` | El reloj de pared de esta VM WSL2 salta +3.58 s cada ~36 s respecto al monotónico (≈ +10 %). |

## Hallazgos de esta ronda que no venían de la revisión

- **Lanzador grabado (regresión de F07, corregida en `707a54c`).** Al mover la cabecera a `shell.page_top`, el toggle de la barra lateral se creaba antes de que `runtime.forced_recorded()` fijara el valor inicial, y `CB_DASHBOARD_RECORDED=1` dejó de tener efecto. Lo mostró el navegador sobre el clon limpio: el toggle apagado y «Cassandra no disponible» en lugar de «modo grabado forzado». La prueba `test_recorded_launcher_starts_each_session_in_forced_recorded_mode` falla sin el arreglo y pasa con él.
- **Texto de la tarjeta.** «de otra corrida (seed-A)» también aparecía para la corrida que acababa de dejar de publicar estado. El texto pasó a «corrida sin estado reciente (X)», que vale para ambos casos.
- **Doble de prueba de `ResponseFuture`.** El plazo empezaba a contar en `result()` y no en el envío, así que con dos consultas a la vez se sumaban. Se corrigió en `tests/dashboard/test_live.py` y se añadió el caso «solo la cubeta anterior lenta».
- **Intervalos de 8.57 s entre ciclos** en las muestras de Chromium. No son latencia: la hora de decisión sale de `datetime.now` (reloj de pared) y ese reloj salta +3.58 s. El navegador recibió un ciclo cada 5.0 s monotónicos, sin tareas largas de más de 1 s. El fragmento tarda ≤0.25 s en observar y ≤0.005 s en dibujar (instrumentación temporal en una copia desechable; no se versionó).

## Límites

- Todas las duraciones de esta carpeta (y de `dashboard_latency_20261212/`) se midieron con el reloj monotónico de esta VM, que aquí avanza ~10 % más lento que el de pared (`wsl_clock_out.txt`). Comparan bien entre sí; como tiempos absolutos pueden quedarse cortos en esa proporción.
- Las pruebas del navegador con datos vivos usan un clúster de **un nodo** (desechable) y filas sintéticas. Prueban la lógica de modo y procedencia del tablero, no la disponibilidad del clúster académico de 3 nodos.
- `lifecycle_old_vs_new.py` y las pruebas unitarias del ciclo de vida usan dobles del driver. El driver real solo se ejercitó en `stress_disposable.py`.
- `browser_states.py sample` lee cada 1.5 s. Si cabecera y panel difieren, vuelve a leer a los 300 ms. Eso no pasó en ninguna muestra, pero un muestreo así no garantiza que nunca ocurra.

## Espacios al final de línea (sin corregir a propósito)

`git diff --check 34d7fd6..HEAD` informa 16 líneas con espacios al final, todas en salidas crudas que se guardan tal cual:

- 6 en `evidence/diag_20261212/nodetool_0445Z.txt` (líneas 3, 4, 6, 9, 10 y 27: así imprime las tablas `nodetool`);
- 10 en `evidence/review_fixes_20261212/coldstart_compose_out.txt` (líneas de progreso de `docker compose`).

No se reescriben para preservar la fidelidad de la evidencia.
