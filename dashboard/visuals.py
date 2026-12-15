"""Diagramas SVG del rediseño de presentación: funciones puras que devuelven marcado.

Reciben cifras y textos ya cargados (de `claims.py` o de `results/`) y no leen archivos: así se
prueban sin Streamlit (`tests/dashboard/test_visuals.py`). Todo texto pasa por `html.escape`.
Se insertan con `st.markdown(unsafe_allow_html=True)`, que conserva SVG (st.html lo eliminaría):
por eso el marcado no lleva líneas en blanco ni sangrías de 4 espacios (Markdown las rompería).
"""

from __future__ import annotations

import html

INK = "#F3F0E8"
INK_2 = "#C9C5BC"
MUTED = "#9A9EA7"
LINE = "#3A3F48"
BG = "#0B0C0F"
ACCENT = "#FF6A3D"
# Entre comillas: «Source Serif 4» sin comillas invalida el font-family entero y el SVG cae a la
# fuente por omisión del navegador.
SERIF = "'Source Serif', 'Source Serif 4', Georgia, Cambria, serif"
SANS = "'Source Sans', 'Source Sans Pro', system-ui, 'Segoe UI', Arial, sans-serif"
MONO = "'Source Code Pro', Consolas, ui-monospace, monospace"


def esc(value: object) -> str:
    return html.escape(str(value), quote=True)


def _text(x, y, body, *, size=16, fill=INK_2, family=SANS, anchor="middle", weight=400, cls=""):
    klass = f' class="{cls}"' if cls else ""
    return (
        f'<text x="{x:.1f}" y="{y:.1f}" font-family="{family}" font-size="{size}" fill="{fill}" '
        f'font-weight="{weight}" text-anchor="{anchor}"{klass}>{esc(body)}</text>'
    )


def _lines(detail: str) -> list[str]:
    """Parte un detalle «a · b · c» en a lo más dos renglones para que no choque con el vecino."""
    parts = [p.strip() for p in detail.split(" · ") if p.strip()]
    if len(parts) <= 1:
        return parts
    return [parts[0], " · ".join(parts[1:])]


def journey_svg(
    stations: list[dict[str, str]], *, active: str | None = None, width: int = 1760
) -> str:
    """Recorrido de un evento por el sistema: estaciones sobre un riel, agrupadas por sistema.

    `stations` son los dicts de `claims.trace_stations` (key, system, title, value, detail). Las
    estaciones contiguas del mismo sistema comparten un corchete (p. ej. Spark: Silver y Gold).
    """
    n = len(stations)
    margin = 110
    step = (width - 2 * margin) / max(n - 1, 1)
    xs = [margin + i * step for i in range(n)]
    rail_y, height = 150, 300
    out = [
        f'<svg viewBox="0 0 {width} {height}" width="100%" role="img" '
        f'aria-label="Recorrido del evento verificado: {esc(" → ".join(s["title"] for s in stations))}" '
        'style="display:block;max-width:100%">'
    ]
    # Corchetes de sistema: agrupan estaciones contiguas del mismo sistema.
    i = 0
    while i < n:
        j = i
        while j + 1 < n and stations[j + 1]["system"] == stations[i]["system"]:
            j += 1
        left, right = xs[i] - step * 0.42, xs[j] + step * 0.42
        out.append(
            f'<path d="M{left:.1f} 46 V38 H{right:.1f} V46" fill="none" stroke="{LINE}" stroke-width="1.5"/>'
        )
        out.append(
            _text((left + right) / 2, 26, stations[i]["system"], size=16, fill=MUTED, weight=600)
        )
        i = j + 1
    out.append(
        f'<line x1="{margin - 70}" y1="{rail_y}" x2="{width - margin + 70}" y2="{rail_y}" '
        f'stroke="{LINE}" stroke-width="2"/>'
    )
    out.append(
        f'<path d="M{width - margin + 70} {rail_y - 7} L{width - margin + 84} {rail_y} '
        f'L{width - margin + 70} {rail_y + 7} Z" fill="{LINE}"/>'
    )
    for x, s in zip(xs, stations, strict=True):
        on = s["key"] == active
        # Con una estación elegida, las demás bajan a tinta secundaria y la elegida lleva halo:
        # tiene que leerse desde el fondo del salón.
        title_fill = INK if (on or active is None) else INK_2
        out.append(
            _text(
                x,
                104,
                s["title"],
                size=28,
                fill=title_fill,
                family=SERIF,
                weight=600 if on else 500,
            )
        )
        if on:
            out.append(
                f'<circle cx="{x:.1f}" cy="{rail_y}" r="20" fill="none" stroke="{INK}" '
                'stroke-opacity="0.35" stroke-width="2"/>'
            )
        out.append(
            f'<circle cx="{x:.1f}" cy="{rail_y}" r="{11 if on else 9}" fill="{INK if on else BG}" '
            f'stroke="{INK}" stroke-width="2.5"/>'
        )
        long_value = len(s["value"]) > 16
        out.append(
            _text(
                x,
                rail_y + 50,
                s["value"],
                size=19 if long_value else 26,
                fill=INK,
                family=MONO if long_value else SERIF,
                weight=500,
            )
        )
        for k, line in enumerate(_lines(s["detail"])):
            out.append(_text(x, rail_y + 82 + k * 22, line, size=16, fill=MUTED))
    out.append("</svg>")
    return "".join(out)


def layers_svg(layers: list[dict[str, str]], links: list[str], *, width: int = 1760) -> str:
    """Capas del lago (Cassandra → bronze → silver → gold) con la transformación en cada conector.

    `layers`: dicts con name, value, unit y note; `links`: un texto por conector (len(layers) - 1).
    Las capas no se dibujan proporcionales: cambia la unidad (filas → barras).
    """
    if len(links) != len(layers) - 1:
        raise ValueError("se espera un texto por conector")
    n = len(layers)
    box_w, height = 300, 236
    gap = (width - n * box_w) / max(n - 1, 1)
    out = [
        f'<svg viewBox="0 0 {width} {height}" width="100%" role="img" '
        f'aria-label="Capas: {esc(" → ".join(layer["name"] for layer in layers))}" '
        'style="display:block;max-width:100%">'
    ]
    for i, layer in enumerate(layers):
        x = i * (box_w + gap)
        out.append(
            f'<rect x="{x + 1:.1f}" y="1" width="{box_w - 2}" height="{height - 2}" rx="6" '
            f'fill="none" stroke="{LINE}" stroke-width="1.5"/>'
        )
        out.append(
            _text(
                x + 24,
                46,
                layer["name"],
                size=26,
                fill=INK,
                family=SERIF,
                anchor="start",
                weight=500,
            )
        )
        out.append(
            _text(
                x + 24,
                122,
                layer["value"],
                size=64,
                fill=INK,
                family=SERIF,
                anchor="start",
                weight=450,
            )
        )
        out.append(_text(x + 24, 154, layer["unit"], size=17, fill=MUTED, anchor="start"))
        for k, line in enumerate(_lines(layer["note"])):
            out.append(_text(x + 24, 192 + k * 22, line, size=16, fill=INK_2, anchor="start"))
        if i < n - 1:
            ax, bx, y = x + box_w + 12, x + box_w + gap - 12, 112
            out.append(
                f'<line x1="{ax:.1f}" y1="{y}" x2="{bx - 10:.1f}" y2="{y}" stroke="{MUTED}" stroke-width="2"/>'
            )
            out.append(
                f'<path d="M{bx - 12:.1f} {y - 7} L{bx:.1f} {y} L{bx - 12:.1f} {y + 7} Z" fill="{MUTED}"/>'
            )
            for k, line in enumerate(_lines(links[i])):
                out.append(
                    _text(
                        (ax + bx) / 2,
                        y - 18 - (len(_lines(links[i])) - 1 - k) * 20,
                        line,
                        size=15,
                        fill=INK_2,
                    )
                )
    out.append("</svg>")
    return "".join(out)
