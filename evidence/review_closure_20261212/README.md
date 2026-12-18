# Evidencia: cierre de la re-revisión (R01–R10), 2026-12-12

Codex re-revisó `012b075` y devolvió CHANGES REQUIRED con R01–R10; se aceptaron los diez. Rama `feat/demo-reliability-sprint`, sin publicar.

- Primera tanda: `538f795` (R01, R02, R03, R09, R10), `878aa7e` (R04, R05, R06), `3a6b99c` (R07), `ea29ba9` (R08).
- Revisión de solo lectura propia sobre `ea29ba9` (4 revisores + 4 verificadores adversariales; un flujo de trabajo, sin Docker): 11 hallazgos, 10 confirmados y 1 refutado (era previo a la ronda). No es una aprobación independiente.
- Segunda tanda, por esos hallazgos: `bc0a421` (R08), `b11689a` (R05, R06), `bcc328f` (R07), `ec9d9fa` (R03). **Código final: `ec9d9fa`.** Ningún commit de esta segunda tanda tuvo otra revisión.

Las salidas de `evidence/review_fixes_20261212/` (revisadas en `012b075`) no se tocaron.

## Archivos

| Archivo | Qué es |
|---|---|
| `wrapper_old_vs_new.py` / `_out.txt` | R01, R02, R03 y R10 con dobles de Docker y de pytest (nada real; `DOCKER_HOST` apunta a TEST-NET 192.0.2.10, que nadie contacta). En `012b075`: `up` con `DOCKER_HOST` o `DOCKER_CONTEXT` heredados llega a la mutación con 4 lecturas sin `--host`; `test` con CQL inalcanzable o con las 5 saltadas sale con 0; `tests/integration/../dashboard` se acepta; una identidad que llega a los 14 s con plazo de 10 s se acepta. En el código final: ABORTADO sin ninguna llamada a Docker, exit 3, exit 4, rechazo y rechazo. |
| `new_tests_vs_012b075_out.txt` | Las pruebas del código final contra el código de `012b075` (con los conftest de `012b075`). Clasifica cada fallo como «conducta» (detecta el defecto) o «texto/interfaz». |
| `r09_no_daemon_out.txt` | R09. El archivo de pruebas de `012b075` falla sin daemon (1 de 30). El código final: 420 passed con `DOCKER_HOST` hacia un socket inexistente; 418 passed y 2 saltadas «sin CLI de Docker» sin `docker` en `PATH`; `-m docker_daemon` → 1 passed (lee el daemon local, no muta). |
| `infra_out.txt` | Infraestructura real con el código final: `config` verificado (daemon `1c2a63e2-…` en `unix:///var/run/docker.sock`); `test` sin contenedor → exit 3; `DOCKER_HOST`, `DOCKER_CONTEXT` y `DOCKER_TLS_VERIFY` heredados → exit 1 antes de llamar a Docker; `test tests/integration/../dashboard` → exit 2; `up` (70 s) → `test` → «integración OK: 5 ejecutadas, 5 pasaron, 0 saltadas, 0 fallaron, 0 con error», exit 0; `down`; `test` de nuevo → exit 3. |
| `stress_out.txt` | `evidence/review_fixes_20261212/stress_disposable.py 200` sin cambios, dos corridas con el escritor sintético: 400 de 400 ciclos correctos; observe p95 0.177–0.190 s; `recent_ticks` p95 0.015 s; hilos máx. 11 (uno más que antes: el de la gráfica) → 2 tras `close`; `close(wait_s=5)` True. |
| `browser_out.txt`, `na_count.py` | Chromium real con `bash scripts/dashboard.sh vivo` contra el clúster desechable: 11 de 11 muestras con cabecera = panel, EN VIVO; tarjetas con procedencia (BTC EN VIVO, ETH «corrida sin estado reciente (seed-B)», SOL «sin corrida registrada»); la gráfica «BTC-USD · últimos 15 min … EN VIVO»; Mercado y Analítica sin ningún panel «no disponible» (2 y 7 gráficas). |
| `streamlit_stall/` | Qué termina un Streamlit con un hilo no daemon retenido: SIGINT ×2, SIGTERM y SIGQUIT no; SIGHUP (cerrar la terminal) sí. De ahí el texto de reinicio de R05. |
| `preflight_out.txt` | `bash scripts/dashboard.sh revisar` sobre el código final: todas las fuentes OK, exit 0. |
| `live_readonly_out.txt` | `pytest -m live_readonly` → 1 passed (lee el clúster académico; la saltada es el módulo de Spark). |
| `academic_containers.txt` | Id y `StartedAt` de `cb-cassandra-1..3` antes de la ronda, antes de `up` y después de `down`: iguales (01:47:29Z). |

## Incidente (sin escritura)

Una versión intermedia de `tests/unit/test_connection_guard.py` probaba que la barrera bloquea el puerto 19041. Al correrla contra el código de `012b075` (que no tiene barrera), el driver real intentó un inicio de sesión en `127.0.0.1:19041`, el clúster académico, con usuario `cb_monitor` y una contraseña falsa: fue rechazado, sin lectura ni escritura. Se cambió el puerto «prohibido» de la prueba a 9042 (nada escucha ahí; la prueba lo comprueba antes y se salta si escucha). Los contenedores académicos conservan Id y `StartedAt`. Es el mismo tipo de incidente que el de la ronda anterior: una prueba de una barrera, corrida sin la barrera, ejecuta la acción real.

## Límites

- El rechazo de un daemon remoto real no se probó (no se contacta un daemon no aprobado): solo con dobles y con variables heredadas que se rechazan antes de cualquier llamada a Docker.
- Un `Cluster.shutdown()` real colgado no se pudo provocar: R05 se probó con dobles y la instrucción de reinicio con una app de Streamlit con un hilo retenido.
- `evidence/review_fixes_20261212/identity_wait.py` corresponde a `1bb96bf` y ya no corre con la firma nueva de `_attempt_identity` / `wait_for_identity` (R03). No se modificó: es evidencia de esa ronda.
- La barrera de R08 decide por la prueba en curso, no por el código que creó el hilo: un intento tardío durante otra prueba simulada se le atribuye a esa otra (y la hace fallar); durante una prueba `real_driver` pasa si va a 127.0.0.1 fuera de los puertos prohibidos (un puerto que nada atiende, en la práctica).
- Comandos históricos que mezclan pruebas reales y simuladas (p. ej. `pytest -m "not integration"` de `docs/PLAN.md`, que incluye `live_readonly`) ahora se abortan con exit 4, a propósito.
- El modo grabado en el navegador no se repitió en esta ronda (las vistas no cambiaron); `preflight_out.txt`: `dashboard.sh revisar` sobre el código final → «el modo grabado está listo», exit 0.
- `git diff --check` suma 18 líneas con espacios finales en salidas crudas nuevas (`infra_out.txt` 17, de Docker Compose; `wrapper_old_vs_new_out.txt` 1); se conservan tal como salieron.
- Las duraciones son del reloj monotónico de esta VM WSL2 (L15): relativas.
