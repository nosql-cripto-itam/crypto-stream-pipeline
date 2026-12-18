# Demo del tablero: guion, respaldo y ensayo

Instrucciones del tablero, separadas de la presentación aceptada (`docs/coinbase_monitor.pptx` y `docs/GUION.md` no cambian). Detalle técnico: `docs/DASHBOARD.md`.

**Regla de la demo:** se abre con la **captura de 1 h del 17 dic** en modo grabado. La grabación en vivo es un extra de 2 min que solo se hace si `revisar --vivo` lo confirma esa mañana; si algo falla, se sigue con lo grabado sin perder nada. Lo grabado es evidencia con fecha y la pantalla lo dice; nunca se presenta como actual.

## Demo del 18 dic: captura de 1 h y grabación en vivo

### 1. Abrir el tablero con la captura de 1 h

```bash
bash scripts/dashboard.sh revisar                                   # «el modo grabado está listo» (2 AVISO de trazas son normales)
bash scripts/dashboard.sh grabar --corrida collect-20261217T170221Z # vivo + control de grabación, abre en la captura de 1 h
# sin clúster o sin red:
bash scripts/dashboard.sh --corrida collect-20261217T170221Z        # grabado puro, misma corrida
```

Abrir http://localhost:8501. El selector de arriba a la derecha dice «Captura de 1 h · 17 dic 2026»; desde ahí se cambia a la del 23 nov (la de las diapositivas) o a las dos de 2 min grabadas desde el tablero. Mercado, Spark y Trazabilidad siguen la corrida elegida; Resiliencia siempre muestra el experimento histórico del 23 nov.

### 2. Correlación, volatilidad, liquidez y tendencias (03 Spark, ≈90 s)

Una pregunta a la vez con la barra numerada; cada una tiene una gráfica, una conclusión que sale del CSV de Spark y la metodología en «Metodología y fuente».

- **1 · Correlación** (abre sola): «Los cinco activos se movieron juntos en esta hora: todas las correlaciones de retornos de 10 s son positivas, de 0.68 a 0.83. BTC–ETH es el par más alto (0.83, con 367 barras); XRP–DOGE, el más bajo (0.68, 193 barras, porque DOGE cotiza poco).» Opcional: «Por frecuencia»: «Las correlaciones observadas son positivas en las tres frecuencias de agregación. El par con mayor correlación cambia de BTC–ETH a 10 segundos (0.83; n=367), a BTC–SOL a 30 segundos (0.82; n=123), y nuevamente a BTC–ETH a 60 segundos (0.84; n=61). Estos resultados son descriptivos de la ventana observada; no se estimó la incertidumbre de las diferencias entre correlaciones.» O «Móvil» (la correlación de 5 min no es constante).
- **2 · Volatilidad**: «DOGE varió más entre barras (7.7 bps de σ) y BTC menos (4.5 bps). La σ móvil muestra que los primeros 10 minutos fueron los más agitados.» La anualizada es solo ilustrativa.
- **3 · Rendimiento**: «Base 100: SOL terminó en 101.2 y ETH en 100.3; la peor caída desde un pico fue de ETH, −1.03 %.»
- **4 · Liquidez**: «El spread mediano de BTC es 0.05 bps; el de DOGE, 6.3 bps.» No afirmar una relación con la volatilidad: son cinco activos.
- **6 · Tendencias** (y 5 si hay tiempo): cruces SMA 6/18 por activo; en abruptos, 11 de 1 562 retornos evaluados pasaron |z| > 3, y la página dice cuántos no se evaluaron.

Cerrar: «Todo esto lo calcula Spark desde Cassandra con la corrida elegida explícitamente; el tablero solo lee los CSV.»

### 3. Iniciar una grabación de 2 min frente al profesor (01 Mercado, ≈30 s + espera)

Solo con el tablero en modo `grabar` y la cabecera en EN VIVO o CONECTADO (si dice GRABADO, saltar al paso 5).

1. En la franja «Grabación», elegir **2 min** y pulsar **Grabar** → **Iniciar**. Arranca `cb collect` real como proceso aparte, en su propia sesión (`start_new_session`); que siga si el tablero se cae está diseñado, pero no se probó con un colector real.
2. Mientras graba (≈2 min), seguir con Spark o Trazabilidad; volver a Mercado cuando convenga.

### 4. Mostrar la ingesta viva en Cassandra (01 Mercado)

- La franja dice **GRABANDO**, con el avance m:ss / 2:00 y **recibidos · escritos · pendientes** leídos de `collector_status` (nunca inventados). La cabecera pasa a **EN VIVO** y las tarjetas de precio citan la corrida nueva.
- «Grabar» queda deshabilitado: no se pueden lanzar dos colectores.
- Al terminar: **COMPLETADA** con los totales finales (en el ensayo: 4 208 recibidos = 4 208 escritos, 0 pendientes) y el comando para procesarla: `bash scripts/process_run.sh <run_id>` (reconcile → Spark → manifiesto, ≈5 min; no se corre en clase). Aparecerá en el selector cuando su manifiesto esté listo.

### 5. Si la red o Cassandra fallan

- La cabecera nunca dice EN VIVO sin las tres señales; con fallas pasa a CONECTADO · … o GRABADO y la franja de grabación se deshabilita con su motivo.
- Abrir la barra lateral (`»`) y activar **Forzar modo grabado**, o relanzar `bash scripts/dashboard.sh --corrida collect-20261217T170221Z`. Todo el paso 2 funciona igual sin red ni Cassandra (`evidence/recording_analytics_20261217/offline_out.txt`).
- Para la ingesta: la grabación real de 2 min de ayer está en el selector («Grabación de 2 min desde el tablero») y sus capturas en `evidence/recording_analytics_20261217/live_recording/` (05: GRABANDO; 12: COMPLETADA).
- Una grabación que falle se muestra como **FALLÓ** con el motivo saneado. Una completada queda en `data/journal/<run_id>` y en Cassandra aunque se cierre el tablero.

### Lista de ensayo (adicional)

- [ ] `bash scripts/dashboard.sh revisar` y `revisar --vivo` la mañana de la demo.
- [ ] Con `grabar --corrida collect-20261217T170221Z`: el selector abre en la de 1 h y las 7 preguntas de Spark cargan sin «no disponible».
- [ ] Ensayar una grabación de 2 min completa (deja una corrida más en Cassandra con su `run_id`; Spark siempre filtra por corrida). No lanzar una si ya hay otra activa.
- [ ] Cronometrar: Mercado + grabación ≈1 min, Spark ≈1½ min, Resiliencia ≈1 min, Trazabilidad ≈45 s.

## Guion anterior (captura del 23 nov)

Sigue válido para Mercado, Resiliencia y Trazabilidad con esa corrida en el selector. La página 03 Spark cambió el 2026-12-17: en lugar de «Los dos hallazgos» y la parada opcional 4, usar el paso 2 de arriba (con la corrida del 23 nov dice sus propias cifras).

## Antes de entrar al salón (5 min)

```bash
bash scripts/dashboard.sh revisar          # debe terminar en «el modo grabado está listo» (sin FALLA)
bash scripts/dashboard.sh                  # modo grabado; abrir http://localhost:8501
```

- Navegador de Windows a pantalla completa (F11), zoom 100 %, ventana a 1920×1080 o la resolución del proyector. Cada página está pensada para leerse completa en esa pantalla sin desplazarse.
- La barra lateral queda colapsada: el chevron `»` arriba a la izquierda la abre si alguien pregunta qué es vivo y qué es histórico (leyenda de etiquetas) o si hay que forzar el modo grabado.
- Dejar abierta **01 Mercado**. La navegación de arriba sigue el orden de la demo.

Solo si se quiere mostrar algo vivo: `docker compose up -d --wait`, `bash scripts/dashboard.sh revisar --vivo` (debe decir qué modo mostraría) y, unos 20 s antes, `uv run cb collect --seconds 240` en otra terminal. Escribe con un `run_id` nuevo; Spark filtra por el de la captura, así que los resultados no cambian. **No** tirar nodos en clase: los experimentos ya están registrados.

## Narrativa (3–5 min): una pregunta por página

Cada página abre con su pregunta en grande; leerla en voz alta es la transición. Los tiempos suman ≈3½ min; las paradas opcionales llevan a ≈5.

**01 Mercado: «¿Qué datos estamos capturando?» (≈40 s).**
> «Capturamos cada ticker de cinco criptoactivos del WebSocket público de Coinbase y lo guardamos en Cassandra. Aquí está cómo se movieron durante los 12 minutos de la captura: cada línea es un activo, medida contra su propio primer precio.»

Señalar la franja de abajo: «y estas son las operaciones por barra de 10 segundos: BTC domina, DOGE casi no cotiza; por eso su línea tiene huecos». Luego el riel: «16 266 eventos válidos, sin huecos ni duplicados de trade_id». Si preguntan si es en vivo: «No; la línea HISTÓRICO lo dice: ningún precio es actual».

**02 Resiliencia: «¿Qué pasa cuando falla Cassandra?» (≈75 s).** Es lo que distingue al proyecto.
> «Tres nodos, factor de replicación 3, y escribimos con LOCAL_QUORUM: bastan dos confirmaciones de tres. Durante la captura real detuvimos un nodo 70 segundos: hubo quórum y cero pendientes. Luego detuvimos dos: ya no hay dos réplicas, las escrituras fallan, pero el colector no se detiene: todo queda en el diario. Llegamos a 960 pendientes.»

Señalar la cifra roja: «Después, `cb replay` los reenvió y `cb reconcile` contó: de 960 faltantes a cero. Diario y Cassandra tienen los mismos 16 266.» Cerrar con la línea HISTÓRICO: «los tres nodos comparten un host Docker: probamos el quórum, no la tolerancia a fallas de hardware».

**03 Spark: «¿Cómo convertimos datos crudos en información?» (≈45 s).**
> «Spark lee 16 504 filas de Cassandra, se queda con las 16 266 de esta captura, las limpia con decimales exactos (cero duplicados, cero en cuarentena) y las agrega en 366 barras de 10 segundos.»

Los dos hallazgos: «spread contra volatilidad: DOGE arriba a la derecha, BTC abajo a la izquierda. Son cinco puntos y los spreads son de pocos ticks, así que el orden también puede reflejar el tamaño del tick frente al precio: es descriptivo, no una relación» y «ninguna alerta de movimiento abrupto, pero solo 217 de 317 retornos tenían historia suficiente para evaluarse».

**04 Trazabilidad: «¿Podemos seguir un evento de punta a punta?» (≈50 s).**
> «Sí. Esta es una operación real de BTC, y la seguimos de izquierda a derecha: el precio llega como texto en el JSON de Coinbase, el colector lo escribe al diario 47.5 ms después, Cassandra lo guarda en su partición de 15 minutos, silver lo vuelve decimal exacto, gold lo usa como cierre de la barra de las 18:52:40, y termina pesando 6.19 % en la varianza de BTC.»

Señalar el sello VERIFICADO: «la traza la genera `spark_jobs/trace.py` sobre la captura; no la elegimos a mano».

**Cierre (≈10 s).**
> «Todo lo que vieron sale de archivos versionados o de consultas de solo lectura, y cada bloque dice de dónde viene.»

### Paradas opcionales (+1–1½ min)

1. **Paso a paso del experimento 2 (+40 s).** En 02, abrir «Paso a paso: los dos experimentos», elegir «Experimento 2» y avanzar con «Siguiente ▶»: el cursor de la línea de tiempo se mueve; en el paso 3 los pendientes van en 675 y en el paso 5 siguen en 960 aunque los nodos ya volvieron (lo que no se pudo escribir espera en el diario hasta `cb replay`).
2. **Una estación de la traza (+20 s).** En 04, elegir «Gold» en el selector bajo el recorrido: la barra de 10 s resaltada y el evento como su cierre.
3. **Explorador de trazas (+30 s).** «Rastrear otro evento»: el campo ya trae la primera sugerencia (el |z| más alto de Q3); «Rastrear». Las etapas sin fuente dicen por qué; el diario no se versiona, así que en otro equipo esa etapa aparece como no disponible.
4. **Las cinco consultas (+20 s).** En 03, «Explorar las cinco consultas», pestaña Q2: el par más correlacionado y cuántas observaciones tiene el más escaso.

## Respaldo: si algo falla

| Síntoma | Qué hacer | Qué decir |
|---|---|---|
| La cabecera dice `GRABADO · CONECTANDO` o `CONECTADO · …` en modo vivo | Abrir la barra lateral (chevron `»`) y activar **Forzar modo grabado** | «Seguimos con la evidencia registrada; el tablero nunca hace pasar un dato viejo por vivo.» |
| Un nodo aparece «TCP sí · CQL no desde el tablero» | Nada; es el fallo intermitente de autenticación diagnosticado (`LESSONS.md` L14). Opcional: forzar grabado | «Es lo que ve este cliente; el estado del anillo lo da `nodetool status`.» |
| Un rol dice «… sin que el driver devuelva el control: … deshabilitada» | Forzar modo grabado y seguir. Para recuperar la lectura en vivo: cerrar la terminal del tablero (Ctrl+C no basta mientras el driver retiene un hilo) y relanzar `bash scripts/dashboard.sh vivo` | «El tablero no reintenta a ciegas sobre un cierre colgado: lo dice.» |
| El tablero no arranca | `bash scripts/dashboard.sh revisar` para ver qué fuente falla; si no hay tiempo, saltar a la presentación | — |
| No hay red en el salón | Nada: el modo grabado no usa red (ni fuentes externas) | — |
| El navegador no abre `localhost:8501` desde Windows | Probar `http://127.0.0.1:8501`; si no, abrir el navegador dentro de WSL o usar el PDF | — |
| Todo lo anterior falla | `data/render/deck.pdf` y las capturas `docs/img/dashboard_v3_*.png` | «Estas capturas son del mismo tablero, en modo grabado.» |

## Lista de ensayo

- [ ] `bash scripts/dashboard.sh revisar` termina en «el modo grabado está listo» (los AVISO de diario y lago locales son normales en otro equipo; una FALLA no).
- [ ] La cabecera dice **GRABADO** y las cuatro vistas cargan sin «no disponible».
- [ ] 02 Resiliencia dice 960 → 0 en la cifra protagonista y en la línea de tiempo.
- [ ] En «Paso a paso», «Siguiente ▶» y «◀ Anterior» mueven el cursor de la línea de tiempo.
- [ ] 04 Trazabilidad: el recorrido muestra las seis estaciones (Evento → Métricas) y el sello VERIFICADO sin tocar nada.
- [ ] Cronometrar la narrativa dos veces (meta 3½ min ± 20 s; con paradas opcionales, ≤5 min).
- [ ] Probar el respaldo una vez: apagar «Forzar modo grabado» sin clúster → la cabecera sigue diciendo GRABADO con el motivo.
- [ ] Si habrá algo vivo: `revisar --vivo` el mismo día, con el colector corriendo, y confirmar que diga EN VIVO.
- [ ] Tener a mano `data/render/deck.pdf`.
