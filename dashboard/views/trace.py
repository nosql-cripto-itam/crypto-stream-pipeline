"""Vista D · Traza de un evento: del JSON de Coinbase a la métrica, con valores reales.

El ejemplo principal es la traza verificada de `docs/TRACE.md` (se muestra tal cual). El explorador
rastrea otros eventos de la captura con las fuentes disponibles y lo rotula como cálculo del tablero.
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta

import pandas as pd
import streamlit as st

from dashboard import components as ui
from dashboard import data, runtime, shell

STAGES = [
    ("raw", "Coinbase · JSON crudo"),
    ("journal", "Diario durable"),
    ("cassandra", "Cassandra"),
    ("silver", "Silver"),
    ("gold", "Gold · barra"),
    ("metric", "Métrica"),
    ("meaning", "Interpretación"),
]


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


def _timeline(sec: dict[int, data.TraceSection], etl: dict) -> None:
    raw = json.loads(sec[1].code)
    journal = json.loads(sec[0].code)
    event = datetime.fromisoformat(raw["time"].replace("Z", "+00:00"))
    received = datetime.fromisoformat(journal["received_at"])
    bar = datetime.fromisoformat(sec[4].table["bar_start"])
    bar_end = bar + timedelta(seconds=int(etl["bar_seconds"]))
    marks = [
        ("Evento en Coinbase", f"{event:%H:%M:%S.%f} UTC", "campo time del payload"),
        ("Recibido y en el diario", f"{received:%H:%M:%S.%f} UTC", f"+{(received - event).total_seconds() * 1000:.1f} ms"),
        ("Fila en Cassandra", sec[2].table["event_time"][11:] + " UTC", "timestamp en ms + event_time_us"),
        ("Barra gold", f"{bar:%H:%M:%S}–{bar_end:%H:%M:%S} UTC", "su precio es el cierre"),
        ("ETL Spark", etl["generated_at"][11:19] + " UTC", "etl_summary.generated_at"),
    ]  # fmt: skip
    cells = []
    for i, (t, v, d) in enumerate(marks):
        if i:
            cells.append('<div class="cc-arrow" aria-hidden="true">→</div>')
        cells.append(
            f'<div class="cc-node"><div class="d">{ui.esc(t)}</div>'
            f'<div class="t mono" style="margin-top:4px">{ui.esc(v)}</div><div class="m">{ui.esc(d)}</div></div>'
        )
    ui.html_block(f'<div class="cc-flow">{"".join(cells)}</div>')


def _verified() -> None:
    sec = runtime.trace_sections()
    metrics = data.trace_metrics(sec)
    etl = runtime.etl_summary()
    raw = json.loads(sec[1].code)
    gold = sec[4].table
    ui.banner(
        f"{ui.pill('verified', 'VERIFICADO', 'docs/TRACE.md')} &nbsp; Traza generada por "
        "<code>spark_jobs/trace.py</code> sobre la captura real. "
        f"<b>{ui.esc(raw['product_id'])} · trade_id {ui.esc(raw['trade_id'])}</b>: la operación que fija el "
        "cierre de la barra mediana de BTC con retorno y SMA lenta definidos (no se eligió a mano).",
        "gold",
    )
    _timeline(sec, etl)
    labels = [f"{i + 1} · {t}" for i, (_, t) in enumerate(STAGES)]
    choice = (
        st.segmented_control("Etapa", labels, default=labels[0], key="trace_stage") or labels[0]
    )
    idx = labels.index(choice)
    key = STAGES[idx][0]
    left, right = st.columns([1.35, 1])
    if key == "raw":
        with left:
            st.code(_pretty(sec[1].code), language="json")
        with right:
            ui.banner(
                _prose(sec[1].prose) or "Payload exacto del canal <code>ticker</code>.", "hist"
            )
            ui.html_block(
                ui.kv_table(
                    {
                        k: raw[k]
                        for k in (
                            "type",
                            "product_id",
                            "trade_id",
                            "price",
                            "side",
                            "last_size",
                            "time",
                        )
                    }
                )
            )
    elif key == "journal":
        with left:
            st.code(_pretty(sec[0].code), language="json")
        with right:
            ui.banner(_prose(sec[0].prose), "hist")
    elif key in ("cassandra", "silver", "gold"):
        n = {"cassandra": 2, "silver": 3, "gold": 4}[key]
        with left:
            ui.html_block(f'<div class="cc-card">{ui.kv_table(sec[n].table)}</div>')
        with right:
            ui.banner(f"<b>{ui.esc(sec[n].title)}</b><br>{_prose(sec[n].prose)}", "hist")
    elif key == "metric":
        with left:
            grid = (
                ui.kpi("σ BTC 10 s (Q1)", f"{metrics['std_10s'] * 1e4:.3f} bps", f"n = {metrics['n_returns']} retornos")
                + ui.kpi("Aporte a la varianza", f"{metrics['share_var_pct']:.2f} %", f"{metrics['share_rv_pct']:.2f} % de la suma de cuadrados")
                + ui.kpi("SMA6 / SMA18 (Q5)", f"{metrics['sma_fast']:,.2f}", f"SMA18 {metrics['sma_slow']:,.2f}")
                + ui.kpi("Régimen SMA", "bajista" if metrics["regime_sma"] < 0 else "alcista", f"regime_sma = {metrics['regime_sma']}")
            )  # fmt: skip
            ui.html_block(
                f'<div style="display:grid;grid-template-columns:1fr 1fr;gap:8px">{grid}</div>'
            )
        with right:
            ui.banner(_prose(sec[5].prose), "hist")
    else:
        ret_bps = float(gold["log_return"]) * 1e4
        counts = etl["counts"]
        no_gaps = " (sin huecos de trade_id)" if float(gold["coverage"]) == 1.0 else ""
        with left:
            ui.html_block(
                '<div class="cc-card"><div class="cc-label">Qué nos dice este evento</div><div class="cc-sub2" style="font-size:.92rem;line-height:1.55">'
                # `side` se muestra crudo: su sentido (lado del taker o del maker) no se verificó.
                f"Una operación con <code>side={ui.esc(raw['side'])}</code> de {ui.esc(raw['last_size'])} BTC a "
                f"<b>{ui.esc(ui.fmt_price(raw['price']))}</b> cerró la barra de las {ui.esc(gold['bar_start'][11:])} UTC. "
                f"Esa barra agrupó {ui.esc(gold['n_ticks'])} ticks con cobertura {ui.esc(gold['coverage'])}{no_gaps} "
                f"y cerró {ret_bps:+.2f} bps frente a la anterior.<br><br>"
                f"Ese retorno aporta el {metrics['share_var_pct']:.2f} % de la varianza con que se calcula la volatilidad de BTC (Q1), "
                f"y en ese momento la SMA6 ({metrics['sma_fast']:,.2f}) estaba por debajo de la SMA18 ({metrics['sma_slow']:,.2f}): "
                "régimen bajista en Q5.<br><br>"
                "El mismo texto de Coinbase (<code>raw</code>) está en el diario y en Cassandra carácter por carácter; "
                f"silver tipa, deduplica, marca banderas y enriquece (en esta captura: "
                f"{counts['duplicates_removed']} duplicados, {counts['quarantine']} en cuarentena), "
                "y gold agrega sin rellenar.</div></div>"
            )
        with right:
            ui.banner(
                "La interpretación se compone con los valores de <code>docs/TRACE.md</code>; "
                "no agrega datos nuevos.",
                "hist",
            )
    ui.html_block(f'<div class="cc-src">{ui.source_note("docs/TRACE.md", kind="verified")}</div>')


def _suggestions(bars: pd.DataFrame) -> list[tuple[str, str, int]]:
    """Eventos reales con interés: el cierre de las barras con mayor |z| (Q3). Opcionales."""
    try:
        moves = runtime.csv("q3_abrupt_moves.csv").head(3)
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


def _explorer() -> None:
    ui.banner(
        "<b>Calculado por el tablero</b> a partir del diario local, Cassandra (lectura puntual "
        "con la clave primaria completa) y los archivos de <code>results/</code>. No forma parte de "
        "la evidencia verificada; la referencia es la traza de <code>docs/TRACE.md</code>. Solo "
        f"eventos de la captura <code>{ui.esc(runtime.capture().run_id)}</code>.",
        "warn",
    )
    cap = runtime.capture()
    bars = runtime.bars()
    sugg = _suggestions(bars)
    if sugg:
        cols = st.columns(len(sugg) + 1)
        cols[0].markdown(
            '<div class="cc-label" style="padding-top:8px">Sugerencias (Q3)</div>',
            unsafe_allow_html=True,
        )
        for col, (label, product, tid) in zip(cols[1:], sugg, strict=True):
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
        c1, c2, c3 = st.columns([1, 1.4, 0.8])
        product = c1.selectbox("Producto", data.PRODUCTS, key="tr_product")
        lo, hi = cap.trade_id_range[product]
        tid = c2.number_input(f"trade_id ({lo}–{hi})", min_value=0, step=1, key="tr_tid", **preset)
        c3.write("")
        submitted = c3.form_submit_button("Rastrear", width="stretch", type="primary")
    if submitted and tid is None:
        ui.banner("Escribe un <code>trade_id</code> para rastrear.", "warn")
        return
    if not submitted and "tr_last" not in st.session_state:
        return
    if submitted:
        st.session_state["tr_last"] = (product, int(tid))
    product, tid = st.session_state["tr_last"]
    index, j_error = runtime.journal_index()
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
            q5=runtime.series("q5_ma_series.csv"), q3=runtime.series("q3_zscore_series.csv"),
            q1=runtime.csv("q1_volatility.csv"), journal_index=index, journal_error=j_error,
            cassandra_row=row, cassandra_error=c_error,
        )  # fmt: skip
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
                f'<div class="cc-card" style="margin-bottom:8px"><div style="display:flex;justify-content:space-between;gap:8px;flex-wrap:wrap">'
                f'<div><span class="cc-label">Etapa {i + 1}</span> <b style="color:var(--ink)">{ui.esc(stage.title)}</b></div>{state}</div>'
                f'<div style="margin-top:8px">{body}</div>{note}'
                f'<div class="cc-src">fuente: <code>{ui.esc(stage.source)}</code></div></div>'
            )


def render() -> None:
    shell.page_top("Traza de un evento")
    view = st.segmented_control(
        "Vista", ["Evento verificado", "Rastrear otro evento"], default="Evento verificado", key="trace_view"
    ) or "Evento verificado"  # fmt: skip
    with ui.guard("Traza"):
        if view == "Evento verificado":
            _verified()
        else:
            _explorer()


if __name__ == "__main__":  # Streamlit ejecuta cada página como script
    render()
