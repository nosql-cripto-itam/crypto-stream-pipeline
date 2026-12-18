"""Monitor de mercado cripto: tablero de demostración del pipeline Coinbase → Cassandra → Spark.

Arranque: `bash scripts/dashboard.sh` (equivale a `uv run --group dashboard streamlit run
dashboard/app.py`). Solo lectura: no hay controles que escriban, detengan nodos ni ejecuten replay.
La única excepción es opt-in: con `bash scripts/dashboard.sh grabar` (CB_DASHBOARD_RECORDING=1),
01 · Mercado puede lanzar una grabación de duración fija (`dashboard/recording.py`).
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:  # Streamlit solo agrega la carpeta del script
    sys.path.insert(0, str(ROOT))

import streamlit as st  # noqa: E402

from dashboard import components as ui  # noqa: E402
from dashboard import data, recording, runtime  # noqa: E402

st.set_page_config(
    page_title="Monitor de mercado cripto",
    page_icon="◆",
    layout="wide",
    # La barra lateral (interruptor de grabado y leyenda) queda a un clic del chevron del
    # encabezado: la pantalla proyectada es para el contenido.
    initial_sidebar_state="collapsed",
)
ui.inject_css()

# El tablero está pensado para 127.0.0.1. Si alguien lo arranca de otra forma, se avisa a la vista.
if st.get_option("server.address") not in ("127.0.0.1", "localhost", "::1"):
    ui.banner(
        "<b>Aviso:</b> el servidor no está limitado a 127.0.0.1. Arráncalo con "
        "<code>bash scripts/dashboard.sh</code>.",
        "warn",
    )


def sidebar() -> None:
    # La fecha es la de la corrida elegida en esta sesión (la que leen Mercado, Spark y Traza).
    try:
        capture_day = f" ({runtime.capture(runtime.bundle()).start:%Y-%m-%d})"
    except Exception:  # la leyenda no depende de que la evidencia cargue
        capture_day = ""
    # La traza también es la de la corrida elegida (o ninguna: una grabación corta no la trae).
    try:
        trace_md = data.resolve(runtime.bundle()).trace_md
        verified = (
            f"traza de {data.rel(trace_md)}"
            if trace_md is not None
            else "esta corrida no tiene traza verificada"
        )
    except Exception:
        verified = "traza verificada de la corrida elegida"
    # Antes del toggle: fija el valor inicial de la sesión (CB_DASHBOARD_RECORDED=1 → grabado).
    # Si el widget se crea primero, deja la clave en False y el lanzador «grabado» no tiene efecto.
    runtime.forced_recorded()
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
            f'<div>{ui.pill("live", "EN VIVO")}<div class="d">estado del colector ≤15 s, ticks ≤30 s que declaran esa corrida y lectura actual correcta</div></div>'
            f'<div>{ui.pill("connected", "CONECTADO")}<div class="d">Cassandra responde, pero falta una señal de EN VIVO (estado del colector, ticks de su corrida o lectura actual)</div></div>'
            f'<div>{ui.pill("recorded", "HISTÓRICO / GRABADO")}<div class="d">evidencia versionada de la corrida elegida{capture_day}; Resiliencia muestra siempre el experimento histórico</div></div>'
            f'<div>{ui.pill("verified", "VERIFICADO")}<div class="d">{ui.esc(verified)}</div></div>'
            "</div>"
        )
        roles = (
            "Roles: <code>cb_monitor</code> (estado) y <code>cb_analytics</code> (lecturas "
            "puntuales). Nunca <code>cb_admin</code>. Servidor en 127.0.0.1."
        )
        if recording.enabled():
            access = (
                "<b>Grabación habilitada</b> (<code>CB_DASHBOARD_RECORDING=1</code>): "
                "01 · Mercado puede lanzar <code>cb collect</code>, que escribe en Cassandra con "
                "el rol de ingesta de <code>.env</code>. Todo lo demás es de solo lectura. "
            )
        else:
            access = "Solo lectura. "
        ui.html_block(f'<div class="cc-src" style="margin-top:18px">{access}{roles}</div>')


# Numeradas porque son la secuencia de la demo; las rutas no cambian (guiones y evidencia las usan).
pages = [
    st.Page("views/market.py", title="01  Mercado", url_path="mercado", default=True),
    st.Page("views/resilience.py", title="02  Resiliencia", url_path="resiliencia"),
    st.Page("views/analytics.py", title="03  Spark", url_path="analitica"),
    st.Page("views/trace.py", title="04  Trazabilidad", url_path="traza"),
]  # fmt: skip
navigation = st.navigation(pages, position="top")
sidebar()
navigation.run()  # cada página abre con `shell.page_top` (cabecera y paneles vivos juntos)
