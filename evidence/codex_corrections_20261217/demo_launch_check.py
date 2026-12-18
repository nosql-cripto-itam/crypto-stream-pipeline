"""Comprobación del arranque de la demo después de F02/F03, SIN grabar.

Uso (desde la raíz, con el tablero ya arrancado con el comando exacto de la demo:
`bash scripts/dashboard.sh grabar --corrida collect-20261217T170221Z`):
  uv run --with playwright python evidence/codex_corrections_20261217/demo_launch_check.py <salida>

Abre 01 Mercado en 127.0.0.1:8501, espera la franja de grabación y registra si «Grabar» está
habilitado y qué motivo muestra la franja. NUNCA hace clic en «Grabar» ni en «Iniciar»: solo mira.
Cualquier petición del navegador fuera de 127.0.0.1 se bloquea y se cuenta.
"""

import sys
import time
from pathlib import Path
from urllib.parse import urlparse

from playwright.sync_api import sync_playwright

CHROME = Path.home() / ".cache/ms-playwright/chromium-1223/chrome-linux64/chrome"
out = Path(sys.argv[1])
out.mkdir(parents=True, exist_ok=True)
log = []


def note(msg):
    line = f"{time.strftime('%H:%M:%S', time.gmtime())}Z {msg}"
    print(line, flush=True)
    log.append(line)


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
    page.goto("http://127.0.0.1:8501/", wait_until="networkidle")
    page.wait_for_selector(".cc-rec", timeout=60_000)
    time.sleep(4)  # un ciclo de la foto viva
    strip = page.locator(".cc-rec").first.inner_text()
    note(f"franja: {' '.join(strip.split())}")
    button = page.get_by_role("button", name="Grabar").first
    note(f"botón «Grabar» visible={button.is_visible()} habilitado={button.is_enabled()}")
    header = page.locator("body").inner_text()
    for needle in ("EN VIVO", "CONECTADO", "GRABADO", "collect-20261217T170221Z"):
        note(f"en la página «{needle}»: {needle in header}")
    page.screenshot(path=str(out / "01_mercado_grabar.png"))
    note(f"peticiones bloqueadas fuera de 127.0.0.1: {len(blocked)}")
    browser.close()

(out / "browser_log.txt").write_text("\n".join(log) + "\n", encoding="utf-8")
