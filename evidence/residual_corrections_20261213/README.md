# Residuos de C01–C03, 2026-12-13

Codex revisó `f12cde7` (código `ec2102f`) y reprodujo tres defectos acotados que quedaban en C01–C03. Esta carpeta guarda la evidencia de su corrección, hecha en dos commits sobre `f12cde7`: `412dafc` y el siguiente. El segundo endurece C01 después de una comprobación propia antes de cerrar: con `412dafc`, totales en la raíz (`<testsuites … failures="2">`) o un atributo ajeno en un caso (`status="failed"`) seguían dando exit 0, y `tests="²"` daba una traza en vez de 4.

- Nada publicado. Clúster académico: sin tocar (mismo Id y `StartedAt`, ver `academic_*.txt`).
- Sin revisión independiente ni interna de esta corrección (se pidió no hacer otra revisión amplia).

## Qué se corrigió

| | Defecto que reprodujo Codex | Corrección |
|---|---|---|
| C01 | El veredicto buscaba `<testcase>` en todo el árbol y no miraba los totales: otra raíz con los cinco casos, o cinco casos aprobados con `failures="1"`, daban «integración OK». | `junit_report` exige la forma que escribe esta invocación de pytest: `<testsuites name="pytest tests">` con un único `<testsuite name="pytest">`, solo `<testcase>` directos (con `classname` y `name`), cada uno con a lo sumo un `skipped`, `failure` o `error`. Cada nivel tiene exactamente los atributos que escribe pytest (`JUNIT_ATTRS`): sin totales en la raíz ni marcas ajenas. Los totales `tests`, `failures`, `errors` y `skipped` tienen que ser, como texto, el conteo de los casos (por presencia, como los cuenta pytest). Si no, exit 4 «informe JUnit no válido». Un código de pytest ≠ 0 se sigue propagando primero; las cinco identidades exactas se siguen exigiendo después. |
| C02 | Un hilo entraba a `guarded_connect` con la ventana abierta, leía la política, se bloqueaba resolviendo los destinos y seguía con la ventana ya cerrada: la conexión llegaba al driver. | `guarded_connect` resuelve primero los destinos y lee la política después, en una sola lectura de la tupla `state`, justo antes de llamar al `connect` real. Sin candado nuevo: soltarlo antes de despachar deja el mismo hueco y retenerlo durante `connect` está prohibido. Lo ya despachado no se revoca (límite aceptado). |
| C03 | El plazo de B vencía mientras `current.done()` estaba bloqueado (la gráfica de A ya terminada) y B encolaba trabajo nuevo. | `recent_ticks` vuelve a mirar el plazo después de `done()` y justo antes de `submit`. Se conservan los demás controles, incluido el del trabajador. |

## Archivos

| Archivo | Qué muestra |
|---|---|
| `regressions_vs_old.sh` | Corre las pruebas nuevas contra `f12cde7` en una copia de `git archive` (directorio temporal) y luego contra el árbol de trabajo. Sin tráfico por construcción: dobles de Docker/pytest (C01; el único pytest real escribe un JUnit de cinco pruebas vacías), paquete `cassandra` doble sin sockets y destino 127.0.0.1:9 (C02), sesiones dobles y reloj falso (C03). |
| `regressions_vs_old_out.txt` | Código anterior: C01 24 fallan (11 totales contradictorios, 13 estructuras o atributos ajenos, todos con exit 0) y 3 pasan (la propagación de un código ≠ 0 y los dos informes genuinos, que también aceptaba); C02 falla (`ventana-cerrada: PERMITIDA`, el doble recibió el intento); C03 falla (`_chart_job` es un trabajo nuevo, no la gráfica anterior). Árbol de trabajo: 29 passed. |
| `focused_and_suite_out.txt` | Ruff limpio; las 29 pruebas nuevas; los tres archivos de prueba completos (C01–C03 y residuos) 169 passed; suite por omisión 466 passed, 1 skipped, 7 deselected. |
| `01_config.txt` … `04_down.txt` | El comando oficial con el validador de `412dafc`: `config` verifica el destino; `up`; `test` → «5 ejecutadas, 5 pasaron, 0 saltadas, 0 fallaron, 0 con error; son exactamente las 5 esperadas», exit 0; `down`. |
| `05_config.txt` … `08_down.txt` | Lo mismo con el validador final (atributos exactos): `test` → «5 ejecutadas, 5 pasaron, 0 saltadas, 0 fallaron, 0 con error; son exactamente las 5 esperadas», exit 0. |
| `academic_before.txt`, `academic_after.txt`, `academic_before_rerun.txt`, `academic_after_rerun.txt` | `docker inspect` de los contenedores académicos antes y después de cada corrida: idénticos. |

## Notas

- C03 en el código anterior ya enviaba 0 consultas en esta intercalación: el control al empezar el trabajo (C03 original) detenía el trabajo encolado. El defecto era encolarlo (ocupaba el único hueco de la gráfica); ahora no se encola.
- La forma genuina se comprobó tres veces: la prueba `test_report_written_by_the_supported_pytest_invocation_is_accepted` hace que este mismo pytest escriba el informe con la misma invocación; un informe real anterior (las cinco saltadas con el clúster abajo, guardado fuera del repositorio) da forma válida y solo se rechaza por los saltos; y las corridas reales de `03_test.txt` y `07_test.txt` pasan.
- La prueba de C02 hace fallar la sesión interna con código 1 a propósito: el intento bloqueado se informa en `pytest_sessionfinish`.
- Las salidas se capturaron en el árbol de trabajo antes de cada commit (por eso `regressions_vs_old_out.txt` nombra `412dafc` como HEAD del lado nuevo, con los cambios aún sin commit).
- `evidence/final_corrections_20261213/regressions_vs_old.sh` ya no corre completo con las pruebas actuales (su parte C01 falla al recoger: el armador de informes usa `dc.JUNIT_OUTCOMES`, que `ec9d9fa` no tiene); no se tocó.
- Las rutas locales en las salidas del comando oficial son las de la máquina donde se corrió; no hay secretos (se revisaron los valores de `.env`).
