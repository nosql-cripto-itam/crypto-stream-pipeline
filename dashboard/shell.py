"""La cabecera de cada página y los paneles vivos que dependen de ella, en UN solo fragmento.

Antes la cabecera (en `app.py`) y los paneles vivos eran fragmentos con temporizadores propios:
cada uno pedía su observación y su hora, así que en el mismo instante podían mostrar fotos
distintas o cruzar un umbral de frescura entre uno y otro (hallazgo F07). Ahora cada página llama
a `page_top` primero: una observación por ciclo, compartida por la cabecera, el título y los
paneles vivos de esa página; el resto de la página se dibuja solo en ejecuciones completas y lee
la misma observación guardada (`runtime.observation`).
"""

from __future__ import annotations

from collections.abc import Callable

import streamlit as st

from dashboard import components as ui
from dashboard import runtime
from dashboard.data import ModeKind

MODE_PILL = {ModeKind.LIVE: "live", ModeKind.CONNECTED: "connected", ModeKind.RECORDED: "recorded"}


def header(obs: runtime.Observation) -> None:
    try:
        cap = runtime.capture()
        window = f"Captura {cap.start:%Y-%m-%d %H:%M}–{cap.end:%H:%M} UTC · {cap.run_id}"
    except Exception:
        window = "Captura no disponible"
    mode = obs.mode
    decided = "" if obs.forced else f"decidido {obs.now:%H:%M:%S} UTC"
    ui.html_block(
        f"""<div class="cc-top"><div class="l">
        <div class="cc-brand">Proyecto final de Bases de Datos No Relacionales, ITAM</div>
        <div class="cc-title">Monitor de mercado cripto</div>
        <div class="cc-sub">Coinbase WebSocket → colector → Cassandra (3 nodos, RF=3) → Spark 3.5 → Parquet → Q1–Q5</div>
        </div><div class="r">{ui.pill(MODE_PILL[mode.kind], mode.label)}
        <div class="cc-sub">{ui.esc(mode.detail)}</div>
        <div class="cc-sub">{ui.esc(window)}</div>
        <div class="cc-sub" data-cycle="{obs.now.isoformat()}">{ui.esc(decided)}</div></div></div>"""
    )


def page_top(title: str, live_body: Callable[[runtime.Observation], None] | None = None) -> None:
    """Cabecera + título + paneles vivos, refrescados juntos cada `REFRESH_S` (no en grabado forzado)."""
    every = None if runtime.forced_recorded() else runtime.REFRESH_S

    @st.fragment(run_every=every)
    def top() -> None:
        obs = runtime.observation(refresh=True)
        header(obs)
        st.markdown(f"## {title}")
        if live_body is not None:
            live_body(obs)

    top()
