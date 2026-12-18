"""Página 02 · Resiliencia: «¿Qué pasa cuando falla Cassandra?».

Lo principal cabe en una pantalla: tres escenarios registrados (3, 2 y 1 nodos arriba), la cifra
protagonista 960 → 0 de la reconciliación y la línea de tiempo de los dos experimentos. El paso a
paso, la gráfica por producto y el flujo de ingesta quedan en expansores.

Los experimentos se reproducen desde `evidence/cassandra_*_down.txt`; son registros históricos y así
se rotulan. Esta vista no puede detener ni arrancar contenedores. El sondeo del clúster de este
ciclo (si hay red) va aparte, en la franja «Ahora», para no confundirse con lo histórico.
"""

from __future__ import annotations

import itertools
from datetime import datetime, timedelta

import plotly.graph_objects as go
import streamlit as st

from dashboard import claims, data, live, runtime, shell
from dashboard import components as ui

STATE_STYLE = {
    # estado: (relleno, borde, texto, guion del borde)
    "up": (ui.INK, ui.INK, "arriba", ""),
    "down": ("none", ui.CRIT, "detenido", "5 4"),
    "starting": ("none", ui.WARN, "arrancando", "3 3"),
    "unknown": ("none", ui.MUTED, "sin verificar", "2 3"),
    # Estados en vivo: lo que el tablero observa, no el estado del nodo en el anillo.
    "cql": (ui.INK, ui.INK, live.NODE_TEXT["cql"], ""),
    "tcp-only": ("none", ui.WARN, live.NODE_TEXT["tcp-only"], "3 3"),
    "tcp": ("none", ui.MUTED, live.NODE_TEXT["tcp"], "2 3"),
    "no-tcp": ("none", ui.CRIT, live.NODE_TEXT["no-tcp"], "5 4"),
}
# Familias de estado: la forma del nodo dice lo mismo que el color (se lee también sin color).
UP_STATES, DOWN_STATES, HALF_STATES = ("up", "cql"), ("down", "no-tcp"), ("starting", "tcp-only")

RF_TEXT = f"RF={data.REPLICATION_FACTOR} · LOCAL_QUORUM necesita {data.QUORUM} de {data.REPLICATION_FACTOR}"

# Estilos propios de esta página. Van aparte de components.py porque solo los usa esta vista; los
# tamaños respetan el piso de proyección (≥ 14 px).
PAGE_CSS = """<style>
.rz-prov { color: var(--ink-2); font-size: 1rem; line-height: 1.45; border-left: 2px solid var(--ink-2);
  padding: 2px 0 2px 14px; margin: -6px 0 14px; }
.rz-prov b { color: var(--ink); }
.rz-scen { display: flex; gap: 0; }
.rz-sc { flex: 1 1 0; padding: 0 22px; border-left: 1px solid var(--line); min-width: 0; }
.rz-sc:first-child { border-left: none; padding-left: 0; }
.rz-sc svg { display: block; margin: 0 0 6px -4px; }
.rz-t { font-family: var(--serif); font-size: 1.5rem; color: var(--ink); font-weight: 500; line-height: 1.15; }
.rz-n { color: var(--ink-2); font-size: 1rem; margin-top: 4px; font-variant-numeric: tabular-nums; }
.rz-n .stop { color: var(--crit-ink); }
.rz-v { color: var(--ink); font-size: 1.06rem; line-height: 1.35; margin-top: 6px; font-weight: 600; }
.rz-v.bad { color: var(--crit-ink); }
.rz-b { color: var(--muted); font-size: .875rem; line-height: 1.35; margin-top: 6px; }
.rz-key { display: flex; flex-wrap: wrap; align-items: center; gap: 6px 22px; color: var(--ink-2);
  font-size: .95rem; margin-top: 12px; padding-top: 8px; border-top: 1px solid var(--line); }
.rz-key svg { vertical-align: -4px; margin-right: 6px; }
.rz-key b { color: var(--ink); font-weight: 600; }
.rz-hero { border-left: 1px solid var(--line); padding-left: 28px; }
.rz-row { display: grid; grid-template-columns: 9.6rem 1fr; align-items: center; gap: 16px; }
.rz-row .cc-fig { font-size: 5.4rem; text-align: right; }
.rz-hl { color: var(--ink); font-size: 1.12rem; font-weight: 600; line-height: 1.3; }
.rz-rail { margin: 6px 0 6px; display: block; }
.rz-tl { margin-top: 4px; }
.rz-tlfoot { display: flex; flex-wrap: wrap; justify-content: space-between; align-items: baseline; gap: 4px 24px; }
.rz-tlfoot .cc-src { margin-top: 4px; }
.rz-now-h { display: flex; align-items: baseline; gap: 14px; margin-bottom: 4px; }
.rz-now-h .t { font-family: var(--serif); font-size: 1.55rem; color: var(--ink); }
.rz-now-h .s { color: var(--muted); font-size: .95rem; }
.rz-counts { display: flex; gap: 26px; flex-wrap: wrap; margin: 4px 0 6px; }
.rz-counts .l { color: var(--muted); font-size: .9rem; }
.rz-counts .v { font-family: var(--serif); font-size: 1.9rem; color: var(--ink); font-variant-numeric: tabular-nums; }
.rz-counts .v.bad { color: var(--accent); }
</style>"""


def _node_svg(x: float, y: float, r: float, state: str, name: str) -> str:
    """Un nodo con la gramática de la diapositiva 5: arriba = círculo de tinta con ✓, detenido =
    bermellón punteado con ✗. El estado se lee por la forma, no solo por el color."""
    fill, stroke, text, dash = STATE_STYLE[state]
    title = f"<title>{ui.esc(name)}: {ui.esc(text)}</title>"
    k = r / 24  # las marcas escalan con el radio
    if state in UP_STATES:
        return (
            f'<g>{title}<circle cx="{x:.1f}" cy="{y:.1f}" r="{r}" fill="{fill}"/>'
            f'<path d="M{x - 9 * k:.1f} {y + 0.5 * k:.1f} L{x - 2.5 * k:.1f} {y + 7 * k:.1f} '
            f'L{x + 9.5 * k:.1f} {y - 6.5 * k:.1f}" fill="none" stroke="{ui.BG}" '
            f'stroke-width="{3.2 * k:.1f}" stroke-linecap="round" stroke-linejoin="round"/></g>'
        )
    ring = (
        f'<circle cx="{x:.1f}" cy="{y:.1f}" r="{r}" fill="{ui.BG}" stroke="{stroke}" '
        f'stroke-width="2.2" stroke-dasharray="{dash}"/>'
    )
    if state in DOWN_STATES:
        d = 8 * k
        mark = (
            f'<path d="M{x - d:.1f} {y - d:.1f} L{x + d:.1f} {y + d:.1f} M{x + d:.1f} {y - d:.1f} '
            f'L{x - d:.1f} {y + d:.1f}" stroke="{stroke}" stroke-width="{2.6 * k:.1f}" '
            'stroke-linecap="round"/>'
        )
    elif state in HALF_STATES:
        h = 10 * k
        mark = f'<path d="M{x:.1f} {y - h:.1f} A{h:.1f} {h:.1f} 0 0 1 {x:.1f} {y + h:.1f} Z" fill="{stroke}"/>'
    else:
        mark = (
            f'<text x="{x:.1f}" y="{y + 5:.1f}" text-anchor="middle" fill="{stroke}" '
            'font-size="15">?</text>'
        )
    return f"<g>{title}{ring}{mark}</g>"


def ring_svg(
    states: dict[str, str],
    *,
    caption: str = "",
    live_verdict: tuple[str, bool | None] | None = None,
    historical: bool = False,
    row: bool = False,
) -> str:
    """Tres nodos en triángulo y, debajo, el medidor de quórum. Estado = forma + texto + color.

    Histórico: el veredicto se deriva de qué nodos estaban arriba (los contadores registrados lo
    confirman). En vivo, el llamador pasa el veredicto de una lectura LOCAL_QUORUM real: lo que el
    cliente ve de cada nodo no prueba que el quórum sea posible o imposible.

    `historical=True` cambia la etiqueta accesible a «Anillo histórico»: el anillo vivo es el único
    que se llama «Anillo Cassandra», para que nadie (ni una prueba) confunda uno con otro.
    `row=True` pone los tres nodos en fila (mitad de alto): así la franja «Ahora» no empuja lo
    principal fuera de la pantalla.
    """
    if row:
        # 175 px entre nodos: «lectura CQL confirmada» mide ~160 px y no debe tocar la vecina.
        pos = {data.NODES[0]: (90, 30), data.NODES[1]: (265, 30), data.NODES[2]: (440, 30)}
        box_w, box_h = 530, 116
    else:
        pos = {data.NODES[0]: (170, 46), data.NODES[1]: (70, 176), data.NODES[2]: (270, 176)}
        box_w, box_h = 340, 262
    up = sum(1 for s in states.values() if s in UP_STATES)
    known = all(s != "unknown" for s in states.values())
    edges = "".join(
        f'<line x1="{pos[a][0]}" y1="{pos[a][1]}" x2="{pos[b][0]}" y2="{pos[b][1]}" '
        f'stroke="{ui.LINE}" stroke-width="1.5" />'
        for a, b in zip(data.NODES, data.NODES[1:] + data.NODES[:1], strict=True)
        if not (row and a == data.NODES[-1])
    )
    nodes = ""
    for name, (x, y) in pos.items():
        state = states.get(name, "unknown")
        text = STATE_STYLE[state][2]
        # Etiqueta a la derecha del nodo superior y debajo de los inferiores: no cruza las aristas.
        lx, ly, anchor = (x + 36, y - 2, "start") if y < 100 and not row else (x, y + 46, "middle")
        # «TCP sí · CQL sin verificar» en dos renglones: en uno se salía del dibujo.
        lines = "".join(
            f'<tspan x="{lx}" dy="{15 if i else 0}">{ui.esc(part)}</tspan>'
            for i, part in enumerate(text.split(" · "))
        )
        tone = ui.CRIT if state in DOWN_STATES else ui.INK_2
        nodes += (
            _node_svg(x, y, 24, state, name)
            + f'<text x="{lx}" y="{ly}" text-anchor="{anchor}" fill="{ui.INK}" font-size="15" '
            f'font-weight="600">{name.replace("cb-cassandra-", "nodo ")}</text>'
            f'<text x="{lx}" y="{ly + 17}" text-anchor="{anchor}" fill="{tone}" font-size="14">{lines}</text>'
        )
    if live_verdict is not None:
        verdict, ok = live_verdict
        color = {True: "var(--good-ink)", False: "var(--crit-ink)", None: "var(--muted)"}[ok]
        meter = f"{up} de {data.REPLICATION_FACTOR} nodos responden CQL a este tablero"
    elif known:
        ok = up >= data.QUORUM
        # En los experimentos, los contadores del colector registrados confirman el resultado.
        verdict = f"{up} de {data.REPLICATION_FACTOR} réplicas · " + (
            "✓ hay quórum, se escribe" if ok else "✗ sin quórum, las escrituras fallan"
        )
        # Verde solo para el quórum confirmado en vivo; el histórico con quórum va en tinta.
        color = "var(--ink)" if ok else "var(--crit-ink)"
        meter = RF_TEXT
    else:
        verdict, color, meter = "quórum sin verificar", "var(--muted)", RF_TEXT
    bars = "".join(
        f'<span class="{"on" if known and i < up else ""}"></span>'
        for i in range(data.REPLICATION_FACTOR)
    )
    label = "Anillo histórico" if historical else "Anillo Cassandra"
    return (
        '<div class="cc-card bare" style="text-align:center">'
        f'<svg viewBox="0 0 {box_w} {box_h}" width="100%" style="max-width:{box_w}px" role="img" '
        f'aria-label="{label}: {ui.esc(verdict)}">{edges}{nodes}</svg>'
        f'<div class="cc-quorum"><div class="c">{ui.esc(meter)}</div>'
        f'<div class="bars" aria-hidden="true">{bars}</div>'
        f'<div class="v" style="color:{color}">{ui.esc(verdict)}</div>'
        f'<div class="cc-src" style="margin-top:2px">{ui.esc(caption)}</div></div></div>'
    )


def _mini_ring(states: dict[str, str], title: str) -> str:
    """Anillo compacto de un escenario histórico (pequeños múltiplos). El viewBox mide lo mismo que
    el dibujo en pantalla, así 14 unidades son 14 px."""
    cx, cy, rr, r = 100, 68, 46, 18
    pos = {
        data.NODES[0]: (cx, cy - rr),
        data.NODES[1]: (cx - rr * 0.866, cy + rr / 2),
        data.NODES[2]: (cx + rr * 0.866, cy + rr / 2),
    }
    up = sum(1 for s in states.values() if s in UP_STATES)
    out = [
        f'<svg viewBox="0 0 200 136" width="200" height="136" role="img" '
        f'aria-label="Anillo histórico · {ui.esc(title)}: {up} de {len(states)} nodos arriba">'
        f'<circle cx="{cx}" cy="{cy}" r="{rr}" fill="none" stroke="{ui.LINE}" stroke-width="2"/>'
    ]
    for name, (x, y) in pos.items():
        state = states.get(name, "unknown")
        out.append(_node_svg(x, y, r, state, name))
        if state in DOWN_STATES:
            out.append(
                f'<text x="{x:.1f}" y="{y + r + 18:.1f}" text-anchor="middle" fill="{ui.CRIT}" '
                f'font-size="14">{name.replace("cb-cassandra-", "nodo ")}</text>'
            )
    out.append("</svg>")
    return "".join(out)


UP_LANE = (
    "rgba(201,197,188,0.42)"  # tinta atenuada: «arriba» es el estado normal, no lo que importa
)
LANE_FILL = {"up": UP_LANE, "down": "url(#cc-hatch)", "starting": ui.WARN}
LANE_TEXT = {"up": "arriba", "down": "detenido", "starting": "arrancando"}


def fault_timeline_svg(
    experiments: dict[str, data.FaultExperiment],
    after: tuple[str, str] | None,
    cursor: datetime | None = None,
) -> str:
    """Los dos experimentos en una sola línea de tiempo: carriles por nodo y pendientes del diario.

    Todo sale de los registros parseados. Entre experimentos no hay registro y así se dibuja.
    Los pendientes son los contadores registrados (puntos); la línea entre ellos solo los une.
    El replay no tiene hora en la evidencia: va a la derecha, fuera del eje de tiempo.
    """
    timed = [(name, [s for s in e.steps if s.at]) for name, e in experiments.items()]
    allsteps = [s for _, steps in timed for s in steps]
    if not allsteps:
        return ""
    t0 = min(s.at for s in allsteps).replace(second=0, microsecond=0)
    last = max(max(s.at for s in allsteps), *(s.counters_at for s in allsteps if s.counters_at))
    t1 = last.replace(second=0, microsecond=0) + timedelta(minutes=1)
    # viewBox casi del ancho real en pantalla: el texto se ve al tamaño que dice el CSS.
    left, right, width = 112, 200, 1740
    span = (t1 - t0).total_seconds()

    def x(t: datetime) -> float:
        return left + (width - left - right) * (t - t0).total_seconds() / span

    lanes = {n: 46 + 26 * i for i, n in enumerate(data.NODES)}
    out = [
        '<defs><pattern id="cc-hatch" width="7" height="7" patternUnits="userSpaceOnUse" '
        f'patternTransform="rotate(45)"><rect width="7" height="7" fill="rgba(255,106,61,.16)"/>'
        f'<line x1="0" y1="0" x2="0" y2="7" stroke="{ui.CRIT}" stroke-width="3"/></pattern></defs>'
    ]
    for node, y in lanes.items():
        out.append(
            f'<text x="{left - 14}" y="{y + 14}" text-anchor="end" class="sub">'
            f"{node.replace('cb-cassandra-', 'nodo ')}</text>"
        )
        out.append(
            f'<rect x="{left}" y="{y + 8}" width="{width - left - right}" height="2" '
            f'fill="{ui.GRID}"/>'
        )
    for name, steps in timed:
        for node, y in lanes.items():
            # Tramos con el mismo estado se dibujan como uno solo.
            runs: list[list] = []
            for a, b in zip(steps, [*steps[1:], None], strict=True):
                end = b.at if b else a.at + timedelta(seconds=2)
                state = a.node_state.get(node, "up")
                if runs and runs[-1][2] == state:
                    runs[-1][1] = end
                else:
                    runs.append([a.at, end, state])
            for start, end, state in runs:
                out.append(
                    f'<rect x="{x(start):.1f}" y="{y}" width="{max(x(end) - x(start), 1.5):.1f}" '
                    f'height="18" fill="{LANE_FILL.get(state, ui.MUTED)}">'
                    f"<title>{node}: {LANE_TEXT.get(state, state)} desde {start:%H:%M:%S}</title></rect>"
                )
        summary = claims.fault_summary(experiments[name].steps)
        x0, x1 = x(steps[0].at), x(steps[-1].at)
        out.append(
            f'<path d="M{x0:.1f} 36 V30 H{x1:.1f} V36" fill="none" stroke="{ui.AXIS}"/>'
            f'<text x="{x0:.1f}" y="20" class="exp">{ui.esc(name.split(" · ")[1])}</text>'
        )
        if summary["down_s"] is not None:
            stop = next(s for s in steps if s.kind == "stop")
            label = f"{summary['down_s']:.0f} s con {summary['down']} caído" + (
                "s" if summary["down"] > 1 else ""
            )
            if summary["max_pending"] == 0:
                label += " · 0 pendientes"
            out.append(
                f'<text x="{x(stop.at) + 4:.1f}" y="{lanes[data.NODES[-1]] + 40}" class="note">'
                f"{label}</text>"
            )
    # Hueco entre experimentos: sin registro, no se inventa estado.
    for (_, a), (_, b) in itertools.pairwise(timed):
        xa, xb = x(a[-1].at) + 8, x(b[0].at) - 8
        if xb > xa:
            out.append(
                f'<text x="{(xa + xb) / 2:.1f}" y="{lanes[data.NODES[1]] + 14}" '
                'text-anchor="middle" class="gap">sin registro</text>'
            )
    # Pendientes en el diario.
    base, top = 210, 150
    points = sorted(
        (s.counters_at, s.counters["pending"]) for s in allsteps if s.counters and s.counters_at
    )
    peak = max((p for _, p in points), default=0) or 1
    out.append(
        f'<text x="{left - 14}" y="{base - 22}" text-anchor="end" class="sub">pendientes</text>'
        f'<text x="{left - 14}" y="{base - 4}" text-anchor="end" class="sub">en el diario</text>'
        f'<line x1="{left}" y1="{base}" x2="{width - right}" y2="{base}" stroke="{ui.AXIS}"/>'
    )
    yv = [(x(t), base - (base - top) * p / peak, p) for t, p in points]
    # Una línea por experimento (el hueco «sin registro» queda vacío) y el acento solo donde hay
    # pendientes: un tramo en 0 no es una falla.
    for _, steps in timed:
        seg = sorted(
            (s.counters_at, s.counters["pending"]) for s in steps if s.counters and s.counters_at
        )
        for (ta, pa), (tb, pb) in itertools.pairwise(seg):
            stroke = "rgba(255,106,61,.65)" if (pa or pb) else ui.AXIS
            out.append(
                f'<line x1="{x(ta):.1f}" y1="{base - (base - top) * pa / peak:.1f}" '
                f'x2="{x(tb):.1f}" y2="{base - (base - top) * pb / peak:.1f}" stroke="{stroke}" '
                'stroke-width="1.5" stroke-dasharray="4 4"/>'
            )
    for (a, b, p), (t, _) in zip(yv, points, strict=True):
        color = ui.CRIT if p else ui.MUTED
        out.append(
            f'<circle cx="{a:.1f}" cy="{b:.1f}" r="5" fill="{color}"><title>{p} pendientes a las {t:%H:%M:%S}</title></circle>'
        )
        if p:
            out.append(
                f'<text x="{a + 9:.1f}" y="{b + 5:.1f}" class="val">{claims.fmt_int(p)}</text>'
            )
    # Después: replay, sin hora en la evidencia, así que fuera del eje.
    xr = width - right + 26
    out.append(
        f'<line x1="{width - right + 8}" y1="30" x2="{width - right + 8}" y2="{base}" '
        f'stroke="{ui.AXIS}" stroke-dasharray="2 4"/>'
        f'<text x="{xr}" y="{top - 4}" class="sub">después, sin hora</text>'
        f'<text x="{xr}" y="{top + 18}" class="sub">cb replay</text>'
        + (
            f'<text x="{xr}" y="{top + 46}" class="lab">{ui.esc(after[0])} → {ui.esc(after[1])} faltantes</text>'
            if after
            else f'<text x="{xr}" y="{top + 46}" class="sub">reconciliación no disponible</text>'
        )
    )
    # Eje de tiempo.
    tick = t0
    while tick <= t1:
        out.append(
            f'<text x="{x(tick):.1f}" y="{base + 22}" text-anchor="middle" class="sub">{tick:%H:%M}</text>'
        )
        tick += timedelta(minutes=1)
    if cursor is not None and t0 <= cursor <= t1:
        out.append(
            f'<line x1="{x(cursor):.1f}" y1="30" x2="{x(cursor):.1f}" y2="{base}" '
            f'stroke="{ui.INK}" stroke-width="2"/>'
        )
    aria = "Línea de tiempo de los experimentos de falla; faltantes tras replay: " + (
        f"{ui.esc(after[0])} a {ui.esc(after[1])}" if after else "no disponible"
    )
    return (
        f'<svg class="cc-timeline" viewBox="0 0 {width} {base + 30}" role="img" aria-label="{aria}">'
        + "".join(out)
        + "</svg>"
    )


def quorum_verdict(snap: live.LiveSnapshot) -> tuple[str, bool | None]:
    """Veredicto de quórum en vivo: solo lo que prueba una lectura LOCAL_QUORUM de esta observación.

    Una lectura confirmada dice eso: que ESA lectura reunió quórum, a esa hora. No garantiza que
    las siguientes lecturas o las escrituras lo logren.
    """
    q = snap.quorum
    if q is None or q.ok is None:
        return f"quórum sin verificar · {q.detail if q else 'sin lectura'}", None
    if q.ok:
        via = f" vía {q.coordinator}" if q.coordinator else ""
        at = f" a las {q.at:%H:%M:%S} UTC" if q.at else ""
        return f"✓ lectura LOCAL_QUORUM confirmada{via}{at}", True
    return f"✗ {q.detail}", False


def probe_summary(nodes: list[live.NodeCheck]) -> str:
    """Qué prueba el sondeo de este ciclo, con los términos que la observación sostiene."""
    total = len(nodes)
    cql = sum(n.verdict == "cql" for n in nodes)
    tcp = sum(bool(n.tcp) for n in nodes)
    if cql:
        return f"LECTURA CQL CONFIRMADA en {cql} de {total} nodos"
    if tcp:
        return f"TCP DISPONIBLE en {tcp} de {total} nodos · CQL SIN VERIFICAR"
    return f"SIN RESPUESTA TCP en los {total} nodos"


TOPOLOGY = (
    "Topología: 3 nodos en <code>dc1</code> (<code>compose.yaml</code>), keyspace "
    "<code>crypto</code> con NetworkTopologyStrategy <code>dc1:3</code> "
    "(<code>cql/schema.cql</code>), Cassandra 5.0.9 según "
    "<code>evidence/cassandra_distribution.txt</code>."
)


def _now_heading() -> None:
    # El título no lleva la marca de estado: la marca (SONDEO ACTUAL) va en el pie de la tabla,
    # junto a lo que se sondeó, como en el resto del tablero.
    ui.html_block(
        '<div class="rz-now-h"><span class="t">Ahora</span><span class="s">sondeo de este '
        "tablero en este ciclo; aparte de los experimentos históricos de abajo</span></div>"
    )


def _cluster_now(obs: runtime.Observation) -> None:
    """Diagnóstico de infraestructura. Es un sondeo de este cliente, no el estado de mercado: nunca
    se rotula EN VIVO; dice SONDEO ACTUAL y qué se verificó (TCP, CQL)."""
    snap = obs.snap
    if not obs.forced and snap is not None and not snap.probe:
        # Se intentó observar y no hubo sondeo (error del cliente o sin destinos): no es grabado.
        with st.container(border=True):
            _now_heading()
            left, right = st.columns([1, 1.6])
            with left:
                ring = dict.fromkeys(data.NODES, "unknown")
                ui.html_block(
                    ring_svg(ring, caption="sondeo no disponible en este ciclo", row=True)
                )
            with right:
                ui.unavailable("Sondeo de nodos", snap.status_error or "sin destinos configurados")
        return
    if snap is None or not snap.probe:
        # Grabado: una sola línea al pie; la topología registrada, bajo demanda.
        ui.banner(
            "<b>Estado actual no consultado.</b> En modo grabado el tablero no toca la red.",
            "hist",
        )
        with st.expander("Topología del clúster"):
            left, right = st.columns([1, 1.6])
            with left:
                ui.html_block(
                    ring_svg(
                        dict.fromkeys(data.NODES, "unknown"), caption="modo grabado: no se consulta"
                    )
                )
            with right:
                ui.banner(TOPOLOGY, "hist")
        return
    nodes = snap.nodes or [
        live.NodeCheck(p.name, p.port, p.reachable, p.latency_ms) for p in snap.probe
    ]
    states = {n.name: n.verdict for n in nodes}
    age = (obs.now - snap.fetched_at).total_seconds()
    with st.container(border=True):
        _now_heading()
        left, right = st.columns([1, 1.6])
        with left:
            ui.html_block(
                ring_svg(
                    states,
                    caption=f"observado {snap.fetched_at:%H:%M:%S} UTC ({data.human_age(age)}) · "
                    f"{snap.elapsed_ms:.0f} ms · se actualiza cada 5 s",
                    live_verdict=quorum_verdict(snap),
                    row=True,
                )
            )
        with right:
            rows = {}
            for n in nodes:
                tcp = (
                    f"TCP {n.tcp_ms:.1f} ms"
                    if n.tcp
                    else "TCP sin respuesta"
                    if n.tcp is False
                    else "TCP no sondeado"
                )
                if n.query_ms is not None:
                    cql = f"lectura CQL {n.query_ms:.0f} ms"
                elif n.pool is None:
                    cql = "CQL sin verificar (sin sesión autenticada del tablero)"
                else:
                    cql = f"CQL falló ({n.query_error})" if n.query_error else "CQL sin respuesta"
                pool = "" if n.pool is None else f" · {n.pool} conexión(es) autenticada(s)"
                rows[n.name] = f"{tcp} · {cql}{pool}"
            if snap.status:
                version, dc = snap.status.get("release_version"), snap.status.get("data_center")
                rows["versión / dc"] = (
                    f"Cassandra {version} · {dc}"
                    if version and dc
                    else f"sin dato en este ciclo ({snap.meta_error or 'metadatos no leídos'})"
                )
            if not snap.observation_ok:
                rows["lectura de este ciclo"] = snap.failure() or "conectando"
            ui.html_block(
                '<div class="cc-card bare">'
                + ui.kv_table(rows)
                + '<div class="cc-src">'
                + ui.source_note(
                    "socket TCP + SELECT de system.local coordinado por cada nodo (cb_monitor)",
                    kind="probe",
                    when=f"{probe_summary(nodes)} · {snap.fetched_at:%H:%M:%S} UTC",
                )
                + "<br>Lo que ve este cliente. Que el tablero no logre hablar con un nodo no prueba "
                "que el nodo esté fuera del anillo: otro coordinador puede seguir usándolo como "
                "réplica. El estado del anillo lo da <code>nodetool status</code>.</div></div>"
            )


def _exp2_pending() -> int | None:
    """Pendientes del último contador registrado en el experimento de dos nodos caídos.

    Solo complementa la reconciliación (que tiene su propia evidencia): si los registros de los
    experimentos faltan o son inválidos, devuelve None y la comparación simplemente no se hace.
    """
    try:
        experiments = runtime.experiments()
    except Exception:  # SourceMissing, InvalidSource o un registro ilegible
        return None
    exp = next((e for k, e in experiments.items() if "dos nodos" in k), None)
    last = next((s for s in reversed(exp.steps) if s.counters), None) if exp else None
    return last.counters["pending"] if last else None


def _answer() -> str:
    """Respuesta de la página: el titular de claims.py, que depende de cada cifra registrada."""
    experiments = runtime.experiments()
    rec = runtime.reconcile()
    one, two = (claims.fault_summary(e.steps) for e in experiments.values())
    return claims.resilience_headline(
        one, two, int(rec["missing_after"].sum()), data.REPLICATION_FACTOR, data.QUORUM
    )


def _faults() -> tuple[dict | None, list | None, Exception | None]:
    """Carga los experimentos una vez. El error se guarda para mostrarlo en su lugar de la página
    (bajo su guard) y no antes de la línea de procedencia."""
    try:
        experiments = runtime.experiments()
        return experiments, claims.scenario_cards(list(experiments.values())), None
    except Exception as exc:  # el guard de «Experimentos de falla» lo describe
        return None, None, exc


def _provenance(experiments: dict | None) -> None:
    first = (
        next((s.at for e in experiments.values() for s in e.steps if s.at), None)
        if experiments
        else None
    )
    day = f"{first:%Y-%m-%d}, " if first else ""
    ui.html_block(
        f'<div class="rz-prov"><b>HISTÓRICO · {day}durante la captura real.</b> Se reproduce el '
        "registro de <code>evidence/</code>; no está ocurriendo ahora. Los tres nodos comparten un "
        "solo host Docker: se prueba el quórum, no la tolerancia a fallas de hardware.</div>"
    )


def _glyph(state: str) -> str:
    return (
        '<svg width="22" height="22" viewBox="0 0 22 22" aria-hidden="true">'
        + _node_svg(11, 11, 9, state, state)
        + "</svg>"
    )


def _scenarios(cards: list[dict]) -> None:
    cols = []
    for card in cards:
        count, _, stop = claims.scenario_count(card).partition(" · ")
        stopped = f' · <span class="stop">{ui.esc(stop)}</span>' if stop else ""
        cols.append(
            f'<div class="rz-sc">{_mini_ring(card["state"], card["title"])}'
            f'<div class="rz-t">{ui.esc(card["title"])}</div>'
            f'<div class="rz-n">{ui.esc(count)}{stopped}</div>'
            f'<div class="rz-v{"" if card["quorum"] else " bad"}">'
            f"{ui.esc(claims.scenario_verdict(card))}</div>"
            f'<div class="rz-b">{ui.esc(card["basis"])}</div></div>'
        )
    rf, q = data.REPLICATION_FACTOR, data.QUORUM
    key = (
        f'<div class="rz-key"><span>{_glyph("up")}arriba</span>'
        f"<span>{_glyph('down')}detenido (de docker stop a docker start)</span>"
        f"<span><b>RF={rf}</b>: cada evento vive en los {rf} nodos</span>"
        f"<span><b>LOCAL_QUORUM</b>: cada escritura necesita {q} de {rf}</span></div>"
    )
    ui.html_block(f'<div class="rz-scen">{"".join(cols)}</div>{key}')


def _rail() -> str:
    """Diario → cb replay → cb reconcile, como en la diapositiva 6 (sin cifras: solo el camino)."""
    stops = [(30, "Diario"), (190, "cb replay"), (350, "cb reconcile")]
    out = [
        '<svg class="rz-rail" viewBox="0 0 470 54" width="470" height="54" role="img" '
        'aria-label="Diario, luego cb replay, luego cb reconcile">'
        f'<line x1="10" y1="14" x2="446" y2="14" stroke="{ui.MUTED}" stroke-width="1.5"/>'
        f'<path d="M446 8 L458 14 L446 20 Z" fill="{ui.MUTED}"/>'
    ]
    for x, label in stops:
        out.append(
            f'<circle cx="{x}" cy="14" r="7" fill="{ui.BG}" stroke="{ui.INK}" stroke-width="2"/>'
            f'<text x="{x}" y="44" text-anchor="middle" fill="{ui.INK_2}" font-size="15">{label}</text>'
        )
    out.append("</svg>")
    return "".join(out)


def _hero() -> None:
    """La cifra protagonista: faltantes antes y después del replay (reconciliación propia)."""
    k = claims.reconcile_claims(runtime.reconcile(), _exp2_pending())
    ui.html_block(
        '<div class="rz-hero">'
        f'<div class="rz-row"><div class="cc-fig accent">{ui.esc(k["before"])}</div>'
        f'<div><div class="rz-hl">Faltantes antes del replay</div>'
        f'<div class="cc-sub2">{ui.esc(k["before_sub"])}</div></div></div>'
        f"{_rail()}"
        f'<div class="rz-row"><div class="cc-fig">{ui.esc(k["after"])}</div>'
        f'<div><div class="rz-hl">Faltantes después de cb replay</div>'
        f'<div class="cc-sub2">{ui.esc(k["after_sub"])}</div></div></div>'
        '<div class="cc-src">'
        + ui.source_note(
            "evidence/reconcile_capture_before_replay.json → evidence/reconcile_capture.json"
        )
        + " · alcance: del diario a Cassandra, en esta captura</div></div>"
    )


def _timeline(experiments: dict, cursor: datetime | None) -> None:
    # Sin la reconciliación, la línea de tiempo sigue (sale de los registros de falla); solo
    # pierde la anotación de replay. La falta la informa el panel de reconciliación.
    try:
        rec = claims.reconcile_claims(runtime.reconcile(), _exp2_pending())
        after = (rec["before"], rec["after"])
    except Exception:
        after = None
    swatch = '<i style="background:{}"></i>'
    cur = '<span><i class="k-cur"></i>paso elegido en «Paso a paso»</span>' if cursor else ""
    # Un solo pie para escenarios y línea de tiempo (salen de los mismos dos registros), en la
    # misma fila que la clave: así el bloque principal cabe en 1080 px.
    sources = " · ".join(e.source for e in experiments.values())
    ui.html_block(
        '<div class="rz-tl">'
        + fault_timeline_svg(experiments, after, cursor=cursor)
        + f'<div class="rz-tlfoot"><div class="cc-tl-key"><span>{swatch.format(UP_LANE)}nodo arriba</span>'
        '<span><i class="k-down"></i>detenido</span><span><i class="k-start"></i>arrancando</span>'
        '<span><i class="k-pend"></i>pendientes (contador registrado)</span>'
        f'{cur}</div><div class="cc-src">{ui.source_note(sources)}</div></div></div>'
    )


def _selected_step(experiments: dict) -> tuple[str, int, datetime | None]:
    """Experimento y paso elegidos en «Paso a paso». La línea de tiempo marca el paso solo si el
    usuario ya movió algo: una raya sin explicación sobre el primer paso no dice nada."""
    first = next(iter(experiments))
    st.session_state.setdefault("exp_name", first)
    name = st.session_state["exp_name"] or first
    key = f"step::{name}"
    st.session_state.setdefault(key, 0)
    i = min(st.session_state[key], len(experiments[name].steps) - 1)
    step = experiments[name].steps[i]
    touched = i > 0 or name != first
    return name, i, (step.at or step.counters_at) if touched else None


NARRATIVE = {
    ("Experimento 1 · un nodo caído", "baseline"): "Antes de la falla. El contador muestra la ingesta al día, sin pendientes.",
    ("Experimento 1 · un nodo caído", "stop"): "Se detiene un nodo. `nodetool status` lo marca DN; quedan 2 de 3 réplicas.",
    ("Experimento 1 · un nodo caído", "during"): "Con 2 de 3 nodos el quórum (2) se alcanza: las escrituras siguen, 0 pendientes y 0 reintentos.",
    ("Experimento 1 · un nodo caído", "start"): "Se arranca de nuevo el nodo detenido; la ingesta sigue sin pendientes.",
    ("Experimento 1 · un nodo caído", "healthy"): "El nodo regresa a UN.",
    ("Experimento 1 · un nodo caído", "repair"): "`nodetool repair --full` sincroniza las réplicas. La ingesta nunca se detuvo.",
    ("Experimento 2 · dos nodos caídos", "baseline"): "Antes de la falla: el contador muestra 0 pendientes.",
    ("Experimento 2 · dos nodos caídos", "stop"): "Se detienen dos nodos: queda 1 réplica y LOCAL_QUORUM (2) es inalcanzable.",
    ("Experimento 2 · dos nodos caídos", "during"): "Las escrituras fallan tras reintentos. El lector no se bloquea: sigue recibiendo y anotando en el diario.",
    ("Experimento 2 · dos nodos caídos", "start"): "Se arrancan los dos nodos.",
    ("Experimento 2 · dos nodos caídos", "healthy"): "Nodos sanos de nuevo. Los pendientes del contador están en el diario, no en Cassandra.",
    ("Experimento 2 · dos nodos caídos", "repair"): "Repair de anti-entropía. Los pendientes se recuperan después con `cb replay` (ver la reconciliación).",
}  # fmt: skip


def _move(key: str, delta: int, n: int) -> None:
    # Callback: corre antes del script, así la línea de tiempo ya dibuja el paso nuevo.
    st.session_state[key] = min(max(st.session_state.get(key, 0) + delta, 0), n - 1)


def _walkthrough(experiments: dict, name: str, i: int) -> None:
    exp = experiments[name]
    key = f"step::{name}"
    n = len(exp.steps)
    step = exp.steps[i]
    c0, b1, b2, _ = st.columns([3.2, 1, 1, 2.2])
    with c0:
        st.segmented_control(
            "Experimento", list(experiments), key="exp_name", label_visibility="collapsed"
        )
    b1.button(
        "◀ Anterior", key=f"prev::{name}", disabled=i == 0, width="stretch",
        on_click=_move, args=(key, -1, n),
    )  # fmt: skip
    b2.button(
        "Siguiente ▶", key=f"next::{name}", disabled=i >= n - 1, width="stretch",
        on_click=_move, args=(key, 1, n),
    )  # fmt: skip
    chips = "".join(
        f'<div class="cc-step {"on" if j == i else "done" if j < i else ""}">'
        f'<div class="n">Paso {j + 1}</div><div class="t">{ui.esc(s.label)}</div></div>'
        for j, s in enumerate(exp.steps)
    )
    ui.html_block(f'<div class="cc-steps" role="list">{chips}</div>')
    left, mid, right = st.columns([1, 1.1, 1.3])
    with left:
        when = (
            f"{step.at:%H:%M:%S.%f}"[:-3] + " UTC"
            if step.at
            else "sin marca de tiempo en el registro"
        )
        basis = claims.step_basis(step.nodetool, step.kind)
        ui.html_block(
            ring_svg(
                step.node_state, caption=f"HISTÓRICO · {when} · nodos: {basis}", historical=True
            )
        )
    with mid:
        # Contador vigente en este paso: el último registrado hasta aquí.
        last = next((s for s in reversed(exp.steps[: i + 1]) if s.counters), None)
        if last:
            c = last.counters
            items = [
                ("Recibidos", c["received"], False),
                ("Escritos", c["written"], False),
                ("Pendientes", c["pending"], bool(c["pending"])),
                ("Reintentos", c["retries"], False),
            ]
            ui.html_block(
                '<div class="rz-counts">'
                + "".join(
                    f'<div><div class="l">{label}</div>'
                    f'<div class="v{" bad" if bad else ""}">{ui.fmt_int(v)}</div></div>'
                    for label, v, bad in items
                )
                + "</div>"
                + f'<div class="cc-src">contador del colector a las {last.counters_at:%H:%M:%S} UTC'
                + ("" if last is step else " (último registrado antes de este paso)")
                + "</div>"
            )
        ui.banner(ui.esc(NARRATIVE.get((name, step.kind), "")).replace("`", ""), "hist")
    with right:
        ui.html_block('<div class="cc-label">Evidencia de este paso</div>')
        ui.html_block(ui.evidence("\n".join(step.lines)))
        ui.html_block(f'<div class="cc-src">{ui.source_note(exp.source)}</div>')


def _reconcile_chart() -> None:
    rec = runtime.reconcile()
    ui.html_block(ui.heading("Faltantes por producto, antes y después de cb replay"))
    fig = go.Figure()
    fig.add_trace(go.Bar(
        y=rec["product_id"], x=rec["missing_before"], orientation="h", name="antes del replay",
        marker=dict(color=ui.CRIT), text=rec["missing_before"], texttemplate="%{text} antes",
        textposition="outside", hovertemplate="%{x} faltantes<extra>antes</extra>",
    ))  # fmt: skip
    fig.add_trace(go.Bar(
        y=rec["product_id"], x=rec["missing_after"], orientation="h", name="después de cb replay",
        marker=dict(color=ui.INK_2), text=rec["missing_after"], texttemplate="%{text} después",
        textposition="outside", hovertemplate="%{x} faltantes<extra>después</extra>",
    ))  # fmt: skip
    ui.style_fig(fig, height=300)
    fig.update_layout(barmode="group", hovermode="closest", bargap=0.3, margin=dict(r=110))
    fig.update_traces(
        textfont=dict(color=ui.INK_2, size=14), cliponaxis=False, constraintext="none"
    )
    fig.update_yaxes(autorange="reversed", tickfont=dict(color=ui.INK_2, size=15))
    ui.chart(fig)
    ui.html_block(
        f'<div class="cc-src">{ui.source_note("evidence/reconcile_capture_before_replay.json → evidence/reconcile_capture.json")}'
        " · cuenta pares únicos (product_id, trade_id). «Sin pérdida» aplica solo entre el diario y "
        "Cassandra para esta captura.</div>"
    )


def _flow(cap: data.Capture, obs: runtime.Observation) -> None:
    ui.html_block(
        '<div style="margin-top:22px">'
        + ui.heading("Flujo de ingesta: el diario va primero")
        + "</div>"
    )
    snap = obs.snap
    c_state, _, row = (
        live.collector_freshness(snap, obs.now)
        if snap is not None and snap.status
        else (None, None, None)
    )
    if snap is not None and not snap.observation_ok:
        c_state = None  # dato reutilizado: «último estado conocido», nunca «estado reciente»
    # Esta parte se dibuja fuera del fragmento que se refresca: hora absoluta, nunca «hace N s»,
    # para que un texto congelado no pase por actual.
    updated = row.get("updated_at") if row else None
    when = f"publicado {data.as_utc(updated):%H:%M:%S} UTC" if updated else "sin hora"
    prefix = "estado del colector" if c_state is data.Freshness.LIVE else "último estado conocido"
    live_m = (
        f"{prefix} ({when}): {row.get('received')} recibidos · {row.get('written')} escritos · "
        f"{row.get('pending')} pendientes"
        if row
        else ""
    )
    try:
        replay_text = claims.reconcile_claims(runtime.reconcile(), _exp2_pending())["flow"]
    except Exception:  # la falta la informa el panel de reconciliación
        replay_text = "reconciliación no disponible"
    steps = [
        ("Coinbase Exchange", "WebSocket ticker + heartbeat", f"{cap.events_per_second:.1f} ev/s · {cap.reconnects} reconexiones", False),
        ("Colector", "valida decimales, tiempo y trade_id", f"{cap.gaps} huecos · {cap.duplicates} duplicados", False),
        ("Diario NDJSON", "append antes de encolar · fsync cada ~1 s", f"{ui.fmt_int(cap.journal_lines)} líneas", True),
        ("Cola acotada", "límite 10 000", f"máx. observada {cap.max_queue_depth}", False),
        ("Cassandra ×3", "INSERT idempotente · LOCAL_QUORUM", f"p50 {cap.write_latency_ms['p50']:.1f} ms · p99 {cap.write_latency_ms['p99']:.1f} ms", False),
        ("cb reconcile / replay", "diario vs Cassandra", replay_text, True),
    ]  # fmt: skip
    cells = []
    for i, (t, d, m, hl) in enumerate(steps):
        if i:
            cells.append('<div class="cc-arrow" aria-hidden="true">→</div>')
        cells.append(
            f'<div class="cc-node{" hl" if hl else ""}"><div class="t">{ui.esc(t)}</div>'
            f'<div class="d">{ui.esc(d)}</div><div class="m">{ui.esc(m)}</div></div>'
        )
    ui.html_block(f'<div class="cc-flow">{"".join(cells)}</div>')
    note = ui.source_note(
        f"{data.rel(data.CAPTURE_REPORT)} · evidence/reconcile_capture_before_replay.json → "
        "evidence/reconcile_capture.json"
    )
    if live_m:
        note += f" · <b>collector_status</b>: {ui.esc(live_m)} · run {ui.esc(row.get('run_id'))}"
    ui.html_block(f'<div class="cc-src">{note}</div>')


def render() -> None:
    st.html(PAGE_CSS)

    def live_part(obs: runtime.Observation) -> None:
        # Con red (aunque Cassandra no responda), el diagnóstico va junto a la cabecera y se
        # refresca con ella. En grabado forzado no hay nada que refrescar: va al final.
        if not obs.forced:
            with ui.guard("Clúster"):
                _cluster_now(obs)

    shell.page_top(
        "Cassandra ante fallas",
        live_part,
        number="02 · Resiliencia",
        question="¿Qué pasa cuando falla Cassandra?",
        answer=_answer,
    )
    obs = runtime.observation()
    experiments, cards, error = _faults()
    _provenance(experiments)
    selected = None
    left, right = st.columns([2.3, 1], gap="large")
    with left, ui.guard("Experimentos de falla"):
        if error is not None:
            raise error
        _scenarios(cards)
    with right, ui.guard("Reconciliación"):
        _hero()
    if experiments:
        with ui.guard("Experimentos de falla"):
            selected = _selected_step(experiments)
            _timeline(experiments, selected[2])
    # Fin del bloque principal (el arnés de capturas mide que quede dentro de 1080 px).
    ui.html_block('<div class="cc-fold"></div>')
    if selected is not None:
        with st.expander("Paso a paso: los dos experimentos"), ui.guard("Experimentos de falla"):
            _walkthrough(experiments, selected[0], selected[1])
    with st.expander("Por producto y flujo de ingesta"):
        with ui.guard("Reconciliación"):
            _reconcile_chart()
        with ui.guard("Flujo de ingesta"):
            _flow(runtime.capture(), obs)
    if obs.forced:
        with ui.guard("Clúster"):
            _cluster_now(obs)


if __name__ == "__main__":  # Streamlit ejecuta cada página como script
    render()
