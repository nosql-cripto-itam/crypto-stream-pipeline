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

# Paleta categórica validada (pasos oscuros, ΔE CVD ≥ 8.4 entre adyacentes sobre #0f1726).
# El color sigue al activo, nunca a su posición en una lista.
ASSET_COLORS = {
    "BTC-USD": "#3987e5",
    "ETH-USD": "#d95926",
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
INK = "#e6eaf2"
INK_2 = "#aab4c5"
MUTED = "#7d8799"
GRID = "rgba(148,163,184,0.10)"
AXIS = "rgba(148,163,184,0.28)"
SURFACE = "#0f1726"
GOOD, WARN, CRIT = "#0ca30c", "#fab219", "#d03b3b"
ACCENT = "#6ea8fe"
GOLD = "#d4af37"

CSS = """
<style>
@import url('https://fonts.googleapis.com/css2?family=Inter:wght@400;500;600;700&family=JetBrains+Mono:wght@400;500&display=swap');
:root {
  --bg: #0a101d; --surface: #0f1726; --surface-2: #131d30; --line: rgba(148,163,184,0.14);
  --line-strong: rgba(148,163,184,0.26); --ink: #e6eaf2; --ink-2: #aab4c5; --muted: #7d8799;
  --accent: #6ea8fe; --gold: #d4af37; --good: #0ca30c; --good-ink: #3ccf5a; --warn: #fab219;
  --crit: #d03b3b; --crit-ink: #ff7b7b;
}
html, body, .stApp, .stMarkdown, button, input, textarea { font-family: 'Inter', system-ui, sans-serif; }
code, pre, .mono { font-family: 'JetBrains Mono', ui-monospace, monospace !important; }
.stApp { background: var(--bg); }
[data-testid="stSidebar"] { background: #0c1322; border-right: 1px solid var(--line); }
[data-testid="stHeader"] { background: transparent; }
.block-container { padding-top: 1.6rem; max-width: 1440px; }
h1, h2, h3 { letter-spacing: -0.01em; }
h2 { font-size: 1.25rem !important; font-weight: 600 !important; }
h3 { font-size: 1.02rem !important; font-weight: 600 !important; color: var(--ink) !important; }
h4 { font-size: .9rem !important; font-weight: 600 !important; color: var(--ink-2) !important; }

.cc-top { display:flex; justify-content:space-between; align-items:flex-end; gap:16px;
  flex-wrap:wrap; padding-bottom:14px; margin-bottom:18px; border-bottom:1px solid var(--line); }
.cc-top > .l { flex: 1 1 480px; min-width: 0; }
.cc-top > .r { flex: 0 1 auto; display:flex; flex-direction:column; align-items:flex-end; gap:4px; text-align:right; }
.cc-legend { display:flex; flex-direction:column; gap:10px; margin-top:10px; }
.cc-legend .d { color: var(--muted); font-size:.74rem; margin: 3px 0 0 4px; }
.cc-quorum { display:flex; flex-direction:column; align-items:center; gap:6px; margin-top:4px; }
.cc-quorum .bars { display:flex; gap:6px; }
.cc-quorum .bars span { width:26px; height:8px; border-radius:2px; background: rgba(148,163,184,0.18); }
.cc-quorum .bars span.on { background: var(--good); }
.cc-quorum .v { font-size:.84rem; font-weight:600; }
.cc-quorum .c { font-size:.72rem; color: var(--muted); letter-spacing:.06em; }
.cc-brand { font-size:.72rem; letter-spacing:.18em; text-transform:uppercase; color:var(--gold); font-weight:600; }
.cc-title { font-size:1.55rem; font-weight:650; color:var(--ink); margin-top:2px; }
.cc-sub { color:var(--muted); font-size:.86rem; margin-top:2px; }

.cc-pill { display:inline-flex; align-items:center; gap:8px; padding:6px 12px; border-radius:999px;
  border:1px solid var(--line-strong); font-size:.78rem; font-weight:600; letter-spacing:.04em;
  background: var(--surface); color: var(--ink); white-space:nowrap; }
.cc-pill .dot { width:9px; height:9px; border-radius:50%; flex:none; }
.cc-pill.live { border-color: rgba(12,163,12,.55); } .cc-pill.live .dot { background: var(--good); }
.cc-pill.connected { border-color: rgba(250,178,25,.5); } .cc-pill.connected .dot { background: var(--warn); border-radius:2px; }
.cc-pill.recorded { border-color: rgba(110,168,254,.45); } .cc-pill.recorded .dot { background: transparent; border:2px solid var(--accent); }
.cc-pill.verified { border-color: rgba(212,175,55,.55); } .cc-pill.verified .dot { background: var(--gold); transform: rotate(45deg); border-radius:1px; }
.cc-pill.down { border-color: rgba(208,59,59,.6); } .cc-pill.down .dot { background: var(--crit); border-radius:1px; }
.cc-pill.na { color: var(--muted); } .cc-pill.na .dot { background: var(--muted); }
.cc-pill small { font-weight:500; color: var(--ink-2); letter-spacing:0; }

.cc-card { background: var(--surface); border:1px solid var(--line); border-radius:12px; padding:14px 16px; height:100%; }
.cc-card.tight { padding:10px 12px; }
.cc-label { color: var(--muted); font-size:.72rem; letter-spacing:.08em; text-transform:uppercase; font-weight:600; }
.cc-value { color: var(--ink); font-size:1.45rem; font-weight:650; font-variant-numeric: tabular-nums; margin-top:4px; line-height:1.15; }
.cc-value.sm { font-size:1.1rem; }
.cc-sub2 { color: var(--ink-2); font-size:.8rem; margin-top:4px; font-variant-numeric: tabular-nums; }
.cc-src { color: var(--muted); font-size:.72rem; margin-top:8px; }
.cc-src code { font-size:.7rem; color: var(--ink-2); background: transparent; padding:0; }
.cc-up { color: var(--good-ink); } .cc-down { color: var(--crit-ink); } .cc-flat { color: var(--ink-2); }
.cc-asset { display:flex; align-items:center; gap:8px; }
.cc-swatch { width:10px; height:10px; border-radius:3px; flex:none; }
.cc-banner { border:1px solid var(--line-strong); border-left:3px solid var(--accent); background: var(--surface);
  border-radius:10px; padding:10px 14px; color: var(--ink-2); font-size:.86rem; margin: 4px 0 14px; }
.cc-banner.hist { border-left-color: var(--accent); }
.cc-banner.warn { border-left-color: var(--warn); }
.cc-banner.live { border-left-color: var(--good); }
.cc-banner.gold { border-left-color: var(--gold); }
.cc-banner b { color: var(--ink); }
.cc-na { border:1px dashed var(--line-strong); border-radius:10px; padding:12px 14px; color: var(--muted); font-size:.85rem; }

.cc-flow { display:flex; align-items:stretch; gap:0; flex-wrap:wrap; margin: 6px 0 4px; }
.cc-node { background: var(--surface); border:1px solid var(--line); border-radius:10px; padding:10px 12px; min-width:128px; flex:1 1 128px; }
.cc-node .t { font-size:.82rem; font-weight:600; color: var(--ink); }
.cc-node .d { font-size:.74rem; color: var(--muted); margin-top:2px; }
.cc-node .m { font-size:.8rem; color: var(--ink-2); margin-top:6px; font-variant-numeric: tabular-nums; }
.cc-node.hl { border-color: rgba(212,175,55,.5); }
.cc-arrow { display:flex; align-items:center; color: var(--muted); padding: 0 6px; font-size:1rem; }

.cc-steps { display:flex; gap:6px; flex-wrap:wrap; margin: 8px 0 12px; }
.cc-step { flex:1 1 110px; border:1px solid var(--line); border-radius:8px; padding:7px 9px; background: var(--surface); }
.cc-step .n { font-size:.66rem; color: var(--muted); letter-spacing:.08em; }
.cc-step .t { font-size:.78rem; color: var(--ink-2); font-weight:500; }
.cc-step.done { border-color: rgba(110,168,254,.35); }
.cc-step.on { border-color: var(--gold); background: var(--surface-2); }
.cc-step.on .t { color: var(--ink); font-weight:600; }
.cc-step.off .t { color: var(--muted); text-decoration: line-through; }

.cc-ev { font-family:'JetBrains Mono', monospace; font-size:.74rem; color: var(--ink-2); background:#0b1322;
  border:1px solid var(--line); border-radius:8px; padding:10px 12px; white-space:pre-wrap; word-break:break-all; }
.cc-kv { width:100%; border-collapse:collapse; font-size:.8rem; }
.cc-kv td { border-bottom:1px solid var(--line); padding:5px 6px; vertical-align:top; }
.cc-kv td:first-child { color: var(--muted); font-family:'JetBrains Mono', monospace; font-size:.72rem; width:1%; white-space:nowrap; padding-right:14px; }
.cc-kv td:last-child { color: var(--ink); font-family:'JetBrains Mono', monospace; font-size:.76rem; word-break:break-all; }
div[data-testid="stTabs"] button p { font-size:.86rem; }
</style>
"""


def inject_css() -> None:
    st.markdown(CSS, unsafe_allow_html=True)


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
    """Pie de procedencia: archivo o consulta, más la marca HISTÓRICO / EN VIVO / VERIFICADO."""
    tag = {
        "recorded": "HISTÓRICO",
        "live": "EN VIVO",
        "verified": "VERIFICADO",
        "stale": "ÚLTIMO CONOCIDO",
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
        f'<span style="color:var(--muted);font-size:.8rem">{esc(ASSET_NAMES.get(product, ""))}</span></span>'
    )


def style_fig(fig: go.Figure, *, height: int = 360, legend: bool = False) -> go.Figure:
    """Tema oscuro sobrio: rejilla tenue, ejes recesivos, tipografía del tablero."""
    fig.update_layout(
        height=height,
        margin=dict(l=8, r=12, t=28, b=8),
        paper_bgcolor="rgba(0,0,0,0)",
        plot_bgcolor="rgba(0,0,0,0)",
        font=dict(family="Inter, system-ui, sans-serif", color=INK_2, size=12),
        hoverlabel=dict(
            bgcolor="#141e33", bordercolor=AXIS, font=dict(family="Inter", color=INK, size=12)
        ),
        showlegend=legend,
        legend=dict(orientation="h", yanchor="bottom", y=1.02, x=0, font=dict(size=11)),
        hovermode="x unified",
    )
    fig.update_xaxes(
        gridcolor=GRID, linecolor=AXIS, zeroline=False, tickfont=dict(color=MUTED, size=11)
    )
    fig.update_yaxes(
        gridcolor=GRID, linecolor=AXIS, zerolinecolor=AXIS, tickfont=dict(color=MUTED, size=11)
    )
    return fig


PLOTLY_CONFIG = {"displaylogo": False, "modeBarButtonsToRemove": ["lasso2d", "select2d"]}


def chart(fig: go.Figure) -> None:
    st.plotly_chart(fig, width="stretch", config=PLOTLY_CONFIG)


def fmt_price(value: float | str | None) -> str:
    """Precio con decimales según magnitud (DOGE necesita 5, BTC 2)."""
    if value is None:
        return "—"
    # Un Decimal de Cassandra se formatea sin pasar por float.
    v = value if isinstance(value, Decimal) else float(value)
    digits = 2 if v >= 100 else 4 if v >= 1 else 5
    return f"${v:,.{digits}f}"


def fmt_int(value: int | float) -> str:
    return f"{int(value):,}".replace(",", " ")
