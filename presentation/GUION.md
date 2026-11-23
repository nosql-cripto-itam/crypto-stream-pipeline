# Guion de la presentación (10–12 min)

Presentación: `presentation/coinbase_monitor.pptx` (12 diapositivas, se reconstruye con
`uv run --with python-pptx python presentation/build_deck.py`). Las notas del orador de cada
diapositiva contienen una versión de este guion con las cifras de `presentation/numbers.json`.

Regla para hablar: decir solo cifras que estén en la diapositiva o en `docs/VERIFICATION.md`. Si
una cifra aparece como «pendiente», decirlo así: «esa medición no la alcanzamos a ejecutar».

Reparto sugerido: **A** = Tamara, **B** = Fernando (ajustar si cambia).

| # | Diapositiva | Quién | Tiempo |
|---|---|---|---|
| 1 | Portada | A | 0:30 |
| 2 | Problema de negocio | A | 1:00 |
| 3 | Fuente y validación del stream | A | 1:15 |
| 4 | Arquitectura | B | 1:15 |
| 5 | Cassandra: distribución y CAP | B | 1:15 |
| 6 | Ingesta y confiabilidad | B | 1:00 |
| 7 | Seguridad | A | 0:45 |
| 8 | Spark | A | 1:00 |
| 9 | Resultados I | B | 1:00 |
| 10 | Resultados II | B | 1:00 |
| 11 | Trazabilidad | A | 0:45 |
| 12 | Conclusiones y limitaciones | A/B | 0:45 |
| | **Total** | | **≈11:30** (+ demo opcional 2 min) |

---

## 1. Portada (0:30)

«Buenas tardes. Presentamos un monitor de mercado cripto en tiempo real: tomamos el feed público
de Coinbase, lo guardamos en un clúster Cassandra de tres nodos y lo convertimos con Spark en
información útil. La idea que queremos que se lleven es que cada cifra del análisis se puede
rastrear hasta el evento crudo que la originó.»

## 2. Problema de negocio (1:00)

«El mercado cripto no cierra nunca y el precio cambia varias veces por segundo. Una mesa de riesgo
necesita contestar cuatro preguntas: qué activo es más volátil, si los activos se mueven juntos,
cuándo hay un salto anómalo y cuánto cuesta operar, es decir, el spread. Para eso hace falta
capturar el flujo sin perder eventos en silencio, una base que aguante muchas escrituras y un
procesamiento que se pueda repetir.»

## 3. Fuente y validación (1:15)

«Usamos el WebSocket público de Coinbase Exchange, canales ticker y heartbeat, sin credenciales.
Cada ticker trae 17 claves: 16 atributos más el tipo. Antes de diseñar la base medimos el stream
real durante 10 minutos el 23 de noviembre: 25,260 tickers válidos, 42.1 eventos por segundo, una
conexión, cero reconexiones y cero huecos en la secuencia de trade_id. BTC concentra alrededor del
70 % del flujo. La latencia mediana fue de unos 105 milisegundos, pero incluye el desfase
de nuestro reloj. Cumplimos holgadamente los mínimos de 10 atributos y un evento por segundo. Y una
precisión honesta: esto certifica lo que nos llegó a nosotros, no que Coinbase no pierda nada.»

## 4. Arquitectura (1:15)

«El colector en Python hace una cosa antes que nada: escribir cada frame en un diario NDJSON
durable. Solo después lo pone en una cola acotada, y un escritor asíncrono lo inserta en Cassandra
con una sentencia preparada e idempotente, a QUORUM. Si Cassandra no contesta, el evento no se
pierde: queda en el diario y `cb replay` lo reenvía; `cb reconcile` comprueba que todo lo del
diario está en la base. Después Spark, con el conector oficial de Cassandra, genera Parquet en
capas y de ahí salen los cinco análisis.»

## 5. Cassandra: distribución y CAP (1:15)

«¿Por qué Cassandra? Porque la carga es casi pura escritura de series de tiempo y queremos tolerar
la caída de un nodo. El keyspace tiene factor de replicación 3: cada fila vive en los tres nodos.
El sharding lo da la clave de partición, producto más una cubeta de 15 minutos, que se reparte en
el anillo de tokens y evita particiones gigantes. Dentro de la partición ordenamos por tiempo
descendente: el último precio es la primera fila y lo obtenemos con a lo más dos lecturas.
En CAP razonamos por operación: escribimos a QUORUM, así que ante una partición el lado minoritario
rechaza la escritura —elegimos consistencia— y la disponibilidad del colector la recupera el diario.
Como W más R es 4, mayor que 3, una lectura QUORUM ve la última escritura.»

## 6. Ingesta y confiabilidad (1:00)

«Estos son los cinco pasos y los resultados de la captura real: duración, eventos por segundo,
filas en Cassandra y faltantes tras conciliar: 12 minutos, 22.6 eventos por segundo, 16,266 filas
y cero faltantes. También detuvimos un nodo durante la escritura
para comprobar que QUORUM sigue aceptando con dos de tres: durante unos 70 segundos con
cb-cassandra-3 abajo se escribieron todos los tickers, sin pendientes. Luego detuvimos dos nodos: ahí
QUORUM es inalcanzable, las escrituras se rechazan como debe ser y el colector siguió recibiendo; lo
no escrito quedó en el diario para `cb replay`. Al volver los nodos, `cb replay` reenvió todo y `cb reconcile` dio 16,266 de 16,266, cero faltantes. La
garantía es del diario a Cassandra; lo de aguas arriba lo medimos, no lo suponemos.»

## 7. Seguridad (0:45)

«Activamos autenticación y autorización en Cassandra, creamos nuestro propio superusuario y
borramos el rol por defecto. Cada componente usa el rol mínimo: el colector solo escribe, Spark
solo lee y el rol de monitoreo solo puede leer una tabla, collector_status. Lo probamos al revés:
intentar insertar como analytics debe fallar. La limitación es que no hay TLS de cliente; por eso
los puertos solo escuchan en localhost.»

## 8. Spark (1:00)

«Spark 3.5 lee la tabla con el conector 3.5.1. Bronze es la tabla tal cual. Silver pone tipos
decimales explícitos, tiempo UTC, elimina duplicados por producto y trade_id y marca problemas de
calidad, como libro cruzado. Lo inservible va a cuarentena con su motivo, no lo corregimos
inventando valores. Gold arma barras de 10 segundos. Un detalle: volume_24h nunca se suma, porque
es una ventana móvil.»

## 9. Resultados I (1:00)

«Volatilidad realizada con retornos de 10 segundos: BTC fue el menos volátil, 2.31 puntos base por
barra, y DOGE el más, 4.88, aunque DOGE tiene solo 29 retornos contra 72 de los demás. A la derecha,
la correlación por pares, cada par con las barras en que ambos tienen retorno y sin rellenar huecos:
BTC y ETH se mueven muy juntos, 0.83; los pares con DOGE quedan entre 0.47 y 0.60. Son 12 minutos de
mercado: las cifras anualizadas son ilustrativas, no una estimación estable.»

## 10. Resultados II (1:00)

«Movimientos abruptos: cero movimientos con el umbral de tres desviaciones estándar en esta
ventana; el máximo fue 2.58 en XRP a las 18:52:40. Fue una ventana tranquila, y decirlo también es un
resultado. Spread relativo: BTC es el más barato de operar, 0.17 puntos base de media, y DOGE el más
caro, 3.87; entre los cinco activos, más spread va con más volatilidad (0.98, con solo cinco puntos).
La mediana de BTC es casi cero porque la mitad de sus cotizaciones tenía un spread de un centavo. Tendencia con medias de 6 y 18 barras: XRP pasó 42 de 56 barras en
régimen alcista, SOL 38 de 56 en bajista y BTC cruzó siete veces, sin tendencia clara.»

## 11. Trazabilidad (0:45)

«Tomamos el trade 1144508450 de BTC, elegido por el script, no a mano. Está en la línea 12354 del
diario, idéntico carácter por carácter al raw_json de Cassandra, y el heartbeat siguiente confirma
que era la última operación de BTC en ese instante. Su payload dice precio 61285.26; en Cassandra está en la cubeta de las 18:45 con raw_json intacto; en silver es un decimal
exacto, sin pasar por float; en gold es el cierre de la barra de las 18:52:40; su retorno aporta el
6.2 % de la varianza de BTC en Q1, y en esa barra la media rápida estaba debajo de la lenta: régimen
bajista. Todo está en docs/TRACE.md.»

## 12. Conclusiones y limitaciones (0:45)

«A la izquierda, los diez requisitos con el estado que podemos respaldar con evidencia. A la
derecha, lo que no resolvimos: ventana corta, el canal ticker puede agrupar operaciones, los tres
nodos están en una sola máquina y no hay TLS. Siguiente paso natural: captura más larga, nodos en
máquinas distintas y alertas en tiempo real. Gracias.»

---

## Demo en vivo (opcional, 2 min; solo si el clúster ya está arriba)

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
