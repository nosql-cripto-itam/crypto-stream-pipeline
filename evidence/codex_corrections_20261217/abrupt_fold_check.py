"""F04: la página 5 · Movimientos abruptos sigue cabiendo en 1920×1080 con la cifra nueva
«con z, de N observados». Modo grabado forzado, sin red (solo 127.0.0.1), servidor propio.

Uso (desde la raíz): uv run --with playwright python evidence/codex_corrections_20261217/abrupt_fold_check.py

Captura la corrida de 1 h con el activo por omisión (mayor |z|) y con DOGE, mide el borde de
`.cc-fold` (el criterio de §11h: ≤1032 px) y cuántas líneas ocupa cada pie de cifra.
"""

import json
import os
import signal
import subprocess
import time
import urllib.request
from pathlib import Path
from urllib.parse import urlparse

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[2]
OUT = Path(__file__).resolve().parent / "abrupt_fold"
CHROME = Path.home() / ".cache/ms-playwright/chromium-1223/chrome-linux64/chrome"
RUN = "collect-20261217T170221Z"
PORT = 8613

OUT.mkdir(exist_ok=True)
env = {k: v for k, v in os.environ.items() if k != "PYTHONPATH"}
env.update(CB_DASHBOARD_RECORDED="1", CB_DASHBOARD_RUN=RUN, CB_DASHBOARD_RECORDING="0")
server = subprocess.Popen(
    ["uv", "run", "--locked", "--group", "dashboard", "streamlit", "run", "dashboard/app.py",
     "--server.address", "127.0.0.1", "--server.port", str(PORT), "--server.headless", "true",
     "--server.fileWatcherType", "none", "--client.showErrorDetails", "none"],
    cwd=ROOT, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    start_new_session=True,
)  # fmt: skip
report = []
try:
    for _ in range(120):
        try:
            urllib.request.urlopen(f"http://127.0.0.1:{PORT}/_stcore/health", timeout=1)
            break
        except Exception:
            time.sleep(0.5)
    with sync_playwright() as p:
        browser = p.chromium.launch(executable_path=str(CHROME))
        page = browser.new_page(viewport={"width": 1920, "height": 1080})
        blocked = []

        def route(r):
            if urlparse(r.request.url).hostname in ("127.0.0.1", "localhost"):
                r.continue_()
            else:
                blocked.append(r.request.url)
                r.abort()

        page.route("**/*", route)
        page.goto(f"http://127.0.0.1:{PORT}/analitica", wait_until="domcontentloaded")
        page.wait_for_selector(".cc-top", timeout=60000)
        time.sleep(3)
        page.locator(".st-key-an_nav button", has_text="5 · Movimientos abruptos").first.click()
        for asset in (None, "DOGE"):
            if asset:
                page.locator(".st-key-an_ctl_an_z_asset button", has_text=asset).first.click()
            time.sleep(4)
            info = page.evaluate(
                """() => {
                const f = document.querySelector('.cc-fold');
                const subs = [...document.querySelectorAll('.cc-kgrid .cc-k .s')];
                const lh = (el) => parseFloat(getComputedStyle(el).lineHeight) || 1;
                return {fold: f ? Math.round(f.getBoundingClientRect().bottom) : null,
                        subs: subs.map(el => ({text: el.innerText,
                               lines: Math.round(el.getBoundingClientRect().height / lh(el))})),
                        na: (document.body.innerText.match(/no disponible:/g) || []).length};
            }"""
            )
            info["asset"] = asset or "por omisión"
            name = f"abrupt_{(asset or 'omision').lower()}.png"
            page.screenshot(path=str(OUT / name))
            print(json.dumps(info, ensure_ascii=False))
            report.append(info)
        print("peticiones bloqueadas fuera de 127.0.0.1:", len(blocked))
        browser.close()
finally:
    os.killpg(server.pid, signal.SIGTERM)
    server.wait(timeout=15)
(OUT / "report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
