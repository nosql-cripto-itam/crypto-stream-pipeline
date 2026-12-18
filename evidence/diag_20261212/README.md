# Diagnóstico acotado del saludo CQL intermitente (L14), 2026-12-12 UTC

Observaciones de **solo lectura** sobre el clúster académico (`cb-cassandra-1..3`), sin reiniciar, reparar ni borrar nada. Las horas son UTC del 2026-12-12. Los tres nodos arrancaron a la vez a las 01:47:29 tras reiniciar WSL.

| Archivo | Qué mide | Cómo |
|---|---|---|
| `auth_new_connections_0209-0215Z.ndjson` | Conexión autenticada **nueva** por nodo (`cb_monitor`) + `SELECT` real, cada ~15–20 s | `auth_loop.py` (`HostFilterPolicy` fija el coordinador) |
| `open_session_reads_0217-0222Z.ndjson` | Lecturas `LOCAL_QUORUM` repetidas sobre sesiones **ya abiertas** (m = monitor, a = analytics, ms) y una conexión nueva | `persist_loop.py` |
| `auth_new_connections_recheck_0433Z.ndjson` | La misma medición de `auth_loop.py`, dos horas después | `auth_loop.py ... 6` |
| `node_logs_grep.txt` | Líneas relevantes de `docker logs` de cada nodo desde las 01:40 (descartes, `ReadTimeoutException`, pausas locales, arranque) | `docker logs --since ... \| grep -E ...` (solo lectura, capturado a las 04:45) |
| `nodetool_0445Z.txt` | `tpstats` (filas con descartes ≠ 0) y `describecluster` | `docker exec ... nodetool` (solo lectura) |
| `dashboard_observe_latency_academic.ndjson` | 30 rondas del cliente viejo del tablero (`status` + `latest`) frente al nuevo `LiveClient.observe()` | script de comparación (no versionado) |

Los scripts leen las credenciales de `.env` con `config.load_dotenv` y nunca las imprimen.

## Hechos confirmados

1. Los tres nodos contestan el saludo CQL **sin autenticar** (`OPTIONS`) en 2–8 ms todo el tiempo. El fallo no está en TCP ni en el transporte nativo. *(Observado con un script de sondeo durante el diagnóstico; su salida cruda no se conservó.)*
2. Las conexiones **autenticadas nuevas** fallan de forma intermitente con un error del servidor: `AuthenticationFailed ... Unable to perform authentication: Operation timed out - received only 1 responses.` Los logs muestran `ReadTimeoutException "... received only 1 responses."` al ejecutar `SELECT salted_hash FROM system_auth.roles WHERE role = 'cb_monitor'` (13 líneas en `node_logs_grep.txt`; no contienen valores de contraseña). Cassandra 5.0 lee los roles con `auth_read_consistency_level` = `LOCAL_QUORUM` (valor por omisión; está comentado en el yaml), así que el coordinador necesita 2 réplicas y solo recibe la suya.
3. El coordinador afectado **rota** en ráfagas de 30 s a 1.5 min: 19042 (02:09:35–02:10:38 y 02:13:12–02:13:55), luego 19043 (02:17:56) y luego 19041 (02:18:37–02:19:47).
4. Las sesiones ya abiertas también agotan su timeout de 3 s en lecturas `LOCAL_QUORUM` cuyo coordinador es el nodo afectado, mientras los otros coordinadores responden en ~10 ms.
5. Las réplicas registran `READ_REQ messages were dropped ... cross node ... Mean cross-node dropped latency` de 7 007 a 30 130 ms (`node_logs_grep.txt`). Por minuto, las líneas de descarte aparecen a las 01:47 (arranque) y entre 02:04 y 02:24, y una vez más a las 02:52; ninguna después hasta la captura de las 04:45. `tpstats` (READ_REQ descartados, acumulado desde el arranque): n1 34, n2 8, n3 16 hacia las 02:22 *(anotado durante el diagnóstico, salida cruda no conservada)*; n1 98, n2 20, n3 80 a las 04:35–04:45 (`nodetool_0445Z.txt`). `MUTATION_REQ` y `HINT_REQ`: 0 en los tres.
6. `nodetool describecluster`: una sola versión de esquema, 3 vivos, 0 inaccesibles en cada comprobación (durante el diagnóstico y a las 04:45, `nodetool_0445Z.txt`).
7. Ventanas sanas, no recuperación demostrada: entre 02:20:30 y 02:21:53 todo respondió, y a las 04:33–04:35, 18 de 18 conexiones autenticadas nuevas entraron en 184–227 ms. Pero los contadores de descarte siguieron subiendo después de las 02:22 (hubo ráfagas al menos a las 02:24 y 02:52), y seis rondas en 90 s no son más largas que las pausas sanas ya vistas. El fallo puede volver.
8. `cb_monitor` no tiene permiso sobre `system_views.internode_*`, así que esas vistas no se consultaron con el rol del tablero.

## Hipótesis (sin confirmar)

- Los mensajes internodo se descartan como «expirados» porque las marcas de tiempo de los JVM no concuerdan (`cross node timeout`). Sería coherente con el arranque simultáneo tras reiniciar WSL y con las pausas locales de 15–19 s al arrancar que muestran los logs. Un modelo de desfase estático no explica que el nodo afectado rote, así que la causa exacta queda abierta.

## Qué no se hizo

No se reinició, reparó, reconstruyó ni borró nada. Un reinicio escalonado de los nodos antes de la demostración es una decisión del equipo; no se ejecutó.

## Mitigación en el cliente

El tablero (`dashboard/live.py`) usa round-robin sin token-aware, ejecución especulativa a 300 ms en lecturas idempotentes, un presupuesto total de 2 s por observación y la última foto válida rotulada como tal. Latencia en el periodo sano (30 rondas): cliente viejo p50 87 ms / p95 93 ms / máx 481 ms; nuevo p50 21 ms / p95 25 ms / máx 223 ms, 30/30 correctas en ambos (el nuevo incluye además una lectura por nodo).
