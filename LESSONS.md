# LESSONS.md — lecciones con evidencia

Solo hallazgos reales de este proyecto. Cada entrada: qué pasó → qué se hizo → cómo aplicarlo.

## L1. Un hash escrito a mano en un commit salió mal (2026-11-23)
El primer mensaje del commit baseline incluyó un SHA-256 truncado y erróneo (`3422cf6a427 6d7...`) en lugar del real (`3422cf6a7d4b…b9dc`).
Se detectó al releer el log, y se corrigió con `git commit --amend` (commit local, sin push) y `git tag -f` sobre el mismo árbol.
**Aplicar:** los valores de procedencia (hashes, conteos, fechas) se obtienen por sustitución de comandos (`$(sha256sum …)`), nunca se teclean.

## L2. `python -I` rompe el descubrimiento de pruebas del starter, y no es el único fallo de import
`python3 -I -m unittest discover -s tests` falla con `ModuleNotFoundError: No module named 'scripts'` porque `-I` quita el cwd de `sys.path`.
Eso es un artefacto del aislamiento, pero la causa de fondo es real: `tests/test_probe.py` importa `scripts.probe_coinbase` como paquete de espacio de nombres, así que **también falla ejecutándolo desde otro directorio**.
**Aplicar:** el código vive en un paquete instalable (`src/coinbase_pipeline`) y se prueba con `uv run pytest`, independiente del cwd.

## L3. La `sequence` del heartbeat no es contigua; no sirve para detectar pérdida de heartbeats
En la medición real de 120 s, los 119 pares consecutivos de heartbeat por producto tuvieron saltos (p. ej. BTC-USD 140103038474 → 140103039959). `sequence` es el contador del feed del producto, no un contador de heartbeats.
Los huecos se detectan con continuidad de `trade_id` del ticker, contrastada con `last_trade_id` del heartbeat.
**Aplicar:** no inferir pérdida de mensajes a partir de saltos de `sequence`.

## L4. Los datos del Cassandra del curso viven en carpetas del host, no en volúmenes Docker
Los contenedores `cassandra-node-1..3` usan bind mounts (`labs-setup/cassandra/mount/`); `down -v` no los borra, pero `START_FROM_SCRATCH=True` sí (`shutil.rmtree`). Hay datos de laboratorio (`blog_red`).
**Aplicar:** nunca ejecutar el notebook de infraestructura del curso con `START_FROM_SCRATCH=True`; el proyecto usa su propio clúster para no compartir riesgo.

## L5. El shell de este equipo tiene ROS Jazzy cargado y contamina el entorno de Python
`PYTHONPATH` apunta a `/opt/ros/jazzy/...` y se antepone al venv de uv. Resultado medido: `uv run pytest` descubre los plugins `launch_testing`, `ament_*` y falla con `ModuleNotFoundError: No module named 'yaml'`. Con `env -u PYTHONPATH` solo cargan `asyncio` y `hypothesispytest`.
Más allá del fallo, es un riesgo de reproducibilidad: cualquier paquete que ROS incluya taparía la versión fijada en `uv.lock`.
**Aplicar:** `.claude/settings.json` fija `PYTHONPATH=""` para las sesiones de Claude. En una terminal propia con ROS cargado, anteponer `env -u PYTHONPATH` (p. ej. `env -u PYTHONPATH uv run pytest`) o usar una terminal sin ROS.

## L6. El conector oficial Spark↔Cassandra no soporta el Spark 4 del curso
El último release de `spark-cassandra-connector` es 3.5.1 (Spark 3.5); el PR para Spark 4.1 sigue abierto sin fusionar. El Spark del curso es 4.1.2 / Scala 2.13 y su red no alcanza al clúster Cassandra.
**Aplicar:** verificar compatibilidad del conector antes de elegir la versión de Spark, no después.

## L7. AGENTS.md solo no se carga en Claude Code 2.1.330; la afirmación de un resumen de la documentación era incorrecta
Un subagente resumió la documentación como «Claude Code lee `AGENTS.md` de forma nativa si no hay `CLAUDE.md`». Se probó en el equipo (`claude -p --model haiku --tools ""`, preguntando por un marcador secreto sin permitir leer archivos):
- Proyecto con `CLAUDE.md` → `@AGENTS.md` y `@MEMORY.md`: ambos visibles.
- Directorio con solo `AGENTS.md`: marcador **no** visible.
La prueba cubre el modo headless de esta versión; no descarta que otra configuración lo habilite.
**Aplicar:** no confiar en resúmenes de documentación para comportamiento de la herramienta; verificar con una prueba de marcador. Mantener `@AGENTS.md` en `CLAUDE.md`.

## L8. Integrar un historial ajeno: fusionar, no reescribir
El repo destino (4 commits de otra integrante) y el trabajo local no compartían historia. Se hizo `git merge origin/main --allow-unrelated-histories`, con un único conflicto (`README.md`, add/add) resuelto conservando la versión remota byte a byte. Así la etiqueta `starter-baseline` sigue válida y un futuro push a `main` es fast-forward, sin `--force`.
**Aplicar:** ante un repo con trabajo previo de otras personas, fusionar y editar sus archivos en commits visibles, nunca reemplazarlos.

## L9. Un código «verde» con 102 pruebas tenía un defecto alto y varios medios: la revisión independiente sí los encontró
Una revisión adversarial de solo lectura, hecha por un subagente con la orden de reproducir lo que afirmara, halló 14 hallazgos que mis pruebas no cubrían. El más grave: tras un `kill -9` con línea parcial, el siguiente `append` pegaba un registro válido a la basura y lo perdía, justo en el diario que es la referencia de la reconciliación. También: `\d` aceptaba dígitos árabe-índicos, `fromisoformat` aceptaba fechas de semana y recortaba nanosegundos, `missing_ids_net` estaba mal calculado y `load_message` dejaba escapar un `ValueError`.
Las pruebas originales «de round-trip» nunca anexaban DESPUÉS de truncar, ni usaban ids fuera de la ventana de 10 000.
**Aplicar:** para cada invariante, probar la secuencia crash → reapertura → escritura, y los bordes de las ventanas; pedir revisión independiente antes de dar por buena una pieza sobre la que se apoyará la reconciliación.

## L10. Verificar que las pruebas de regresión fallan contra el código viejo, y hacerlo sin efectos secundarios
Se extrajo `HEAD` anterior con `git archive` y se corrieron las pruebas nuevas contra él: 40 fallaron (y las 148 pasan con el código corregido), así que cada hallazgo tiene una prueba que de verdad lo detecta.
Costo inesperado: dos pruebas del CLI, contra el código viejo, aceptaron `--seconds nan` y lanzaron una sonda real contra Coinbase que escribió `data/probe/…` y `evidence/probe_….json` (corrida de 0.002 s, 0 tickers). Se verificó el contenido y se borraron solo esos dos artefactos.
**Aplicar:** al correr pruebas contra código antiguo, hacerlo en un directorio de trabajo desechable; las pruebas de CLI que podrían ejecutar la acción real deben evitar la red (p. ej. `--uri` local).

## L11. `pgrep -f` se encuentra a sí mismo: un vigilante `until ! pgrep -f "..."` nunca termina
Un vigilante en segundo plano (`until ! pgrep -f "cb probe --seconds 600"; do sleep 3; done`) corrió 1 h 41 min sin terminar, aunque la sonda real había acabado a los 10 min (la evidencia ya existía). `pgrep -f` compara contra la línea de comandos completa, y la del propio `bash -c` del vigilante contiene el patrón, así que siempre había una coincidencia: él mismo. Mis comprobaciones manuales lo ocultaban porque filtraban `bash -c` con `grep -v`.
**Aplicar:** esperar por PID (`while kill -0 $PID`), por la existencia del archivo de evidencia (`until [ -f ... ]`) o con el aviso nativo de finalización de la tarea; nunca `pgrep -f` con un patrón que aparezca en el propio comando. Y ante una espera anormalmente larga, comprobar la evidencia primero.

## L12. Un healthcheck de Cassandra con solo `statusbinary` deja que dos nodos hagan bootstrap a la vez
En el primer `docker compose up --wait`, `depends_on: service_healthy` arrancó el nodo 3 mientras el nodo 2 seguía en `UJ`, porque `statusbinary` ya decía `running`. Además, `grep -q running` coincide con `not running`. El nodo 3 falló con «A node with address … already exists, cancelling join». Tras un `nodetool assassinate`, el anillo quedó partido: dos vistas con tokens repetidos.
**Aplicar:** el healthcheck exige `statusbinary` exactamente `running` (`grep -qx`) y que el propio nodo aparezca como `UN` en `nodetool status`. Si el anillo se parte, no remendarlo: recrearlo sobre volúmenes nuevos y vacíos. Se usaron nombres nuevos (`cb-data-*`) en lugar de borrar los viejos, que requeriría autorización.

## L13. Desde WSL sí hay render real del deck: PowerPoint de Windows por COM
Se suponía que la presentación solo podía verse con un render aproximado en Pillow, porque LibreOffice no está instalado. Pero `POWERPNT.EXE` y `powershell.exe` son accesibles desde WSL, y `PowerPoint.Application` exporta cada diapositiva a PNG y a PDF. El primer render real mostró defectos que la estimación no detectaba: el título de la portada se encimaba con el subtítulo, el JSON se partía en `BTC-|USD` y los hallazgos se encimaban con la banda Q3. Además, la caché de fuentes de matplotlib no veía Liberation Sans aunque estaba instalada: las gráficas salían en DejaVu hasta registrarla con `font_manager.addfont`.
**Aplicar:** `bash presentation/render_powerpoint.sh` después de cada cambio visual (el script es local: `presentation/` no se versiona). Comprobar las herramientas del host antes de declarar que algo «no se puede verificar».

## L14. Un nodo «healthy» puede aceptar TCP y CQL sin autenticar y aun así fallar la autenticación: el problema estaba entre réplicas (2026-11-23, diagnosticado 2026-12-12)
**Síntoma (2026-11-23).** Lecturas de `cb_monitor`/`cb_analytics` agotaban el timeout de 3 s de forma intermitente contra un nodo cuyo healthcheck decía `healthy`, con TCP en 0.1 ms y los 3 nodos `UN` en `nodetool status`. Se atribuyó entonces a un «saludo CQL colgado» en ese nodo.

**Diagnóstico acotado (2026-12-12, solo lectura; `evidence/diag_20261212/`).** Esa atribución era incompleta:
- confirmado: el saludo CQL sin autenticar (`OPTIONS`) responde en 2–8 ms en los tres nodos todo el tiempo;
- confirmado: lo que falla es la autenticación, con un error del servidor (`Unable to perform authentication: Operation timed out - received only 1 responses`). Cassandra 5.0 lee `system_auth.roles` a `LOCAL_QUORUM`, y al coordinador no le llega la respuesta de la otra réplica;
- confirmado: el nodo afectado rota en ráfagas de 30 s a 1.5 min, las sesiones abiertas también fallan cuando ese nodo coordina, y las réplicas registran `READ_REQ` descartados «cross node» con latencias medias de varios segundos; hubo ráfagas al menos hasta las 02:52 y una ventana sana no demuestra recuperación. Esquema único y 3 nodos vivos todo el tiempo;
- hipótesis sin confirmar: relojes o pausas de los JVM tras el arranque simultáneo en WSL hacen que los mensajes internodo lleguen «expirados». Un desfase estático no explica la rotación.

Se rodeó en el cliente, sin tocar el clúster: round-robin sin token-aware, ejecución especulativa a 300 ms en lecturas idempotentes, presupuesto total de 2 s por observación y la última foto válida rotulada como tal (nunca como EN VIVO).
**Aplicar:** un puerto abierto, un healthcheck verde o un `OPTIONS` correcto no prueban que el nodo pueda atender una lectura autenticada: medir con una conexión autenticada real y un `SELECT` por coordinador fijo (`HostFilterPolicy`). Desde el cliente no se puede afirmar «sin quórum»: solo una lectura `LOCAL_QUORUM` que devuelve `Unavailable` lo demuestra. Y nunca `pkill -f` con un patrón que aparezca en el propio comando (L11): usar `pkill -f "[s]treamlit run"`.

## L15. En esta VM WSL2 el reloj de pared salta respecto al monotónico; y un widget de Streamlit con `key` fija su estado antes que el código que lo inicializa (2026-12-12)
**Reloj.** Las muestras de Chromium mostraban ciclos de 8.57 s en un tablero que refresca cada 5 s. La instrumentación descartó la latencia: el fragmento tardaba ≤0.25 s y el navegador recibía un ciclo cada 5.0 s monotónicos. El reloj de pared salta +3.58 s cada ~36 s respecto al monotónico, ≈ +10 % (`evidence/review_fixes_20261212/wsl_clock_out.txt`). La hora de decisión del tablero viene del reloj de pared.
**Widget.** Al mover la cabecera a `shell.page_top`, el `st.toggle(key="forced_recorded")` de la barra lateral pasó a crearse antes de que `runtime.forced_recorded()` fijara el valor inicial desde `CB_DASHBOARD_RECORDED`. El widget dejó la clave en False y el lanzador «grabado» dejó de surtir efecto. Las pruebas AppTest no lo vieron porque fijaban la clave a mano; lo vio el navegador sobre un clon limpio.
**Aplicar:** comparar intervalos con `time.monotonic()`, no con horas de pared impresas, y tratar las duraciones medidas aquí como relativas. Inicializar el estado de sesión antes de crear el widget que lo usa, y probar al menos un arranque sin fijar el estado a mano.

## L16. La prueba de una barrera, corrida sin la barrera, ejecuta la acción real; y Ctrl+C no termina un Streamlit con un hilo retenido (2026-12-12)
**Barrera.** Para probar que la barrera de R08 bloquea el puerto del clúster académico, una prueba intentaba conectarse a 127.0.0.1:19041. Corrida contra el código anterior (sin barrera, para mostrar que la prueba detecta el defecto), el driver real intentó un inicio de sesión en el clúster académico; fue rechazado (contraseña falsa) y no hubo lectura ni escritura. Es el segundo incidente de este tipo (el primero, en la ronda F01–F14, con un doble incompleto).
**Streamlit.** Con un trabajador no daemon de `ThreadPoolExecutor` retenido, SIGINT (dos veces), SIGTERM y SIGQUIT no terminan `streamlit run`: su manejador solo detiene el servidor y el intérprete espera al hilo. SIGHUP (cerrar la terminal) sí (`evidence/review_closure_20261212/streamlit_stall/`).
**Aplicar:** en la prueba de una barrera, usar como destino «prohibido» algo que nada atienda (y comprobarlo antes), nunca la infraestructura real que la barrera protege. Las instrucciones de recuperación se miden con el proceso real antes de mostrarlas.

## L17. Streamlit recarga los módulos al editarlos y se lleva los dobles del arnés: un servidor de capturas leyó el clúster real (2026-12-17)
Dos agentes trabajaban en paralelo: uno editaba `dashboard/data.py` y `runtime.py` mientras el otro tomaba capturas con dobles inyectados por `sitecustomize`. El vigilante de archivos de Streamlit recargó los módulos, los reemplazos se perdieron y el servidor de capturas (127.0.0.1:8612) leyó `collector_status` y los últimos precios del clúster del proyecto con los roles de solo lectura del tablero. No hubo escrituras ni se pulsó «Iniciar» (`evidence/recording_analytics_20261217/README.md` §5). Es el tercer incidente de este tipo (L16).
**Aplicar:** todo arnés con dobles arranca con `--server.fileWatcherType none --server.runOnSave false` y bloquea los puertos CQL dentro del propio proceso, registrando cualquier intento. No tomar capturas mientras otro proceso edita `dashboard/`.

## L18. Un bundle de datos nuevo también puede romper la suite: correrla antes de cada commit, no solo cuando cambia el código (2026-12-17)
La grabación de 2 min (`collect-20261217T192618Z`) se procesó y se hizo commit (`a1b9f3a`) sin correr las pruebas. Las pruebas recorren todos los manifiestos `ready`, y esa corrida tiene un `q3_abrupt_by_product.csv` sin filas (ningún retorno con 20 previos). Fallaron 18 pruebas hasta que se corrigió en el código (`53bb9f9`).
**Aplicar:** después de agregar o procesar una corrida, correr `uv run --group dashboard pytest` y `bash scripts/dashboard.sh revisar` antes del commit. Una corrida corta es el caso límite natural de cada métrica.
