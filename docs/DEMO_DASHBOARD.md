# Demo del tablero: guion, respaldo y ensayo

Instrucciones del tablero, separadas de la presentación aceptada (`docs/coinbase_monitor.pptx` y `docs/GUION.md` no cambian). Detalle técnico: `docs/DASHBOARD.md`.

**Regla de la demo:** se presenta en **modo grabado**. Lo vivo es un extra que se muestra solo si la revisión previa lo confirma esa misma mañana. Todo lo grabado es evidencia del 2026-11-23 y la pantalla lo dice; nunca se presenta como actual.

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
