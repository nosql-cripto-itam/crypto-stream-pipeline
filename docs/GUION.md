# Guion de la presentación (≈11:00)

Presentación: [`docs/coinbase_monitor.pptx`](coinbase_monitor.pptx) (12 diapositivas, con notas
del orador). La tabla de tiempos y el texto de cada diapositiva de este archivo (entre los
marcadores `notas:inicio` y `notas:fin`) son las mismas notas del orador del .pptx, generadas
junto con él; para cambiar lo que se dice, cambiar las notas y regenerar ambos, no editar esa
sección a mano.

Regla para hablar: decir solo cifras que estén en la diapositiva o en `docs/VERIFICATION.md`. Si
una cifra aparece como «pendiente», decirlo así: «esa medición no la alcanzamos a ejecutar».

Reparto sugerido: **A** = Tamara, **B** = Fernando (ajustar si cambia).

Marcas en las notas:

- `[A]`, `[B]`: quién habla.
- `[→ B]`: frase de relevo; la dice quien termina, y la otra persona empieza sin pausa.
- `[pausa]`: un segundo de silencio después de una idea central.
- `[si preguntan: …]`: respuesta preparada. No se dice si nadie pregunta.

<!-- notas:inicio -->
<!-- Sección generada a partir de las notas del orador del .pptx; no editar a mano. -->

| # | Diapositiva | Quién | Tiempo | Estimado por notas |
|---|---|---|---|---|
| 1 | Portada | A | 0:30 | 0:31 |
| 2 | El mercado cripto no cierra y cambia cada segundo | A | 0:50 | 0:43 |
| 3 | Medimos el stream real antes de diseñar la base | A | 0:55 | 0:49 |
| 4 | Del WebSocket al análisis, con el diario como respaldo | B | 1:05 | 0:57 |
| 5 | RF=3 y QUORUM: aguanta un nodo caído (probado) | B | 1:15 | 1:12 |
| 6 | Dos nodos caídos: 960 pendientes, 0 faltantes | B | 1:20 | 1:21 |
| 7 | Cada componente solo puede hacer lo que necesita | A | 0:40 | 0:36 |
| 8 | Spark limpia y agrega sin inventar valores | A | 1:05 | 1:07 |
| 9 | BTC es el menos volátil y se mueve con ETH (0.83) | B | 0:55 | 0:44 |
| 10 | A más spread, más volatilidad (r = 0.98, n = 5) | B | 1:00 | 1:02 |
| 11 | Un trade real, del JSON crudo a la conclusión | A | 0:55 | 0:49 |
| 12 | Cada cifra es rastreable hasta su evento crudo | B | 0:30 | 0:33 |
| | **Total** | | **11:00** | |

---

## 1. Portada (A, 0:30)

«[A] Nuestro proyecto consiste en construir un sistema que monitorea el mercado de criptomonedas en tiempo real.

Para hacerlo, recibimos información directamente de Coinbase, la almacenamos en una base de datos llamada Cassandra y después utilizamos Spark para analizarla.

Pero nuestro objetivo no era solamente obtener gráficas. Queríamos que cualquier resultado pudiera comprobarse regresando hasta la operación original que recibimos de Coinbase.

De hecho, ese mensaje de Bitcoin que aparece en pantalla lo vamos a seguir hasta el final de la presentación.»

---

## 2. Problema: El mercado cripto no cierra y cambia cada segundo (A, 0:50)

«[A]
A diferencia de los mercados financieros tradicionales, el mercado de criptomonedas funciona las 24 horas del día.

Esto significa que los precios cambian constantemente y necesitamos sistemas capaces de procesar mucha información.

Nos planteamos cinco preguntas: ¿qué criptomonedas son más volátiles?, ¿cuáles se mueven juntas?, ¿cuándo ocurren movimientos anormales?, ¿cuánto cuesta operar con ellas? y ¿qué tendencias presentan sus precios?

Para contestarlas necesitamos tres cosas: recibir los datos continuamente, almacenarlos de manera confiable y analizarlos.

Y eso es justamente lo que construimos.»

---

## 3. Fuente de datos: Medimos el stream real antes de diseñar la base (A, 0:55)

«[A] 
Elegimos Coinbase Exchange, que permite recibir información del mercado mediante una conexión WebSocket.

La ventaja es que no tenemos que estar preguntando constantemente por nuevos datos: Coinbase nos envía actualizaciones conforme ocurren operaciones.

Antes de desarrollar el sistema, hicimos una prueba de diez minutos. Recibimos más de 25 mil eventos, aproximadamente 42 por segundo.

Cada evento tenía 16 atributos, y tampoco observamos saltos en los identificadores de operaciones durante esa prueba.

Por lo tanto, comprobamos que la fuente cumplía los requisitos.

Es importante aclarar que esto demuestra lo que nosotros recibimos, no que Coinbase garantice la entrega de todas las operaciones.




[→ B] Ahora, cómo guardamos ese flujo.»

---

## 4. Arquitectura: Del WebSocket al análisis, con el diario como respaldo (B, 1:05)

«[B] Este es el flujo completo; es el único diagrama de la tubería que vamos a mostrar. El colector en Python hace una cosa antes que nada: escribe cada frame en un diario NDJSON durable, que se sincroniza a disco cada segundo. Solo después lo pone en una cola acotada, y un escritor asíncrono lo inserta en Cassandra con una sentencia preparada e idempotente, a LOCAL_QUORUM. Si Cassandra no contesta, el evento no se pierde: queda en el diario, cb replay lo reenvía y cb reconcile comprueba que todo lo del diario está en la base. [pausa] Después, Spark 3.5 con el conector oficial de Cassandra genera Parquet en capas bronze, silver y gold, y de ahí salen los cinco análisis. La identidad de cada evento es el par producto y trade_id, la misma en todas las capas.»

---

## 5. Cassandra: RF=3 y QUORUM: aguanta un nodo caído (probado) (B, 1:15)

«[B] ¿Por qué Cassandra? Porque la carga es casi pura escritura de series de tiempo y queremos tolerar la caída de un nodo. El keyspace tiene factor de replicación 3: en el diagrama, la misma partición, BTC en la cubeta de las 18:45, vive en los tres nodos. El sharding lo da la clave de partición, producto más una cubeta de 15 minutos, que se reparte en el anillo de tokens y evita particiones gigantes. Dentro de la partición ordenamos por tiempo descendente: el último precio sale con a lo más 2 lecturas, p50 de 7.1 milisegundos. [pausa] Sobre CAP razonamos por operación: escribimos a QUORUM, dos de tres; con un solo centro de datos, LOCAL_QUORUM es lo mismo. Ante una partición, el lado minoritario rechaza la escritura: elegimos consistencia, y la disponibilidad del colector la recupera el diario. Como W más R es 4, mayor que 3, una lectura QUORUM ve la última escritura. [si preguntan: ¿por qué no MongoDB? El acceso es «últimos ticks de un producto», una lectura de partición ordenada.]»

---

## 6. Confiabilidad: Dos nodos caídos: 960 pendientes, 0 faltantes (B, 1:20)

«[B] Lo más importante de la ingesta es el orden: primero el diario, después la base. Y lo pusimos a prueba. Con un nodo detenido unos 70 segundos, QUORUM siguió aceptando con dos de tres: de 1,305 a 3,010 escritos, todos a QUORUM, 0 pendientes. Luego detuvimos dos nodos: ahí QUORUM es inalcanzable y las escrituras se rechazan, como debe ser; el colector siguió recibiendo y 960 escrituras quedaron pendientes en el diario. Al volver los nodos, cb replay las reenvió y cb reconcile da la cifra grande: 0 faltantes, 16,266 de 16,266 filas. [pausa] Abajo, la captura real: 12 minutos a 22.6 eventos por segundo; esa es la tasa del mercado, no nuestra capacidad. La capacidad la medimos aparte, con una prueba de carga desde un solo cliente: 1,096.6 escrituras por segundo, unas 26 veces la tasa media de la sonda; no aislamos si el cuello de botella era el cliente o el host. La garantía es del diario a Cassandra; lo de aguas arriba lo medimos con trade_id, no lo suponemos. [si preguntan: ¿el replay duplica? No: la clave incluye trade_id y el INSERT es idempotente.] [→ A] Pasemos a quién puede hacer qué.»

---

## 7. Seguridad: Cada componente solo puede hacer lo que necesita (A, 0:40)

«[A]
En seguridad aplicamos el principio de mínimo privilegio: cada componente solo puede hacer lo que necesita. Activamos usuario y contraseña en Cassandra, creamos nuestro propio administrador y eliminamos el que viene de fábrica. 
[pausa] 
Luego creamos un rol para cada componente: el colector solo puede escribir, Spark solo puede leer, y el monitoreo solo ve una tabla de estado, no los precios. 

Para probarlo intentamos acciones prohibidas, como escribir con el rol de lectura o entrar con la contraseña de fábrica, y Cassandra las bloqueó; pasaron las 5 pruebas. 
La limitación es que no ciframos las conexiones; por eso la base solo acepta conexiones desde la misma computadora.»

---

## 8. Spark: Spark limpia y agrega sin inventar valores (A, 1:05)

«[A] Una vez almacenadas las operaciones, necesitamos convertirlas en información que podamos analizar.

Para hacerlo utilizamos Spark y organizamos el procesamiento en tres etapas.

La primera se llama Bronze. Aquí leemos las operaciones originales de Cassandra, conservando la información cruda.

La segunda es Silver. Aquí verificamos que los datos tengan formatos correctos, revisamos duplicados, detectamos posibles inconsistencias y añadimos información sobre cada criptomoneda, como su nombre y categoría.

En nuestra captura analizamos 16,266 operaciones, sin registros rechazados por las reglas de calidad aplicadas.

Finalmente tenemos Gold. Aquí agrupamos las operaciones en intervalos de diez segundos para obtener precios de apertura, cierre y otras medidas que necesitamos para calcular nuestros indicadores.

El resultado fueron 366 grupos temporales, incluyendo intervalos sin operaciones que conservamos como valores faltantes.

.»

---

## 9. Resultados · riesgo: BTC es el menos volátil y se mueve con ETH (0.83) (B, 0:55)

«[B] Q1, riesgo: con retornos de 10 segundos, BTC fue el menos volátil, 2.31 puntos base por barra, y DOGE el más, 4.88, aunque DOGE tiene solo 29 retornos. Q2, diversificación: correlación por pares, cada par con las barras en que ambos tienen retorno y sin rellenar huecos. BTC y ETH se mueven muy juntos, 0.83; los pares con DOGE quedan más abajo. Si esto se sostuviera en una ventana larga, para una mesa de riesgo BTC pediría menos colchón por volatilidad que DOGE, y tener BTC y ETH juntos diversificaría poco. [pausa] Son 12 minutos de mercado: tómenlo como descriptivo, no como una estimación estable.»

---

## 10. Resultados · costo y tendencia: A más spread, más volatilidad (r = 0.98, n = 5) (B, 1:00)

«[B] Q4, costo de operar: BTC es el más barato, 0.17 puntos base de spread medio, y DOGE el más caro, 3.87. Entre los cinco activos, más spread va con más volatilidad: r de 0.98, pero con solo cinco puntos, así que es descriptivo. Q5, tendencia: la gráfica es BTC con medias móviles simples de 6 y 18 barras: cruzó 7 veces, sin tendencia clara. En otros activos sí la hubo: SMA 6/18: XRP-USD alcista 42 de 56 barras y SOL-USD bajista 38 de 56; BTC-USD cruzó 7 veces (3 al alza, 4 a la baja), sin tendencia. [pausa] Y Q3, abajo: 0 movimientos abruptos con el umbral de tres desviaciones; el máximo fue 2.58. Fue una ventana tranquila, y decirlo también es un resultado. [si preguntan: ¿y la EMA? El trabajo también calcula cruces EMA; la gráfica muestra solo SMA.] [→ A] Ahora, una de estas cifras, hacia atrás.»

---

## 11. Trazabilidad: Un trade real, del JSON crudo a la conclusión (A, 0:55)

«[A] 
Esta es la propiedad que más nos importa para poder seguir cualquier dato desde que llega hasta la conclusión. 
Arriba aparece el mensaje original que recibimos de Coinbase. Corresponde a una operación de Bitcoin con un precio de 61,285.26 dólares.

Primero quedó registrado en nuestro diario de respaldo. Después se almacenó en Cassandra, conservando el mensaje original exactamente igual.

En Spark, ese precio se transformó a un valor decimal preciso y se integró a una barra de diez segundos. 

Ese cierre marcó una caída que por sí sola explica el 6 % de la volatilidad de Bitcoin en Q1, y en ese momento la media rápida estaba por debajo de la lenta: régimen bajista en Q5. [pausa] 
Así se ve, en un solo evento, cómo un dato crudo se convierte en información.»

---

## 12. Cierre: Cada cifra es rastreable hasta su evento crudo (B, 0:30)

«[B] Para cerrar: cada cifra que mostramos es rastreable hasta su evento crudo, y la tolerancia a fallas la probamos deteniendo nodos. A la izquierda, los 10 requisitos, cada uno con la diapositiva que lo respalda y su evidencia en docs/VERIFICATION.md. A la derecha, lo que no resolvimos: ventana corta, el canal ticker puede agrupar operaciones, tres nodos en una sola máquina y sin TLS. Siguiente paso: captura más larga, nodos en máquinas distintas y alertas en tiempo real. Gracias.»

<!-- notas:fin -->

---

## Ensayo y demo

- **Dos ensayos cronometrados** con ambos, en el equipo donde se va a presentar y con la vista de
  moderador (para leer las notas). Meta: 11:00 ± 1 min. Si el primero se pasa de 12:00, recortar
  las frases de las notas que no estén en la diapositiva, no las cifras.
- **Congelar el deck** antes del segundo ensayo: ya no se cambia nada visual después.
- **Respaldo:** llevar también el PDF exportado desde PowerPoint (por si el equipo del aula no tiene
  PowerPoint o cambia las fuentes) y una copia en USB o en la nube.
- **Demo (propuesta; confirmar entre ambos):** no está en los 11:00. Va solo si el clúster está
  arriba y sobra tiempo, justo después de la diapositiva 6, y reemplaza la lectura de la tabla de
  pruebas (≈1 min). Si no, queda como respuesta a una pregunta.

### Demo en vivo (opcional, 2 min; solo si el clúster ya está arriba)

Preparar antes: clúster levantado (`docker compose up -d --wait`), `.env` con contraseñas, una
terminal con letra grande. **No** correr `docker compose down -v`.

```bash
# 1. Tres nodos Up/Normal
docker exec cb-cassandra-1 nodetool status

# 2. Último precio (≤2 lecturas puntuales a LOCAL_QUORUM)
uv run cb latest --products BTC-USD ETH-USD

# 3. Detener un nodo y repetir: QUORUM (2 de 3) sigue respondiendo
docker stop cb-cassandra-3
docker exec cb-cassandra-1 nodetool status     # cb-cassandra-3 aparece DN
uv run cb latest --products BTC-USD

# 4. Restaurar
docker start cb-cassandra-3
```

Qué decir: «con un nodo abajo seguimos leyendo y escribiendo porque QUORUM necesita dos de tres;
si bajáramos dos, la escritura fallaría y el colector seguiría guardando en el diario para
reenviar después».

Plan B si algo falla en vivo: mostrar la salida guardada en `evidence/` y la diapositiva 6.

## Preguntas probables

- **¿Por qué no MongoDB?** No necesitamos consultas *ad hoc* sobre documentos; el acceso es
  «últimos ticks de un producto», que Cassandra resuelve con una lectura de partición ordenada.
- **¿Por qué cubetas de 15 minutos?** Acotan el tamaño de partición: con la tasa de BTC de la
  sonda serían del orden de 26,600 filas por cubeta (estimación).
- **¿Pueden duplicar datos con el replay?** No: la clave incluye trade_id y el INSERT es
  idempotente; reenviar sobrescribe la misma fila con los mismos valores.
- **¿Es «exactamente una vez»?** No lo afirmamos. Garantizamos que lo que está en el diario llega a
  Cassandra tras replay, y medimos los huecos aguas arriba con trade_id.
- **¿RF=3 con tres nodos en una sola máquina es tolerancia a fallas real?** Tolera la caída de un
  proceso Cassandra, que es lo que probamos; no tolera la caída del host. Por eso lo listamos como
  limitación.
- **¿Por qué 12 minutos y barras de 10 s?** La captura larga se canceló por el plazo; con 12 minutos,
  barras de 10 s dan 72 retornos por activo (29 en DOGE). Las cifras son descriptivas.
- **¿Q5 usa EMA?** El trabajo calcula cruces SMA y EMA (`results/q5_crossovers.csv`); la gráfica
  muestra solo SMA 6/18 para no saturarla.
