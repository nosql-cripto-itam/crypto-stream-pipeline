"""Tres «nodos mudos»: sockets en 127.0.0.1:19241-19243 que aceptan TCP y nunca responden CQL.

    python3 evidence/review_fixes_20261212/silent_nodes.py 240   # segundos que quedan escuchando

Con el tablero apuntando ahí (CB_CASSANDRA_HOSTS=127.0.0.1:19241,...), el diagnóstico de nodos
debe decir SONDEO ACTUAL · TCP DISPONIBLE · CQL SIN VERIFICAR y nunca EN VIVO (F08).
"""
import socket, time, sys
socks=[]
for port in (19241,19242,19243):
    s=socket.socket(); s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1); s.bind(("127.0.0.1",port)); s.listen(256); socks.append(s)
print("listening", flush=True)
time.sleep(float(sys.argv[1]))
