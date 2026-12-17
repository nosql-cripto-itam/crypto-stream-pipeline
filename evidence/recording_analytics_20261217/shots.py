"""Capturas del tablero a 1920×1080 por corrida, en modo grabado y sin red (solo 127.0.0.1).

Basado en `evidence/dashboard_redesign_20261215/shots.py` (que no se toca). Uso, desde la raíz:

  env -u PYTHONPATH uv run --group dashboard --with playwright python \\
      evidence/recording_analytics_20261217/shots.py <salida> [--port-base 8631]

Por cada corrida válida de `runs/` arranca SU servidor (`streamlit run dashboard/app.py` con
CB_DASHBOARD_RECORDED=1, CB_DASHBOARD_RUN=<run_id>, --server.fileWatcherType none, un puerto
distinto por corrida, sesión propia para matarlo por grupo de procesos) y captura:

- las 4 páginas (`<run>_<página>.png`), comprobando que la cabecera nombra la corrida;
- para cada corrida: las 7 preguntas de Spark (`<run>_spark_<n>_<clave>.png`); para la de 1 h,
  además, los 3 modos de correlación (`<run>_corr_<modo>.png`);
- la página de Trazabilidad de cada corrida (la de 2 min no tiene traza: debe verse el aviso) y,
  para la de 1 h, la estación «Diario» (su TRACE.md no trae la sección 0).

Toda petición que no sea a 127.0.0.1 se aborta y se informa. Por captura imprime: corrida en la
cabecera, «no disponible:» (caja de panel caído), «Traceback», alto del área principal y borde de
`.cc-fold`. Al final verifica que ningún puerto usado quedó escuchando.
"""

from __future__ import annotations

import json
import os
import signal
import socket
import subprocess
import sys
import time
import urllib.request
from pathlib import Path
from urllib.parse import urlparse

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from dashboard import runs  # noqa: E402

CHROME = Path.home() / ".cache/ms-playwright/chromium-1223/chrome-linux64/chrome"
ROUTES = {"mercado": "", "resiliencia": "resiliencia", "analitica": "analitica", "traza": "traza"}
RUN_PAGES = {"mercado", "analitica", "traza"}  # Resiliencia es siempre el experimento histórico
MIN_PLOTS = {"mercado": 1, "resiliencia": 0, "analitica": 1, "traza": 0}
ONE_HOUR = "collect-20261217T170221Z"
QUESTIONS = [
    ("corr", "1 · Correlación", 1),
    ("vol", "2 · Volatilidad", 1),
    ("perf", "3 · Rendimiento", 1),
    ("liq", "4 · Liquidez", 1),
    ("abrupt", "5 · Movimientos abruptos", 1),
    ("trend", "6 · Tendencias", 1),
    ("layers", "7 · Capas", 0),
]
CORR_MODES = [("q2", "Matriz Q2"), ("freq", "Por frecuencia"), ("roll", "Móvil")]

argv = sys.argv[1:]
port_base = 8631
if "--port-base" in argv:
    i = argv.index("--port-base")
    port_base = int(argv[i + 1])
    del argv[i : i + 2]
out = Path(argv[0])
out.mkdir(parents=True, exist_ok=True)


def port_open(port: int) -> bool:
    with socket.socket() as s:
        s.settimeout(0.3)
        return s.connect_ex(("127.0.0.1", port)) == 0


def start_server(run_id: str, port: int) -> subprocess.Popen:
    if port_open(port):
        raise SystemExit(f"el puerto {port} ya está ocupado: no se capturaría este servidor")
    env = {k: v for k, v in os.environ.items() if k != "PYTHONPATH"}
    env.update(CB_DASHBOARD_RECORDED="1", CB_DASHBOARD_RUN=run_id, CB_DASHBOARD_RECORDING="0")
    server = subprocess.Popen(
        ["uv", "run", "--locked", "--group", "dashboard", "streamlit", "run", "dashboard/app.py",
         "--server.address", "127.0.0.1", "--server.port", str(port), "--server.headless", "true",
         "--server.fileWatcherType", "none", "--client.showErrorDetails", "none"],
        cwd=ROOT, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        start_new_session=True,
    )  # fmt: skip
    for _ in range(120):
        try:
            urllib.request.urlopen(f"http://127.0.0.1:{port}/_stcore/health", timeout=1)
            return server
        except Exception:
            time.sleep(0.5)
    stop_server(server)
    raise SystemExit(f"el servidor de {run_id} no respondió en {port}")


def stop_server(server: subprocess.Popen) -> None:
    # Por grupo: `uv run` deja a streamlit como hijo y terminar solo a uv lo dejaría escuchando.
    try:
        os.killpg(server.pid, signal.SIGTERM)
    except ProcessLookupError:
        return
    try:
        server.wait(timeout=15)
    except subprocess.TimeoutExpired:
        os.killpg(server.pid, signal.SIGKILL)
        server.wait(timeout=5)


def settle(pg, min_plots: int) -> None:
    pg.wait_for_selector(".cc-top", timeout=60000)
    pg.wait_for_function(
        "() => !document.querySelector('[data-testid=\"stStatusWidget\"]')", timeout=60000
    )
    try:
        pg.wait_for_function(
            "(n) => [...document.querySelectorAll('.js-plotly-plot')]"
            ".filter(p => p.querySelector('.main-svg')).length >= n",
            arg=min_plots,
            timeout=30000,
        )
    except Exception:
        print(f"  (aviso: menos de {min_plots} gráfica(s) dibujadas)")
    time.sleep(1.5)


def measure(pg, run_id: str) -> dict:
    return pg.evaluate(
        """(rid) => {
        const m = document.querySelector('[data-testid=stMain]');
        const f = document.querySelector('.cc-fold');
        const top = document.querySelector('.cc-top');
        const t = m ? m.innerText : document.body.innerText;
        return {run_in_header: top ? top.innerText.includes(rid) : false,
                na_box: (t.match(/no disponible:/g) || []).length,
                traceback: t.includes('Traceback'),
                scroll: m ? m.scrollHeight : 0,
                fold: f ? Math.round(f.getBoundingClientRect().bottom) : null};
    }""",
        run_id,
    )


def shot(pg, name: str, run_id: str, *, run_page: bool, report: list) -> None:
    pg.screenshot(path=str(out / f"{name}.png"))
    info = measure(pg, run_id)
    info["name"] = name
    if run_page and not info["run_in_header"]:
        info["error"] = "la cabecera no nombra la corrida"
    print(json.dumps(info, ensure_ascii=False))
    report.append(info)


def click_in(pg, box: str, label: str) -> None:
    pg.locator(f".st-key-{box} button", has_text=label).first.click()
    time.sleep(0.6)


bundles, skipped = runs.discover()
print("corridas:", [b.run_id for b in bundles], "omitidas:", skipped)
report: list[dict] = []
blocked: list[str] = []
ports = []
fonts: set[str] = set()
with sync_playwright() as p:
    browser = p.chromium.launch(executable_path=str(CHROME))
    for index, bundle in enumerate(bundles):
        run_id, port = bundle.run_id, port_base + index
        ports.append(port)
        server = start_server(run_id, port)
        base = f"http://127.0.0.1:{port}"
        try:
            pg = browser.new_page(viewport={"width": 1920, "height": 1080})

            def route(r):
                host = urlparse(r.request.url).hostname
                if host in ("127.0.0.1", "localhost") or r.request.url.startswith("data:"):
                    r.continue_()
                else:
                    blocked.append(r.request.url)
                    r.abort()

            pg.route("**/*", route)
            for page, path in ROUTES.items():
                pg.goto(f"{base}/{path}", wait_until="domcontentloaded")
                settle(pg, MIN_PLOTS[page])
                shot(pg, f"{run_id}_{page}", run_id, run_page=page in RUN_PAGES, report=report)
            # Las 7 preguntas de Spark de cada corrida: la de 2 min (sin ventanas móviles ni
            # retornos evaluados) es la que más se aparta de lo que se diseñó con la de 12 min.
            pg.goto(f"{base}/analitica", wait_until="domcontentloaded")
            settle(pg, 1)
            for n, (key, label, plots) in enumerate(QUESTIONS, start=1):
                click_in(pg, "an_nav", label)
                settle(pg, plots)
                shot(pg, f"{run_id}_spark_{n}_{key}", run_id, run_page=True, report=report)
            if run_id == ONE_HOUR:
                click_in(pg, "an_nav", QUESTIONS[0][1])
                settle(pg, 1)
                for mode, label in CORR_MODES:
                    click_in(pg, "an_ctl_an_corr_mode", label)
                    settle(pg, 1)
                    shot(pg, f"{run_id}_corr_{mode}", run_id, run_page=True, report=report)
                # Su traza no trae la sección 0: la estación «Diario» debe decirlo, sin caja roja.
                pg.goto(f"{base}/traza", wait_until="domcontentloaded")
                settle(pg, 0)
                click_in(pg, "trace_stage", "Diario")
                settle(pg, 0)
                shot(pg, f"{run_id}_traza_diario", run_id, run_page=True, report=report)
            fonts |= set(
                pg.evaluate(
                    "() => [...document.fonts].filter(f => f.status === 'loaded')"
                    ".map(f => f.family)"
                )
            )
            pg.close()
        finally:
            stop_server(server)
    browser.close()

print("bloqueadas (no loopback):", blocked)
print("fuentes:", sorted(fonts))
left = [p for p in ports if port_open(p)]
print("puertos aún abiertos:", left)
bad = [r for r in report if r.get("error") or r["na_box"] or r["traceback"]]
print(f"{len(report)} capturas; con problemas: {[r['name'] for r in bad]}")
(out / "report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
sys.exit(1 if bad or left or blocked else 0)
