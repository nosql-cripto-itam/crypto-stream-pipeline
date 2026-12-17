"""Grabación real de 2 min iniciada desde el tablero (modo `grabar`), observada con Chromium.

Uso (desde la raíz, con el tablero ya arrancado con `bash scripts/dashboard.sh grabar --server.port N`):
  uv run --with playwright python evidence/recording_analytics_20261217/live_recording.py <salida> --port N

Hace clic en 2 min → «Grabar» → «Iniciar», intenta un segundo arranque mientras la grabación está
activa (el botón debe estar deshabilitado) y captura la franja cada ~15 s hasta «Completada» o «Falló».
Solo navega a 127.0.0.1: cualquier otra petición del navegador se bloquea y se cuenta.
"""

import sys
import time
from pathlib import Path
from urllib.parse import urlparse

from playwright.sync_api import sync_playwright

CHROME = Path.home() / ".cache/ms-playwright/chromium-1223/chrome-linux64/chrome"
argv = sys.argv[1:]
port = int(argv[argv.index("--port") + 1])
out = Path(argv[0])
out.mkdir(parents=True, exist_ok=True)
base = f"http://127.0.0.1:{port}"
log = []


def note(msg):
    line = f"{time.strftime('%H:%M:%S', time.gmtime())}Z {msg}"
    print(line, flush=True)
    log.append(line)


with sync_playwright() as p:
    b = p.chromium.launch(executable_path=str(CHROME))
    pg = b.new_page(viewport={"width": 1920, "height": 1080})
    blocked = []

    def route(r):
        if urlparse(r.request.url).hostname in ("127.0.0.1", "localhost"):
            r.continue_()
        else:
            blocked.append(r.request.url)
            r.abort()

    pg.route("**/*", route)
    pg.goto(base + "/", wait_until="networkidle")
    pg.get_by_text("Grabación", exact=False).first.wait_for(timeout=60000)
    time.sleep(6)
    pg.screenshot(path=str(out / "00_inactiva.png"))
    pg.get_by_text("2 min", exact=True).first.click()
    time.sleep(1)
    pg.get_by_role("button", name="Grabar").first.click()
    time.sleep(1.5)
    pg.screenshot(path=str(out / "01_confirmacion.png"))
    pg.get_by_role("button", name="Iniciar", exact=True).first.click()
    note("clic en Iniciar")
    t0 = time.monotonic()
    second_tried = False
    i = 2
    final = None
    while time.monotonic() - t0 < 330:
        time.sleep(15)
        body = pg.inner_text("body").lower()
        phase = next((w for w in ("iniciando", "grabando", "terminando", "completada", "falló",
                                  "sin estado reciente") if w in body), "desconocida")
        note(f"fase visible: {phase}")
        pg.screenshot(path=str(out / f"{i:02d}_{phase.replace(' ', '_')}.png"))
        i += 1
        if phase in ("grabando", "iniciando") and not second_tried:
            second_tried = True
            btn = pg.get_by_role("button", name="Grabar").first
            note(f"segundo arranque: botón «Grabar» habilitado={btn.is_enabled()}")
        if phase in ("completada", "falló"):
            final = phase
            break
    note(f"final={final} · peticiones fuera de 127.0.0.1 bloqueadas={len(blocked)}")
    b.close()
(out / "browser_log.txt").write_text("\n".join(log) + "\n", encoding="utf-8")
