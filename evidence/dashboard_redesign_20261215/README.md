# Rediseño de presentación del tablero (2026-12-15 UTC)

Rama `feat/dashboard-presentation-design`, desde `06cdc17`. Cambia diseño, jerarquía y redacción del tablero (`dashboard/`, `.streamlit/config.toml`); no toca el colector, Cassandra, Spark, `results/`, la evidencia previa, `docs/GUION.md` ni el .pptx.

## Archivos

| Archivo | Qué es |
|---|---|
| `before/` | Las 4 páginas de `06cdc17` a 1920×1080 (y desplazadas, `_s1`/`_s2`) |
| `iter1/` | Primera pantalla de cada página tras construir las vistas |
| `iter2/`, `iter2/expandido/` | Tras la inspección de la iteración 1; `expandido` abre los expansores |
| `after/`, `after/expandido/` | Estado final, tras la revisión adversaria (= `docs/img/dashboard_v3_*.png`) |
| `comparacion_*.png` | Antes y después lado a lado, por página (`compare.py`) |
| `shots.py` | Arnés de capturas: levanta su propio Streamlit en modo grabado forzado, bloquea todo lo que no sea loopback, espera a que Plotly dibuje y mide el borde del bloque principal (`.cc-fold`) antes de abrir expansores |
| `offline_browse.py`, `coldstart.py`, `audit_hook_sitecustomize.py` | Copias de `evidence/dashboard_clean_checkout_20261212/` (cambios anotados en cada docstring: Chromium en caché; «lista» exige trazas dibujadas) |
| `offline_out.txt`, `coldstart_out.txt` | Salidas de la corrida sin red en un clon limpio de `65aa377` |
| `live_shots.py`, `live_doubles/`, `after/modos/` | Capturas de Mercado y Resiliencia en EN VIVO, CONECTADO y GRABADO sin forzar, con dobles del cliente vivo |

Comandos: `uv run --with playwright python evidence/dashboard_redesign_20261215/shots.py <dir> [páginas] --port N [--expand]`; `compare.py <este directorio>`.

## Medidas (primera pantalla, modo grabado forzado, 1920×1080)

| Página | Alto total antes → después | Borde del bloque principal |
|---|---|---|
| 01 Mercado | 1423 → 1080 px | 972 px |
| 02 Resiliencia | 2758 → 1263 px | 987 px |
| 03 Spark | 1080 → 1127 px | 1025 px |
| 04 Trazabilidad | 1233 → 1238 px | 722 px |

En las 4: 0 «no disponible», sin trazas, píldora GRABADO, 0 peticiones fuera de loopback, Source Serif / Sans / Code Pro cargadas. «1144508450» y VERIFICADO en `/traza` sin interacción.

## Iteración 1: lo que se vio en las capturas (`iter1/`)

- **Mercado:** la pregunta llevaba encima «01 · Mercado», que repite la navegación. La respuesta repetía 16 266 y 12 min 12 s, que ya están en el riel. La respuesta se partía en 2–3 líneas por un ancho de 78ch. La gráfica y el riel funcionan.
- **Resiliencia:** cabe en 1080. El pie del primer escenario decía «a partir del paso anterior» en el primer paso.
- **Spark:** las capas y los dos hallazgos caben (1050 px, justo). La respuesta era el aviso del alcance, no una respuesta.
- **Trazabilidad:** el riel es lo más fuerte de la página. La estación activa se distingue poco a distancia (solo un círculo lleno). La tabla de campos tenía bordes verticales de Streamlit.
- **Arnés:** la captura de Mercado salió vacía una vez, porque la espera fija se adelantó a Plotly. Ahora se espera a que haya trazas dibujadas.

## Iteración 2: cambios

- Número de página fuera de la pregunta (queda en la navegación y como aria-label). Respuesta de Mercado sin las cifras del riel (`claims.market_answer`). Ancho de la respuesta a 112ch.
- Riel de Trazabilidad: la estación elegida lleva halo y título en tinta; las demás, en tinta secundaria.
- Botón primario legible (texto oscuro sobre tinta clara). Tablas sin bordes verticales.
- Frases nuevas con cifras movidas a `claims.py` con prueba: `capture_integrity`, `scenario_count`, `trace_answer`, `layer_cards` (falla si la resta de corridas no cuadra).

## Revisión adversaria (3 revisores + 3 verificadores, solo lectura)

17 confirmadas: 15 corregidas, 1 en parte (V13, separadores de miles) y 1 sin aplicar (V08, abajo). Las corregidas:

- Las familias tipográficas del SVG iban sin comillas: «Source Serif 4» invalidaba el atributo y los diagramas caían a la fuente por omisión del navegador.
- ETH (`#d95926`) casi no se distinguía del acento de falla (ΔE76 11.3). Pasó a violeta `#9e5cad`. Con `validate_palette.js --mode dark --surface #0B0C0F`, pasa en pares adyacentes: el peor CVD sigue siendo XRP/SOL, 8.4, como antes. Con `--pairs all` fallan la paleta anterior y la nueva, por el mismo par previo DOGE/SOL (CVD deutan 1.6). El peor par en visión normal mejora de 10.6 (XRP/ETH) a 12.0 (DOGE/ETH). La identidad no depende solo del color: etiqueta directa al final de cada línea y nombre en el riel.
- «A más volatilidad, más spread»: con spreads medianos de 1–2 ticks en 4 de 5 activos, el orden también refleja el tamaño del tick. Título neutro y la salvedad en el subtítulo.
- El subtítulo de Q3 decía «cada retorno» (solo 217 de 317 se evaluaron). La estación Gold decía «cierre 18:52:40»; esa hora es el inicio de la barra.
- La respuesta de Spark era un aviso: ahora nombra las tres capas con sus cifras, y el límite de la ventana va al pie del diagrama.
- La línea de pendientes cruzaba el hueco «sin registro» y pintaba los tramos en 0 con el color de falla. Ahora hay una línea por experimento, gris donde vale 0.
- Aislamiento: la respuesta caída ya no deja la caja «no disponible» sobre la pregunta. Sin reconciliación, la línea de tiempo y el flujo siguen y lo dicen. «Explorar un activo» tiene su propio guard. El separador «Captura histórica» depende de `forced`.
- El cambio en la ventana aparecía en pb (gráfica) y en % (riel): ahora solo en la gráfica, en bps como el resto del tablero («puntos básicos (bps)» en el eje). Precios sin ceros de relleno ($73.20); los separadores de miles siguen distintos en precios (coma) y conteos (espacio). JSON partido entre campos. Encabezado opaco.

Refutadas o no aplicadas, con motivo:

- «960 se acumuló después del arranque»: refutada. Los 942 sin escribir ya estaban en pendientes o cola durante la falla.
- «Cada ticker…» sin alcance: refutada para la captura (0 huecos, 0 duplicados, recibidos = válidos).
- 960 repetido en Resiliencia, filas de botones bajo el riel, cabecera alta, DOGE fragmentado, línea técnica bajo las capas, segundo expansor cortado: decisiones de diseño o requisitos de pruebas, no defectos. DOGE no se imputa: sus huecos son datos.
- «70 s con 1 caído · 0 pendientes» en tinta de falla: la cadena la fija una prueba existente. No se cambió.

## Sin red y arranque en frío (clon limpio de `65aa377`)

- `offline_out.txt`: las 4 vistas en grabado, 0 peticiones fuera de 127.0.0.1, 0 aperturas bajo el directorio original (4 536 eventos), un solo `bind 127.0.0.1` y ningún `connect`.
- `coldstart_out.txt`: con el criterio anterior, corridas intercaladas en la misma sesión: `06cdc17` 3.86–5.03 s (sin contar 7.9 s, la primera tras `uv sync`) y el rediseño 3.92–5.42 s. Las medianas son parecidas (≈4.8 y ≈4.9 s). El equipo estuvo más lento que el 2026-12-12 (3.85–4.03 s entonces), así que el rediseño no muestra un costo medible, pero ninguna de las dos versiones cumple siempre ≤5 s hoy. Con el criterio nuevo (trazas dibujadas): 4.25–5.19 s.
- Pruebas en el clon: 488 passed, 2 skipped (sin `pyspark`; sin `data/journal`), 7 deselected.
- El commit siguiente (`preflight` llama a las frases nuevas; documentación) no cambia lo que dibuja el navegador.

## Modos EN VIVO, CONECTADO y GRABADO sin forzar (con dobles, `after/modos/`)

`live_shots.py` arranca Streamlit sin `CB_DASHBOARD_RECORDED` y con `live_doubles/sitecustomize.py`. Ese archivo reemplaza `runtime.live_snapshot` y `runtime.recent_ticks` por fotos inventadas con la forma de las pruebas, y hace fallar `runtime.live_client`: no se toca Cassandra. Las capturas prueban el diseño, no datos (`collect-DOBLE`).

- Las 6 capturas (Mercado y Resiliencia × 3 modos): sin trazas. Píldora EN VIVO / CONECTADO · SIN TICKS RECIENTES / GRABADO según el caso. En CONECTADO, las tarjetas dicen ALMACENADO; en GRABADO sin forzar, la franja dice «sin respuesta TCP» y «quórum sin verificar». 0 peticiones fuera de loopback. Los «no disponible» contados en GRABADO son el motivo del modo («Cassandra no disponible: …»), no paneles caídos.
- Defectos que solo aparecían en estos modos, corregidos: los rótulos de los nodos del anillo vivo se encimaban en la fila («lectura CQL confirmada» ×3), y la píldora «ALMACENADO hace 2 min» se salía de su tarjeta.
- En EN VIVO y CONECTADO, la franja «Ahora» va primero y lo histórico queda debajo de 1080 px (alto total 1975 px en Mercado EN VIVO). Es la decisión del plan: lo actual primero.

## Alcance

- Los modos no forzados se capturaron solo con dobles, nunca contra el clúster académico.
- Las horas son del equipo del autor (WSL2, reloj monotónico ~10 % corto, L15).
