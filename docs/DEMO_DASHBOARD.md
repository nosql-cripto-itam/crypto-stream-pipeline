# Guion de demo del tablero (≈2½ min)

Antes de clase:
1. `docker compose up -d --wait`.
2. `bash scripts/dashboard.sh` y abrir http://localhost:8501 en el navegador de Windows.
3. Comprobar que la cabecera diga **CONECTADO** o **GRABADO**.
4. Si la red de la sala falla, activar **Forzar modo grabado** en la barra lateral. Todo sigue funcionando con la evidencia versionada.

Opcional, para mostrar datos vivos: en otra terminal, `uv run cb collect --seconds 180` unos 20 s antes de la demo. Escribe con un `run_id` nuevo y no altera los resultados analizados, porque Spark filtra por el `run_id` de la captura.

---

**1 · Mercado (≈35 s)**
> «Esto es lo que recibimos de Coinbase: cinco activos, 16 266 tickers en 12 minutos. Arriba a la derecha el tablero dice si el dato es vivo o histórico; estos precios son de la captura del 23 de noviembre, y lo dice en cada tarjeta.»
- Elegir ETH en el selector. Pasar el cursor por la gráfica: cierre por barra de 10 s, la banda de máximo y mínimo muestreados, y el spread abajo.
- Si el colector está corriendo, bajar a «Estado vivo»: el colector aparece **ACTIVO** con contadores que suben cada 5 s. Si no corre, aparece **DETENIDO** con la edad del último dato.

**2 · Infraestructura y resiliencia (≈60 s)**
> «Los datos viven en tres nodos Cassandra con factor de replicación 3. Escribimos con LOCAL_QUORUM: bastan 2 de 3 confirmaciones.»
- Señalar el anillo con los 3 nodos y el flujo, donde el diario va antes que la base.
- **Experimento 1**: avanzar con «Siguiente ▶» hasta el paso 3.
> «Apagamos un nodo durante la captura real: quedan 2 de 3, hay quórum, y en 70 segundos se escribieron 1 705 tickers más con cero pendientes.»
- **Experimento 2**: avanzar hasta el paso 3 y luego al 5.
> «Con dos nodos caídos no hay quórum: las escrituras fallan, pero el lector no se detiene: todo queda en el diario. Al final quedaron 960 pendientes.»
- Bajar a «Reconciliación».
> «`cb replay` los reenvió de forma idempotente: de 960 faltantes a cero, producto por producto.»
- Aclarar: «Esto es evidencia histórica del 23 de noviembre; ahora no estamos tirando nodos.»

**3 · Analítica Spark (≈30 s)**
- Pestaña «Capas»: 16 504 filas en Cassandra → 16 266 de la captura → silver sin duplicados → 366 barras gold.
- Q2: «BTC y ETH se mueven juntos, con 0.83; con DOGE hay solo 29 observaciones, así que lo tomamos con cautela.»
- Q3: «No hubo movimientos abruptos: un resultado negativo honesto.»

**4 · Traza de un evento (≈30 s)**
> «Seguimos una sola operación de BTC de punta a punta.»
- Recorrer las etapas 1 → 7: el JSON de Coinbase, el diario (47.5 ms después), la fila en Cassandra con el mismo texto carácter por carácter, silver con decimales exactos, la barra de 10 s donde esta operación es el cierre, su 6.19 % de la varianza (Q1) y el régimen bajista (Q5).
- Si sobra tiempo: «Rastrear otro evento» → sugerencia «XRP 18:52:40 · z=−2.58». Las etapas sin fuente dicen por qué no están disponibles.

**Cierre (≈5 s)**
> «Todo lo que vieron sale de archivos de evidencia o de consultas de solo lectura, y cada cifra dice de dónde viene.»
