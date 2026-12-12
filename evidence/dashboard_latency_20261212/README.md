# Latencia del tablero con nodos que aceptan TCP y nunca responden CQL (2026-12-12 UTC)

Reproduce el síntoma de L14 sin tocar ningún clúster: tres sockets reales en 127.0.0.1 que aceptan conexiones y no contestan nada. Credenciales falsas por variable de entorno; no se lee `.env`.

```bash
git show 34d7fd6:dashboard/data.py > old_data.py     # cliente anterior al sprint
CB_MONITOR_PASSWORD=solo-pruebas CB_ANALYTICS_PASSWORD=solo-pruebas \
  uv run --locked --group dashboard python evidence/dashboard_latency_20261212/latency_silent.py "$PWD" old_data.py
```

Cada «refresco» llama `status()` + `latest()` del cliente anterior y una `observe()` del actual, con 5 s entre refrescos (el ciclo del tablero). Salida: `latency_silent_out.txt`.

| | Refresco 0 | Refrescos 1–5 |
|---|---|---|
| Cliente anterior (`34d7fd6`) | 12.01 s | 12.01 s cada uno |
| Cliente actual | 1.00 s (`CONNECT_WAIT_S`) | 0.00–0.01 s |

El actual rotula esas observaciones como «conectando» (cabecera `GRABADO · CONECTANDO`): la apertura sigue en un hilo de fondo y la página no la espera. Una medición previa con una versión intermedia del cliente (02:32 UTC) dio 12.0 s frente a 2.0 s por refresco; no se guardó y queda reemplazada por esta.
