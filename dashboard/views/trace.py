"""Vista 04 · Trazabilidad: ¿podemos seguir un evento de punta a punta?

El ejemplo principal es la traza verificada de `docs/TRACE.md` (se muestra tal cual): un riel con
las estaciones del recorrido y, debajo, el detalle de la estación elegida. El explorador rastrea
otros eventos de la captura con las fuentes disponibles y lo rotula como cálculo del tablero.
"""

from __future__ import annotations

import json
import re
from datetime import timedelta

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from dashboard import claims, data, runtime, shell, visuals
from dashboard import components as ui

VIEWS = ["Evento verificado", "Rastrear otro evento"]

# Opciones del selector bajo el riel: mismos nombres que las estaciones de `claims.trace_stations`
# para que el clic y el punto resaltado se lean como una sola cosa. «Interpretación» no es una
# estación (resume todo el recorrido), por eso no resalta ninguna.
STAGES = [
    ("coinbase", "Evento"),
    ("journal", "Diario"),
    ("cassandra", "Fila"),
    ("silver", "Silver"),
    ("gold", "Gold"),
    ("result", "Métricas"),
    ("meaning", "Interpretación"),
]
# Campos del payload que hacen posible la traza (identidad, hora y el valor que se sigue).
KEY_FIELDS = {
    "product_id": "partición en Cassandra; con trade_id, la identidad del evento",
    "trade_id": "identidad del evento; ordena dentro de la partición",
    "time": "hora del evento; fija bucket_start y event_time",
    "price": "el valor que seguimos: llega como texto",
    "last_size": "tamaño de la operación, también texto",
}
# Columnas que silver agrega a la fila (enriquecimiento y banderas de calidad).
SILVER_ADDS = ("mid", "rel_spread_bps", "flag_crossed_quote", "flag_price_outside_24h",
               "flag_nonpositive_quote", "asset_name", "category")  # fmt: skip
WINDOW = timedelta(minutes=3)  # contexto de las gráficas alrededor de la barra del evento

# Estilos de esta página: solo se inyectan aquí (Streamlit los retira al cambiar de página).
CSS = """
<style>
.st-key-trace_view, .st-key-trace_view > div { display: flex; justify-content: flex-end; width: 100%; }
.st-key-trace_view [data-testid="stButtonGroup"] { justify-content: flex-end; }
.st-key-trace_stage button p, .st-key-trace_view button p { font-size: 1.02rem; }
/* El botón primario del formulario: texto oscuro sobre el relleno claro del tema (legible al proyectar). */
button[kind="primaryFormSubmit"] p { color: var(--bg) !important; font-weight: 600; }
.tr-prov { display:flex; align-items:center; gap:16px; flex-wrap:wrap; color: var(--ink-2); font-size: 1.02rem; line-height:1.45; }
.tr-prov code { font-size: .92rem; color: var(--ink-2); background: transparent; padding: 0; }
.tr-raw { font-family: var(--mono); font-size: .95rem; line-height: 1.7; color: var(--muted);
  background: var(--surface); border: 1px solid var(--line); border-radius: 6px; padding: 14px 16px;
  white-space: pre-wrap; word-break: normal; overflow-wrap: anywhere; }
.tr-raw .k { color: var(--ink); font-weight: 600; border-bottom: 2px solid var(--ink-2); white-space: nowrap; }
.tr-fields { width: 100%; border-collapse: collapse; }
.tr-fields td { border: none !important; border-bottom: 1px solid var(--line) !important; padding: 8px 8px 8px 0; vertical-align: top; }
.tr-fields td.f { font-family: var(--mono); font-size: .92rem; color: var(--muted); width: 1%; white-space: nowrap; padding-right: 18px; }
.tr-fields td.v { font-family: var(--mono); font-size: 1rem; color: var(--ink); width: 1%; white-space: nowrap; padding-right: 18px; }
.tr-fields td.r { color: var(--ink-2); font-size: .98rem; line-height: 1.4; }
.tr-body { color: var(--ink-2); font-size: 1.05rem; line-height: 1.55; max-width: 72ch; }
.tr-body code { font-size: .9rem; color: var(--ink-2); background: transparent; padding: 0; }
.tr-body b { color: var(--ink); }
.tr-figs { display: flex; gap: 48px; flex-wrap: wrap; margin: 4px 0 18px; }
.tr-env { font-family: var(--mono); font-size: .95rem; border-collapse: collapse; width: 100%; }
.tr-env td { padding: 7px 10px 7px 0; border-bottom: 1px solid var(--line); vertical-align: top; }
.tr-env td:first-child { color: var(--muted); width: 22%; }
.tr-env td:last-child { color: var(--ink); overflow-wrap: anywhere; }
.tr-env .dim { color: var(--muted); }
.tr-key { display: flex; gap: 14px; flex-wrap: wrap; margin: 2px 0 14px; }
.tr-key .grp { border: 1px solid var(--line-strong); border-radius: 6px; padding: 10px 14px 12px; flex: 1 1 300px; }
.tr-key .grp.part { border-color: var(--ink-2); }
.tr-key .gl { color: var(--ink-2); font-size: .98rem; font-weight: 600; margin-bottom: 8px; }
.tr-key .gl span { color: var(--muted); font-weight: 400; }
.tr-key .cols { display: flex; gap: 22px; flex-wrap: wrap; }
.tr-key .c .n { font-family: var(--mono); font-size: .9rem; color: var(--muted); }
.tr-key .c .v { font-family: var(--serif); font-size: 1.45rem; color: var(--ink); font-variant-numeric: tabular-nums; margin-top: 2px; }
.tr-pk { font-family: var(--mono); font-size: .95rem; color: var(--muted); margin: 0 0 10px; }
.tr-pk b { color: var(--ink); font-weight: 600; }
.tr-tx { display: grid; grid-template-columns: 12ch 1fr 2.2em 1fr; gap: 6px 14px; align-items: baseline; margin: 4px 0 14px; }
.tr-tx .h { color: var(--muted); font-size: .92rem; }
.tr-tx .f { font-family: var(--mono); color: var(--muted); font-size: .92rem; }
.tr-tx .v { font-family: var(--mono); color: var(--ink); font-size: 1.12rem; overflow-wrap: anywhere; }
.tr-tx .s { color: var(--muted); font-size: .92rem; }
.tr-tx .a { color: var(--muted); font-size: 1.3rem; text-align: center; }
.tr-stage { border-left: 2px solid var(--line-strong); padding: 6px 0 14px 18px; margin: 0 0 8px; }
.tr-stage .hd { display:flex; justify-content:space-between; align-items:center; gap:10px; flex-wrap:wrap; margin-bottom: 8px; }
.tr-stage .hd b { font-family: var(--serif); font-size: 1.3rem; font-weight: 500; color: var(--ink); }
.tr-stage .hd .cc-label { color: var(--muted); margin-right: 8px; }
.tr-stage .cc-kv, .tr-stage .cc-ev { max-width: 1240px; }
</style>
"""


def _run():
    """La corrida elegida en la sesión: todo lo de esta página sale de ella."""
    return runtime.bundle()


def _res() -> str:
    """Directorio de resultados de la corrida, relativo (para citar la fuente)."""
    return data.rel(data.resolve(_run()).results)


def _trace_label() -> str:
    path = data.resolve(_run()).trace_md
    return data.rel(path) if path is not None else "TRACE.md (esta corrida no tiene)"


def _pretty(raw: str) -> str:
    try:
        return json.dumps(json.loads(raw), indent=2, ensure_ascii=False)
    except ValueError:
        return raw


def _prose(lines: list[str]) -> str:
    """El texto de TRACE.md lleva `código` en Markdown; aquí se muestra escapado y en mono."""
    out = []
    for line in lines:
        parts = ui.esc(line).split("`")
        out.append("".join(f"<code>{p}</code>" if i % 2 else p for i, p in enumerate(parts)))
    return "<br>".join(out).replace("**", "")


def _para(lines: list[str]) -> str:
    """Igual que `_prose`, pero une los renglones partidos del Markdown en un solo párrafo."""
    return _prose([" ".join(lines)])


def _signed(value: float) -> str:
    """Signo tipográfico (− en vez de guion) para cifras grandes en serif."""
    return f"{value:+.2f}".replace("-", "\u2212")


def _verified_answer() -> str:
    """Respuesta de la pregunta, compuesta con el producto y el trade_id del JSON de TRACE.md.

    Si la traza falta devuelve "" (sin respuesta): el aviso «Traza · no disponible» lo da el
    cuerpo de la página, y así no aparece duplicado ni se cuela en la vista del explorador.
    """
    if data.resolve(_run()).trace_md is None:
        # Corrida sin traza: la respuesta lo dice (el aviso de abajo explica qué hacer).
        return "No con una traza verificada: esta grabación no tiene TRACE.md."
    try:
        return claims.trace_answer(runtime.trace_sections(_run()))
    except Exception:
        return ""


def _explorer_answer() -> str:
    return "Elige cualquier otra operación de la captura y mira hasta dónde llega."


def _highlight_raw(raw: str) -> str:
    """El payload exacto (sin reformatear) con los campos clave resaltados; todo escapado."""
    spans = []
    for name in KEY_FIELDS:
        found = re.search(rf'"{name}":("(?:[^"\\]|\\.)*"|[^,}}]+)', raw)
        if found:
            spans.append(found.span())

    # <wbr> tras cada coma: el texto se parte entre campos, no a mitad de una clave o un número.
    def plain(text: str) -> str:
        return ui.esc(text).replace(",", ",<wbr>")

    out, pos = [], 0
    for start, end in sorted(spans):
        out.append(plain(raw[pos:start]))
        out.append(f'<span class="k">{ui.esc(raw[start:end])}</span>')
        pos = end
    out.append(plain(raw[pos:]))
    return f'<div class="tr-raw">{"".join(out)}</div>'


def _bar_window(frame: pd.DataFrame, bar: pd.Timestamp, product: str) -> pd.DataFrame:
    rows = frame[
        (frame["product_id"] == product)
        & (frame["bar_start"] >= bar - WINDOW)
        & (frame["bar_start"] <= bar + WINDOW)
    ]
    return rows.sort_values("bar_start")


def _end_label(fig: go.Figure, x, y, text: str, color: str) -> None:
    fig.add_annotation(
        x=x, y=y, text=text, showarrow=False, xanchor="left", xshift=8,
        font=dict(color=color, size=15),
    )  # fmt: skip


def _mark_event(fig: go.Figure, bar: pd.Timestamp, bar_end: pd.Timestamp, x, y, text: str) -> None:
    """Barra del evento como franja tenue y el evento como anillo de tinta con su rótulo."""
    fig.add_vrect(
        x0=bar, x1=bar_end, fillcolor="rgba(243,240,232,0.09)", line_width=0, layer="below"
    )
    fig.add_trace(
        go.Scatter(
            x=[x], y=[y], mode="markers", hoverinfo="skip", showlegend=False,
            marker=dict(size=17, color="rgba(0,0,0,0)", line=dict(color=ui.INK, width=2.5)),
        )
    )  # fmt: skip
    fig.add_annotation(
        x=x, y=y, text=text, showarrow=True, arrowcolor=ui.INK_2, arrowwidth=1.5, ax=40, ay=-150,
        font=dict(color=ui.INK, size=15), xanchor="left", bgcolor=ui.BG, borderpad=3,
    )  # fmt: skip


def _gold_chart(sec, raw: dict, bar: pd.Timestamp, bar_end: pd.Timestamp, step: timedelta) -> None:
    """Cierres de BTC alrededor de la barra; cada punto se dibuja al terminar su barra de 10 s,
    que es cuando el cierre queda fijado: así el evento cae justo sobre el punto de su barra."""
    product = raw["product_id"]
    rows = _bar_window(runtime.bars(_run()), bar, product)
    if rows.empty:
        raise data.SourceMissing("bars_10s.csv sin barras alrededor del evento")
    color = ui.ASSET_COLORS.get(product, ui.INK_2)
    ends = rows["bar_start"] + step
    fig = go.Figure(
        go.Scatter(
            x=ends, y=rows["close"], mode="lines+markers", connectgaps=False,
            line=dict(color=color, width=2.5), marker=dict(size=6, color=color),
            customdata=rows["bar_start"].dt.strftime("%H:%M:%S"),
            hovertemplate="barra %{customdata} · cierre %{y:,.2f}<extra></extra>",
        )
    )  # fmt: skip
    event = pd.Timestamp(raw["time"]).tz_convert("UTC")
    _mark_event(
        fig,
        bar,
        bar_end,
        event,
        float(raw["price"]),
        f"trade_id {ui.esc(raw['trade_id'])} · cierre",
    )
    ui.style_fig(fig, height=330)
    fig.update_layout(hovermode="closest", margin=dict(l=8, r=12, t=40, b=8))
    fig.update_yaxes(tickformat=",.0f")
    fig.update_xaxes(tickformatstops=ui.TIME_TICKSTOPS)
    ui.chart(fig)


def _q5_chart(raw: dict, bar: pd.Timestamp, bar_end: pd.Timestamp, step: timedelta) -> None:
    """Cierre, SMA6 y SMA18 de Q5 alrededor de la barra, con la misma convención de tiempo."""
    product = raw["product_id"]
    rows = _bar_window(runtime.series("q5_ma_series.csv", _run()), bar, product)
    if rows.empty:
        raise data.SourceMissing("q5_ma_series.csv sin filas alrededor del evento")
    ends = rows["bar_start"] + step
    fig = go.Figure()
    series = [
        ("close", "cierre", ui.ASSET_COLORS.get(product, ui.INK_2), "solid", 2.5),
        ("sma_fast", "SMA6", ui.INK, "solid", 2),
        ("sma_slow", "SMA18", ui.MUTED, "dash", 2),
    ]
    for col, label, color, dash, width in series:
        fig.add_trace(
            go.Scatter(
                x=ends, y=rows[col], mode="lines", name=label, connectgaps=False,
                line=dict(color=color, width=width, dash=dash),
                customdata=rows["bar_start"].dt.strftime("%H:%M:%S"),
                hovertemplate=f"barra %{{customdata}} · {label} %{{y:,.2f}}<extra></extra>",
            )
        )  # fmt: skip
        last = rows[col].last_valid_index()
        if last is not None:
            _end_label(fig, ends[last], rows.at[last, col], label, color)
    event = pd.Timestamp(raw["time"]).tz_convert("UTC")
    _mark_event(
        fig, bar, bar_end, event, float(raw["price"]), f"trade_id {ui.esc(raw['trade_id'])}"
    )
    ui.style_fig(fig, height=330)
    fig.update_layout(hovermode="closest", margin=dict(l=8, r=70, t=40, b=8))
    fig.update_yaxes(tickformat=",.0f")
    fig.update_xaxes(tickformatstops=ui.TIME_TICKSTOPS)
    ui.chart(fig)


def _full_record(render) -> None:
    with st.expander("Ver registro completo"):
        render()


def _detail(key: str, sec: dict, stations: dict, etl: dict) -> None:
    """Detalle de la estación elegida: lo esencial a la vista, el registro completo bajo demanda."""
    raw = json.loads(sec[1].code)
    metrics = data.trace_metrics(sec)
    gold = sec[4].table
    step = timedelta(seconds=int(etl["bar_seconds"]))
    bar = pd.Timestamp(gold["bar_start"]).tz_localize("UTC")
    bar_end = bar + step
    left, right = st.columns([1.45, 1], gap="large")
    if key == "coinbase":
        with left:
            ui.html_block(
                ui.heading("El JSON tal como llegó", "canal ticker; se guarda igual en el diario y en Cassandra (raw_json)")
                + _highlight_raw(sec[1].code)
            )  # fmt: skip
        with right:
            rows = "".join(
                f'<tr><td class="f">{ui.esc(k)}</td><td class="v">{ui.esc(raw[k])}</td>'
                f'<td class="r">{ui.esc(why)}</td></tr>'
                for k, why in KEY_FIELDS.items()
                if k in raw
            )
            ui.html_block(
                ui.heading("Los campos que hacen posible la traza")
                + f'<table class="tr-fields">{rows}</table>'
            )
        _full_record(lambda: st.code(_pretty(sec[1].code), language="json"))
    elif key == "journal" and 0 not in sec:
        # La traza de esta corrida no trae la línea del diario: se dice, sin inventarla.
        ui.html_block(
            ui.not_in_run(
                "Diario",
                f"{_trace_label()} no incluye la sección 0 (la línea del diario durable). El resto "
                "del recorrido sí es de la traza; «Rastrear otro evento» busca la línea en el "
                "diario local si está en este equipo.",
            )
        )
    elif key == "journal":
        journal = json.loads(sec[0].code)
        prose0 = " ".join(sec[0].prose)
        line = re.search(r"línea (\d+)", prose0)
        identical = "idéntico" in prose0
        with left:
            figs = ui.figure(stations["journal"]["value"], "después del time del evento")
            if line:
                figs += ui.figure(ui.fmt_int(int(line[1])), "línea del diario", size="lg")
            if identical:
                figs += ui.figure(
                    "idéntico", "raw = raw_json de Cassandra, carácter por carácter", size="lg"
                )
            payload = str(journal.get("raw", ""))
            env = (
                f"<tr><td>received_at</td><td>{ui.esc(journal.get('received_at', '—'))}</td></tr>"
                f"<tr><td>connection</td><td>{ui.esc(journal.get('connection', '—'))}</td></tr>"
                f'<tr><td>raw</td><td>{ui.esc(payload[:56])}<span class="dim">…</span></td></tr>'
            )
            ui.html_block(
                f'<div class="tr-figs">{figs}</div>'
                + ui.heading("La procedencia va aparte del payload")
                + f'<table class="tr-env">{env}</table>'
            )
        with right:
            ui.html_block(
                ui.heading("Qué confirma")
                + f'<div class="tr-body">{_prose(sec[0].prose[1:])}</div>'
            )

        def journal_record() -> None:
            st.code(_pretty(sec[0].code), language="json", wrap_lines=True)
            ui.html_block(f'<div class="tr-body">{_prose(sec[0].prose)}</div>')

        _full_record(journal_record)
    elif key == "cassandra":
        cass = sec[2].table
        part = "".join(
            f'<div class="c"><div class="n">{ui.esc(k)}</div><div class="v">{ui.esc(cass.get(k, "—"))}</div></div>'
            for k in ("product_id", "bucket_start")
        )
        clus = "".join(
            f'<div class="c"><div class="n">{ui.esc(k)}</div><div class="v">{ui.esc(cass.get(k, "—"))}</div></div>'
            for k in ("event_time", "trade_id")
        )
        with left:
            ui.html_block(
                ui.heading("La fila en crypto.ticks_by_product_bucket")
                + '<div class="tr-pk">PRIMARY KEY ((<b>product_id</b>, <b>bucket_start</b>), <b>event_time</b>, <b>trade_id</b>)</div>'
                + f'<div class="tr-key"><div class="grp part"><div class="gl">Clave de partición <span>· dónde vive la fila</span></div><div class="cols">{part}</div></div>'
                + f'<div class="grp"><div class="gl">Clave de agrupamiento <span>· orden dentro de la partición</span></div><div class="cols">{clus}</div></div></div>'
            )  # fmt: skip
        with right:
            env = (
                f"<tr><td>event_time</td><td>{ui.esc(cass.get('event_time', '—'))}</td></tr>"
                f"<tr><td>event_time_us</td><td>{ui.esc(cass.get('event_time_us', '—'))}</td></tr>"
            )
            ui.html_block(
                ui.heading("Milisegundos y microsegundos", "timestamp de Cassandra guarda ms; event_time_us conserva los µs del payload")
                + f'<table class="tr-env">{env}</table>'
            )  # fmt: skip

        def row_record() -> None:
            ui.html_block(
                f'<div class="tr-body">{_para(sec[2].prose)}</div>' + ui.kv_table(sec[2].table)
            )

        _full_record(row_record)
    elif key == "silver":
        silver, cass = sec[3].table, sec[2].table
        with left:
            ui.html_block(
                ui.heading("El mismo valor, con su tipo")
                + '<div class="tr-tx"><div></div><div class="h">antes</div><div></div><div class="h">silver</div>'
                + f'<div class="f">price</div><div><div class="v">"{ui.esc(raw["price"])}"</div><div class="s">texto en el JSON</div></div>'
                + f'<div class="a">→</div><div><div class="v">{ui.esc(silver.get("price", "—"))}</div><div class="s">decimal(38,18), sin pasar por float</div></div>'
                + f'<div class="f">event_time</div><div><div class="v">{ui.esc(cass.get("event_time", "—"))}</div><div class="s">Cassandra, en ms</div></div>'
                + f'<div class="a">→</div><div><div class="v">{ui.esc(silver.get("event_time", "—"))}</div><div class="s">reconstruido desde event_time_us</div></div></div>'
            )  # fmt: skip
        with right:
            # Lo que silver agrega (no lo que ya se ve a la izquierda): enriquecimiento y banderas
            # de esta fila, y lo que deduplicó o apartó en toda la captura (etl_summary.json).
            added = {k: v for k, v in silver.items() if k in SILVER_ADDS}
            counts = etl["counts"]
            ui.html_block(
                ui.heading("Lo que silver agrega", f"en toda la captura: {counts['duplicates_removed']} duplicados, {counts['quarantine']} en cuarentena")
                + f'<table class="tr-env">{"".join(f"<tr><td>{ui.esc(k)}</td><td>{ui.esc(v)}</td></tr>" for k, v in added.items())}</table>'
                + f'<div class="cc-src">{ui.source_note(f"{_res()}/etl_summary.json")} · duplicados y cuarentena</div>'
            )  # fmt: skip

        def silver_record() -> None:
            ui.html_block(
                f'<div class="tr-body">{_para(sec[3].prose)}</div>' + ui.kv_table(sec[3].table)
            )

        _full_record(silver_record)
    elif key == "gold":
        with left:
            ui.html_block(
                ui.heading(
                    f"{raw['product_id'].split('-')[0]} alrededor del evento",
                    f"cierre de cada barra de {etl['bar_seconds']} s, dibujado al terminar la barra",
                )
            )
            # Guard propio: si falta el CSV, solo la gráfica queda «no disponible» (la traza sigue).
            with ui.guard("Traza"):
                _gold_chart(sec, raw, bar, bar_end, step)
                ui.html_block(
                    f'<div class="cc-src">{ui.source_note(f"{_res()}/bars_10s.csv")}</div>'
                )
        with right:
            ret_bps = float(gold["log_return"]) * 1e4
            cover = (
                "sin huecos de trade_id"
                if float(gold["coverage"]) == 1.0
                else "operaciones observadas / abarcadas"
            )
            ui.html_block(
                ui.heading(f"La barra {bar:%H:%M:%S}–{bar_end:%H:%M:%S} UTC", "el evento es su última operación: su precio es el cierre")
                + '<div class="tr-figs" style="flex-direction:column;gap:22px">'
                + ui.figure(str(gold["n_ticks"]), "ticks agrupados en la barra", size="md")
                + ui.figure(str(gold["coverage"]), f"cobertura · {cover}", size="md")
                + ui.figure(_signed(ret_bps), "retorno logarítmico frente a la barra anterior", size="md", unit="bps")
                + "</div>"
            )  # fmt: skip
        _full_record(lambda: ui.html_block(ui.kv_table(sec[4].table)))
    elif key == "result":
        regime = "bajista" if metrics["regime_sma"] < 0 else "alcista"
        sym = raw["product_id"].split("-")[0]
        with left:
            ui.html_block(
                ui.heading(
                    "Q5 · medias móviles alrededor del evento",
                    f"SMA6 por debajo de SMA18 = régimen bajista · cada punto al terminar su barra de {etl['bar_seconds']} s",
                )
            )
            with ui.guard("Traza"):
                _q5_chart(raw, bar, bar_end, step)
                ui.html_block(
                    f'<div class="cc-src">{ui.source_note(f"{_res()}/q5_ma_series.csv")}</div>'
                )
        with right:
            ui.html_block(
                ui.heading("Lo que aporta este evento")
                + '<div class="tr-figs" style="flex-direction:column;gap:22px">'
                + ui.figure(f"{metrics['share_var_pct']:.2f} %", f"de la varianza de {sym} en {etl['bar_seconds']} s (Q1, σ = {metrics['std_10s'] * 1e4:.3f} bps, n = {metrics['n_returns']})", size="md")
                + ui.figure(f"{metrics['sma_fast']:,.2f}", f"SMA6 en la barra, frente a SMA18 = {metrics['sma_slow']:,.2f}", size="md")
                + ui.figure(regime, f"régimen SMA en Q5 (regime_sma = {metrics['regime_sma']})", size="md")
                + "</div>"
            )  # fmt: skip
        _full_record(lambda: ui.html_block(f'<div class="tr-body">{_prose(sec[5].prose)}</div>'))
    else:
        ret_bps = float(gold["log_return"]) * 1e4
        counts = etl["counts"]
        no_gaps = " (sin huecos de trade_id)" if float(gold["coverage"]) == 1.0 else ""
        sym = raw["product_id"].split("-")[0]
        # El régimen sale de la traza de la corrida (no siempre es bajista, como en la del 23 nov).
        below = metrics["regime_sma"] < 0
        relation, regime = ("por debajo de", "bajista") if below else ("por encima de", "alcista")
        with left:
            ui.html_block(
                ui.heading("Qué nos dice este evento")
                + '<div class="tr-body" style="font-size:1.12rem">'
                # `side` se muestra crudo: su sentido (lado del taker o del maker) no se verificó.
                f"Una operación con <code>side={ui.esc(raw['side'])}</code> de {ui.esc(raw['last_size'])} {ui.esc(sym)} a "
                f"<b>{ui.esc(ui.fmt_price(raw['price']))}</b> cerró la barra de las {ui.esc(gold['bar_start'][11:])} UTC. "
                f"Esa barra agrupó {ui.esc(gold['n_ticks'])} ticks con cobertura {ui.esc(gold['coverage'])}{no_gaps} "
                f"y cerró {_signed(ret_bps)} bps frente a la anterior.<br><br>"
                f"Ese retorno aporta el {metrics['share_var_pct']:.2f} % de la varianza con que se calcula la volatilidad de {ui.esc(sym)} (Q1), "
                f"y en ese momento la SMA6 ({metrics['sma_fast']:,.2f}) estaba {relation} la SMA18 ({metrics['sma_slow']:,.2f}): "
                f"régimen {regime} en Q5.<br><br>"
                + (
                    "El mismo texto de Coinbase (<code>raw</code>) está en el diario y en Cassandra carácter por carácter; "
                    if 0 in sec
                    else "El texto de Coinbase se guarda tal cual en Cassandra (<code>raw_json</code>; esta traza no incluye la línea del diario); "
                )
                + f"silver tipa, deduplica, marca banderas y enriquece (en esta captura: "
                f"{ui.esc(counts['duplicates_removed'])} duplicados, {ui.esc(counts['quarantine'])} en cuarentena), "
                "y gold agrega sin rellenar.</div>"
            )  # fmt: skip
            ui.html_block(
                '<div class="cc-src" style="margin-top:14px">La interpretación se compone con los valores de '
                f"<code>{ui.esc(_trace_label())}</code> y <code>{ui.esc(_res())}/etl_summary.json</code>; no agrega datos nuevos.</div>"
            )


def _verified(context) -> None:
    sec = runtime.trace_sections(_run())  # primero: sin la traza, nada de esta vista se dibuja
    etl = runtime.etl_summary(_run())
    stations_list = claims.trace_stations(sec, etl, journal_optional=True)
    stations = {s["key"]: s for s in stations_list}
    raw = json.loads(sec[1].code)
    with context:
        ui.html_block(
            f'<div class="tr-prov">{ui.pill("verified", "VERIFICADO", _trace_label())}'
            "<span>Generada por <code>spark_jobs/trace.py</code> sobre la captura real; la operación fija "
            f"el cierre de la barra mediana de {ui.esc(raw['product_id'].split('-')[0])} (no se eligió a mano).</span></div>"
        )
    rail = st.container()
    labels = [t for _, t in STAGES]
    choice = (
        st.segmented_control(
            "Estación", labels, default=labels[0], key="trace_stage", label_visibility="collapsed"
        )
        or labels[0]
    )
    key = STAGES[labels.index(choice)][0]
    with rail:
        ui.html_block(visuals.journey_svg(stations_list, active=key if key in stations else None))
    ui.html_block('<div class="cc-fold"></div>')
    _detail(key, sec, stations, etl)
    ui.html_block(f'<div class="cc-src">{ui.source_note(_trace_label(), kind="verified")}</div>')


def _suggestions(bars: pd.DataFrame) -> list[tuple[str, str, int]]:
    """Eventos reales con interés: el cierre de las barras con mayor |z| (Q3). Opcionales."""
    try:
        moves = runtime.csv("q3_abrupt_moves.csv", _run()).head(3)
    except data.SourceMissing:
        return []
    out = []
    for m in moves.itertuples():
        bar = bars[
            (bars["product_id"] == m.product_id)
            & (bars["bar_start"] == pd.Timestamp(m.bar_start, tz="UTC"))
        ]
        if not bar.empty:
            out.append(
                (
                    f"{m.product_id.split('-')[0]} {m.bar_start[11:]} · z={m.z:+.2f}",
                    m.product_id,
                    int(bar.iloc[0]["last_trade_id"]),
                )
            )
    return out


def _explorer(context) -> None:
    with context:
        ui.banner(
            "<b>Calculado por el tablero</b> a partir del diario local, Cassandra (lectura puntual "
            f"con la clave primaria completa) y los archivos de <code>{ui.esc(_res())}/</code>. No forma "
            f"parte de la evidencia verificada; la referencia es la traza de <code>{ui.esc(_trace_label())}</code>. Solo "
            f"eventos de la captura <code>{ui.esc(runtime.capture(_run()).run_id)}</code>.",
            "warn",
        )
    cap = runtime.capture(_run())
    bars = runtime.bars(_run())
    sugg = _suggestions(bars)
    if sugg:
        cols = st.columns([0.8] + [1] * len(sugg) + [1.2], vertical_alignment="center")
        cols[0].markdown(
            '<div class="cc-label">Sugerencias (Q3)</div>',
            unsafe_allow_html=True,
        )
        for col, (label, product, tid) in zip(cols[1 : len(sugg) + 1], sugg, strict=True):
            if col.button(label, key=f"sugg::{product}::{tid}", width="stretch"):
                st.session_state["tr_product"], st.session_state["tr_tid"] = product, tid
                st.session_state["tr_last"] = (product, tid)
    # Valor inicial: la primera sugerencia (sale de las barras y de Q3, las entradas de este
    # explorador); sin sugerencias, ninguno. No depende de docs/TRACE.md (la traza verificada).
    if "tr_tid" not in st.session_state and sugg:
        st.session_state["tr_product"], st.session_state["tr_tid"] = sugg[0][1], sugg[0][2]
    st.session_state.setdefault("tr_product", data.PRODUCTS[0])
    preset = {} if "tr_tid" in st.session_state else {"value": None}
    with st.form("trace_form", border=False):
        c1, c2, c3, _ = st.columns([1, 1.4, 0.6, 1.6], vertical_alignment="bottom")
        product = c1.selectbox("Producto", data.PRODUCTS, key="tr_product")
        lo, hi = cap.trade_id_range[product]
        tid = c2.number_input(f"trade_id ({lo}–{hi})", min_value=0, step=1, key="tr_tid", **preset)
        submitted = c3.form_submit_button("Rastrear", width="stretch", type="primary")
    if submitted and tid is None:
        ui.banner("Escribe un <code>trade_id</code> para rastrear.", "warn")
        return
    if not submitted and "tr_last" not in st.session_state:
        return
    if submitted:
        st.session_state["tr_last"] = (product, int(tid))
    product, tid = st.session_state["tr_last"]
    index, j_error = runtime.journal_index(_run())
    hit = index.get((product, tid)) if index else None
    row, c_error = None, None
    mode, _ = runtime.current()
    if mode.kind is data.ModeKind.RECORDED:
        c_error = "modo grabado: no se consulta Cassandra"
    elif hit is None:
        c_error = "sin la línea del diario no se conoce event_time (parte de la clave primaria)"
    else:
        try:
            row = runtime.live_client().tick(product, tid, json.loads(hit.raw)["time"])
            if row is None:
                c_error = "la lectura puntual no devolvió fila"
        except data.SourceMissing as exc:
            c_error = str(exc)
    with ui.guard("Traza"):
        stages = data.trace_event(
            product, tid, capture=cap, bars=bars,
            q5=runtime.series("q5_ma_series.csv", _run()), q3=runtime.series("q3_zscore_series.csv", _run()),
            q1=runtime.csv("q1_volatility.csv", _run()), journal_index=index, journal_error=j_error,
            cassandra_row=row, cassandra_error=c_error, bundle=_run(),
        )  # fmt: skip
        ui.html_block(
            ui.heading(
                f"{product} · trade_id {tid}", "cada etapa dice de dónde sale o por qué falta"
            )
        )
        for i, stage in enumerate(stages):
            state = ui.pill(
                "recorded" if stage.available else "na",
                "disponible" if stage.available else "no disponible",
            )
            body = ui.kv_table(stage.values) if stage.values else ""
            if stage.raw:
                body = ui.evidence(stage.raw) + '<div style="height:8px"></div>' + body
            note = (
                f'<div class="cc-sub2" style="margin-top:6px">{ui.esc(stage.note)}</div>'
                if stage.note
                else ""
            )
            ui.html_block(
                f'<div class="tr-stage"><div class="hd">'
                f'<div><span class="cc-label">Etapa {i + 1}</span><b>{ui.esc(stage.title)}</b></div>{state}</div>'
                f"<div>{body}</div>{note}"
                f'<div class="cc-src">fuente: <code>{ui.esc(stage.source)}</code></div></div>'
            )


def render() -> None:
    # La vista elegida se lee antes de la cabecera para que la respuesta corresponda a ella
    # (el valor del control ya está en session_state al empezar la ejecución).
    current = st.session_state.get("trace_view") or VIEWS[0]
    shell.page_top(
        "Traza",
        number="04 · Trazabilidad",
        question="¿Podemos seguir un evento de punta a punta?",
        answer=_verified_answer if current == VIEWS[0] else _explorer_answer,
        run=True,
    )
    st.html(CSS)
    context, switch = st.columns([3, 1], vertical_alignment="center")
    with switch:
        view = st.segmented_control(
            "Vista", VIEWS, default=VIEWS[0], key="trace_view", label_visibility="collapsed"
        ) or VIEWS[0]  # fmt: skip
    with ui.guard("Traza"):
        if view == VIEWS[0] and data.resolve(_run()).trace_md is None:
            # Corrida sin traza (p. ej. una grabación corta): aviso neutro, no un panel caído.
            ui.html_block(
                ui.not_in_run(
                    "Evento verificado",
                    f"La corrida {_run().run_id} no tiene traza verificada (TRACE.md de "
                    "spark_jobs/trace.py). «Rastrear otro evento» sigue una operación con las "
                    "fuentes de esta corrida; el selector de arriba a la derecha cambia de corrida.",
                )
            )
        elif view == VIEWS[0]:
            _verified(context)
        else:
            _explorer(context)


if __name__ == "__main__":  # Streamlit ejecuta cada página como script
    render()
