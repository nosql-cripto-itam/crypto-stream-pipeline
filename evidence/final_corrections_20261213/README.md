# Tres correcciones finales (C01–C03), 2026-12-13

Codex verificó el cierre R01–R10 (sobre `d419e0d`) y dejó tres defectos concretos. El modo grabado ya estaba verificado de forma independiente. Esta carpeta guarda la evidencia de las tres correcciones.

- Base: `d419e0d` (código anterior = `ec9d9fa`; los tres archivos corregidos no cambiaron entre ambos).
- Código final: `ec2102f`. Commits: `dcbab36` (C01), `d3aa6c2` (C02), `ec2102f` (C03).
- Nada publicado. Clúster académico: sin tocar (mismo Id y `StartedAt`, ver `academic_containers.txt`).

## Qué se corrigió

| | Defecto que reprodujo Codex | Corrección |
|---|---|---|
| C01 (P1) | `disposable_cluster.py test -k roundtrip` corría 1 de 5 pruebas y decía «integración OK». | `test` no acepta argumentos (exit 2) y corre siempre `pytest -m integration tests/integration`. El éxito exige que el JUnit tenga exactamente las cinco identidades de `EXPECTED_TESTS` (`classname` + `name`, tomadas de un JUnit real), una vez cada una y aprobadas. Se rechazan faltantes, ajenas, duplicadas, saltadas, fallidas y con error. Un código de pytest distinto de 0 se propaga tal cual. Las protecciones de destino Docker, contenedor, CQL y autenticación no cambiaron. |
| C02 (P1) | El teardown de la sesión restauraba `Cluster.connect`; un hilo de fondo de una prueba simulada conectaba después (Codex usó un doble, sin tráfico). | `tests/conftest.py` reemplaza `Cluster.connect` al importarse y no lo restaura nunca. Fuera de una ventana autorizada, la llamada se bloquea. Ventanas: `real_driver` y `live_readonly` durante la prueba (como antes); `integration` durante todo el protocolo de la prueba (`pytest_runtest_protocol`), porque su barrera de identidad es un fixture de sesión. Lo bloqueado antes de la primera prueba o después de la última se informa en `pytest_sessionfinish` y la sesión termina con 1; después de eso sigue bloqueado y solo hay aviso por stderr. |
| C03 (P2) | Un pedido B esperaba la gráfica de otra sesión A; el plazo de B vencía, A terminaba y B encolaba trabajo nuevo que enviaba CQL. | El plazo se mira al volver de la espera, bajo el candado justo antes de encolar, y al empezar el trabajo (antes de pedir la sesión y otra vez antes del CQL). Un pedido vencido no encola nada y no envía consultas. |

## Archivos

| Archivo | Qué muestra |
|---|---|
| `regressions_vs_old.sh` | Corre las pruebas nuevas contra el código anterior en una copia de `git archive` (directorio temporal) y mide las consultas CQL del pedido vencido con reloj falso. Sin tráfico por construcción: dobles de Docker/pytest (C01), paquete `cassandra` doble sin sockets (C02), sesiones dobles (C03). |
| `regressions_vs_old_out.txt` | Código anterior: C01 11 fallan (acepta `-k`/`-q`/`-x`/`-v`; da éxito con 1 prueba, con otras identidades y con duplicadas); C02 2 fallan (el doble recibió los intentos tardíos: `PERMITIDA` en `pytest_sessionfinish` y al salir el intérprete); C03 3 fallan. Repro de C03: antes, trabajo nuevo encolado y **2** consultas CQL enviadas; ahora, ninguno y **0**. |
| `focused_and_suite_out.txt` | Sobre `ec2102f`: pruebas focalizadas 40 passed; ruff limpio; suite por omisión 437 passed, 1 skipped, 7 deselected. |
| `no_daemon_out.txt` | La suite por omisión con `DOCKER_HOST` hacia un socket inexistente: 437 passed, 1 skipped, 7 deselected (R09 sigue vigente). |
| `01_config.txt` … `05_down.txt` | El comando oficial: `config` verifica el destino; `test -k roundtrip` → exit 2; `test` con el clúster abajo → exit 3; `up`; `test` → «5 ejecutadas, 5 pasaron, 0 saltadas, 0 fallaron, 0 con error; son exactamente las 5 esperadas», exit 0; `down`. |
| `06_apptest_preflight.txt` | Modo grabado: AppTest (`test_dashboard.py`) y revisión previa (`test_preflight.py`) 103 passed; `bash scripts/dashboard.sh revisar` → «el modo grabado está listo», exit 0. |
| `07_marked.txt` | `-m live_readonly` 1 passed (camino real autorizado, solo lectura); `-m docker_daemon` 1 passed; `-m ""` (mezcla) se aborta con código 4. |
| `academic_containers.txt` | `docker inspect` de los contenedores en marcha antes y después: idénticos. |

## Cómo se corrió (orden real)

1. Las tres correcciones con sus pruebas, en el árbol de trabajo.
2. `01`–`07`: sobre ese árbol, que se commiteó sin cambios después (`dcbab36`, `d3aa6c2`, `ec2102f`).
3. `regressions_vs_old_out.txt`, `focused_and_suite_out.txt` y `no_daemon_out.txt`: sobre los commits.

## Límites

- C01: la lista de cinco identidades está escrita en el script. Una prueba de integración nueva o renombrada hace fallar `test` hasta que se actualice: falla cerrado, no da un éxito parcial.
- C02: después de `pytest_sessionfinish` pytest ya no puede cambiar su código de salida. Un intento en ese momento (por ejemplo, un hilo que el intérprete espera al salir) se bloquea y se avisa por stderr, pero la sesión no falla por él. Sigue el límite conocido: la política es la de la ventana en curso, no la del código que creó el hilo. En una sesión de solo `integration` o solo `live_readonly`, un hilo de una prueba anterior hereda el permiso de la siguiente; todas son del camino real y una sesión mixta se aborta.
- C02, prueba: la sesión interna usa 127.0.0.1:9042 (prohibido por la barrera) y un driver doble, no el puerto académico. El aislamiento no depende de eso: el doble no abre sockets y los hilos se niegan a llamar si `Cluster` no es el doble. El puerto se eligió por la lección L16.
- C03: el reloj falso cubre `dashboard.live.time`; la espera entre sesiones se simula reemplazando `live.wait`. No se repitió el benchmark de latencia ni la auditoría visual con navegador: C03 solo añade controles de plazo antes del trabajo.
- `evidence/review_closure_20261212/wrapper_old_vs_new.py` llama a `check_test_args`, que C01 eliminó: ya no corre contra el código actual (es evidencia histórica de `ec9d9fa` y no se tocó; lo mismo pasa con `evidence/review_fixes_20261212/identity_wait.py`).
- Sin revisión independiente de estas correcciones todavía.
- Los espacios al final de línea en `03_up.txt` y `05_down.txt` son salida cruda de Docker Compose y se conservan tal cual.
