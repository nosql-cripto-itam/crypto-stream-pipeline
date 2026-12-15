"""Arranque en frío: proceso nuevo del servidor → página lista en el navegador. Tres corridas.

Copia de evidence/dashboard_clean_checkout_20261212/coldstart.py. Cambios: Chromium en caché y
«lista» exige además que la gráfica de la portada tenga trazas dibujadas (no solo el contenedor).
"""
import os, subprocess, sys, time, urllib.request
from pathlib import Path
from playwright.sync_api import sync_playwright
clean, port = sys.argv[1], int(sys.argv[2])
env = {k: v for k, v in os.environ.items() if k != "PYTHONPATH"} | {"CB_DASHBOARD_RECORDED": "1"}
res = []
with sync_playwright() as p:
    b = p.chromium.launch(executable_path=str(Path.home() / ".cache/ms-playwright/chromium-1223/chrome-linux64/chrome"))
    for run in range(3):
        t0 = time.perf_counter()
        srv = subprocess.Popen([f"{clean}/.venv/bin/python", "-m", "streamlit", "run", "dashboard/app.py",
            "--server.address", "127.0.0.1", "--server.port", str(port), "--server.headless", "true"],
            cwd=clean, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            while True:
                try:
                    urllib.request.urlopen(f"http://127.0.0.1:{port}/_stcore/health", timeout=0.5); break
                except Exception:
                    time.sleep(0.05)
            t_health = time.perf_counter() - t0
            pg = b.new_page(viewport={"width": 1920, "height": 1080})
            pg.goto(f"http://127.0.0.1:{port}/", wait_until="domcontentloaded")
            pg.wait_for_selector(".cc-top", timeout=30000)
            pg.wait_for_selector(".js-plotly-plot .main-svg g.trace", timeout=30000)
            pg.wait_for_function("() => !document.querySelector('[data-testid=\"stStatusWidget\"]')", timeout=30000)
            res.append((round(t_health, 2), round(time.perf_counter() - t0, 2)))
            pg.close()
        finally:
            srv.terminate(); srv.wait()
    b.close()
print("(servidor sano s, página lista s):", res)
