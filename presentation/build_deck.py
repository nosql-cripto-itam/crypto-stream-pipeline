# ruff: noqa: E501, RUF001
"""Genera presentation/coinbase_monitor.pptx (16:9, 12 diapositivas) a partir de numbers.json.

Uso (desde la raíz del repositorio, sin tocar las dependencias del proyecto):

    uv run --with python-pptx python presentation/build_deck.py

Todas las cifras salen de presentation/numbers.json para que una sola edición actualice la
presentación. Las gráficas se toman de docs/img/ si existen; si no, se dibuja un recuadro
«Resultado pendiente de ejecución». Así el mismo comando sirve antes y después de correr Spark.
"""

from __future__ import annotations

import glob
import json
import math
from itertools import pairwise
from pathlib import Path

from pptx import Presentation
from pptx.chart.data import CategoryChartData
from pptx.dml.color import RGBColor
from pptx.enum.chart import XL_CHART_TYPE, XL_LABEL_POSITION
from pptx.enum.shapes import MSO_CONNECTOR, MSO_SHAPE
from pptx.enum.text import MSO_ANCHOR, PP_ALIGN
from pptx.oxml.ns import qn
from pptx.util import Inches, Pt

ROOT = Path(__file__).resolve().parent.parent
HERE = Path(__file__).resolve().parent
OUT = HERE / "coinbase_monitor.pptx"
NUM = json.loads((HERE / "numbers.json").read_text(encoding="utf-8"))

# Paleta: fondo oscuro, oro sobrio para cifras clave y azul para flujo de datos.
BG = RGBColor(0x0B, 0x12, 0x20)
CARD = RGBColor(0x13, 0x1D, 0x33)
CARD2 = RGBColor(0x1A, 0x27, 0x44)
LINE = RGBColor(0x2A, 0x3A, 0x5C)
TEXT = RGBColor(0xE8, 0xEC, 0xF3)
MUTED = RGBColor(0x9A, 0xA8, 0xC0)
GOLD = RGBColor(0xD4, 0xA7, 0x2C)
BLUE = RGBColor(0x3B, 0x82, 0xF6)
GREEN = RGBColor(0x34, 0xC7, 0x85)
AMBER = RGBColor(0xE8, 0x9B, 0x3A)
FONT = "Arial"  # métrica idéntica a Liberation Sans: la revisión de ajuste de texto es fiable

W, H = 13.333, 7.5
PENDING = "pendiente"


# ---------------------------------------------------------------- cifras
def get(path: str):
    """Lee una cifra por ruta con puntos; devuelve None si falta o está pendiente."""
    node = NUM
    for part in path.split("."):
        if not isinstance(node, dict) or part not in node:
            return None
        node = node[part]
    if node is None or (isinstance(node, str) and node.strip().lower() == PENDING):
        return None
    return node


def fmt(path: str, suffix: str = "", decimals: int | None = None) -> str:
    """Formatea una cifra (separador de miles con coma, como en México) o «pendiente»."""
    value = get(path)
    if value is None:
        return PENDING
    if isinstance(value, bool):
        return str(value)
    if isinstance(value, int):
        return f"{value:,}{suffix}"
    if isinstance(value, float):
        d = 1 if decimals is None else decimals
        return f"{value:,.{d}f}{suffix}"
    return f"{value}{suffix}"


def is_pending(text: str) -> bool:
    # Solo el marcador en sí («pendiente», «pendiente de 3»…); «0 pendientes» es una cifra real.
    return text.strip().lower().startswith(PENDING)


# ---------------------------------------------------------------- primitivas
def _fill(shape, color, line=None, line_w=0.75):
    shape.fill.solid()
    shape.fill.fore_color.rgb = color
    if line is None:
        shape.line.fill.background()
    else:
        shape.line.color.rgb = line
        shape.line.width = Pt(line_w)
    shape.shadow.inherit = False


def box(
    slide,
    x,
    y,
    w,
    h,
    color=CARD,
    line=None,
    radius=0.08,
    shape=MSO_SHAPE.ROUNDED_RECTANGLE,
    name=None,
):
    shp = slide.shapes.add_shape(shape, Inches(x), Inches(y), Inches(w), Inches(h))
    _fill(shp, color, line)
    if shape == MSO_SHAPE.ROUNDED_RECTANGLE:
        shp.adjustments[0] = radius
    if name:
        shp.name = name
    shp.text_frame.text = ""
    return shp


def _bullet(paragraph, char="•", color=GOLD):
    pPr = paragraph._p.get_or_add_pPr()
    pPr.set("marL", str(Inches(0.22)))
    pPr.set("indent", str(-Inches(0.22)))
    for tag in ("a:buClr", "a:buFont", "a:buChar", "a:buNone"):
        for el in pPr.findall(qn(tag)):
            pPr.remove(el)
    clr = pPr.makeelement(qn("a:buClr"), {})
    srgb = clr.makeelement(qn("a:srgbClr"), {"val": str(color)})
    clr.append(srgb)
    pPr.append(clr)
    pPr.append(pPr.makeelement(qn("a:buFont"), {"typeface": FONT}))
    pPr.append(pPr.makeelement(qn("a:buChar"), {"char": char}))


def text(
    slide,
    x,
    y,
    w,
    h,
    paras,
    size=16,
    color=TEXT,
    bold=False,
    align=PP_ALIGN.LEFT,
    anchor=MSO_ANCHOR.TOP,
    margin=0.0,
    space_after=4,
    name=None,
    line_spacing=None,
):
    """Caja de texto. `paras` es str o lista de str/dict(text, size, color, bold, italic, bullet)."""
    tb = slide.shapes.add_textbox(Inches(x), Inches(y), Inches(w), Inches(h))
    if name:
        tb.name = name
    tf = tb.text_frame
    tf.word_wrap = True
    tf.auto_size = None
    for side in ("left", "right", "top", "bottom"):
        setattr(tf, f"margin_{side}", Inches(margin))
    tf.vertical_anchor = anchor
    if isinstance(paras, str):
        paras = [paras]
    for i, item in enumerate(paras):
        spec = {"text": item} if isinstance(item, str) else dict(item)
        p = tf.paragraphs[0] if i == 0 else tf.add_paragraph()
        p.alignment = spec.get("align", align)
        p.space_after = Pt(spec.get("space_after", space_after))
        if line_spacing:
            p.line_spacing = line_spacing
        runs = spec.get("runs") or [spec]
        for r in runs:
            run = p.add_run()
            run.text = r["text"]
            f = run.font
            f.name = FONT
            f.size = Pt(r.get("size", spec.get("size", size)))
            f.bold = r.get("bold", spec.get("bold", bold))
            f.italic = r.get("italic", spec.get("italic", False))
            c = r.get("color", spec.get("color", color))
            if is_pending(r["text"]) and "color" not in r and "color" not in spec:
                c = AMBER
            f.color.rgb = c
        if spec.get("bullet"):
            _bullet(p)
    return tb


def arrow(slide, x1, y1, x2, y2, color=BLUE, width=1.75, begin=None, end=None, dashed=False):
    """Conector recto con punta de flecha; si se dan figuras, queda pegado a ellas (editable)."""
    con = slide.shapes.add_connector(
        MSO_CONNECTOR.STRAIGHT, Inches(x1), Inches(y1), Inches(x2), Inches(y2)
    )
    if begin is not None:
        con.begin_connect(*begin)
    if end is not None:
        con.end_connect(*end)
    con.line.color.rgb = color
    con.line.width = Pt(width)
    ln = con.line._get_or_add_ln()
    if dashed:
        ln.append(ln.makeelement(qn("a:prstDash"), {"val": "dash"}))
    ln.append(ln.makeelement(qn("a:tailEnd"), {"type": "triangle", "w": "med", "len": "med"}))
    return con


def badge(slide, x, y, label, d=0.5, color=GOLD, fg=BG, size=14):
    """Círculo numerado: el motivo visual que se repite en todas las diapositivas."""
    c = slide.shapes.add_shape(MSO_SHAPE.OVAL, Inches(x), Inches(y), Inches(d), Inches(d))
    _fill(c, color)
    tf = c.text_frame
    for side in ("left", "right", "top", "bottom"):
        setattr(tf, f"margin_{side}", 0)
    tf.vertical_anchor = MSO_ANCHOR.MIDDLE
    p = tf.paragraphs[0]
    p.alignment = PP_ALIGN.CENTER
    r = p.add_run()
    r.text = label
    r.font.name = FONT
    r.font.size = Pt(size)
    r.font.bold = True
    r.font.color.rgb = fg
    return c


STATUS_STYLE = {
    "verificado": (GREEN, "verificado"),
    "passed": (GREEN, "verificado"),
    "parcial": (AMBER, "parcial"),
    "partial": (AMBER, "parcial"),
    "pendiente": (MUTED, "pendiente"),
    "pending": (MUTED, "pendiente"),
    "failed": (RGBColor(0xE5, 0x48, 0x4D), "falló"),
}


def pill(slide, x, y, status, w=1.25, h=0.32):
    color, label = STATUS_STYLE.get(str(status).lower(), (MUTED, str(status)))
    p = box(slide, x, y, w, h, color=CARD2, line=color, radius=0.5)
    tf = p.text_frame
    for side in ("left", "right", "top", "bottom"):
        setattr(tf, f"margin_{side}", 0)
    tf.vertical_anchor = MSO_ANCHOR.MIDDLE
    par = tf.paragraphs[0]
    par.alignment = PP_ALIGN.CENTER
    r = par.add_run()
    r.text = label
    r.font.name = FONT
    r.font.size = Pt(11)
    r.font.bold = True
    r.font.color.rgb = color
    return p


def stat(slide, x, y, w, value, label, value_color=GOLD, size=40):
    shown_color = AMBER if is_pending(value) else value_color
    shown_size = 22 if is_pending(value) else size
    text(
        slide,
        x,
        y,
        w,
        0.8,
        [{"text": value, "size": shown_size, "bold": True, "color": shown_color}],
        anchor=MSO_ANCHOR.BOTTOM,
    )
    text(slide, x, y + 0.85, w, 0.6, label, size=12, color=MUTED)


IMAGE_BOTTOM = [0.0]  # borde inferior (pulgadas) de la última imagen o marcador


def image_or_placeholder(slide, patterns, x, y, w, h, alt):
    """Inserta la primera imagen que coincida con los patrones; si no hay, un recuadro pendiente."""
    for pattern in patterns or []:
        hits = sorted(glob.glob(str(ROOT / pattern)))
        if hits:
            pic = slide.shapes.add_picture(hits[0], Inches(x), Inches(y), width=Inches(w))
            if pic.height > Inches(h):
                ratio = Inches(h) / pic.height
                pic.height = Inches(h)
                pic.width = int(pic.width * ratio)
            pic.left = int(Inches(x) + (Inches(w) - pic.width) / 2)
            pic.top = int(Inches(y))  # arriba: el hallazgo queda pegado a su gráfica
            pic._element.nvPicPr.cNvPr.set("descr", alt)
            IMAGE_BOTTOM[0] = y + pic.height / 914400
            return Path(hits[0]).relative_to(ROOT).as_posix()
    ph = box(slide, x, y, w, h, color=CARD, line=LINE, radius=0.04)
    ph.line.dash_style = 4  # guiones: deja claro que es un hueco, no un resultado
    text(
        slide,
        x,
        y,
        w,
        h,
        [
            {
                "text": "Resultado pendiente de ejecución",
                "size": 14,
                "bold": True,
                "color": AMBER,
                "align": PP_ALIGN.CENTER,
            },
            {"text": alt, "size": 11, "color": MUTED, "align": PP_ALIGN.CENTER},
        ],
        anchor=MSO_ANCHOR.MIDDLE,
        margin=0.15,
    )
    IMAGE_BOTTOM[0] = y + h
    return None


# ---------------------------------------------------------------- marco común
prs = Presentation()
prs.slide_width = Inches(W)
prs.slide_height = Inches(H)
BLANK = prs.slide_layouts[6]
SLIDES: list = []


def new_slide(kicker: str, title: str, notes: str):
    s = prs.slides.add_slide(BLANK)
    s.background.fill.solid()
    s.background.fill.fore_color.rgb = BG
    n = len(prs.slides._sldIdLst)
    if kicker:
        text(
            s,
            0.6,
            0.35,
            9.0,
            0.35,
            [{"text": kicker.upper(), "size": 12, "bold": True, "color": GOLD}],
            name="Kicker",
        )
        text(s, 0.6, 0.68, 12.1, 0.8, [{"text": title, "size": 32, "bold": True}], name="Título")
    text(
        s,
        0.6,
        7.0,
        8.0,
        0.3,
        "Monitor cripto en tiempo real · BDNR ITAM · Otoño 2026",
        size=10,
        color=MUTED,
        name="Pie",
    )
    text(
        s,
        11.73,
        7.0,
        1.0,
        0.3,
        f"{n:02d}",
        size=10,
        color=MUTED,
        align=PP_ALIGN.RIGHT,
        name="Número",
    )
    s.notes_slide.notes_text_frame.text = notes
    SLIDES.append(s)
    return s


sonda_rate = fmt("sonda.eventos_por_s")
sonda_n = fmt("sonda.tickers_validos")

# ---------------------------------------------------------------- 1 Portada
s = new_slide(
    "",
    "",
    (
        "Buenas tardes. Presentamos un monitor de mercado cripto en tiempo real. "
        "Tomamos el feed público de Coinbase, lo guardamos en un clúster Cassandra de tres nodos "
        "y lo transformamos con Spark en información útil: volatilidad, correlación, saltos, "
        "liquidez y tendencia. La idea central es que cada cifra del análisis se puede rastrear "
        "hasta el evento crudo que la originó."
    ),
)
text(
    s,
    0.9,
    1.2,
    8,
    0.4,
    [
        {
            "text": "PROYECTO FINAL · BASES DE DATOS NO RELACIONALES",
            "size": 13,
            "bold": True,
            "color": GOLD,
        }
    ],
)
text(
    s,
    0.9,
    1.75,
    11.5,
    1.9,
    [{"text": "Monitor de mercado cripto en tiempo real", "size": 48, "bold": True}],
    line_spacing=0.95,
)
text(
    s,
    0.9,
    3.55,
    11.5,
    0.6,
    "Del evento crudo de Coinbase a información estratégica, con trazabilidad",
    size=20,
    color=MUTED,
)
chips = ["Coinbase WS", "Colector Python", "Cassandra ×3", "Spark 3.5", "Parquet", "Análisis"]
cx = 0.9
prev = None
for i, label in enumerate(chips):
    wch = 1.72
    c = box(
        s,
        cx,
        4.55,
        wch,
        0.55,
        color=CARD2 if i % 2 else CARD,
        line=BLUE if i in (2, 3) else LINE,
        radius=0.5,
        name=f"Etapa {label}",
    )
    text(
        s,
        cx,
        4.55,
        wch,
        0.55,
        [{"text": label, "size": 13, "bold": True, "align": PP_ALIGN.CENTER}],
        anchor=MSO_ANCHOR.MIDDLE,
    )
    if prev is not None:
        arrow(s, 0, 0, 0, 0, begin=(prev, 3), end=(c, 1), width=1.25)
    prev = c
    cx += wch + 0.24
text(
    s,
    0.9,
    5.65,
    11.5,
    0.9,
    [
        {"text": NUM["equipo"], "size": 16, "bold": True},
        {"text": f"{NUM['curso']} · Prof. {NUM['profesor']}", "size": 13, "color": MUTED},
    ],
)

# ---------------------------------------------------------------- 2 Problema
s = new_slide(
    "01 · Problema de negocio",
    "El mercado cripto no cierra y cambia cada segundo",
    (
        "El mercado cripto opera 24 horas, 7 días a la semana. Un analista o una mesa de riesgo necesita "
        "responder cuatro preguntas: qué activo es más volátil, si los activos se mueven juntos, cuándo "
        "ocurre un salto anómalo y qué tan caro es operar, es decir, el spread. Para responderlas hace "
        "falta capturar el flujo continuo sin perder eventos en silencio, guardarlo en una base que "
        "escale en escrituras y procesarlo de forma reproducible. Ese es el sistema que construimos."
    ),
)
cards = [
    ("1", "Riesgo", "¿Qué activo es más volátil y cuándo?"),
    ("2", "Diversificación", "¿Se mueven juntos BTC, ETH, SOL, XRP y DOGE?"),
    ("3", "Alertas", "¿Cuándo hay un salto de precio anómalo?"),
    ("4", "Costo de operar", "¿Qué tan amplio es el spread bid-ask?"),
]
cw, gap = 2.8, 0.3
for i, (n, head, body) in enumerate(cards):
    x = 0.6 + i * (cw + gap)
    box(s, x, 1.85, cw, 2.6, color=CARD, name=f"Pregunta {n}")
    badge(s, x + 0.3, 2.15, n)
    text(s, x + 0.3, 2.85, cw - 0.6, 0.45, [{"text": head, "size": 20, "bold": True}])
    text(s, x + 0.3, 3.35, cw - 0.6, 1.0, body, size=15, color=MUTED)
box(s, 0.6, 4.85, 12.1, 1.45, color=CARD2, name="Requisito técnico")
text(
    s,
    0.95,
    4.85,
    11.4,
    1.45,
    [
        {"text": "Lo que exige técnicamente", "size": 18, "bold": True, "color": GOLD},
        {
            "text": "Ingesta continua sin pérdida silenciosa · base distribuida optimizada para escrituras de "
            "series de tiempo · procesamiento analítico reproducible · cada cifra rastreable a su "
            "evento crudo",
            "size": 16,
        },
    ],
    anchor=MSO_ANCHOR.MIDDLE,
)

# ---------------------------------------------------------------- 3 Fuente
s = new_slide(
    "02 · Fuente de datos",
    "Coinbase Exchange: stream real validado en vivo",
    (
        "La fuente es el WebSocket público de Coinbase Exchange, canales ticker y heartbeat, sin "
        "autenticación. Cada ticker trae 17 claves: 16 atributos más el campo type. Antes de diseñar "
        f"la base hicimos una sonda real de {fmt('sonda.duracion_min')} minutos, el "
        f"{NUM['sonda']['ventana']}, con cinco productos. Recibimos {sonda_n} tickers válidos, "
        f"{sonda_rate} eventos por segundo, con una sola conexión, cero reconexiones y cero huecos "
        "en la secuencia de trade_id por producto. BTC domina el flujo. La latencia mediana de "
        f"recepción fue {fmt('sonda.latencia_p50_ms', ' ms')}, pero incluye el desfase del reloj local, "
        "que no comparamos contra NTP. Esto cumple de sobra el mínimo de 10 atributos y 1 evento por "
        "segundo. Ojo: la sonda certifica la entrega a nuestro cliente, no la ausencia de pérdida "
        "aguas arriba."
    ),
)
stats = [
    (sonda_n, "tickers válidos en 10 min"),
    (fmt("sonda.eventos_por_s", " ev/s"), "eventos por segundo"),
    (fmt("sonda.atributos_por_ticker"), "atributos por ticker (17 claves)"),
    (fmt("sonda.huecos_trade_id"), "huecos de trade_id"),
]
for i, (v, lab) in enumerate(stats):
    col, row = i % 2, i // 2
    x = 0.6 + col * 2.95
    y = 1.75 + row * 1.75
    box(s, x, y, 2.75, 1.55, color=CARD, name=f"Cifra {i + 1}")
    stat(s, x + 0.25, y + 0.0, 2.35, v, lab, size=36)
text(
    s,
    0.6,
    5.35,
    5.7,
    1.4,
    [
        {
            "text": f"Sonda {NUM['sonda']['ventana']} · {fmt('sonda.conexiones')} conexión · "
            f"{fmt('sonda.reconexiones')} reconexiones",
            "size": 13,
            "color": MUTED,
        },
        {
            "text": f"Latencia recepción − evento: p50 {fmt('sonda.latencia_p50_ms', ' ms')}, "
            f"p95 {fmt('sonda.latencia_p95_ms', ' ms')} (incluye desfase de reloj)",
            "size": 13,
            "color": MUTED,
        },
        {
            "text": "wss://ws-feed.exchange.coinbase.com · ticker + heartbeat · público",
            "size": 13,
            "color": MUTED,
        },
    ],
)
rates = NUM["sonda"]["eventos_por_s_por_producto"]
cd = CategoryChartData()
cd.categories = list(rates.keys())
cd.add_series("ev/s", list(rates.values()))
gf = s.shapes.add_chart(
    XL_CHART_TYPE.BAR_CLUSTERED, Inches(6.75), Inches(1.75), Inches(5.95), Inches(4.9), cd
)
gf.name = "Eventos por segundo por producto"
ch = gf.chart
ch.has_legend = False
ch.has_title = True
ch.chart_title.text_frame.text = "Eventos por segundo por producto (sonda)"
tp = ch.chart_title.text_frame.paragraphs[0]
tp.runs[0].font.size = Pt(14)
tp.runs[0].font.bold = True
tp.runs[0].font.color.rgb = TEXT
tp.runs[0].font.name = FONT
plot = ch.plots[0]
plot.gap_width = 60
plot.has_data_labels = True
dl = plot.data_labels
dl.number_format = "0.0"
dl.number_format_is_linked = False
dl.position = XL_LABEL_POSITION.OUTSIDE_END
dl.font.size = Pt(12)
dl.font.color.rgb = TEXT
dl.font.name = FONT
ser = plot.series[0]
ser.format.fill.solid()
ser.format.fill.fore_color.rgb = BLUE
pt0 = ser.points[0]
pt0.format.fill.solid()
pt0.format.fill.fore_color.rgb = GOLD
cat = ch.category_axis
cat.reverse_order = True
cat.tick_labels.font.size = Pt(12)
cat.tick_labels.font.color.rgb = MUTED
cat.tick_labels.font.name = FONT
cat.format.line.color.rgb = LINE
cat.has_major_gridlines = False
val = ch.value_axis
val.visible = False
val.has_major_gridlines = False

# ---------------------------------------------------------------- 4 Arquitectura
s = new_slide(
    "03 · Arquitectura",
    "Del WebSocket al análisis, con el diario como respaldo",
    (
        "Este es el flujo completo. El colector en Python lee el WebSocket y lo primero que hace con "
        "cada frame es anexarlo a un diario NDJSON, que se sincroniza a disco cada segundo; solo después lo encola. Un escritor "
        "asíncrono inserta en Cassandra con sentencias preparadas e idempotentes a LOCAL_QUORUM. "
        "Si Cassandra no responde o la cola se llena, el frame queda pendiente y cb replay lo reenvía "
        "desde el diario; cb reconcile compara diario contra Cassandra. Spark 3.5, con el conector "
        "oficial de Cassandra 3.5.1, lee la tabla y escribe Parquet en capas bronze, silver y gold, "
        "de donde salen los cinco análisis en CSV y gráficas."
    ),
)
stages = [
    ("Coinbase", "WebSocket público\nticker + heartbeat"),
    ("Colector", "Python 3.12\nasyncio + cola acotada"),
    ("Cassandra ×3", "RF=3 · dc1\nLOCAL_QUORUM"),
    ("Spark 3.5", "SCC 3.5.1\nmodo local[*]"),
    ("Parquet", "bronze · silver\nquarantine · gold"),
    ("Análisis", "5 consultas\nCSV + gráficas"),
]
bw, bg_ = 1.75, 0.32
top = 1.95
shapes_row = []
for i, (head, body) in enumerate(stages):
    x = 0.6 + i * (bw + bg_)
    color = CARD2 if head in ("Cassandra ×3", "Spark 3.5") else CARD
    b = box(
        s,
        x,
        top,
        bw,
        1.6,
        color=color,
        line=BLUE if head in ("Cassandra ×3", "Spark 3.5") else LINE,
        name=f"Componente {head}",
    )
    text(
        s,
        x + 0.1,
        top + 0.18,
        bw - 0.2,
        0.4,
        [{"text": head, "size": 16, "bold": True, "align": PP_ALIGN.CENTER}],
    )
    text(
        s,
        x + 0.1,
        top + 0.7,
        bw - 0.2,
        0.8,
        [
            {"text": line, "size": 12, "color": MUTED, "align": PP_ALIGN.CENTER, "space_after": 0}
            for line in body.split("\n")
        ],
    )
    shapes_row.append(b)
for a, b in pairwise(shapes_row):
    arrow(s, 0, 0, 0, 0, begin=(a, 3), end=(b, 1))
jx = 0.6 + 1 * (bw + bg_)
journal = box(s, jx - 0.3, 4.35, bw + 0.6, 1.25, color=CARD, line=GOLD, name="Diario NDJSON")
text(
    s,
    jx - 0.2,
    4.45,
    bw + 0.4,
    1.1,
    [
        {
            "text": "Diario NDJSON",
            "size": 15,
            "bold": True,
            "color": GOLD,
            "align": PP_ALIGN.CENTER,
        },
        {
            "text": "se escribe antes de encolar",
            "size": 12,
            "color": MUTED,
            "align": PP_ALIGN.CENTER,
        },
    ],
    anchor=MSO_ANCHOR.MIDDLE,
)
arrow(s, 0, 0, 0, 0, begin=(shapes_row[1], 2), end=(journal, 0), color=GOLD)
cas = shapes_row[2]
arrow(s, 0, 0, 0, 0, begin=(journal, 3), end=(cas, 2), color=GOLD, dashed=True)
text(
    s,
    5.75,
    4.6,
    3.0,
    0.8,
    [
        {"text": "cb replay → reenvía pendientes", "size": 13, "color": TEXT},
        {"text": "cb reconcile → diario vs Cassandra", "size": 13, "color": TEXT},
    ],
)
box(s, 8.9, 4.35, 3.8, 1.25, color=CARD, line=LINE, name="Consulta operativa")
text(
    s,
    9.1,
    4.45,
    3.4,
    1.1,
    [
        {"text": "cb latest --products BTC-USD", "size": 13, "bold": True, "color": BLUE},
        {
            "text": f"≤{fmt('cassandra.latest_lecturas_max')} lecturas puntuales · p50 {fmt('cassandra.latest_p50_ms', ' ms')} a QUORUM",
            "size": 12,
            "color": MUTED,
        },
    ],
    anchor=MSO_ANCHOR.MIDDLE,
)
text(
    s,
    0.6,
    6.1,
    12.1,
    0.6,
    "Clúster propio en Docker Compose (cb-cassandra-1..3), puertos solo en "
    "127.0.0.1 · identidad de evento (product_id, trade_id) · payload crudo preservado en raw_json",
    size=13,
    color=MUTED,
)

# ---------------------------------------------------------------- 5 Cassandra
s = new_slide(
    "04 · Distribución",
    "Cassandra: RF=3 y partición por producto y tiempo",
    (
        "Elegimos Cassandra porque la carga es casi pura escritura de series de tiempo y necesitamos "
        "tolerar la caída de un nodo. El keyspace crypto usa NetworkTopologyStrategy con tres réplicas "
        "en dc1: cada fila vive en los tres nodos. El sharding lo da la clave de partición: producto más "
        "una cubeta de 15 minutos, así las particiones no crecen sin límite y se reparten por el anillo "
        "de tokens. Dentro de la partición, las filas se ordenan por tiempo descendente, de modo que el "
        "último precio es la primera fila; como mucho leemos la cubeta actual y la anterior. "
        "Sobre CAP: escribimos a QUORUM, dos de tres. Ante una partición de red, el lado minoritario "
        "rechaza escrituras, es decir, elegimos consistencia; la disponibilidad del colector la recupera "
        "el diario más replay. Con W más R igual a 4, mayor que 3, una lectura QUORUM ve la última "
        f"escritura. Estado del clúster: {fmt('cassandra.nodos_up_normal')} de 3 nodos UN."
    ),
)
cxr, cyr, r = 3.3, 4.15, 1.55
ring = s.shapes.add_shape(
    MSO_SHAPE.OVAL, Inches(cxr - r), Inches(cyr - r), Inches(2 * r), Inches(2 * r)
)
ring.fill.background()
ring.line.color.rgb = LINE
ring.line.width = Pt(2)
ring.name = "Anillo de tokens"

for i in range(3):
    ang = math.radians(-90 + i * 120)
    nx, ny = cxr + r * math.cos(ang), cyr + r * math.sin(ang)
    badge(s, nx - 0.55, ny - 0.55, f"N{i + 1}", d=1.1, color=BLUE, fg=TEXT, size=18)
    lab_y = ny - 1.0 if i == 0 else ny + 0.6
    text(
        s,
        nx - 1.0,
        lab_y,
        2.0,
        0.35,
        [{"text": f"cb-cassandra-{i + 1}", "size": 12, "color": MUTED, "align": PP_ALIGN.CENTER}],
    )
text(
    s,
    cxr - 1.1,
    cyr - 0.45,
    2.2,
    0.9,
    [
        {"text": "RF = 3", "size": 26, "bold": True, "color": GOLD, "align": PP_ALIGN.CENTER},
        {"text": "dc1 · NTS", "size": 12, "color": MUTED, "align": PP_ALIGN.CENTER},
    ],
    anchor=MSO_ANCHOR.MIDDLE,
)
rows = [
    ("Clave de partición", "(product_id, bucket_start de 15 min)"),
    ("Orden en la partición", "event_time DESC, trade_id DESC"),
    (
        "Último precio",
        f"≤{fmt('cassandra.latest_lecturas_max')} lecturas · p50 {fmt('cassandra.latest_p50_ms', ' ms')}, p99 {fmt('cassandra.latest_p99_ms', ' ms')} (QUORUM)",
    ),
    ("Escrituras", "LOCAL_QUORUM (2 de 3), idempotentes"),
    (
        "CAP por operación",
        "partición → minoría rechaza: consistencia; diario + replay: disponibilidad",
    ),
    ("Lectura tras escritura", "W + R = 4 > 3 a QUORUM"),
]
y = 1.75
for head, body in rows:
    box(s, 6.6, y, 6.1, 0.72, color=CARD, name=f"Dato {head}")
    text(
        s,
        6.8,
        y,
        2.25,
        0.72,
        [{"text": head, "size": 13, "bold": True, "color": GOLD}],
        anchor=MSO_ANCHOR.MIDDLE,
    )
    text(s, 9.05, y, 3.55, 0.72, body, size=13, anchor=MSO_ANCHOR.MIDDLE, space_after=0)
    y += 0.84
text(
    s,
    0.6,
    6.45,
    5.6,
    0.4,
    [
        {
            "runs": [
                {"text": "Nodos Up/Normal: ", "size": 13, "color": MUTED},
                {
                    "text": (
                        PENDING
                        if get("cassandra.nodos_up_normal") is None
                        else f"{fmt('cassandra.nodos_up_normal')} de {fmt('cassandra.nodos_total')}"
                    ),
                    "size": 13,
                    "bold": True,
                },
                {
                    "text": f" · Cassandra {fmt('cassandra.version')} · num_tokens {fmt('cassandra.num_tokens')}",
                    "size": 13,
                    "color": MUTED,
                },
            ]
        }
    ],
)

# ---------------------------------------------------------------- 6 Ingesta
s = new_slide(
    "05 · Ingesta y confiabilidad",
    "Primero el diario, después la base",
    (
        "El principio de diseño es journal-first. Cada frame recibido se escribe en el diario NDJSON "
        "con su hora de recepción y metadatos de conexión, aparte del payload crudo. Luego pasa a una "
        "cola asyncio acotada; el lector nunca espera a la base, porque Coinbase desconecta a los "
        "consumidores lentos. El escritor usa execute_async con sentencias preparadas idempotentes: "
        "reinsertar el mismo (product_id, trade_id) no duplica. Si la cola se llena o Cassandra cae, "
        "nada se descarta en silencio: queda pendiente y cb replay lo recupera; cb reconcile demuestra "
        "que todo ticker válido del diario está en Cassandra. "
        f"Captura: {fmt('captura.tickers_validos')} tickers, {fmt('captura.filas_cassandra')} filas en "
        f"Cassandra, {fmt('captura.reconcile_faltantes')} faltantes tras reconcile. Prueba con un nodo "
        f"detenido: {fmt('cassandra.prueba_nodo_caido')}. Dos nodos detenidos: {fmt('cassandra.prueba_dos_nodos')}. "
        f"Prueba de carga aparte, con el diario de la sonda: {fmt('carga.escrituras_por_s')} escrituras por segundo "
        f"desde un solo cliente, unas {fmt('carga.veces_pico_sonda')} veces la tasa de la sonda."
    ),
)
steps = [
    ("1", "Recibir", "frame del WebSocket"),
    ("2", "Diario", "NDJSON durable + received_at"),
    ("3", "Cola", "asyncio acotada, no bloquea"),
    ("4", "Escribir", "INSERT preparado idempotente"),
    ("5", "Recuperar", "replay y reconcile desde el diario"),
]
sw, sg = 2.2, 0.275
prev = None
for i, (n, head, body) in enumerate(steps):
    x = 0.6 + i * (sw + sg)
    b = box(
        s, x, 1.75, sw, 1.8, color=CARD, line=GOLD if n in ("2", "5") else None, name=f"Paso {n}"
    )
    badge(s, x + 0.25, 1.93, n, d=0.45, size=13)
    text(s, x + 0.25, 2.5, sw - 0.45, 0.4, [{"text": head, "size": 17, "bold": True}])
    text(s, x + 0.25, 2.92, sw - 0.45, 0.6, body, size=13, color=MUTED)
    if prev is not None:
        arrow(s, 0, 0, 0, 0, begin=(prev, 3), end=(b, 1), width=1.5)
    prev = b
kpis = [
    (fmt("captura.duracion_min", " min"), "captura real"),
    (fmt("captura.eventos_por_s", " ev/s"), "rendimiento medido"),
    (fmt("captura.filas_cassandra"), "filas en Cassandra"),
    (fmt("captura.reconcile_faltantes"), "faltantes tras reconcile"),
]
for i, (v, lab) in enumerate(kpis):
    x = 0.6 + i * 3.1
    box(s, x, 3.95, 2.8, 1.35, color=CARD2, name=f"Indicador {lab}")
    stat(s, x + 0.25, 3.9, 2.4, v, lab, size=34)
text(
    s,
    0.6,
    5.45,
    12.1,
    1.45,
    [
        {
            "runs": [
                {"text": "Prueba con un nodo detenido: ", "size": 14, "bold": True, "color": GOLD},
                {"text": fmt("cassandra.prueba_nodo_caido"), "size": 14},
            ]
        },
        {
            "runs": [
                {"text": "Dos nodos detenidos: ", "size": 13, "bold": True, "color": GOLD},
                {"text": fmt("cassandra.prueba_dos_nodos"), "size": 13},
            ]
        },
        {
            "text": f"Captura: {fmt('captura.escritos_en_vivo')} escritos en vivo a LOCAL_QUORUM (p50 "
            f"{fmt('captura.escritura_p50_ms', ' ms')}, p95 {fmt('captura.escritura_p95_ms', ' ms')}); replay: "
            f"{fmt('captura.replay_reenviados')} filas a ~{fmt('captura.replay_escrituras_por_s')} escrituras/s, 0 fallos",
            "size": 13,
            "color": TEXT,
        },
        {
            "text": "Alcance: la garantía cubre del diario a Cassandra; la pérdida aguas arriba se mide "
            "con la continuidad de trade_id, no se asume cero.",
            "size": 12,
            "color": MUTED,
        },
    ],
)

# ---------------------------------------------------------------- 7 Seguridad
s = new_slide(
    "06 · Seguridad",
    "Mínimo privilegio con roles de Cassandra",
    (
        "Activamos PasswordAuthenticator y CassandraAuthorizer, creamos un superusuario propio, "
        "cb_admin, y eliminamos el rol por defecto cassandra. Cada componente se conecta con el rol "
        "mínimo: el colector con cb_ingest, que solo puede escribir; Spark con cb_analytics, que solo "
        "lee; y un rol de monitoreo, cb_monitor, que solo puede leer la tabla collector_status, un "
        "permiso a nivel de tabla. Las pruebas negativas intentan, por ejemplo, insertar como "
        "analytics o leer los ticks como monitor, y deben fallar. "
        f"Resultado de las pruebas negativas: {fmt('seguridad.pruebas_negativas')}. "
        "Limitación: no hay TLS de cliente; mitigamos publicando los puertos solo en 127.0.0.1."
    ),
)
matrix = [
    ["Rol", "crypto (todas las tablas)", "collector_status", "Uso"],
    ["cb_admin", "superusuario", "superusuario", "setup-db, esquema y roles"],
    ["cb_ingest", "MODIFY", "MODIFY", "colector, replay"],
    ["cb_analytics", "SELECT", "SELECT", "Spark, cb latest, reconcile"],
    ["cb_monitor", "—", "SELECT", "tablero de estado"],
]
tshape = s.shapes.add_table(len(matrix), 4, Inches(0.6), Inches(1.8), Inches(8.0), Inches(3.4))
tshape.name = "Matriz de roles"
tbl = tshape.table
for j, wcol in enumerate([1.8, 2.3, 1.8, 2.1]):
    tbl.columns[j].width = Inches(wcol)
for i, row in enumerate(matrix):
    tbl.rows[i].height = Inches(0.68)
    for j, val_ in enumerate(row):
        cell = tbl.cell(i, j)
        cell.fill.solid()
        cell.fill.fore_color.rgb = CARD2 if i == 0 else (CARD if i % 2 else BG)
        cell.vertical_anchor = MSO_ANCHOR.MIDDLE
        cell.margin_left = Inches(0.12)
        tf = cell.text_frame
        tf.word_wrap = True
        p = tf.paragraphs[0]
        p.text = ""
        run = p.add_run()
        run.text = val_
        run.font.name = FONT
        run.font.size = Pt(13 if i else 12)
        run.font.bold = i == 0 or j == 0
        color = TEXT
        if i == 0:
            color = GOLD
        elif val_ in ("SELECT",):
            color = BLUE
        elif val_ == "MODIFY":
            color = GOLD
        elif val_ == "—":
            color = MUTED
        run.font.color.rgb = color
tbl_xml = tshape._element.graphic.graphicData.tbl
tbl_xml.tblPr.set("bandRow", "0")
tbl_xml.tblPr.set("firstRow", "0")
items = [
    "PasswordAuthenticator + CassandraAuthorizer",
    "Rol por defecto cassandra eliminado",
    "Contraseñas en .env (no versionado)",
    "Puertos solo en 127.0.0.1",
]
box(s, 8.95, 1.8, 3.75, 3.4, color=CARD, name="Controles")
text(
    s,
    9.2,
    2.0,
    3.3,
    3.1,
    [{"text": it, "size": 14, "bullet": True, "space_after": 10} for it in items],
)
text(
    s,
    0.6,
    5.55,
    12.1,
    0.9,
    [
        {
            "runs": [
                {
                    "text": "Pruebas negativas (INSERT como analytics, SELECT de ticks como monitor, login anónimo): ",
                    "size": 14,
                    "color": MUTED,
                },
                {"text": fmt("seguridad.pruebas_negativas"), "size": 14, "bold": True},
            ]
        },
        {"text": "Limitación: sin TLS de cliente.", "size": 12, "color": MUTED},
    ],
)

# ---------------------------------------------------------------- 8 Spark
s = new_slide(
    "07 · Transformación",
    "Spark 3.5: de filas crudas a barras de 10 segundos",
    (
        "Spark 3.5 lee Cassandra con el Spark Cassandra Connector 3.5.1, cuyo JAR verificamos por "
        "SHA-256. La capa bronze es la tabla tal cual. Silver aplica los tipos decimales explícitos, "
        "marcas de tiempo UTC con microsegundos, deduplicación por product_id y trade_id, y banderas de "
        "calidad, como libro cruzado o precio fuera del rango de 24 horas. Lo que no sirve va a "
        "cuarentena con su motivo; no corregimos inventando valores. Gold agrega en barras de 10 "
        "segundos: apertura y cierre de operaciones, máximo y mínimo muestreados, número de operaciones "
        "y spread relativo. volume_24h nunca se suma porque es una métrica móvil. "
        f"Filas: bronze {fmt('spark.filas_bronze')}, silver {fmt('spark.filas_silver')}, cuarentena "
        f"{fmt('spark.filas_cuarentena')}, barras gold {fmt('spark.barras_gold')}."
    ),
)
layers = [
    (
        "Bronze",
        "Lectura completa vía SCC",
        ["tabla tal cual", "raw_json intacto"],
        fmt("spark.filas_bronze"),
    ),
    (
        "Silver",
        "Limpieza y tipado",
        ["decimal explícito", "UTC en µs", "dedup (product_id, trade_id)", "banderas de calidad"],
        fmt("spark.filas_silver"),
    ),
    (
        "Gold",
        "Barras de 10 s",
        [
            "open / close por operación",
            "high / low muestreados",
            "nº operaciones",
            "spread relativo",
        ],
        fmt("spark.barras_gold"),
    ),
]
lw, lg = 3.65, 0.575
prev = None
for i, (head, sub, bullets, count) in enumerate(layers):
    x = 0.6 + i * (lw + lg)
    b = box(
        s,
        x,
        1.8,
        lw,
        3.5,
        color=CARD if i != 2 else CARD2,
        line=GOLD if i == 2 else None,
        name=f"Capa {head}",
    )
    text(
        s,
        x + 0.3,
        1.95,
        lw - 0.6,
        0.5,
        [{"text": head, "size": 22, "bold": True, "color": GOLD if i == 2 else TEXT}],
    )
    text(s, x + 0.3, 2.45, lw - 0.6, 0.4, sub, size=13, color=MUTED)
    text(
        s,
        x + 0.3,
        2.95,
        lw - 0.6,
        1.6,
        [{"text": t, "size": 14, "bullet": True, "space_after": 5} for t in bullets],
    )
    text(
        s,
        x + 0.3,
        4.6,
        lw - 0.6,
        0.55,
        [
            {
                "runs": [
                    {"text": "filas: ", "size": 13, "color": MUTED},
                    {"text": count, "size": 15, "bold": True},
                ]
            }
        ],
        anchor=MSO_ANCHOR.MIDDLE,
    )
    if prev is not None:
        arrow(s, 0, 0, 0, 0, begin=(prev, 3), end=(b, 1))
    prev = b
q = box(s, 4.825, 5.65, 3.65, 0.95, color=CARD, line=AMBER, name="Cuarentena")
text(
    s,
    5.05,
    5.65,
    3.2,
    0.95,
    [
        {
            "runs": [
                {"text": "Cuarentena: ", "size": 14, "bold": True, "color": AMBER},
                {"text": fmt("spark.filas_cuarentena"), "size": 14, "bold": True},
            ]
        },
        {"text": "filas inutilizables con motivo", "size": 12, "color": MUTED},
    ],
    anchor=MSO_ANCHOR.MIDDLE,
)
silver_shape = next(sh for sh in s.shapes if sh.name == "Capa Silver")
arrow(s, 0, 0, 0, 0, begin=(silver_shape, 2), end=(q, 0), color=AMBER)
text(
    s,
    8.85,
    5.7,
    3.85,
    0.9,
    [
        {"text": "Parquet en data/lake/ · volume_24h nunca se suma", "size": 12, "color": MUTED},
        {"text": "Spark 3.5 + SCC 3.5.1 (JAR con SHA-256)", "size": 12, "color": MUTED},
    ],
    anchor=MSO_ANCHOR.MIDDLE,
)

# ---------------------------------------------------------------- 9 Resultados I
A = NUM["analisis"]


def hallazgo(key):
    v = A.get(key, {}).get("hallazgo")
    return PENDING if v is None or str(v).strip().lower() == PENDING else str(v)


used_images: dict[str, str | None] = {}
s = new_slide(
    "08 · Resultados I",
    "Riesgo y co-movimiento",
    (
        "Primer bloque de resultados. A la izquierda, la volatilidad realizada por activo, calculada "
        "con retornos logarítmicos sobre las barras de 10 segundos; la anualización es ilustrativa "
        "porque la ventana es corta. Hallazgo: " + hallazgo("volatilidad") + ". A la derecha, la "
        "correlación de retornos alineados en el tiempo, sin rellenar huecos hacia adelante. "
        "Hallazgo: " + hallazgo("correlacion") + "."
    ),
)
for i, key in enumerate(["volatilidad", "correlacion"]):
    x = 0.6 + i * 6.2
    a = A[key]
    text(s, x, 1.7, 5.9, 0.45, [{"text": f"{i + 1}. {a['titulo']}", "size": 18, "bold": True}])
    used_images[key] = image_or_placeholder(s, a.get("imagenes"), x, 2.2, 5.9, 3.55, a["titulo"])
    cap_y = IMAGE_BOTTOM[0] + 0.15
    text(s, x, cap_y, 5.9, 6.85 - cap_y, hallazgo(key), size=14, color=TEXT)

# ---------------------------------------------------------------- 10 Resultados II
s = new_slide(
    "09 · Resultados II",
    "Saltos, liquidez y tendencia",
    (
        "Segundo bloque. Movimientos abruptos: comparamos cada retorno contra la media y desviación de "
        "la ventana previa con un z-score y ordenamos los mayores. Hallazgo: "
        + hallazgo("movimientos")
        + ". Spread relativo: diferencia entre mejor oferta de venta y de compra dividida entre el punto "
        "medio; mide el costo de operar. Hallazgo: " + hallazgo("spread") + ". Tendencia: cruce de "
        "media móvil simple y exponencial para clasificar regímenes alcistas o bajistas. Hallazgo: "
        + hallazgo("tendencia")
        + "."
    ),
)
for i, key in enumerate(["movimientos", "spread", "tendencia"]):
    x = 0.6 + i * 4.13
    a = A[key]
    text(s, x, 1.7, 3.85, 0.45, [{"text": f"{i + 3}. {a['titulo']}", "size": 16, "bold": True}])
    used_images[key] = image_or_placeholder(s, a.get("imagenes"), x, 2.2, 3.85, 3.3, a["titulo"])
    cap_y = IMAGE_BOTTOM[0] + 0.15
    text(s, x, cap_y, 3.85, 6.85 - cap_y, hallazgo(key), size=13, color=TEXT)

# ---------------------------------------------------------------- 11 Trazabilidad
T = NUM["traza"]
s = new_slide(
    "10 · Trazabilidad",
    "De un evento crudo a una conclusión",
    (
        "Esta es la propiedad que más nos importa: cualquier cifra se puede seguir hacia atrás. "
        f"Tomamos un evento real de {T.get('product_id', 'BTC-USD')}, trade_id {fmt('traza.trade_id')}. "
        "Aparece primero como línea del diario NDJSON, con el payload exacto de Coinbase; luego como "
        "fila en Cassandra, identificada por producto, cubeta y trade_id, con raw_json intacto; después "
        "en silver, ya tipado y con banderas; luego dentro de una barra gold de 10 segundos; y finalmente "
        "en la métrica de volatilidad y su interpretación. El recorrido completo está en docs/TRACE.md."
    ),
)
chain = [
    ("Diario", "línea NDJSON", "traza.journal"),
    ("Cassandra", "fila + raw_json", "traza.cassandra"),
    ("Silver", "tipado + banderas", "traza.silver"),
    ("Gold", "barra de 10 s", "traza.gold"),
    ("Métrica", "volatilidad", "traza.metrica"),
    ("Insight", "interpretación", "traza.interpretacion"),
]
cw2, cg2 = 1.8, 0.26
prev = None
for i, (head, sub, key) in enumerate(chain):
    x = 0.6 + i * (cw2 + cg2)
    b = box(
        s,
        x,
        2.25,
        cw2,
        3.3,
        color=CARD if i < 5 else CARD2,
        line=GOLD if i == 5 else None,
        name=f"Eslabón {head}",
    )
    badge(s, x + (cw2 - 0.5) / 2, 2.45, str(i + 1))
    text(
        s,
        x + 0.1,
        3.1,
        cw2 - 0.2,
        0.4,
        [{"text": head, "size": 16, "bold": True, "align": PP_ALIGN.CENTER}],
    )
    text(
        s,
        x + 0.1,
        3.5,
        cw2 - 0.2,
        0.4,
        [{"text": sub, "size": 12, "color": MUTED, "align": PP_ALIGN.CENTER}],
    )
    text(
        s,
        x + 0.12,
        4.0,
        cw2 - 0.24,
        1.45,
        [{"text": fmt(key), "size": 12, "align": PP_ALIGN.CENTER}],
    )
    if prev is not None:
        arrow(s, 0, 0, 0, 0, begin=(prev, 3), end=(b, 1), width=1.5)
    prev = b
text(
    s,
    0.6,
    1.65,
    12.1,
    0.45,
    [
        {
            "runs": [
                {"text": "Evento de ejemplo: ", "size": 15, "color": MUTED},
                {
                    "text": f"{T.get('product_id', 'BTC-USD')} · trade_id {fmt('traza.trade_id')}",
                    "size": 15,
                    "bold": True,
                },
            ]
        }
    ],
)
text(
    s,
    0.6,
    5.85,
    12.1,
    0.8,
    [
        {
            "text": "Identidad (product_id, trade_id) en todas las capas · payload crudo preservado · "
            "recorrido completo en docs/TRACE.md",
            "size": 13,
            "color": MUTED,
        },
    ],
)

# ---------------------------------------------------------------- 12 Conclusiones
s = new_slide(
    "11 · Conclusiones",
    "Qué demostramos y qué falta",
    (
        "Para cerrar: a la izquierda, los diez requisitos del proyecto con su estado verificado. Solo "
        "marcamos como verificado lo que tiene comando y evidencia en docs/VERIFICATION.md. "
        "A la derecha, las limitaciones honestas: la ventana de captura es corta, el canal ticker puede "
        "agrupar operaciones, no hay TLS de cliente y los tres nodos corren en un solo host, así que no "
        "son dominios de falla reales. Como trabajo futuro: captura más larga, TLS, nodos en hosts "
        "distintos y alertas en tiempo real. Gracias; con gusto respondemos preguntas o mostramos la "
        "demo en vivo."
    ),
)
text(
    s,
    0.6,
    1.6,
    7.0,
    0.4,
    [{"text": "Requisitos y estado", "size": 16, "bold": True, "color": GOLD}],
)
y = 2.05
for i, (name_, status) in enumerate(NUM["requisitos"]):
    text(
        s,
        0.6,
        y,
        0.45,
        0.4,
        [{"text": f"{i + 1:02d}", "size": 12, "bold": True, "color": MUTED}],
        anchor=MSO_ANCHOR.MIDDLE,
    )
    text(s, 1.05, y, 5.1, 0.4, name_, size=13, anchor=MSO_ANCHOR.MIDDLE, space_after=0)
    pill(s, 6.25, y + 0.04, status)
    y += 0.47
box(s, 7.95, 1.6, 4.75, 5.15, color=CARD, name="Limitaciones")
lims = [
    "Ventana de captura corta: anualizaciones solo ilustrativas",
    "El canal ticker puede agrupar operaciones: high/low muestreados",
    "Tres nodos en un solo host Docker: no son dominios de falla reales",
    "Sin TLS de cliente (puertos solo en 127.0.0.1)",
    "RF = 3 con 3 nodos: cada nodo guarda el 100 % de los datos",
    "La sonda mide entrega a nuestro cliente, no pérdida aguas arriba",
]
text(s, 8.2, 1.8, 4.3, 0.45, [{"text": "Limitaciones", "size": 16, "bold": True, "color": GOLD}])
text(
    s, 8.2, 2.3, 4.3, 4.3, [{"text": t, "size": 14, "bullet": True, "space_after": 9} for t in lims]
)

prs.save(OUT)

if __name__ == "__main__":
    pend = sum(
        1
        for sl in SLIDES
        for sh in sl.shapes
        if sh.has_text_frame
        and any(is_pending(r.text) for p in sh.text_frame.paragraphs for r in p.runs)
    )
    print(
        f"Escrito {OUT.relative_to(ROOT)}: {len(SLIDES)} diapositivas, {pend} cuadros con «pendiente»"
    )
    for key, path in used_images.items():
        print(f"  imagen {key}: {path or 'marcador pendiente'}")
