"""Vista B · Infraestructura y resiliencia: el anillo, el flujo de ingesta y los dos experimentos.

Los experimentos se reproducen paso a paso desde `evidence/cassandra_*_down.txt`; son registros
históricos y así se rotulan. Esta vista no puede detener ni arrancar contenedores.
"""

from __future__ import annotations

from datetime import UTC, datetime

import plotly.graph_objects as go
import streamlit as st

from dashboard import claims, data, live, runtime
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
        nodes += (
            f'<circle cx="{x}" cy="{y}" r="24" fill="#0b1322" stroke="{stroke}" stroke-width="2" '
            f'stroke-dasharray="{dash}" />{mark}'
            f'<text x="{lx}" y="{ly}" text-anchor="{anchor}" fill="{ui.INK}" font-size="13" '
            f'font-weight="600">{name.replace("cb-cassandra-", "nodo ")}</text>'
            f'<text x="{lx}" y="{ly + 16}" text-anchor="{anchor}" fill="{ui.INK_2}" font-size="11">{text}</text>'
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
      <svg viewBox="0 0 340 240" width="100%" style="max-width:340px" role="img" aria-label="Anillo Cassandra: {ui.esc(verdict)}">
      {edges}{nodes}</svg>
      <div class="cc-quorum"><div class="c">{ui.esc(meter)}</div>
      <div class="bars" aria-hidden="true">{bars}</div>
      <div class="v" style="color:{color}">{ui.esc(verdict)}</div>
      <div class="cc-src" style="margin-top:2px">{ui.esc(caption)}</div></div></div>"""


def quorum_verdict(snap: live.LiveSnapshot) -> tuple[str, bool | None]:
    """Veredicto de quórum en vivo: solo lo que prueba una lectura LOCAL_QUORUM de esta observación."""
    q = snap.quorum
    if q is None or q.ok is None:
        return f"quórum sin verificar · {q.detail if q else 'sin lectura'}", None
    if q.ok:
        via = f" vía {q.coordinator}" if q.coordinator else ""
        return f"✓ lectura LOCAL_QUORUM confirmada{via}", True
    return f"✗ {q.detail}", False


@st.fragment(run_every=None if runtime.forced_recorded() else 5)
def _cluster_now() -> None:
    _, snap = runtime.current()
    st.markdown("### Clúster ahora")
    left, right = st.columns([1, 1.25])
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
    age = (datetime.now(UTC) - snap.fetched_at).total_seconds()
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
                cql = f"CQL {n.query_ms:.0f} ms"
            elif n.pool is None:
                cql = "sin sesión del tablero"
            else:
                cql = f"CQL falló ({n.query_error})" if n.query_error else "CQL sin respuesta"
            pool = "" if n.pool is None else f" · {n.pool} conexión(es) autenticada(s)"
            rows[n.name] = f"{tcp} · {cql}{pool}"
        if snap.status:
            rows["versión / dc"] = (
                f"Cassandra {snap.status['release_version']} · {snap.status['data_center']}"
            )
        if not snap.observation_ok:
            rows["lectura de este ciclo"] = snap.failure() or "conectando"
        ui.html_block(
            '<div class="cc-card">'
            + ui.kv_table(rows)
            + '<div class="cc-src">'
            + ui.source_note(
                "socket TCP + SELECT de system.local coordinado por cada nodo (cb_monitor)",
                kind="live",
            )
            + "<br>Lo que ve este cliente. Que el tablero no logre hablar con un nodo no prueba "
            "que el nodo esté fuera del anillo: otro coordinador puede seguir usándolo como "
            "réplica. El estado del anillo lo da <code>nodetool status</code>.</div></div>"
        )


def _exp2_pending() -> int | None:
    """Pendientes del último contador registrado en el experimento de dos nodos caídos."""
    exp = next((e for k, e in runtime.experiments().items() if "dos nodos" in k), None)
    last = next((s for s in reversed(exp.steps) if s.counters), None) if exp else None
    return last.counters["pending"] if last else None


def _flow(cap: data.Capture) -> None:
    st.markdown("### Flujo de ingesta: el diario va primero")
    _, snap = runtime.current()
    c_state, age, row = (
        live.collector_freshness(snap, datetime.now(UTC))
        if snap is not None and snap.status
        else (None, None, None)
    )
    if snap is not None and not snap.observation_ok:
        c_state = None  # dato reutilizado: «último estado conocido», nunca «ahora»
    prefix = "ahora" if c_state is data.Freshness.LIVE else "último estado conocido"
    live_m = (
        f"{prefix}: {row.get('received')} recibidos · {row.get('written')} escritos · {row.get('pending')} pendientes "
        f"({data.human_age(age)})"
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


def _walkthrough() -> None:
    st.markdown("### Experimentos de falla controlada")
    experiments = runtime.experiments()
    first = next((s.at for e in experiments.values() for s in e.steps if s.at), None)
    day = f"{first:%Y-%m-%d}, " if first else ""
    ui.banner(
        f"<b>HISTÓRICO · {day}durante la captura real.</b> Estos pasos reproducen el registro "
        "de <code>evidence/</code>; no está ocurriendo una falla ahora. Los tres nodos comparten un "
        "solo host Docker: se prueba el comportamiento del quórum, no la tolerancia a fallas de hardware.",
        "hist",
    )
    name = st.segmented_control(
        "Experimento", list(experiments), default=next(iter(experiments)), key="exp_name"
    ) or next(iter(experiments))
    exp = experiments[name]
    key = f"step::{name}"
    st.session_state.setdefault(key, 0)
    n = len(exp.steps)
    b1, b2, _ = st.columns([1, 1, 6])
    if b1.button(
        "◀ Anterior", key=f"prev::{name}", disabled=st.session_state[key] == 0, width="stretch"
    ):
        st.session_state[key] -= 1
    if b2.button(
        "Siguiente ▶", key=f"next::{name}", disabled=st.session_state[key] >= n - 1, width="stretch"
    ):
        st.session_state[key] += 1
    i = st.session_state[key]
    step = exp.steps[i]
    chips = "".join(
        f'<div class="cc-step {"on" if j == i else "done" if j < i else ""}">'
        f'<div class="n">PASO {j + 1}</div><div class="t">{ui.esc(s.label)}</div></div>'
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
    series = exp.counter_series()
    if series:
        fig = go.Figure()
        for field, label, color in (
            ("written", "escritos en Cassandra", ui.GOOD),
            ("received", "recibidos", ui.ACCENT),
            ("pending", "pendientes en el diario", ui.CRIT),
        ):
            fig.add_trace(
                go.Scatter(
                    x=[s["at"] for s in series],
                    y=[s[field] for s in series],
                    name=label,
                    mode="lines+markers",
                    line=dict(color=color, width=2, dash="dot" if field == "received" else None),
                    marker=dict(size=8),
                    hovertemplate=f"%{{y:,}} {label}<extra></extra>",
                )
            )
        for s in exp.steps:
            if s.kind in ("stop", "start") and s.at:
                fig.add_vline(x=s.at, line=dict(color=ui.AXIS, dash="dot", width=1))
                fig.add_annotation(
                    x=s.at, y=1, yref="paper", text=s.label.replace("docker ", ""), showarrow=False,
                    font=dict(size=10, color=ui.MUTED), xanchor="left", yanchor="top",
                )  # fmt: skip
        if step.at:
            fig.add_vline(x=step.at, line=dict(color=ui.GOLD, width=1.5))
        ui.style_fig(fig, height=280, legend=True)
        fig.update_xaxes(tickformat="%H:%M:%S", hoverformat="%H:%M:%S UTC")
        st.markdown("#### Contadores del colector durante el experimento")
        ui.chart(fig)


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
    st.markdown("## Infraestructura y resiliencia")
    with ui.guard("Clúster"):
        _cluster_now()
    with ui.guard("Flujo de ingesta"):
        _flow(runtime.capture())
    with ui.guard("Experimentos de falla"):
        _walkthrough()
    with ui.guard("Reconciliación"):
        _reconcile()


if __name__ == "__main__":  # Streamlit ejecuta cada página como script
    render()
