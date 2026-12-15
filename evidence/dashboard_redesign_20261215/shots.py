"""Capturas del tablero a 1920×1080 en modo grabado, sin red (solo 127.0.0.1).

Uso (desde la raíz del repo):
  uv run --with playwright python evidence/dashboard_redesign_20261215/shots.py <salida> [páginas] [--port N] [--expand]

Arranca su propio `streamlit run dashboard/app.py` con CB_DASHBOARD_RECORDED=1 en el puerto dado,
captura cada página (vista inicial + vistas desplazadas), aborta toda petición que no sea a
127.0.0.1 y reporta: alto del área principal, borde inferior de `.cc-fold` (fin del bloque
principal, si la vista lo marca), «no disponible», «Traceback», peticiones bloqueadas y fuentes.
"""

import os
import subprocess
import sys
import time
import urllib.request
from pathlib import Path
from urllib.parse import urlparse

from playwright.sync_api import sync_playwright

CHROME = Path.home() / ".cache/ms-playwright/chromium-1223/chrome-linux64/chrome"
ROUTES = {"mercado": "", "resiliencia": "resiliencia", "analitica": "analitica", "traza": "traza"}
# Gráficas Plotly visibles sin interacción en cada página (las de expansores cerrados no cuentan).
MIN_PLOTS = {"mercado": 1, "resiliencia": 0, "analitica": 2, "traza": 0}

argv = sys.argv[1:]
port = 8620
if "--port" in argv:
    i = argv.index("--port")
    port = int(argv[i + 1])
    del argv[i : i + 2]
args = [a for a in argv if not a.startswith("--")]
out = Path(args[0])
pages = args[1].split(",") if len(args) > 1 else list(ROUTES)
expand = "--expand" in sys.argv
out.mkdir(parents=True, exist_ok=True)

env = {k: v for k, v in os.environ.items() if k != "PYTHONPATH"}
env["CB_DASHBOARD_RECORDED"] = "1"
server = subprocess.Popen(
    ["uv", "run", "--locked", "--group", "dashboard", "streamlit", "run", "dashboard/app.py",
     "--server.address", "127.0.0.1", "--server.port", str(port), "--client.showErrorDetails", "none"],
    env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
)
base = f"http://127.0.0.1:{port}"
try:
    for _ in range(120):
        try:
            urllib.request.urlopen(f"{base}/_stcore/health", timeout=1)
            break
        except Exception:
            time.sleep(0.5)
    blocked = []
    with sync_playwright() as p:
        b = p.chromium.launch(executable_path=str(CHROME))
        pg = b.new_page(viewport={"width": 1920, "height": 1080})

        def route(r):
            host = urlparse(r.request.url).hostname
            if host in ("127.0.0.1", "localhost") or r.request.url.startswith("data:"):
                r.continue_()
            else:
                blocked.append(r.request.url)
                r.abort()

        pg.route("**/*", route)
        for name in pages:
            pg.goto(f"{base}/{ROUTES[name]}", wait_until="domcontentloaded")
            pg.wait_for_selector(".cc-top", timeout=60000)
            pg.wait_for_function("() => !document.querySelector('[data-testid=\"stStatusWidget\"]')", timeout=60000)
            # Plotly se dibuja después de que Streamlit termina: esperar a que cada gráfica tenga su SVG.
            pg.wait_for_function(
                "(n) => { const ps = [...document.querySelectorAll('.js-plotly-plot')];"
                " return ps.filter(p => p.querySelector('.main-svg g.trace')).length >= n; }",
                arg=MIN_PLOTS[name],
                timeout=30000,
            )
            time.sleep(1.5)
            fold_before = pg.evaluate("() => { const f = document.querySelector('.cc-fold'); return f ? Math.round(f.getBoundingClientRect().bottom) : null; }")
            if expand:
                for el in pg.locator("[data-testid=stExpander] summary").all():
                    el.click()
                time.sleep(1.5)
            pg.screenshot(path=str(out / f"{name}.png"))
            info = pg.evaluate("""() => {
                const m = document.querySelector('[data-testid=stMain]');
                const f = document.querySelector('.cc-fold');
                const t = m ? m.innerText : document.body.innerText;
                return {scroll: m ? m.scrollHeight : 0, fold: f ? Math.round(f.getBoundingClientRect().bottom) : null,
                        na: (t.match(/no disponible/g) || []).length, tb: t.includes('Traceback'),
                        grabado: t.includes('GRABADO')};
            }""")
            info["fold"] = fold_before  # medido antes de abrir expansores (abrirlos desplaza la página)
            print(name, info)
            h = info["scroll"]
            y, i = 1000, 1
            while y < h - 200 and i <= 4:
                pg.evaluate(f"() => {{ const m=document.querySelector('[data-testid=stMain]'); if (m) m.scrollTo(0,{y}); window.scrollTo(0,{y}); }}")
                time.sleep(0.8)
                pg.screenshot(path=str(out / f"{name}_s{i}.png"))
                y += 1000
                i += 1
        fonts = pg.evaluate("() => [...document.fonts].filter(f => f.status === 'loaded').map(f => f.family)")
        b.close()
    print("blocked non-loopback:", blocked)
    print("fonts:", sorted(set(fonts)))
finally:
    server.terminate()
    server.wait(timeout=10)
