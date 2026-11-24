# Guion de presentación: Monitor de mercado cripto en tiempo real

**Duración objetivo:** aproximadamente 10–11 minutos.

## Diapositiva 1. Introducción
**Tamara · 30 segundos**

Buenas tardes. Nuestro proyecto consiste en construir un sistema que monitorea el mercado de criptomonedas en tiempo real.

Para hacerlo, recibimos información directamente de Coinbase, la almacenamos en una base de datos llamada Cassandra y después utilizamos Spark para analizarla.

Pero nuestro objetivo no era solamente obtener gráficas. Queríamos que cualquier resultado pudiera comprobarse regresando hasta la operación original que recibimos de Coinbase.

De hecho, ese mensaje de Bitcoin que aparece en pantalla lo vamos a seguir hasta el final de la presentación.

## Diapositiva 2. Problema de negocio
**Tamara · 50 segundos**

A diferencia de los mercados financieros tradicionales, el mercado de criptomonedas funciona las 24 horas del día.

Esto significa que los precios cambian constantemente y necesitamos sistemas capaces de procesar mucha información.

Nos planteamos cinco preguntas: ¿qué criptomonedas son más volátiles?, ¿cuáles se mueven juntas?, ¿cuándo ocurren movimientos anormales?, ¿cuánto cuesta operar con ellas? y ¿qué tendencias presentan sus precios?

Para contestarlas necesitamos tres cosas: recibir los datos continuamente, almacenarlos de manera confiable y analizarlos.

Y eso es justamente lo que construimos.

## Diapositiva 3. Fuente de datos
**Tamara · 55 segundos**

Elegimos Coinbase Exchange, que permite recibir información del mercado mediante una conexión WebSocket.

La ventaja es que no tenemos que estar preguntando constantemente por nuevos datos: Coinbase nos envía actualizaciones conforme ocurren operaciones.

Antes de desarrollar el sistema, hicimos una prueba de diez minutos. Recibimos más de 25 mil eventos, aproximadamente 42 por segundo.

Cada evento tenía 16 atributos, cuando el profesor pedía al menos diez, y tampoco observamos saltos en los identificadores de operaciones durante esa prueba.

Por lo tanto, comprobamos que la fuente cumplía los requisitos.

Es importante aclarar que esto demuestra lo que nosotros recibimos, no que Coinbase garantice la entrega de todas las operaciones.

Ahora veamos qué hicimos con esos datos.

## Diapositiva 4. Arquitectura
**Fernando · 1 minuto**

Este diagrama resume todo nuestro sistema.

Primero, Coinbase nos envía información sobre las operaciones de criptomonedas. Un programa que desarrollamos en Python recibe estos mensajes.

Aquí tomamos una decisión importante: **antes de intentar guardarlos en la base de datos, los escribimos en un diario de respaldo**.

¿Para qué? Porque si Cassandra deja de funcionar, todavía tenemos los mensajes recibidos y podemos volver a enviarlos cuando se recupere.

Después, los eventos se insertan en Cassandra, que tiene tres nodos. Utilizamos una escritura llamada LOCAL_QUORUM, que necesita la confirmación de dos de esos tres nodos.

Finalmente, Spark lee los datos de Cassandra, los limpia, los organiza en periodos de diez segundos y calcula nuestros cinco análisis.

En pocas palabras: Coinbase genera los datos, Python los recibe, Cassandra los almacena y Spark los convierte en información útil.

## Diapositiva 5. Cassandra y consistencia
**Fernando · 1 minuto y 15 segundos**

Elegimos Cassandra porque nuestro sistema recibe una gran cantidad de operaciones y necesita guardarlas rápidamente.

Creamos un clúster con tres nodos y un factor de replicación de tres. Esto significa que cada operación se guarda en los tres nodos.

Sin embargo, para confirmar una escritura no necesitamos que respondan los tres, sino solamente dos. A eso le llamamos quórum.

**¿Por qué es importante?** Porque si uno de los nodos falla, los otros dos pueden seguir funcionando. Más adelante vamos a mostrar cómo lo probamos.

También organizamos la información por criptomoneda y en bloques de quince minutos. Esto nos permite localizar rápidamente las operaciones recientes, sin buscar en toda la base de datos. La consulta del último precio tardó aproximadamente 7 milisegundos en la mediana.

Y aquí entra el teorema CAP: si existe una falla de comunicación y no podemos alcanzar el quórum, Cassandra prefiere rechazar una escritura antes que confirmarla sin suficientes réplicas.

Mientras tanto, nuestro diario permite seguir recibiendo información y recuperarla posteriormente.

## Diapositiva 6. Pruebas de confiabilidad
**Fernando · 1 minuto y 20 segundos**

Esta es probablemente la prueba más importante de nuestro proyecto, porque quisimos comprobar que el sistema resistiera fallas, no solamente asumirlo.

Primero apagamos uno de los tres nodos de Cassandra durante aproximadamente 70 segundos.

¿Qué ocurrió? Nada grave: los otros dos siguieron aceptando operaciones, porque todavía teníamos el quórum necesario.

Después hicimos una prueba más exigente: apagamos dos nodos.

Ahora Cassandra ya no podía confirmar escrituras. Durante ese periodo, **960 operaciones quedaron pendientes**, pero nuestro colector siguió guardándolas en el diario de respaldo.

Cuando restauramos los nodos, ejecutamos un proceso llamado *replay*, que vuelve a enviar las operaciones.

El resultado fue que recuperamos las 960 pendientes y terminamos con **16,266 operaciones en Cassandra de las 16,266 recibidas y válidas en el diario**. No quedó ninguna faltante en la reconciliación.

Por último, medimos la capacidad de escritura: alcanzamos aproximadamente 1,097 operaciones por segundo en una prueba de carga separada, muy por encima de la tasa de 42 eventos por segundo observada en nuestra primera sonda.

Esto demuestra recuperación ante las fallas que probamos, aunque no garantiza ausencia absoluta de pérdidas en cualquier situación.

## Diapositiva 7. Seguridad
**Tamara · 40 segundos**

No queríamos que todos los componentes tuvieran acceso completo a la base de datos.

Por eso configuramos diferentes usuarios y permisos.

El colector puede escribir información, pero no consultar los datos históricos. Spark puede leer la información para analizarla, pero no modificarla. Y el usuario de monitoreo solamente puede consultar el estado del colector.

También eliminamos el usuario predeterminado de Cassandra y verificamos que los accesos no autorizados fueran rechazados.

Las cinco pruebas de integración pasaron correctamente.

Una limitación es que todavía no implementamos cifrado TLS para las conexiones de clientes, por lo que restringimos los puertos al equipo local.

## Diapositiva 8. Procesamiento con Spark
**Tamara · 1 minuto**

Una vez almacenadas las operaciones, necesitamos convertirlas en información que podamos analizar.

Para hacerlo utilizamos Spark y organizamos el procesamiento en tres etapas.

La primera se llama *Bronze*. Aquí leemos las operaciones originales de Cassandra, conservando la información cruda.

La segunda es *Silver*. Aquí verificamos que los datos tengan formatos correctos, revisamos duplicados, detectamos posibles inconsistencias y añadimos información sobre cada criptomoneda, como su nombre y categoría.

En nuestra captura analizamos 16,266 operaciones, sin registros rechazados por las reglas de calidad aplicadas.

Finalmente tenemos *Gold*. Aquí agrupamos las operaciones en intervalos de diez segundos para obtener precios de apertura, cierre y otras medidas que necesitamos para calcular nuestros indicadores.

El resultado fueron 366 barras temporales, incluyendo intervalos sin operaciones que conservamos como valores faltantes.

Con esa información pudimos realizar los análisis que siguen.

## Diapositiva 9. Volatilidad y correlación
**Fernando · 55 segundos**

El primer análisis responde qué criptomoneda tuvo mayor volatilidad, es decir, cuáles precios variaron más durante nuestra muestra.

Calculamos los cambios de precio en intervalos de diez segundos.

Encontramos que Bitcoin fue el menos volátil, con 2.31 puntos base, mientras que Dogecoin fue el más volátil, con 4.88. Sin embargo, Dogecoin tuvo menos observaciones, así que debemos interpretar ese resultado con cuidado.

El segundo análisis pregunta qué tanto se mueven juntas las criptomonedas.

Aquí encontramos una correlación de **0.83 entre Bitcoin y Ethereum**, bastante alta dentro de nuestra muestra.

Esto significa que sus movimientos de precio tendieron a coincidir, por lo que combinarlas no necesariamente produciría mucha diversificación si este comportamiento se mantuviera.

Pero recordemos que estamos analizando solo doce minutos: son observaciones descriptivas, no conclusiones permanentes sobre el mercado.

## Diapositiva 10. Spread, tendencia y movimientos abruptos
**Fernando · 1 minuto**

Nuestro siguiente análisis fue el *spread*, que es la diferencia entre el mejor precio al que alguien quiere comprar y el mejor precio al que alguien quiere vender.

Mientras mayor sea esa diferencia, generalmente más costoso puede resultar ejecutar una operación.

Encontramos que Bitcoin tenía el spread relativo más bajo, de 0.17 puntos base en promedio, y Dogecoin el más alto, de 3.87.

Además, observamos que los activos con mayor spread también mostraron mayor volatilidad. La correlación fue de 0.98, aunque solamente estamos comparando cinco activos.

Después analizamos tendencias mediante dos medias móviles: una de seis periodos y otra de dieciocho. En Bitcoin se cruzaron siete veces, lo que no nos permitió identificar una tendencia sostenida durante la muestra.

Finalmente buscamos movimientos extraordinarios mediante un indicador estadístico llamado z-score. Ninguno superó nuestro umbral de tres desviaciones estándar.

Es decir, no detectamos movimientos anómalos según ese criterio en los doce minutos analizados.

## Diapositiva 11. Trazabilidad
**Tamara · 55 segundos**

Para terminar la parte técnica, queremos mostrar cómo seguimos una operación real desde que llegó al sistema.

Arriba aparece el mensaje original que recibimos de Coinbase. Corresponde a una operación de Bitcoin con un precio de 61,285.26 dólares.

Primero quedó registrado en nuestro diario de respaldo. Después se almacenó en Cassandra, conservando el mensaje original exactamente igual.

En Spark, ese precio se transformó a un valor decimal preciso y se integró a una barra de diez segundos.

Esa barra participó en nuestro cálculo de volatilidad y también en el análisis de tendencias, donde la media rápida estaba por debajo de la lenta.

Así demostramos que nuestros resultados no son números aislados: podemos rastrearlos hasta un dato real y comprobar cómo se procesaron.

## Diapositiva 12. Conclusiones
**Tamara o ambos · 30 segundos**

En conclusión, desarrollamos un sistema que recibe información real de Coinbase, la almacena en Cassandra, la procesa con Spark y genera cinco análisis del mercado.

Verificamos los diez requisitos técnicos del proyecto, aunque algunos dentro de un alcance limitado.

También identificamos limitaciones importantes: la captura fue corta, los tres nodos comparten una sola máquina y algunas garantías de seguridad y recuperación podrían mejorarse.

Pero demostramos algo fundamental: podemos seguir el recorrido completo de un dato, recuperar operaciones pendientes después de una falla y transformar información cruda en resultados verificables.

Muchas gracias.