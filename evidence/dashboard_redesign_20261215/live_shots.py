"""Capturas de Mercado y Resiliencia en EN VIVO, CONECTADO y GRABADO sin forzar, con dobles.

Arranca Streamlit sin CB_DASHBOARD_RECORDED y con `live_doubles/sitecustomize.py`, que reemplaza
el cliente vivo (no se toca Cassandra). Bloquea toda petición del navegador fuera de loopback.
Uso: uv run --with playwright python evidence/dashboard_redesign_20261215/live_shots.py <salida> [puerto]
"""

import os
import subprocess
import sys
import time
import urllib.request
from pathlib import Path
from urllib.parse import urlparse

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[2]
HERE = Path(__file__).resolve().parent
out = Path(sys.argv[1])
out.mkdir(parents=True, exist_ok=True)
port = int(sys.argv[2]) if len(sys.argv) > 2 else 8660
CHROME = Path.home() / ".cache/ms-playwright/chromium-1223/chrome-linux64/chrome"
blocked = []
for scenario in ("vivo", "conectado", "grabado"):
    env = {k: v for k, v in os.environ.items() if k not in ("PYTHONPATH", "CB_DASHBOARD_RECORDED")}
    env |= {"CB_DOUBLES_SCENARIO": scenario, "PYTHONPATH": f"{HERE / 'live_doubles'}:{ROOT}"}
    srv = subprocess.Popen(
        ["uv", "run", "--locked", "--group", "dashboard", "streamlit", "run", "dashboard/app.py",
         "--server.address", "127.0.0.1", "--server.port", str(port), "--server.headless", "true"],
        cwd=ROOT, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )
    try:
        for _ in range(200):
            try:
                urllib.request.urlopen(f"http://127.0.0.1:{port}/_stcore/health", timeout=0.5)
                break
            except Exception:
                time.sleep(0.1)
        with sync_playwright() as p:
            b = p.chromium.launch(executable_path=str(CHROME))
            pg = b.new_page(viewport={"width": 1920, "height": 1080})

            def route(r):
                if urlparse(r.request.url).hostname in ("127.0.0.1", "localhost"):
                    r.continue_()
                else:
                    blocked.append(r.request.url)
                    r.abort()

            pg.route("**/*", route)
            for name, path in (("mercado", ""), ("resiliencia", "resiliencia")):
                pg.goto(f"http://127.0.0.1:{port}/{path}", wait_until="domcontentloaded")
                pg.wait_for_selector(".cc-top", timeout=30000)
                time.sleep(7)  # un ciclo del fragmento (5 s) y Plotly
                main = pg.locator("[data-testid=stMain]")
                text = main.inner_text()
                pill = pg.locator(".cc-top").inner_text().split("\n")[0]
                scroll = pg.evaluate("() => document.querySelector('[data-testid=stMain]').scrollHeight")
                print(scenario, name, {"pill": pill, "scroll": scroll, "na": text.count("no disponible"),
                                       "tb": "Traceback" in text, "en_vivo": text.count("EN VIVO")})
                pg.screenshot(path=str(out / f"{scenario}_{name}.png"))
            b.close()
    finally:
        srv.terminate()
        srv.wait()
print("blocked non-loopback:", blocked)
