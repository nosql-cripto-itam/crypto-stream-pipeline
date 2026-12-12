"""Monitor de mercado cripto: tablero de demostración del pipeline Coinbase → Cassandra → Spark.

Arranque: `bash scripts/dashboard.sh` (equivale a `uv run --group dashboard streamlit run
dashboard/app.py`). Solo lectura: no hay controles que escriban, detengan nodos ni ejecuten replay.
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:  # Streamlit solo agrega la carpeta del script
    sys.path.insert(0, str(ROOT))

import streamlit as st  # noqa: E402

from dashboard import components as ui  # noqa: E402
from dashboard import runtime  # noqa: E402
from dashboard.data import ModeKind  # noqa: E402

st.set_page_config(
    page_title="Monitor de mercado cripto",
    page_icon="◆",
    layout="wide",
    initial_sidebar_state="expanded",
)
ui.inject_css()

# El tablero está pensado para 127.0.0.1. Si alguien lo arranca de otra forma, se avisa a la vista.
if st.get_option("server.address") not in ("127.0.0.1", "localhost", "::1"):
    ui.banner(
        "<b>Aviso:</b> el servidor no está limitado a 127.0.0.1. Arráncalo con "
        "<code>bash scripts/dashboard.sh</code>.",
        "warn",
    )

MODE_PILL = {ModeKind.LIVE: "live", ModeKind.CONNECTED: "connected", ModeKind.RECORDED: "recorded"}


def _live_every():
    """Refresco automático solo cuando hay algo vivo que refrescar."""
    return None if runtime.forced_recorded() else 5


@st.fragment(run_every=_live_every())
def header() -> None:
    mode, _ = runtime.current()
    try:
        cap = runtime.capture()
        window = f"Captura {cap.start:%Y-%m-%d %H:%M}–{cap.end:%H:%M} UTC · {cap.run_id}"
    except Exception:
        window = "Captura no disponible"
    ui.html_block(
        f"""<div class="cc-top"><div class="l">
        <div class="cc-brand">Proyecto final de Bases de Datos No Relacionales, ITAM</div>
        <div class="cc-title">Monitor de mercado cripto</div>
        <div class="cc-sub">Coinbase WebSocket → colector → Cassandra (3 nodos, RF=3) → Spark 3.5 → Parquet → Q1–Q5</div>
        </div><div class="r">{ui.pill(MODE_PILL[mode.kind], mode.label)}
        <div class="cc-sub">{ui.esc(mode.detail)}</div>
        <div class="cc-sub">{ui.esc(window)}</div></div></div>"""
    )


def sidebar() -> None:
    try:
        capture_day = f" del {runtime.capture().start:%Y-%m-%d}"
    except Exception:  # la leyenda no depende de que la evidencia cargue
        capture_day = ""
    with st.sidebar:
        st.toggle(
            "Forzar modo grabado",
            key=runtime.FORCE_KEY,
            help="No consulta Cassandra ni la red: usa la evidencia versionada y, si existe, el "
            "diario local. Útil si la infraestructura falla antes de presentar.",
        )
        ui.html_block(
            '<div class="cc-label" style="margin-top:14px">Cómo leer las etiquetas</div>'
            '<div class="cc-legend">'
            f'<div>{ui.pill("live", "EN VIVO")}<div class="d">colector ≤15 s, ticks ≤30 s de esa corrida y lectura actual correcta</div></div>'
            f'<div>{ui.pill("connected", "CONECTADO")}<div class="d">Cassandra responde, pero falta una señal de EN VIVO (colector, ticks o lectura actual)</div></div>'
            f'<div>{ui.pill("recorded", "HISTÓRICO / GRABADO")}<div class="d">evidencia versionada de la captura{capture_day}</div></div>'
            f'<div>{ui.pill("verified", "VERIFICADO")}<div class="d">traza de docs/TRACE.md</div></div>'
            "</div>"
        )
        ui.html_block(
            '<div class="cc-src" style="margin-top:18px">Solo lectura. Roles: '
            "<code>cb_monitor</code> (estado) y <code>cb_analytics</code> (lecturas puntuales). "
            "Nunca <code>cb_admin</code>. Servidor en 127.0.0.1.</div>"
        )


pages = [
    st.Page("views/market.py", title="Mercado", icon=":material/candlestick_chart:", url_path="mercado", default=True),
    st.Page("views/resilience.py", title="Cassandra ante fallas", icon=":material/hub:", url_path="resiliencia"),
    st.Page("views/analytics.py", title="Analítica Spark", icon=":material/insights:", url_path="analitica"),
    st.Page("views/trace.py", title="Traza de un evento", icon=":material/route:", url_path="traza"),
]  # fmt: skip
navigation = st.navigation(pages, position="sidebar")
sidebar()
header()
navigation.run()
