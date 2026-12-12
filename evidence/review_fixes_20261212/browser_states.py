"""Estados del tablero vistos en Chromium real (Playwright), con muestreo a lo largo de refrescos.

    uv run --no-project --with "playwright==1.60.0" python evidence/review_fixes_20261212/browser_states.py \
        sample http://127.0.0.1:8531/ 30 etiqueta
    ... text http://127.0.0.1:8531/analitica etiqueta [--click Q3] "texto esperado" ["otro" ...]

`sample`: cada 1.5 s lee la cabecera (etiqueta de modo y `data-cycle`, la hora de decisión) y, si
existe, el panel de precios (su `data-cycle` y la etiqueta de cada tarjeta). Una línea JSON por
muestra. Si cabecera y panel difieren, vuelve a leer a los 300 ms: Streamlit entrega los elementos
de un mismo fragmento uno tras otro y una lectura puede caer entre dos. Se informa la cuenta.
`text`: abre la página, espera a que asiente y comprueba que cada texto aparezca.
Las capturas van a data/review-fixes-shots-20261212/ (no versionado).
"""

from __future__ import annotations

import json
import re
import sys
import time
from datetime import UTC, datetime
from pathlib import Path

from playwright.sync_api import sync_playwright

SHOTS = Path(__file__).resolve().parents[2] / "data" / "review-fixes-shots-20261212"
READ = """() => {
  const top = document.querySelector('.cc-top');
  const cyc = top && top.querySelector('[data-cycle]');
  const pill = top && top.querySelector('.cc-pill');
  const grid = document.querySelector('div[data-cycle][style*="grid"]');
  const cards = grid ? [...grid.querySelectorAll('.cc-card')].map(c => c.innerText.replace(/\\s+/g, ' ').trim()) : null;
  return {mode: pill ? pill.innerText.trim() : null, detail: top ? top.innerText : null,
          header_cycle: cyc ? cyc.dataset.cycle : null,
          panel_cycle: grid ? grid.dataset.cycle : null, cards};
}"""


def card_label(text: str) -> str:
    m = re.match(r"(\S+)\s.*?(EN VIVO|ALMACENADO)\s*(.*?)\s*evento", text)
    return f"{m.group(1)} {m.group(2)} {m.group(3)}".strip() if m else text[:60]


def settle(page) -> None:
    page.wait_for_selector(".cc-top", timeout=30000)
    page.wait_for_timeout(2500)


def sample(url: str, seconds: float, label: str) -> None:
    SHOTS.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page(viewport={"width": 1600, "height": 1000})
        page.goto(url)
        settle(page)
        page.screenshot(path=str(SHOTS / f"{label}_inicio.png"), full_page=True)
        end, rows, mismatches, healed = time.monotonic() + seconds, [], 0, 0
        while time.monotonic() < end:
            s = page.evaluate(READ)
            if s["panel_cycle"] and s["panel_cycle"] != s["header_cycle"]:
                mismatches += 1
                page.wait_for_timeout(300)
                s2 = page.evaluate(READ)
                healed += s2["panel_cycle"] == s2["header_cycle"]
                s = s2
            row = {
                "t": datetime.now(UTC).strftime("%H:%M:%S.%f")[:-3],
                "modo": s["mode"],
                "ciclo_cabecera": (s["header_cycle"] or "")[11:23],
                "ciclo_panel": (s["panel_cycle"] or "")[11:23] or None,
                "iguales": None if s["panel_cycle"] is None else s["panel_cycle"] == s["header_cycle"],
                "tarjetas": [card_label(c) for c in (s["cards"] or [])][:3],
            }
            rows.append(row)
            print(json.dumps(row, ensure_ascii=False), flush=True)
            page.wait_for_timeout(1500)
        page.screenshot(path=str(SHOTS / f"{label}_fin.png"), full_page=True)
        browser.close()
    cycles = {r["ciclo_cabecera"] for r in rows}
    comparable = [r for r in rows if r["ciclo_panel"] is not None]
    print(
        f"RESUMEN {label}: {len(rows)} muestras, {len(cycles)} ciclos distintos; con panel vivo "
        f"(comparables) {len(comparable)}, de ellas con cabecera = panel "
        f"{sum(r['ciclo_panel'] == r['ciclo_cabecera'] for r in comparable)}; sin panel vivo "
        f"(p. ej. GRABADO) {len(rows) - len(comparable)}; lecturas entre elementos de un mismo "
        f"refresco: {mismatches} (asentadas a los 300 ms: {healed})"
    )


def text(url: str, label: str, expected: list[str]) -> None:
    """`--click X` (opcional, primero): pulsa la pestaña o el botón X antes de leer."""
    click = expected[1] if expected[:1] == ["--click"] else None
    expected = expected[2:] if click else expected
    SHOTS.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page(viewport={"width": 1600, "height": 1000})
        page.goto(url)
        settle(page)
        if click:
            target = page.get_by_role("tab", name=click)
            if not target.count():
                target = page.get_by_role("button", name=click)
            target.first.click()
            page.wait_for_timeout(2500)
        body = page.inner_text("body")
        mode = page.evaluate(READ)["mode"]  # la píldora de la cabecera, no la leyenda lateral
        page.screenshot(path=str(SHOTS / f"{label}.png"), full_page=True)
        browser.close()
    for item in expected:
        print(f"{'OK   ' if item in body else 'FALTA'} {label}: {item!r}")
    print(f"  modo en la cabecera: {mode or '?'}")


if __name__ == "__main__":
    cmd, url = sys.argv[1], sys.argv[2]
    if cmd == "sample":
        sample(url, float(sys.argv[3]), sys.argv[4])
    else:
        text(url, sys.argv[3], sys.argv[4:])
