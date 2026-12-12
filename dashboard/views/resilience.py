"""Vista B · Cassandra ante fallas: la línea de tiempo y el paso a paso de los dos experimentos, el anillo y el flujo de ingesta.

Los experimentos se reproducen paso a paso desde `evidence/cassandra_*_down.txt`; son registros
históricos y así se rotulan. Esta vista no puede detener ni arrancar contenedores.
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
    "up": (ui.GOOD, ui.GOOD, "arriba", ""),
    "down": ("none", ui.CRIT, "detenido", "4 3"),
    "starting": ("none", ui.WARN, "arrancando", "2 2"),
    "unknown": ("none", ui.MUTED, "sin verificar", "2 3"),
    # Estados en vivo: lo que el tablero observa, no el estado del nodo en el anillo.
    "cql": (ui.GOOD, ui.GOOD, live.NODE_TEXT["cql"], ""),
    "tcp-only": ("none", ui.WARN, live.NODE_TEXT["tcp-only"], "2 2"),
    "tcp": ("none", ui.MUTED, live.NODE_TEXT["tcp"], "2 3"),
    "no-tcp": ("none", ui.CRIT, live.NODE_TEXT["no-tcp"], "4 3"),
}


RF_TEXT = f"RF={data.REPLICATION_FACTOR} · LOCAL_QUORUM necesita {data.QUORUM} de {data.REPLICATION_FACTOR}"


def ring_svg(
    states: dict[str, str],
    *,
    caption: str = "",
    live_verdict: tuple[str, bool | None] | None = None,
) -> str:
    """Tres nodos en triángulo y, debajo, el medidor de quórum. Estado = forma + texto + color.

    Histórico: el veredicto se deriva de qué nodos estaban arriba (los contadores registrados lo
    confirman). En vivo, el llamador pasa el veredicto de una lectura LOCAL_QUORUM real: lo que el
    cliente ve de cada nodo no prueba que el quórum sea posible o imposible.
    """
    pos = {data.NODES[0]: (170, 46), data.NODES[1]: (70, 176), data.NODES[2]: (270, 176)}
    up = sum(1 for s in states.values() if s in ("up", "cql"))
    known = all(s != "unknown" for s in states.values())
    edges = "".join(
        f'<line x1="{pos[a][0]}" y1="{pos[a][1]}" x2="{pos[b][0]}" y2="{pos[b][1]}" '
        'stroke="rgba(148,163,184,0.22)" stroke-width="1.5" />'
        for a, b in zip(data.NODES, data.NODES[1:] + data.NODES[:1], strict=True)
    )
    nodes = ""
    for name, (x, y) in pos.items():
        state = states.get(name, "unknown")
        fill, stroke, text, dash = STATE_STYLE[state]
        if state in ("up", "cql"):
            mark = f'<circle cx="{x}" cy="{y}" r="9" fill="{fill}" />'
        elif state in ("down", "no-tcp"):
            mark = (
                f'<path d="M{x - 7} {y - 7} L{x + 7} {y + 7} M{x + 7} {y - 7} L{x - 7} {y + 7}" '
                f'stroke="{stroke}" stroke-width="2.4" stroke-linecap="round" />'
            )
        elif state in ("starting", "tcp-only"):
            mark = f'<path d="M{x} {y - 9} A9 9 0 0 1 {x} {y + 9} Z" fill="{stroke}" />'
        else:
            mark = f'<text x="{x}" y="{y + 5}" text-anchor="middle" fill="{stroke}" font-size="14">?</text>'
        # Etiqueta a la derecha del nodo superior y debajo de los inferiores: no cruza las aristas.
        lx, ly, anchor = (x + 36, y - 2, "start") if y < 100 else (x, y + 44, "middle")
        # «TCP sí · CQL sin verificar» en dos renglones: en uno se salía del dibujo.
        lines = "".join(
            f'<tspan x="{lx}" dy="{13 if i else 0}">{ui.esc(part)}</tspan>'
            for i, part in enumerate(text.split(" · "))
        )
        nodes += (
            f'<circle cx="{x}" cy="{y}" r="24" fill="#0b1322" stroke="{stroke}" stroke-width="2" '
            f'stroke-dasharray="{dash}" />{mark}'
            f'<text x="{lx}" y="{ly}" text-anchor="{anchor}" fill="{ui.INK}" font-size="13" '
            f'font-weight="600">{name.replace("cb-cassandra-", "nodo ")}</text>'
            f'<text x="{lx}" y="{ly + 16}" text-anchor="{anchor}" fill="{ui.INK_2}" font-size="11">{lines}</text>'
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
        color = "var(--good-ink)" if ok else "var(--crit-ink)"
        meter = RF_TEXT
    else:
        verdict, color, meter = "quórum sin verificar", "var(--muted)", RF_TEXT
    bars = "".join(
        f'<span class="{"on" if known and i < up else ""}"></span>'
        for i in range(data.REPLICATION_FACTOR)
    )
    return f"""<div class="cc-card" style="text-align:center">
      <svg viewBox="0 0 340 256" width="100%" style="max-width:340px" role="img" aria-label="Anillo Cassandra: {ui.esc(verdict)}">
      {edges}{nodes}</svg>
      <div class="cc-quorum"><div class="c">{ui.esc(meter)}</div>
      <div class="bars" aria-hidden="true">{bars}</div>
      <div class="v" style="color:{color}">{ui.esc(verdict)}</div>
      <div class="cc-src" style="margin-top:2px">{ui.esc(caption)}</div></div></div>"""


LANE_FILL = {"up": ui.GOOD, "down": "url(#cc-hatch)", "starting": ui.WARN}
LANE_TEXT = {"up": "arriba", "down": "detenido", "starting": "arrancando"}


def fault_timeline_svg(
    experiments: dict[str, data.FaultExperiment],
    after: tuple[str, str],
    cursor: datetime | None = None,
) -> str:
    """Los dos experimentos en una sola línea de tiempo: carriles por nodo y pendientes del diario.

    Todo sale de los registros parseados. Entre experimentos no hay registro y así se dibuja.
    Los pendientes son los contadores registrados (puntos); la línea entre ellos solo los une.
    """
    timed = [(name, [s for s in e.steps if s.at]) for name, e in experiments.items()]
    allsteps = [s for _, steps in timed for s in steps]
    if not allsteps:
        return ""
    t0 = min(s.at for s in allsteps).replace(second=0, microsecond=0)
    last = max(max(s.at for s in allsteps), *(s.counters_at for s in allsteps if s.counters_at))
    t1 = last.replace(second=0, microsecond=0) + timedelta(minutes=1)
    left, right, width = 132, 250, 1200
    span = (t1 - t0).total_seconds()

    def x(t: datetime) -> float:
        return left + (width - left - right) * (t - t0).total_seconds() / span

    lanes = {n: 74 + 34 * i for i, n in enumerate(data.NODES)}
    out = [
        '<defs><pattern id="cc-hatch" width="7" height="7" patternUnits="userSpaceOnUse" '
        f'patternTransform="rotate(45)"><rect width="7" height="7" fill="rgba(229,72,77,.18)"/>'
        f'<line x1="0" y1="0" x2="0" y2="7" stroke="{ui.CRIT}" stroke-width="3"/></pattern></defs>'
    ]
    for node, y in lanes.items():
        out.append(
            f'<text x="{left - 14}" y="{y + 15}" text-anchor="end" class="lab">'
            f"{node.replace('cb-cassandra-', 'nodo ')}</text>"
        )
        out.append(
            f'<rect x="{left}" y="{y + 9}" width="{width - left - right}" height="2" '
            'fill="rgba(148,163,184,.18)"/>'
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
                    f'height="20" fill="{LANE_FILL.get(state, ui.MUTED)}">'
                    f"<title>{node}: {LANE_TEXT.get(state, state)} desde {start:%H:%M:%S}</title></rect>"
                )
        summary = claims.fault_summary(experiments[name].steps)
        x0, x1 = x(steps[0].at), x(steps[-1].at)
        out.append(
            f'<path d="M{x0:.1f} 46 V40 H{x1:.1f} V46" fill="none" stroke="{ui.AXIS}"/>'
            f'<text x="{x0:.1f}" y="30" class="exp">{ui.esc(name.split(" · ")[1])}</text>'
        )
        if summary["down_s"] is not None:
            stop = next(s for s in steps if s.kind == "stop")
            label = f"{summary['down_s']:.0f} s con {summary['down']} caído" + (
                "s" if summary["down"] > 1 else ""
            )
            if summary["max_pending"] == 0:
                label += " · 0 pendientes"
            out.append(
                f'<text x="{x(stop.at) + 4:.1f}" y="{lanes[data.NODES[-1]] + 44}" class="note">'
                f"{label}</text>"
            )
    # Hueco entre experimentos: sin registro, no se inventa estado.
    for (_, a), (_, b) in itertools.pairwise(timed):
        xa, xb = x(a[-1].at) + 8, x(b[0].at) - 8
        if xb > xa:
            out.append(
                f'<text x="{(xa + xb) / 2:.1f}" y="{lanes[data.NODES[1]] + 15}" '
                'text-anchor="middle" class="gap">sin registro</text>'
            )
    # Pendientes en el diario.
    base, top = 290, 196
    points = sorted(
        (s.counters_at, s.counters["pending"]) for s in allsteps if s.counters and s.counters_at
    )
    peak = max((p for _, p in points), default=0) or 1
    out.append(
        f'<text x="{left - 14}" y="{base - 30}" text-anchor="end" class="lab">pendientes</text>'
        f'<text x="{left - 14}" y="{base - 12}" text-anchor="end" class="sub">en el diario</text>'
        f'<line x1="{left}" y1="{base}" x2="{width - right}" y2="{base}" stroke="{ui.AXIS}"/>'
    )
    yv = [(x(t), base - (base - top) * p / peak, p) for t, p in points]
    out.append(
        '<polyline fill="none" stroke="rgba(229,72,77,.55)" stroke-width="1.5" '
        f'stroke-dasharray="4 4" points="{" ".join(f"{a:.1f},{b:.1f}" for a, b, _ in yv)}"/>'
    )
    for (a, b, p), (t, _) in zip(yv, points, strict=True):
        color = ui.CRIT if p else ui.GOOD
        out.append(
            f'<circle cx="{a:.1f}" cy="{b:.1f}" r="5" fill="{color}"><title>{p} pendientes a las {t:%H:%M:%S}</title></circle>'
        )
        if p:
            out.append(
                f'<text x="{a + 9:.1f}" y="{b + 5:.1f}" class="val">{claims.fmt_int(p)}</text>'
            )
    # Después: replay.
    xr = width - right + 26
    out.append(
        f'<line x1="{width - right + 6}" y1="40" x2="{width - right + 6}" y2="{base}" '
        f'stroke="{ui.AXIS}" stroke-dasharray="2 4"/>'
        f'<text x="{xr}" y="{top - 4}" class="lab">después, con cb replay</text>'
        f'<text x="{xr}" y="{top + 30}" class="big">{ui.esc(after[0])} → {ui.esc(after[1])}</text>'
        f'<text x="{xr}" y="{top + 54}" class="sub">faltantes diario vs Cassandra</text>'
        f'<text x="{xr}" y="{top + 74}" class="sub">(cb reconcile)</text>'
    )
    # Eje de tiempo.
    tick = t0
    while tick <= t1:
        out.append(
            f'<text x="{x(tick):.1f}" y="{base + 24}" text-anchor="middle" class="sub">{tick:%H:%M}</text>'
        )
        tick += timedelta(minutes=1)
    if cursor is not None and t0 <= cursor <= t1:
        out.append(
            f'<line x1="{x(cursor):.1f}" y1="40" x2="{x(cursor):.1f}" y2="{base}" '
            f'stroke="{ui.GOLD}" stroke-width="2"/>'
        )
    aria = (
        "Línea de tiempo de los experimentos de falla; faltantes tras replay: "
        f"{ui.esc(after[0])} a {ui.esc(after[1])}"
    )
    return (
        f'<svg class="cc-timeline" viewBox="0 0 {width} {base + 36}" role="img" aria-label="{aria}">'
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


def _cluster_now(obs: runtime.Observation) -> None:
    """Diagnóstico de infraestructura. Es un sondeo de este cliente, no el estado de mercado: nunca
    se rotula EN VIVO; dice SONDEO ACTUAL y qué se verificó (TCP, CQL)."""
    snap = obs.snap
    st.markdown("### Clúster ahora")
    left, right = st.columns([1, 1.25])
    if not obs.forced and snap is not None and not snap.probe:
        # Se intentó observar y no hubo sondeo (error del cliente o sin destinos): no es grabado.
        with left:
            ring = dict.fromkeys(data.NODES, "unknown")
            ui.html_block(ring_svg(ring, caption="sondeo no disponible en este ciclo"))
        with right:
            ui.unavailable("Sondeo de nodos", snap.status_error or "sin destinos configurados")
        return
    if snap is None or not snap.probe:
        with left:
            ui.html_block(
                ring_svg(
                    dict.fromkeys(data.NODES, "unknown"), caption="modo grabado: no se consulta"
                )
            )
        with right:
            ui.banner(
                "<b>Estado actual no consultado.</b> En modo grabado el tablero no toca la red. "
                "Topología: 3 nodos en <code>dc1</code> (<code>compose.yaml</code>), keyspace "
                "<code>crypto</code> con NetworkTopologyStrategy <code>dc1:3</code> "
                "(<code>cql/schema.cql</code>), Cassandra 5.0.9 según "
                "<code>evidence/cassandra_distribution.txt</code>.",
                "hist",
            )
        return
    nodes = snap.nodes or [
        live.NodeCheck(p.name, p.port, p.reachable, p.latency_ms) for p in snap.probe
    ]
    states = {n.name: n.verdict for n in nodes}
    age = (obs.now - snap.fetched_at).total_seconds()
    with left:
        ui.html_block(
            ring_svg(
                states,
                caption=f"observado {snap.fetched_at:%H:%M:%S} UTC ({data.human_age(age)}) · "
                f"{snap.elapsed_ms:.0f} ms · se actualiza cada 5 s",
                live_verdict=quorum_verdict(snap),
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
            '<div class="cc-card">'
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


def _flow(cap: data.Capture, obs: runtime.Observation) -> None:
    st.markdown("### Flujo de ingesta: el diario va primero")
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
    replay_text = claims.reconcile_claims(runtime.reconcile(), _exp2_pending())["flow"]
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


def _walkthrough() -> None:
    experiments = runtime.experiments()
    rec = runtime.reconcile()
    after = claims.reconcile_claims(rec, _exp2_pending())
    one, two = (claims.fault_summary(e.steps) for e in experiments.values())
    ui.html_block(
        '<div class="cc-lede">'
        + ui.esc(
            claims.resilience_headline(
                one, two, int(rec["missing_after"].sum()), data.REPLICATION_FACTOR, data.QUORUM
            )
        )
        + "</div>"
    )
    first = next((s.at for e in experiments.values() for s in e.steps if s.at), None)
    day = f"{first:%Y-%m-%d}, " if first else ""
    ui.banner(
        f"<b>HISTÓRICO · {day}durante la captura real.</b> Se reproduce el registro de "
        "<code>evidence/</code>; no está ocurriendo una falla ahora. Los tres nodos comparten un "
        "solo host Docker: se prueba el comportamiento del quórum, no la tolerancia a fallas de hardware.",
        "hist",
    )
    st.session_state.setdefault("exp_name", next(iter(experiments)))
    name = st.session_state["exp_name"] or next(iter(experiments))
    exp = experiments[name]
    key = f"step::{name}"
    st.session_state.setdefault(key, 0)
    n = len(exp.steps)
    i = min(st.session_state[key], n - 1)
    step = exp.steps[i]
    cursor = step.at or step.counters_at
    ui.html_block(
        '<div class="cc-tl">'
        + fault_timeline_svg(experiments, (after["before"], after["after"]), cursor=cursor)
        + '<div class="cc-tl-key"><span><i class="k-up"></i>nodo arriba</span>'
        '<span><i class="k-down"></i>detenido</span><span><i class="k-start"></i>arrancando</span>'
        '<span><i class="k-pend"></i>pendientes (contador registrado)</span>'
        '<span><i class="k-cur"></i>paso seleccionado</span></div></div>'
    )
    ui.html_block(
        f'<div class="cc-src">{ui.source_note(" · ".join(e.source for e in experiments.values()))}'
        " → <code>evidence/reconcile_capture_before_replay.json</code> → "
        "<code>evidence/reconcile_capture.json</code></div>"
    )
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
        ui.html_block(ring_svg(step.node_state, caption=f"HISTÓRICO · {when} · nodos: {basis}"))
    with mid:
        # Contador vigente en este paso: el último registrado hasta aquí.
        last = next((s for s in reversed(exp.steps[: i + 1]) if s.counters), None)
        if last:
            c = last.counters
            ui.html_block(
                '<div style="display:grid;grid-template-columns:1fr 1fr;gap:8px">'
                + ui.kpi("Recibidos", ui.fmt_int(c["received"]))
                + ui.kpi("Escritos", ui.fmt_int(c["written"]))
                + ui.kpi(
                    "Pendientes",
                    ui.fmt_int(c["pending"]),
                    value_class="cc-down" if c["pending"] else "",
                )
                + ui.kpi("Reintentos", ui.fmt_int(c["retries"]))
                + "</div>"
                + f'<div class="cc-src">contador del colector a las {last.counters_at:%H:%M:%S} UTC'
                + ("" if last is step else " (último registrado antes de este paso)")
                + "</div>"
            )
        ui.banner(ui.esc(NARRATIVE.get((name, step.kind), "")).replace("`", ""), "gold")
    with right:
        ui.html_block('<div class="cc-label">Evidencia de este paso</div>')
        ui.html_block(ui.evidence("\n".join(step.lines)))
        ui.html_block(f'<div class="cc-src">{ui.source_note(exp.source)}</div>')


def _reconcile() -> None:
    st.markdown("### Reconciliación: diario vs Cassandra")
    rec = runtime.reconcile()
    k = claims.reconcile_claims(rec, _exp2_pending())
    c1, c2, c3 = st.columns(3)
    c1.markdown(ui.kpi("Tickers únicos en el diario", k["journal"]), unsafe_allow_html=True)
    c2.markdown(
        ui.kpi("Faltantes antes del replay", k["before"], k["before_sub"], value_class="cc-down"),
        unsafe_allow_html=True,
    )
    c3.markdown(
        ui.kpi("Faltantes después de cb replay", k["after"], k["after_sub"], value_class="cc-up"),
        unsafe_allow_html=True,
    )
    fig = go.Figure()
    fig.add_trace(go.Bar(
        y=rec["product_id"], x=rec["missing_before"], orientation="h", name="faltantes antes del replay",
        marker=dict(color=ui.CRIT), text=rec["missing_before"], textposition="outside",
        hovertemplate="%{x} faltantes<extra>antes</extra>",
    ))  # fmt: skip
    fig.add_trace(go.Bar(
        y=rec["product_id"], x=rec["missing_after"], orientation="h", name="faltantes después",
        marker=dict(color=ui.GOOD), text=rec["missing_after"], textposition="outside",
        hovertemplate="%{x} faltantes<extra>después</extra>",
    ))  # fmt: skip
    ui.style_fig(fig, height=250, legend=True)
    fig.update_layout(barmode="group", hovermode="closest", bargap=0.3)
    fig.update_traces(textfont=dict(color=ui.INK_2, size=11), cliponaxis=False)
    fig.update_yaxes(autorange="reversed")
    ui.chart(fig)
    ui.html_block(
        f'<div class="cc-src">{ui.source_note("evidence/reconcile_capture_before_replay.json → evidence/reconcile_capture.json")}'
        " · cuenta pares únicos (product_id, trade_id). «Sin pérdida» aplica solo entre el diario y "
        "Cassandra para esta captura.</div>"
    )


def render() -> None:
    def live_part(obs: runtime.Observation) -> None:
        # Con red (aunque Cassandra no responda), el diagnóstico va junto a la cabecera y se
        # refresca con ella. En grabado forzado no hay nada que refrescar: va al final.
        if not obs.forced:
            with ui.guard("Clúster"):
                _cluster_now(obs)

    shell.page_top("Cassandra ante fallas", live_part)
    obs = runtime.observation()
    with ui.guard("Experimentos de falla"):
        st.markdown("### Dos experimentos de falla, en una línea de tiempo")
        _walkthrough()
    with ui.guard("Reconciliación"):
        _reconcile()
    with ui.guard("Flujo de ingesta"):
        _flow(runtime.capture(), obs)
    if obs.forced:
        with ui.guard("Clúster"):
            _cluster_now(obs)


if __name__ == "__main__":  # Streamlit ejecuta cada página como script
    render()
