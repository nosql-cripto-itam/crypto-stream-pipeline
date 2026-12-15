"""Recorre las 4 vistas abortando toda petición que no sea a 127.0.0.1; informa lo bloqueado.

Copia de evidence/dashboard_clean_checkout_20261212/offline_browse.py; solo cambia el Chromium
en caché (la versión de Playwright que trae uv pide otro) y espera a que Plotly dibuje.
"""
import sys, time
from urllib.parse import urlparse
from pathlib import Path
from playwright.sync_api import sync_playwright
base, out = sys.argv[1], Path(sys.argv[2]); out.mkdir(parents=True, exist_ok=True)
blocked, failed = [], []
with sync_playwright() as p:
    b = p.chromium.launch(executable_path=str(Path.home() / ".cache/ms-playwright/chromium-1223/chrome-linux64/chrome")); pg = b.new_page(viewport={"width": 1920, "height": 1080})
    def route(r):
        host = urlparse(r.request.url).hostname
        if host in ("127.0.0.1", "localhost") or r.request.url.startswith("data:"):
            r.continue_()
        else:
            blocked.append(r.request.url); r.abort()
    pg.route("**/*", route)
    pg.on("requestfailed", lambda r: failed.append(r.url))
    texts = {}
    for name, route_ in (("mercado", ""), ("resiliencia", "resiliencia"), ("analitica", "analitica"), ("traza", "traza")):
        pg.goto(f"{base}/{route_}", wait_until="domcontentloaded")
        pg.wait_for_selector(".cc-top", timeout=30000)
        pg.wait_for_function("() => !document.querySelector('[data-testid=\"stStatusWidget\"]')", timeout=30000)
        pg.wait_for_function("() => [...document.querySelectorAll('.js-plotly-plot')].every(p => !p.offsetParent || p.querySelector('.main-svg g.trace'))", timeout=30000)
        time.sleep(1.5)
        body = pg.inner_text("section.main, [data-testid='stMain']")
        texts[name] = body
        pg.screenshot(path=str(out / f"{name}.png"))
    fonts = pg.evaluate("() => [...document.fonts].filter(f => f.status === 'loaded').map(f => f.family)")
    b.close()
for k, v in texts.items():
    print(k, "| GRABADO" if "GRABADO" in v or "HISTÓRICO" in v else "| ?", "| no disponible:", v.count("no disponible"), "| Traceback:", "Traceback" in v)
print("trace verified:", "1144508450" in texts["traza"] and "VERIFICADO" in texts["traza"])
print("blocked non-loopback requests:", blocked)
print("failed requests:", [u for u in failed if u not in blocked])
print("fonts loaded:", sorted(set(fonts)))
