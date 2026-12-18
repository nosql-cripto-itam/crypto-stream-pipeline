"""Reloj de pared contra reloj monotónico en esta VM WSL2, durante 150 s (solo lectura).

    python3 evidence/review_fixes_20261212/wsl_clock.py

Explica los «intervalos de 8.57 s» entre ciclos del tablero en las muestras de Chromium: la hora
de decisión (`datetime.now`) salta con el reloj de pared; el temporizador del navegador y las
mediciones de latencia usan el monotónico.
"""

import time

t0, m0 = time.time(), time.monotonic()
prev = d = 0.0
end = m0 + 150
while time.monotonic() < end:
    time.sleep(0.5)
    d = (time.time() - t0) - (time.monotonic() - m0)
    if abs(d - prev) > 0.5:
        print(f"{time.strftime('%H:%M:%S')} salto del reloj de pared: {d - prev:+.2f} s (acumulado {d:+.2f} s)")
        prev = d
print(f"fin: desviación acumulada {d:+.2f} s en {time.monotonic() - m0:.0f} s monotónicos")
