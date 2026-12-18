"""Piezas visuales compartidas: estilos, etiquetas de procedencia, tarjetas y tema de Plotly.

Todo texto que viene de archivos o de Cassandra pasa por `html.escape` antes de entrar a HTML.
"""

from __future__ import annotations

import contextlib
import html
from collections.abc import Iterator
from decimal import Decimal

import plotly.graph_objects as go
import streamlit as st

# Paleta categórica validada (pasos oscuros). Revalidada sobre el fondo del rediseño #0B0C0F con
# validate_palette.js: CVD ΔE ≥ 8.4 entre adyacentes, contraste ≥ 3:1. El color sigue al activo,
# nunca a su posición en una lista.
ASSET_COLORS = {
    "BTC-USD": "#3987e5",
    "ETH-USD": "#9e5cad",  # violeta: el naranja anterior se confundía con el acento de falla
    "SOL-USD": "#199e70",
    "XRP-USD": "#c98500",
    "DOGE-USD": "#d55181",
}
ASSET_NAMES = {
    "BTC-USD": "Bitcoin",
    "ETH-USD": "Ethereum",
    "SOL-USD": "Solana",
    "XRP-USD": "XRP",
    "DOGE-USD": "Dogecoin",
}
# Identidad del deck «Dark Editorial» (docs/coinbase_monitor.pptx): fondo casi negro, tinta cálida
# y un solo acento bermellón con significado (falla, pendiente, lo que importa), nunca decorativo.
BG = "#0B0C0F"
SURFACE = "#14161B"
LINE = "#262A31"
INK = "#F3F0E8"
INK_2 = "#C9C5BC"
MUTED = "#9A9EA7"  # el gris más oscuro permitido para texto: más oscuro se pierde al proyectar
GRID = "rgba(243,240,232,0.07)"
AXIS = "rgba(243,240,232,0.22)"
ACCENT = "#FF6A3D"
CRIT = ACCENT  # falla y pendientes usan el acento: es lo que la página quiere que se vea
GOOD = "#3CCF5A"  # solo para el estado EN VIVO y el quórum confirmado en vivo
WARN = "#FAB219"
GOLD = "#D4AF37"  # solo VERIFICADO
PLOT_FONT = "'Source Sans', 'Source Sans Pro', system-ui, 'Segoe UI', Arial, sans-serif"
SERIF_FONT = "'Source Serif', 'Source Serif 4', Georgia, Cambria, serif"

CSS = """
<style>
/* Sin fuentes remotas: Source Serif, Source Sans y Source Code (OFL) vienen dentro de Streamlit y
   las sirve el propio servidor; así el tablero se ve igual en cualquier equipo y sin red. */
:root {
  --sans: "Source Sans", "Source Sans Pro", system-ui, "Segoe UI", Arial, sans-serif;
  --serif: "Source Serif", "Source Serif 4", Georgia, Cambria, serif;
  --mono: "Source Code Pro", "Cascadia Mono", Consolas, ui-monospace, monospace;
  --bg: #0B0C0F; --surface: #14161B; --surface-2: #1B1E24; --line: #262A31; --line-strong: #3A3F48;
  --ink: #F3F0E8; --ink-2: #C9C5BC; --muted: #9A9EA7; --accent: #FF6A3D; --gold: #D4AF37;
  --good: #3CCF5A; --warn: #FAB219; --crit: #FF6A3D; --crit-ink: #FF8A66; --good-ink: #5ED97A;
}
html, body, .stApp, .stMarkdown, button, input, textarea, select { font-family: var(--sans); }
code, pre, .mono, .stCode * { font-family: var(--mono) !important; }
.stApp { background: var(--bg); color: var(--ink); font-size: 17px; }
.stMarkdown p, .stMarkdown li { font-size: 1.05rem; line-height: 1.5; }
[data-testid="stHeader"] { background: var(--bg); border-bottom: 1px solid var(--line); }
[data-testid="stDecoration"] { display: none; }
[data-testid="stSidebar"] { background: #0F1114; border-right: 1px solid var(--line); }
.block-container { padding: 3.6rem 3.5rem 3rem !important; max-width: 1860px; }
h1, h2, h3, h4 { font-family: var(--serif) !important; letter-spacing: -0.01em; color: var(--ink) !important; }
h3 { font-size: 1.6rem !important; font-weight: 500 !important; margin: 0.4rem 0 0.2rem !important; }
h4 { font-size: 1.2rem !important; font-weight: 500 !important; color: var(--ink-2) !important; }
:focus-visible { outline: 2px solid var(--ink) !important; outline-offset: 2px; }

/* Navegación superior: discreta, numerada (es la secuencia de la demo). */
[data-testid="stTopNav"] a, [data-testid="stTopNav"] button { font-size: 1.02rem !important; }
[data-testid="stTopNav"] a p, [data-testid="stTopNav"] button p { font-size: 1.02rem !important; }

/* Banda superior: marca a la izquierda, modo y procedencia a la derecha. */
.cc-top { display:flex; justify-content:space-between; align-items:center; gap:24px; flex-wrap:wrap;
  padding: 2px 0 14px; margin-bottom: 18px; border-bottom:1px solid var(--line); }
.cc-top > .l { flex: 1 1 420px; min-width: 0; }
.cc-top > .r { flex: 0 1 auto; display:flex; flex-direction:column; align-items:flex-end; gap:4px; text-align:right; }
.cc-brand { font-family: var(--serif); font-size: 1.32rem; color: var(--ink); font-weight: 500; }
.cc-title { font-size: .95rem; color: var(--muted); margin-top: 1px; }
.cc-sub { color: var(--muted); font-size: .9rem; line-height:1.35; }
.cc-top .r .cc-sub { max-width: 70ch; }

/* Pregunta de la página y su respuesta: lo primero que se lee. */
.cc-q { font-family: var(--serif); font-size: 2.9rem; line-height: 1.08; font-weight: 450;
  color: var(--ink); letter-spacing: -0.015em; margin: 0 0 10px; }
.cc-q .n { color: var(--muted); font-size: 1.1rem; font-family: var(--sans); font-weight: 600;
  letter-spacing: .02em; display:block; margin-bottom: 6px; }
.cc-a { font-size: 1.28rem; line-height: 1.45; color: var(--ink-2); max-width: 112ch; margin: 0 0 22px; }
.cc-a b { color: var(--ink); font-weight: 600; }
.cc-lede { font-size: 1.28rem; line-height: 1.45; color: var(--ink-2); max-width: 112ch; margin: .2rem 0 1rem; }

/* Cifras protagonistas en serif, con su unidad pequeña al lado. */
.cc-fig { font-family: var(--serif); font-variant-numeric: lining-nums tabular-nums; color: var(--ink);
  font-weight: 450; line-height: 1; letter-spacing: -0.02em; }
.cc-fig.xl { font-size: 7.2rem; } .cc-fig.lg { font-size: 4.4rem; } .cc-fig.md { font-size: 2.6rem; }
.cc-fig.accent { color: var(--accent); }
.cc-fig small { font-family: var(--sans); font-size: 1rem; color: var(--muted); letter-spacing: 0; margin-left: 6px; font-weight: 500; }
.cc-figlabel { color: var(--ink-2); font-size: 1.02rem; margin-top: 6px; line-height: 1.35; }
.cc-h { font-family: var(--serif); font-size: 1.55rem; font-weight: 500; color: var(--ink); margin: 0 0 6px; }
.cc-hsub { color: var(--muted); font-size: .98rem; margin: -2px 0 10px; line-height: 1.4; }

.cc-pill { display:inline-flex; align-items:center; gap:8px; padding:5px 12px; border-radius:999px;
  border:1px solid var(--line-strong); font-size:.9rem; font-weight:650; letter-spacing:.04em;
  background: transparent; color: var(--ink); white-space:nowrap; font-family: var(--sans); }
.cc-pill .dot { width:10px; height:10px; border-radius:50%; flex:none; }
/* En las tarjetas de precio vivo la píldora («ALMACENADO hace 2 min») no debe salirse de la tarjeta. */
.cc-card.tight .cc-pill { font-size:.76rem; padding:3px 9px; gap:6px; letter-spacing:.02em; max-width:100%; }
.cc-card.tight .cc-pill small { font-size:.72rem; }
.cc-pill.live { border-color: rgba(60,207,90,.65); } .cc-pill.live .dot { background: var(--good); }
.cc-pill.connected { border-color: rgba(250,178,25,.6); } .cc-pill.connected .dot { background: var(--warn); border-radius:2px; }
.cc-pill.recorded { border-color: rgba(243,240,232,.45); } .cc-pill.recorded .dot { background: transparent; border:2px solid var(--ink); }
.cc-pill.verified { border-color: rgba(212,175,55,.7); color: var(--gold); } .cc-pill.verified .dot { background: var(--gold); transform: rotate(45deg); border-radius:1px; }
.cc-pill.down { border-color: rgba(255,106,61,.7); } .cc-pill.down .dot { background: var(--crit); border-radius:1px; }
.cc-pill.na { color: var(--muted); } .cc-pill.na .dot { background: var(--muted); }
.cc-pill small { font-weight:500; color: var(--ink-2); letter-spacing:0; font-size:.86rem; }

.cc-card { background: var(--surface); border:1px solid var(--line); border-radius:6px; padding:14px 16px; height:100%; }
.cc-card.tight { padding:12px 14px; }
.cc-card.bare { background: transparent; border: none; padding: 0; }
.cc-label { color: var(--ink-2); font-size:.95rem; font-weight:600; }
.cc-value { color: var(--ink); font-size:1.8rem; font-weight:500; font-family: var(--serif);
  font-variant-numeric: tabular-nums lining-nums; margin-top:3px; line-height:1.15; }
.cc-value.sm { font-size:1.35rem; }
.cc-value.accent { color: var(--accent); }
.cc-sub2 { color: var(--ink-2); font-size:.95rem; margin-top:4px; font-variant-numeric: tabular-nums; line-height:1.4; }
.cc-src { color: var(--muted); font-size:.875rem; margin-top:8px; line-height:1.45; }
.cc-src b { color: var(--ink-2); font-weight: 600; letter-spacing: .03em; }
.cc-src code { font-size:.86rem; color: var(--muted); background: transparent; padding:0; }
.cc-up { color: var(--good-ink); } .cc-down { color: var(--crit-ink); } .cc-flat { color: var(--ink-2); }
.cc-asset { display:flex; align-items:center; gap:8px; font-size:1rem; }
.cc-swatch { width:12px; height:12px; border-radius:2px; flex:none; }

/* Avisos: una línea con marca a la izquierda, sin caja pesada. */
.cc-banner { border-left:2px solid var(--line-strong); padding:4px 0 4px 14px; color: var(--ink-2);
  font-size:1rem; line-height:1.5; margin: 6px 0 16px; max-width: 120ch; }
.cc-banner.hist { border-left-color: var(--ink-2); }
.cc-banner.warn { border-left-color: var(--warn); }
.cc-banner.live { border-left-color: var(--good); }
.cc-banner.gold { border-left-color: var(--gold); }
.cc-banner.accent { border-left-color: var(--accent); }
.cc-banner b { color: var(--ink); }
.cc-na { border:1px dashed var(--line-strong); border-radius:6px; padding:12px 14px; color: var(--muted); font-size:.98rem; }

.cc-legend { display:flex; flex-direction:column; gap:12px; margin-top:10px; }
.cc-legend .d { color: var(--muted); font-size:.9rem; margin: 4px 0 0 4px; line-height:1.35; }
.cc-quorum { display:flex; flex-direction:column; align-items:center; gap:6px; margin-top:4px; }
.cc-quorum .bars { display:flex; gap:6px; }
.cc-quorum .bars span { width:28px; height:8px; border-radius:1px; background: rgba(243,240,232,0.16); }
.cc-quorum .bars span.on { background: var(--ink); }
.cc-quorum .v { font-size:1.02rem; font-weight:600; }
.cc-quorum .c { font-size:.9rem; color: var(--muted); }

.cc-flow { display:flex; align-items:stretch; gap:0; flex-wrap:wrap; margin: 6px 0 4px; }
.cc-node { background: var(--surface); border:1px solid var(--line); border-radius:6px; padding:11px 13px; min-width:140px; flex:1 1 140px; }
.cc-node .t { font-size:1rem; font-weight:600; color: var(--ink); }
.cc-node .d { font-size:.9rem; color: var(--muted); margin-top:3px; line-height:1.35; }
.cc-node .m { font-size:.95rem; color: var(--ink-2); margin-top:7px; font-variant-numeric: tabular-nums; }
.cc-node.hl { border-color: rgba(243,240,232,.45); }
.cc-arrow { display:flex; align-items:center; color: var(--muted); padding: 0 6px; font-size:1.05rem; }

.cc-tl { margin: 6px 0 2px; }
.cc-timeline { width:100%; height:auto; display:block; font-family: var(--sans); }
.cc-timeline .lab { fill: var(--ink); font-size:16px; font-weight:600; }
.cc-timeline .sub { fill: var(--muted); font-size:15px; }
.cc-timeline .exp { fill: var(--ink-2); font-size:16px; font-weight:600; }
.cc-timeline .note { fill: var(--crit-ink); font-size:15px; font-weight:600; }
.cc-timeline .gap { fill: var(--muted); font-size:15px; font-style:italic; }
.cc-timeline .val { fill: var(--crit-ink); font-size:16px; font-weight:650; }
.cc-timeline .big { fill: var(--ink); font-size:30px; font-weight:500; font-family: var(--serif); }
.cc-tl-key { display:flex; flex-wrap:wrap; gap:18px; color: var(--ink-2); font-size:.92rem; margin: 4px 0 0 4px; }
.cc-tl-key i { display:inline-block; width:18px; height:10px; border-radius:2px; margin-right:6px; vertical-align:middle; }
.cc-tl-key .k-up { background: var(--ink-2); }
.cc-tl-key .k-down { background: repeating-linear-gradient(45deg, var(--crit) 0 3px, rgba(255,106,61,.18) 3px 7px); }
.cc-tl-key .k-start { background: var(--warn); }
.cc-tl-key .k-pend { width:10px; height:10px; border-radius:50%; background: var(--crit); }
.cc-tl-key .k-cur { width:3px; height:14px; background: var(--ink); }

.cc-steps { display:flex; gap:6px; flex-wrap:wrap; margin: 8px 0 12px; }
.cc-step { flex:1 1 120px; border:1px solid var(--line); border-radius:4px; padding:8px 10px; background: transparent; }
.cc-step .n { font-size:.86rem; color: var(--muted); }
.cc-step .t { font-size:.92rem; color: var(--ink-2); font-weight:500; line-height:1.3; }
.cc-step.done { border-color: var(--line-strong); }
.cc-step.on { border-color: var(--ink); background: var(--surface); }
.cc-step.on .t { color: var(--ink); font-weight:600; }
.cc-step.off .t { color: var(--muted); text-decoration: line-through; }

.cc-ev { font-family: var(--mono); font-size:.88rem; color: var(--ink-2); background: var(--surface);
  border:1px solid var(--line); border-radius:4px; padding:10px 12px; white-space:pre-wrap; word-break:break-all; line-height:1.45; }
.cc-kv { width:100%; border-collapse:collapse; font-size:.96rem; }
.cc-kv td { border:none !important; border-bottom:1px solid var(--line) !important; padding:6px 6px; vertical-align:top; }
.cc-kv td:first-child { color: var(--muted); width:42%; padding-right:12px; }
.cc-kv td:last-child { color: var(--ink); font-variant-numeric: tabular-nums; overflow-wrap:anywhere; }

/* Controles de Streamlit con la misma voz: neutros, nunca con el acento. */
div[data-testid="stTabs"] button p { font-size:1.05rem; }
[data-testid="stExpander"] details { border-color: var(--line) !important; border-radius: 6px !important; background: transparent; }
[data-testid="stExpander"] summary p { font-size: 1.02rem; color: var(--ink-2); }
[data-testid="stWidgetLabel"] p { color: var(--muted); font-size: .95rem; }
/* El color primario es la tinta clara: el texto de los botones primarios va en el fondo oscuro. */
button[kind^="primary"] p, button[kind^="primary"] { color: var(--bg) !important; }
@media (prefers-reduced-motion: reduce) { * { transition: none !important; animation: none !important; } }
</style>
"""


def inject_css() -> None:
    # st.html con solo <style> no ocupa espacio en la página (st.markdown sí dejaba un hueco).
    st.html(CSS)


def esc(value: object) -> str:
    return html.escape(str(value), quote=True)


def pill(kind: str, label: str, detail: str = "") -> str:
    """Estado con punto de forma distinta por tipo + texto: nunca solo color."""
    extra = f" <small>{esc(detail)}</small>" if detail else ""
    return (
        f'<span class="cc-pill {kind}" role="status" aria-label="{esc(label)} {esc(detail)}">'
        f'<span class="dot" aria-hidden="true"></span>{esc(label)}{extra}</span>'
    )


def html_block(markup: str) -> None:
    st.markdown(markup, unsafe_allow_html=True)


def kpi(label: str, value: str, sub: str = "", source: str = "", value_class: str = "") -> str:
    sub_html = f'<div class="cc-sub2">{sub}</div>' if sub else ""
    src_html = f'<div class="cc-src">{source}</div>' if source else ""
    return (
        f'<div class="cc-card"><div class="cc-label">{esc(label)}</div>'
        f'<div class="cc-value {value_class}">{esc(value)}</div>{sub_html}{src_html}</div>'
    )


def source_note(path: str, *, kind: str = "recorded", when: str = "") -> str:
    """Pie de procedencia: archivo o consulta, más la marca HISTÓRICO / EN VIVO / VERIFICADO.

    `probe` es un diagnóstico de infraestructura de este ciclo (TCP, CQL): no es dato de mercado
    y nunca se rotula EN VIVO. `current` es una lectura correcta de este ciclo cuando la página no
    está EN VIVO (la cabecera manda: un pie nunca dice EN VIVO si ella no lo dice).
    """
    tag = {
        "recorded": "HISTÓRICO",
        "live": "EN VIVO",
        "verified": "VERIFICADO",
        "stale": "ÚLTIMO CONOCIDO",
        "probe": "SONDEO ACTUAL",
        "current": "LECTURA ACTUAL",
    }[kind]
    when_html = f" · {esc(when)}" if when else ""
    return f"<b>{tag}</b> · <code>{esc(path)}</code>{when_html}"


def banner(markup: str, kind: str = "hist") -> None:
    html_block(f'<div class="cc-banner {kind}">{markup}</div>')


def unavailable(title: str, reason: str) -> None:
    html_block(f'<div class="cc-na"><b>{esc(title)}</b> · no disponible: {esc(reason)}</div>')


@contextlib.contextmanager
def guard(title: str) -> Iterator[None]:
    """Aísla un panel: si su fuente falla, muestra el motivo y el resto del tablero sigue."""
    from dashboard.data import SourceMissing, describe_error

    try:
        yield
    except SourceMissing as exc:
        unavailable(title, str(exc))
    except Exception as exc:  # sin trazas en la interfaz: solo el tipo de error
        unavailable(title, describe_error(exc))


def kv_table(values: dict) -> str:
    rows = "".join(
        f"<tr><td>{esc(k)}</td><td>{esc('—' if v is None else v)}</td></tr>"
        for k, v in values.items()
    )
    return f'<table class="cc-kv">{rows}</table>'


def evidence(text: str) -> str:
    return f'<div class="cc-ev">{esc(text)}</div>'


def asset_label(product: str) -> str:
    color = ASSET_COLORS.get(product, MUTED)
    return (
        f'<span class="cc-asset"><span class="cc-swatch" style="background:{color}"></span>'
        f"<b>{esc(product.split('-')[0])}</b>"
        f'<span style="color:var(--muted);font-size:.88rem">{esc(ASSET_NAMES.get(product, ""))}</span></span>'
    )


def question(number: str, text: str, answer: str = "") -> str:
    """Pregunta central de la página (serif) y su respuesta en una frase (texto ya escapado)."""
    # El número de la página ya está en la navegación superior: aquí solo queda como aria-label.
    a = f'<p class="cc-a">{answer}</p>' if answer else ""
    label = f' aria-label="{esc(number)}: {esc(text)}"' if number else ""
    return f'<div class="cc-q" role="heading" aria-level="1"{label}>{esc(text)}</div>{a}'


def figure(value: str, label: str = "", *, size: str = "lg", tone: str = "", unit: str = "") -> str:
    """Cifra protagonista en serif con su rótulo debajo; `tone="accent"` solo para lo que falla."""
    unit_html = f"<small>{esc(unit)}</small>" if unit else ""
    label_html = f'<div class="cc-figlabel">{esc(label)}</div>' if label else ""
    return f'<div><div class="cc-fig {size} {tone}">{esc(value)}{unit_html}</div>{label_html}</div>'


def heading(text: str, sub: str = "") -> str:
    """Título de bloque (serif) con una línea opcional que dice cómo leerlo."""
    sub_html = f'<div class="cc-hsub">{esc(sub)}</div>' if sub else ""
    return f'<div class="cc-h">{esc(text)}</div>{sub_html}'


def style_fig(fig: go.Figure, *, height: int = 360, legend: bool = False) -> go.Figure:
    """Tema de proyección: rejilla tenue, ejes recesivos, texto ≥ 14 px, tipografía del tablero."""
    fig.update_layout(
        height=height,
        margin=dict(l=8, r=12, t=28, b=8),
        paper_bgcolor="rgba(0,0,0,0)",
        plot_bgcolor="rgba(0,0,0,0)",
        font=dict(family=PLOT_FONT, color=INK_2, size=15),
        hoverlabel=dict(
            bgcolor=SURFACE, bordercolor=AXIS, font=dict(family=PLOT_FONT, color=INK, size=15)
        ),
        showlegend=legend,
        legend=dict(orientation="h", yanchor="bottom", y=1.02, x=0, font=dict(size=14)),
        hovermode="x unified",
    )
    fig.update_xaxes(
        gridcolor=GRID, linecolor=AXIS, zeroline=False, tickfont=dict(color=MUTED, size=14)
    )
    fig.update_yaxes(
        gridcolor=GRID, linecolor=AXIS, zerolinecolor=AXIS, tickfont=dict(color=MUTED, size=14)
    )
    return fig


PLOTLY_CONFIG = {"displaylogo": False, "modeBarButtonsToRemove": ["lasso2d", "select2d"]}

# Ejes de hora: HH:MM cuando las marcas van cada minuto o más (captura de 12 min o 1 h) y HH:MM:SS
# cuando Plotly las pone cada pocos segundos (una grabación de 2 min): con «%H:%M» fijo, las marcas
# cada 10 s se leían «19:26 19:26 19:26…».
TIME_TICKSTOPS = [
    dict(dtickrange=[None, 59_999], value="%H:%M:%S"),  # marcas cada minuto exacto: HH:MM
    dict(dtickrange=[60_000, None], value="%H:%M"),
]


def chart(fig: go.Figure) -> None:
    st.plotly_chart(fig, width="stretch", config=PLOTLY_CONFIG)


def fmt_price(value: float | str | None) -> str:
    """Precio con decimales según magnitud (DOGE necesita 5, BTC 2)."""
    if value is None:
        return "—"
    # Un Decimal de Cassandra se formatea sin pasar por float.
    v = value if isinstance(value, Decimal) else float(value)
    digits = 2 if v >= 100 else 4 if v >= 1 else 5
    text = f"{v:,.{digits}f}"
    # Sin ceros de relleno más allá de 2 decimales: 73.2 es «$73.20», no «$73.2000».
    whole, _, frac = text.partition(".")
    frac = frac.rstrip("0").ljust(2, "0")
    return f"${whole}.{frac}"


def fmt_int(value: int | float) -> str:
    return f"{int(value):,}".replace(",", " ")


# --- Vista Spark por pregunta: navegación, conclusión y cifras clave ---------------------------
# CSS propio de la vista (se inyecta solo ahí con `st.html`, que con solo <style> no ocupa sitio).
# Los controles van en contenedores con clave (`st.container(key=...)` → `.st-key-<clave>`).
ANALYTICS_CSS = """<style>
/* Navegación de preguntas: segmentos sobrios, la elegida en tinta clara (nunca el acento). */
.st-key-an_nav [data-testid="stButtonGroup"] { gap: 6px; flex-wrap: wrap; }
.st-key-an_nav button { border: 1px solid var(--line) !important; border-radius: 4px !important;
  background: transparent !important; padding: 6px 14px !important; min-height: 0 !important; }
.st-key-an_nav button p { font-size: 1.02rem !important; color: var(--ink-2) !important; font-weight: 500; }
.st-key-an_nav button:hover { border-color: var(--line-strong) !important; }
.st-key-an_nav button[kind$="Active"], .st-key-an_nav button[aria-checked="true"] {
  background: var(--surface) !important; border-color: var(--ink) !important; }
.st-key-an_nav button[kind$="Active"] p, .st-key-an_nav button[aria-checked="true"] p {
  color: var(--ink) !important; font-weight: 650; }
/* Controles secundarios (modo, activo, frecuencia): más pequeños que la navegación. */
[class*="st-key-an_ctl"] button { padding: 3px 11px !important; min-height: 0 !important; border-radius: 4px !important; }
[class*="st-key-an_ctl"] button p { font-size: .95rem !important; }
[class*="st-key-an_ctl"] [data-testid="stWidgetLabel"] p { font-size: .9rem; }
.cc-scope { color: var(--muted); font-size: .9rem; margin: 2px 0 10px; font-variant-numeric: tabular-nums; }
.cc-aq { font-family: var(--serif); font-size: 1.85rem; line-height: 1.15; color: var(--ink);
  font-weight: 450; letter-spacing: -0.01em; margin: 4px 0 2px; }
.cc-aq-sub { color: var(--muted); font-size: .98rem; margin: 0 0 6px; line-height: 1.4; }
.cc-concl { font-size: 1.14rem; line-height: 1.5; color: var(--ink); border-left: 2px solid var(--ink-2);
  padding: 2px 0 2px 14px; margin: 6px 0 14px; }
.cc-kgrid { display: grid; grid-template-columns: 1fr 1fr; gap: 14px 18px; margin: 0 0 12px; }
.cc-k .v { font-family: var(--serif); font-size: 2.05rem; line-height: 1.05; color: var(--ink);
  font-variant-numeric: lining-nums tabular-nums; letter-spacing: -0.01em; }
.cc-k .v small { font-family: var(--sans); font-size: .9rem; color: var(--muted); margin-left: 4px; }
.cc-k .l { color: var(--ink-2); font-size: .92rem; margin-top: 3px; line-height: 1.3; }
.cc-k .s { color: var(--muted); font-size: .86rem; margin-top: 1px; line-height: 1.3; }
.cc-none { border: 1px dashed var(--line-strong); border-radius: 6px; padding: 14px 16px;
  color: var(--ink-2); font-size: 1rem; line-height: 1.45; }
.cc-none b { color: var(--ink); font-weight: 600; }
.cc-rank { width: 100%; border-collapse: collapse; font-size: .95rem; font-variant-numeric: tabular-nums; }
.cc-rank td { padding: 4px 6px; border-bottom: 1px solid var(--line); color: var(--ink-2); }
.cc-rank td.n { text-align: right; color: var(--ink); }
.cc-rank td.m { text-align: right; color: var(--muted); font-size: .88rem; }
.cc-method { color: var(--ink-2); font-size: .95rem; line-height: 1.5; }
.cc-method code { font-size: .9rem; }
</style>"""


def key_figures(items: list[tuple[str, str, str]], unit: dict[int, str] | None = None) -> str:
    """Rejilla de 2–4 cifras clave (valor, rótulo, detalle); todo texto se escapa."""
    unit = unit or {}
    cells = "".join(
        f'<div class="cc-k"><div class="v">{esc(v)}'
        + (f"<small>{esc(unit[i])}</small>" if i in unit else "")
        + f'</div><div class="l">{esc(label)}</div>'
        + (f'<div class="s">{keep_together(esc(sub))}</div>' if sub else "")
        + "</div>"
        for i, (v, label, sub) in enumerate(items)
    )
    return f'<div class="cc-kgrid">{cells}</div>'


def keep_together(markup: str) -> str:
    """«n = 72» y «ρ = 0.83» no se parten entre renglones (solo formato: espacios duros)."""
    for joint in (" = ", " &gt; ", " &lt; "):
        markup = markup.replace(joint, joint.replace(" ", "\u00a0"))
    return markup


def conclusion(text: str) -> str:
    """La frase de conclusión de una pregunta (texto plano de `claims.py`, se escapa aquí)."""
    return f'<div class="cc-concl">{keep_together(esc(text))}</div>'


def extra_invalid(name: str, reason: str) -> str:
    """Aviso neutro de un archivo auxiliar presente pero roto: se omite esa parte y el resto de la
    pregunta (con los datos centrales de Spark) sigue en pie; no es la caja de un panel caído."""
    return (
        f'<div class="cc-none"><b>{esc(name)}</b>: archivo inválido; se omite esta parte. '
        f"{esc(reason)}</div>"
    )


def not_in_run(title: str, reason: str) -> str:
    """Aviso neutro de un análisis que la grabación no trae (no es un panel caído)."""
    return (
        f'<div class="cc-none"><b>{esc(title)}</b>: no disponible para esta grabación. '
        f"{esc(reason)}</div>"
    )
