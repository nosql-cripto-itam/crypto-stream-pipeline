# Qué termina un Streamlit con un hilo del driver retenido (B-live-2, R05)

`app.py` (en esta carpeta) deja un trabajador NO daemon de `ThreadPoolExecutor` esperando un evento que nunca llega, como un `Cluster.shutdown()` colgado en `LiveClient`.

Corrida del 2026-12-12 (Streamlit 1.67.0 del grupo `dashboard`, Python 3.12, WSL2):

```
env -u PYTHONPATH .venv/bin/python -m streamlit run <scratch>/app.py --server.address 127.0.0.1 --server.port 18599 --server.headless true &
# una pestaña de chrome-headless-shell abrió la página; app.py escribió su marca (el hilo quedó retenido)
kill -INT  <PID>; sleep 4   → vivo      (Streamlit imprime «Stopping...» y luego espera al hilo)
kill -INT  <PID>; sleep 4   → vivo
kill -TERM <PID>; sleep 4   → vivo
kill -QUIT <PID>; sleep 3   → vivo
kill -HUP  <PID>; sleep 3   → terminado
```

El manejador de Streamlit para SIGINT/SIGTERM/SIGQUIT solo llama a `server.stop()`, y al salir el intérprete espera a los hilos no daemon. SIGHUP no tiene manejador: es lo que llega al cerrar la terminal (el lanzador usa `exec`). De ahí el texto de `RESTART_TEXT` en `dashboard/live.py`: cerrar la terminal (o `kill -9`) y relanzar con `bash scripts/dashboard.sh vivo`. No se probó con un `Cluster.shutdown()` real colgado: no hay forma controlada de provocarlo.
