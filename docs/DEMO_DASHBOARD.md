# Demo del tablero: guion, respaldo y ensayo

Instrucciones del tablero, separadas de la presentación aceptada (`docs/coinbase_monitor.pptx` y `docs/GUION.md` no cambian). Detalle técnico: `docs/DASHBOARD.md`.

**Regla de la demo:** se presenta en **modo grabado**. Lo vivo es un extra que se muestra solo si la revisión previa lo confirma esa misma mañana. Todo lo grabado es evidencia del 2026-11-23 y la pantalla lo dice; nunca se presenta como actual.

## Antes de entrar al salón (5 min)

```bash
bash scripts/dashboard.sh revisar          # debe terminar en «el modo grabado está listo» (sin FALLA)
bash scripts/dashboard.sh                  # modo grabado; abrir http://localhost:8501
```

- Navegador de Windows a pantalla completa (F11), zoom 100 %, ventana a 1920×1080 o la resolución del proyector.
- Barra lateral visible: la leyenda de etiquetas ayuda a quien pregunte qué es vivo y qué es histórico.
- Dejar abierta la vista **Cassandra ante fallas** en el paso 1 del experimento 1.

Solo si se quiere mostrar algo vivo: `docker compose up -d --wait`, `bash scripts/dashboard.sh revisar --vivo` (debe decir qué modo mostraría) y, unos 20 s antes, `uv run cb collect --seconds 240` en otra terminal. Escribe con un `run_id` nuevo; Spark filtra por el de la captura, así que los resultados no cambian. **No** tirar nodos en clase: los experimentos ya están registrados.

## Guion corto (2–3 min)

**1 · Cassandra ante fallas (≈75 s).** Empezar aquí: es lo que distingue al proyecto.
> «Los datos viven en tres nodos Cassandra con factor de replicación 3, y escribimos con LOCAL_QUORUM: bastan dos confirmaciones de tres.»

Señalar la frase de arriba y la línea de tiempo, de izquierda a derecha:
> «Durante la captura real apagamos un nodo: 70 segundos con uno caído, cero pendientes. Luego apagamos dos: ya no hay dos réplicas, las escrituras se rechazan, pero el colector no se detiene: todo va al diario. Llegamos a 960 pendientes. Después, `cb replay` los reenvió y `cb reconcile` contó: de 960 faltantes a cero.»

Si preguntan si está pasando ahora: «No; es el registro del 23 de noviembre, y la pantalla lo rotula HISTÓRICO.»

**2 · Traza de un evento (≈45 s).**
> «Cada cifra se puede seguir hasta su evento crudo. Esta es una operación real de BTC.»

Recorrer las etapas 1 → 5: el JSON de Coinbase, el diario 47.5 ms después, la misma fila en Cassandra, silver con decimales exactos y la barra de 10 s donde esa operación es el cierre.

**3 · Analítica Spark (≈30 s).** Pestaña **Capas**:
> «Spark leyó 16 504 filas de Cassandra; 16 266 son de la captura, sin duplicados, y salen 366 barras de 10 segundos.»

Pestaña **Q2**: leer el recuadro dorado (el par más correlacionado y cuántas observaciones tiene el más escaso).

**Cierre (≈10 s).**
> «Lo que vieron sale de archivos versionados o de consultas de solo lectura, y cada panel dice de dónde viene.»

## Guion extendido (≈5 min)

Igual que el corto, con estas paradas extra:

1. **Mercado (+45 s), al inicio.** Las tarjetas dicen HISTÓRICO y la ventana real de cada activo. Elegir ETH, pasar el cursor por la gráfica: cierre por barra, banda de máximo y mínimo muestreados, spread abajo. Si hay un colector corriendo, la vista abre con el estado vivo: el colector con **ESTADO RECIENTE** y los precios con su edad y su corrida (solo los de esa corrida dicen EN VIVO).
2. **Paso a paso del experimento 2 (+45 s).** Elegir «Experimento 2» y avanzar con «Siguiente ▶» hasta el paso 3 («tras ~30 s»); la línea dorada se para en el punto 675. Bajar un poco: el anillo con dos nodos caídos y el contador con 675 pendientes. Luego el paso 5 («nodos 2 y 3 sanos»): 960 pendientes aunque los nodos ya volvieron: lo que no se pudo escribir queda pendiente en el diario hasta `cb replay`. Bajar a **Reconciliación**: faltantes por producto antes y después.
3. **Q3 (+20 s).** «De los 317 retornos de 10 s, 217 tenían al menos 20 previos para compararse; ninguno de esos 217 superó |z| > 3. Es un resultado negativo acotado a esa muestra, no una alerta inventada; de los otros 100 no se concluye nada.» (Las cifras están en la nota de la pestaña Q3.)
4. **Explorador de trazas (+30 s).** «Rastrear otro evento»: el campo ya trae la primera sugerencia (el |z| más alto de Q3); «Rastrear». Las etapas sin fuente dicen por qué; el diario no se versiona, así que en otro equipo esa etapa aparece como no disponible.

## Respaldo: si algo falla

| Síntoma | Qué hacer | Qué decir |
|---|---|---|
| La cabecera dice `GRABADO · CONECTANDO` o `CONECTADO · …` en modo vivo | Activar **Forzar modo grabado** en la barra lateral | «Seguimos con la evidencia registrada; el tablero nunca hace pasar un dato viejo por vivo.» |
| Un nodo aparece «TCP sí · CQL no desde el tablero» | Nada; es el fallo intermitente de autenticación diagnosticado (`LESSONS.md` L14). Opcional: forzar grabado | «Es lo que ve este cliente; el estado del anillo lo da `nodetool status`.» |
| Un rol dice «… sin que el driver devuelva el control: … deshabilitada» | Forzar modo grabado y seguir. Para recuperar la lectura en vivo: cerrar la terminal del tablero (Ctrl+C no basta mientras el driver retiene un hilo) y relanzar `bash scripts/dashboard.sh vivo` | «El tablero no reintenta a ciegas sobre un cierre colgado: lo dice.» |
| El tablero no arranca | `bash scripts/dashboard.sh revisar` para ver qué fuente falla; si no hay tiempo, saltar a la presentación | — |
| No hay red en el salón | Nada: el modo grabado no usa red (ni fuentes externas) | — |
| El navegador no abre `localhost:8501` desde Windows | Probar `http://127.0.0.1:8501`; si no, abrir el navegador dentro de WSL o usar el PDF | — |
| Todo lo anterior falla | `data/render/deck.pdf` y las capturas `docs/img/dashboard_v2_*.png` | «Estas capturas son del mismo tablero, en modo grabado.» |

## Lista de ensayo

- [ ] `bash scripts/dashboard.sh revisar` termina en «el modo grabado está listo» (los AVISO de diario y lago locales son normales en otro equipo; una FALLA no).
- [ ] La cabecera dice **GRABADO** y las cuatro vistas cargan sin «no disponible».
- [ ] La frase de la vista de fallas dice 960 tickers y 0 faltantes; la línea de tiempo muestra «960 → 0».
- [ ] Botones «Siguiente ▶» y «◀ Anterior» mueven la línea dorada.
- [ ] Traza: etapas 1 → 7 y el sello VERIFICADO.
- [ ] Cronometrar el guion corto dos veces (meta 2½ min ± 20 s) dentro de la presentación de 11 min.
- [ ] Probar el respaldo una vez: apagar «Forzar modo grabado» sin clúster → la cabecera sigue diciendo GRABADO con el motivo.
- [ ] Si habrá algo vivo: `revisar --vivo` el mismo día, con el colector corriendo, y confirmar que diga EN VIVO.
- [ ] Tener a mano `data/render/deck.pdf`.
