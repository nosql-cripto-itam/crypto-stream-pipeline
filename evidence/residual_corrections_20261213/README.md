# Residuos de C01–C03, 2026-12-13

Codex revisó `f12cde7` (código `ec2102f`) y reprodujo tres defectos acotados que quedaban en C01–C03. Esta carpeta guarda la evidencia de su corrección, hecha en un solo commit sobre `f12cde7`.

- Nada publicado. Clúster académico: sin tocar (mismo Id y `StartedAt`, ver `academic_before.txt` y `academic_after.txt`).
- Sin revisión independiente ni interna de esta corrección (se pidió no hacer otra revisión amplia).

## Qué se corrigió

| | Defecto que reprodujo Codex | Corrección |
|---|---|---|
| C01 | El veredicto buscaba `<testcase>` en todo el árbol y no miraba los totales: otra raíz con los cinco casos, o cinco casos aprobados con `failures="1"`, daban «integración OK». | `junit_report` exige la forma que escribe esta invocación de pytest: `<testsuites name="pytest tests">` con un único `<testsuite name="pytest">`, solo `<testcase>` directos (con `classname` y `name`), cada uno con a lo sumo un `skipped`, `failure` o `error`. Los totales `tests`, `failures`, `errors` y `skipped` tienen que existir, ser enteros no negativos y coincidir con los casos (por presencia, como los cuenta pytest). Si no, exit 4 «informe JUnit no válido». Un código de pytest ≠ 0 se sigue propagando primero; las cinco identidades exactas se siguen exigiendo después. |
| C02 | Un hilo entraba a `guarded_connect` con la ventana abierta, leía la política, se bloqueaba resolviendo los destinos y seguía con la ventana ya cerrada: la conexión llegaba al driver. | `guarded_connect` resuelve primero los destinos y lee la política después, en una sola lectura de la tupla `state`, justo antes de llamar al `connect` real. Sin candado nuevo: soltarlo antes de despachar deja el mismo hueco y retenerlo durante `connect` está prohibido. Lo ya despachado no se revoca (límite aceptado). |
| C03 | El plazo de B vencía mientras `current.done()` estaba bloqueado (la gráfica de A ya terminada) y B encolaba trabajo nuevo. | `recent_ticks` vuelve a mirar el plazo después de `done()` y justo antes de `submit`. Se conservan los demás controles, incluido el del trabajador. |

## Archivos

| Archivo | Qué muestra |
|---|---|
| `regressions_vs_old.sh` | Corre las pruebas nuevas contra `f12cde7` en una copia de `git archive` (directorio temporal) y luego contra el árbol de trabajo. Sin tráfico por construcción: dobles de Docker/pytest (C01; el único pytest real escribe un JUnit de cinco pruebas vacías), paquete `cassandra` doble sin sockets y destino 127.0.0.1:9 (C02), sesiones dobles y reloj falso (C03). |
| `regressions_vs_old_out.txt` | Código anterior: C01 16 fallan (8 totales contradictorios, 8 estructuras ajenas, todos con exit 0) y 3 pasan (la propagación de un código ≠ 0 y los dos informes genuinos, que también aceptaba); C02 falla (`ventana-cerrada: PERMITIDA`, el doble recibió el intento); C03 falla (`_chart_job` es un trabajo nuevo, no la gráfica anterior). Árbol de trabajo: 21 passed. |
| `focused_and_suite_out.txt` | Ruff limpio; las 21 pruebas nuevas; los tres archivos de prueba completos (C01–C03 y residuos) 161 passed; suite por omisión 458 passed, 1 skipped, 7 deselected. |
| `01_config.txt` … `04_down.txt` | El comando oficial, una vez, para comprobar que un informe real pasa el validador nuevo: `config` verifica el destino; `up`; `test` → «5 ejecutadas, 5 pasaron, 0 saltadas, 0 fallaron, 0 con error; son exactamente las 5 esperadas», exit 0; `down`. |
| `academic_before.txt`, `academic_after.txt` | `docker inspect` de los contenedores académicos antes y después: idénticos. |

## Notas

- C03 en el código anterior ya enviaba 0 consultas en esta intercalación: el control al empezar el trabajo (C03 original) detenía el trabajo encolado. El defecto era encolarlo (ocupaba el único hueco de la gráfica); ahora no se encola.
- La forma genuina se comprobó tres veces: la prueba `test_report_written_by_the_supported_pytest_invocation_is_accepted` hace que este mismo pytest escriba el informe con la misma invocación; un informe real anterior (las cinco saltadas con el clúster abajo, guardado fuera del repositorio) da forma válida y solo se rechaza por los saltos; y la corrida real de `03_test.txt` pasa.
- La prueba de C02 hace fallar la sesión interna con código 1 a propósito: el intento bloqueado se informa en `pytest_sessionfinish`.
- Las rutas locales en `03_test.txt` y `04_down.txt` son las de la máquina donde se corrió; no hay secretos (se revisaron los valores de `.env`).
