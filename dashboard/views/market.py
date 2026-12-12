"""Vista A · Mercado: precios de la captura (histórico) y, si hay conexión, el último dato almacenado."""

from __future__ import annotations

from datetime import UTC, datetime

import pandas as pd
import plotly.graph_objects as go
import streamlit as st
from plotly.subplots import make_subplots

from dashboard import claims, data, live, runtime, shell
from dashboard import components as ui

SYMBOL_KEY = "market_symbol"


def _ms(moment: datetime) -> str:
    return data.as_utc(moment).strftime("%H:%M:%S.%f")[:-3]


def _read_when(read_at: datetime | None, snap: live.LiveSnapshot, now: datetime) -> str:
    """Cuándo se leyó lo que se muestra; si se reutilizó, lo dice."""
    if read_at is None:
        return ""
    when = f"leído {read_at:%H:%M:%S} UTC"
    if read_at < snap.fetched_at:
        when += f" ({data.human_age((now - read_at).total_seconds())}; la lectura actual falló)"
    return when


GAP_BREAK_S = 60.0


def gap_broken(times: pd.Series, values: pd.Series) -> tuple[list, list]:
    """Corta la línea donde no hubo ticks por más de GAP_BREAK_S: un hueco no es un precio plano."""
    xs, ys, prev = [], [], None
    for t, v in zip(times, values, strict=True):
        if prev is not None and (t - prev).total_seconds() > GAP_BREAK_S:
            xs.append(None)
            ys.append(None)
        xs.append(t)
        ys.append(v)
        prev = t
    return xs, ys


def _hex_rgba(color: str, alpha: float) -> str:
    r, g, b = (int(color[i : i + 2], 16) for i in (1, 3, 5))
    return f"rgba({r},{g},{b},{alpha})"


def _change(value: float) -> tuple[str, str]:
    if value > 0:
        return f"▲ {value:+.3f} %", "cc-up"
    if value < 0:
        return f"▼ {value:+.3f} %", "cc-down"
    return "■ 0.000 %", "cc-flat"


def _tiles(summary: pd.DataFrame, q4: pd.DataFrame, bar_s: int) -> None:
    """Una tarjeta por activo. El spread es la mediana de Q4 (Spark), la misma cifra del análisis."""
    spread = q4.set_index("product_id")["median_bps"]
    cols = st.columns(len(summary))
    for col, row in zip(cols, summary.itertuples(), strict=True):
        text, cls = _change(row.change_pct)
        span = claims.span_text((row.last_bar - row.first_bar).total_seconds())
        col.markdown(
            f"""<div class="cc-card tight">{ui.asset_label(row.product_id)}
            <div class="cc-value">{ui.esc(ui.fmt_price(row.last_close))}</div>
            <div class="cc-sub2"><span class="{cls}">{ui.esc(text)}</span>
              <span style="color:var(--muted)">en {ui.esc(span)}</span></div>
            <div class="cc-sub2">spread mediano {spread[row.product_id]:.4f} bps ·
              {ui.fmt_int(row.n_ticks)} ticks</div>
            <div class="cc-src"><b>HISTÓRICO</b> · última barra {row.last_bar:%H:%M:%S} UTC ({bar_s} s)</div></div>""",
            unsafe_allow_html=True,
        )


def _price_chart(bars: pd.DataFrame, product: str) -> go.Figure:
    sub = bars[bars["product_id"] == product]
    color = ui.ASSET_COLORS[product]
    fig = make_subplots(
        rows=2,
        cols=1,
        shared_xaxes=True,
        row_heights=[0.72, 0.28],
        vertical_spacing=0.06,
        subplot_titles=(
            "Cierre por barra de 10 s (USD) · banda = máx./mín. muestreados",
            "Spread relativo medio por barra (bps)",
        ),
    )
    fig.add_trace(
        go.Scatter(
            x=sub["bar_start"], y=sub["high_sampled"], mode="lines", line=dict(width=0),
            hoverinfo="skip", showlegend=False, connectgaps=False,
        ),
        row=1, col=1,
    )  # fmt: skip
    fig.add_trace(
        go.Scatter(
            x=sub["bar_start"], y=sub["low_sampled"], mode="lines", line=dict(width=0),
            fill="tonexty", fillcolor=_hex_rgba(color, 0.14), hoverinfo="skip",
            showlegend=False, connectgaps=False,
        ),
        row=1, col=1,
    )  # fmt: skip
    fig.add_trace(
        go.Scatter(
            x=sub["bar_start"],
            y=sub["close"],
            mode="lines",
            line=dict(color=color, width=2),
            name="cierre",
            connectgaps=False,
            customdata=sub[["n_ticks", "high_sampled", "low_sampled"]].to_numpy(),
            hovertemplate=(
                "<b>%{y:$,.5~f}</b> cierre<br>máx. %{customdata[1]:$,.5~f} · "
                "mín. %{customdata[2]:$,.5~f}<br>%{customdata[0]} ticks<extra></extra>"
            ),
        ),
        row=1,
        col=1,
    )
    fig.add_trace(
        go.Bar(
            x=sub["bar_start"],
            y=sub["mean_rel_spread_bps"],
            marker=dict(color=_hex_rgba(color, 0.55), line=dict(width=0)),
            name="spread",
            hovertemplate="%{y:.4f} bps<extra>spread medio</extra>",
        ),
        row=2,
        col=1,
    )
    ui.style_fig(fig, height=470)
    fig.update_annotations(font=dict(size=13, color=ui.MUTED), x=0, xanchor="left")
    fig.update_xaxes(tickformat="%H:%M:%S", hoverformat="%H:%M:%S UTC", row=2, col=1)
    fig.update_yaxes(tickprefix="$", row=1, col=1)
    fig.update_layout(bargap=0.15)
    return fig


def _asset_panel(bars: pd.DataFrame, product: str, cap: data.Capture) -> None:
    sub = bars[(bars["product_id"] == product) & bars["close"].notna()]
    first, last = sub.iloc[0], sub.iloc[-1]
    # Movimiento final por tiempo, no por filas: en activos escasos 7 barras con cierre pueden
    # abarcar más de un minuto. Base = último cierre en o antes de (última barra − 60 s).
    base_rows = sub[sub["bar_start"] <= last["bar_start"] - pd.Timedelta(seconds=60)]
    base = base_rows.iloc[-1] if not base_rows.empty else first
    span_s = int((last["bar_start"] - base["bar_start"]).total_seconds())
    minute_bps = (float(last["close"]) / float(base["close"]) - 1) * 1e4
    all_bars = bars[bars["product_id"] == product]
    empty = int(all_bars["close"].isna().sum())  # barras de la rejilla sin ticks (close nulo)
    lo, hi = cap.trade_id_range[product]
    rows = {
        "apertura": ui.fmt_price(first["open"]),
        "cierre": ui.fmt_price(last["close"]),
        "máx. muestreado": ui.fmt_price(sub["high_sampled"].max()),
        "mín. muestreado": ui.fmt_price(sub["low_sampled"].min()),
        ("último minuto" if span_s == 60 else f"últimos {span_s} s"): f"{minute_bps:+.2f} bps",
        "ticks (silver)": ui.fmt_int(cap.by_product[product]),
        "barras con datos / vacías": f"{len(sub)} / {empty}",
        "primer trade_id": lo,
        "último trade_id": hi,
        "huecos trade_id (colector)": cap.gaps_by_product.get(product, "—"),
    }
    ui.html_block(
        f'<div class="cc-card">{ui.asset_label(product)}<div style="margin-top:10px">'
        f"{ui.kv_table(rows)}</div>"
        f'<div class="cc-src">{ui.source_note(f"results/bars_10s.csv · results/etl_summary.json · {data.rel(data.CAPTURE_REPORT)}")}</div></div>'
    )


def split_by_run(
    frame: pd.DataFrame, runs: set[str] | frozenset[str]
) -> tuple[pd.DataFrame, pd.DataFrame]:
    """(ticks de una corrida con estado reciente, el resto). Sin `ingest_run_id` va al resto."""
    own = frame["ingest_run_id"].isin(runs) & frame["ingest_run_id"].notna()
    return frame[own], frame[~own]


def _recent_chart(product: str, obs: runtime.Observation) -> None:
    """Ticks recientes: solo los de la corrida activa se dibujan como serie viva; el resto, aparte."""
    ticks, capped = runtime.recent_ticks(product)
    if ticks.empty:
        ui.unavailable("Ticks recientes", f"sin ticks de {product} en los últimos 15 min")
        return
    own, other = split_by_run(ticks, obs.runs)
    fig = go.Figure()
    if not other.empty:
        x, y = gap_broken(other["event_time"], other["price"].astype(float))
        fig.add_trace(go.Scatter(
            x=x, y=y, mode="lines", name="otra corrida o sin corrida (almacenado)",
            line=dict(color=ui.MUTED, width=1.4, shape="hv", dash="dot"),
            hovertemplate="%{y:$,.5~f}<extra>otra corrida</extra>",
        ))  # fmt: skip
    if not own.empty:
        x, y = gap_broken(own["event_time"], own["price"].astype(float))
        fig.add_trace(go.Scatter(
            x=x, y=y, mode="lines", name="corrida con estado reciente",
            line=dict(color=ui.ASSET_COLORS[product], width=2, shape="hv"),
            hovertemplate="%{y:$,.5~f}<extra></extra>",
        ))  # fmt: skip
    ui.style_fig(fig, height=260, legend=not other.empty)
    fig.update_xaxes(tickformat="%H:%M:%S", hoverformat="%H:%M:%S.%L UTC")
    span = (
        f"últimos {len(ticks)} ticks (tope de lectura alcanzado)"
        if capped
        else f"últimos 15 min, {len(ticks)} ticks"
    )
    if own.empty:
        tag = "ninguno de la corrida con estado reciente"
    else:
        t_state, t_age = data.classify_freshness(
            own["event_time"].max(), obs.now, data.TICK_MAX_AGE_S
        )
        tag = (
            "EN VIVO" if t_state is data.Freshness.LIVE else f"último tick {data.human_age(t_age)}"
        )
    if not other.empty:
        span += f" ({len(other)} de otra corrida o sin corrida, en gris)"
    st.markdown(f"#### {product} · {span} · {tag}")
    ui.chart(fig)


def _live_panel(product: str, obs: runtime.Observation) -> None:
    """Estado vivo; se dibuja dentro del fragmento de cabecera (`shell.page_top`): misma observación."""
    mode, snap, now = obs.mode, obs.snap, obs.now
    st.markdown("### Estado vivo del sistema")
    if mode.kind is data.ModeKind.RECORDED:
        try:
            day = f" del {runtime.capture().start:%Y-%m-%d}"
        except Exception:  # este aviso no depende de que el reporte de captura cargue
            day = ""
        ui.banner(
            f"<b>Sin datos en vivo.</b> {ui.esc(mode.detail)}. Todo lo que ves en esta página es la "
            f"captura histórica{day}; ningún precio se presenta como actual.",
            "hist",
        )
        return
    c_state, c_age, row = live.collector_freshness(snap, now)
    # Datos reutilizados de una lectura anterior (la de este ciclo falló): se rotulan como tales.
    status_reused = snap.status_at is not None and snap.status_at < snap.fetched_at
    left, right = st.columns([1, 2])
    with left:
        if row is None:
            ui.unavailable("Colector", "collector_status está vacío")
        else:
            fresh = c_state is data.Freshness.LIVE and not status_reused
            # Lo observable es cuándo publicó estado, no si el proceso sigue vivo: ≤15 s es
            # «estado reciente»; más viejo no prueba que se haya detenido.
            label = "ESTADO RECIENTE" if fresh else "SIN ESTADO RECIENTE"
            if status_reused:
                label = "ÚLTIMO ESTADO CONOCIDO"
            updated = row.get("updated_at")
            ui.html_block(
                f'<div class="cc-card"><div class="cc-label">Colector</div>'
                f"{ui.pill('live' if fresh else 'connected', label, data.human_age(c_age))}"
                '<div style="margin-top:10px">'
                + ui.kv_table(
                    {
                        "run_id": row.get("run_id"),
                        "updated_at (UTC)": (
                            f"{data.as_utc(updated):%Y-%m-%d %H:%M:%S}" if updated else None
                        ),
                        "recibidos / válidos": f"{row.get('received')} / {row.get('valid')}",
                        "escritos": row.get("written"),
                        "pendientes (diario)": row.get("pending"),
                        "cola": row.get("queue_depth"),
                        "reconexiones": row.get("reconnects"),
                    }
                )
                + f'</div><div class="cc-src">{ui.source_note("crypto.collector_status · cb_monitor", kind=("live" if mode.kind is data.ModeKind.LIVE else "current") if fresh else "stale", when=_read_when(snap.status_at, snap, now))}</div></div>'
            )
    with right:
        latest = snap.latest
        if latest is None:
            ui.unavailable("Último precio", snap.latest_error or "sin lectura")
            return
        cells = []
        for p in data.PRODUCTS:
            tick = latest.get(p)
            if not tick:
                cells.append(
                    f'<div class="cc-card tight">{ui.asset_label(p)}<div class="cc-value sm">—</div>'
                    '<div class="cc-src">sin ticks en las dos últimas cubetas de 15 min</div></div>'
                )
                continue
            # EN VIVO por tarjeta: el modo global lo es Y este evento es reciente y declara una
            # corrida con estado reciente (`live.tick_status`). Si no, «almacenado» y el motivo.
            ok, why = live.tick_status(tick, obs.runs, now)
            _, age = data.classify_freshness(tick["event_time"], now, data.TICK_MAX_AGE_S)
            shown = ok and mode.kind is data.ModeKind.LIVE
            tag = ui.pill(
                "live" if shown else "connected",
                "EN VIVO" if shown else "ALMACENADO",
                data.human_age(age),
            )
            # El motivo va en su propia línea (en la píldora se cortaba): corrida ajena o ausente.
            reason = "" if shown or why == data.human_age(age) else why
            run = tick.get("ingest_run_id") or "sin corrida"
            cells.append(
                f'<div class="cc-card tight">{ui.asset_label(p)}'
                f'<div class="cc-value sm">{ui.esc(ui.fmt_price(tick["price"]))}</div>'
                f'<div style="margin-top:6px">{tag}</div>'
                + (f'<div class="cc-sub2" data-reason="1">{ui.esc(reason)}</div>' if reason else "")
                + f'<div class="cc-src">evento {_ms(tick["event_time"])} UTC · {ui.esc(run)}</div></div>'
            )
        ui.html_block(
            # data-cycle: la misma hora de decisión que la cabecera (verificable en el navegador).
            f'<div data-cycle="{now.isoformat()}" style="display:grid;grid-template-columns:repeat(auto-fit,minmax(170px,1fr));gap:8px">'
            + "".join(cells)
            + "</div>"
        )
        note = ui.source_note(
            "≤2 lecturas puntuales por activo (patrón de cb latest) · LOCAL_QUORUM · cb_analytics",
            # Lectura de este ciclo, no un rótulo de los precios: cada tarjeta dice si es EN VIVO.
            kind="current" if mode.kind is data.ModeKind.LIVE else "stale",
            when=_read_when(snap.latest_at, snap, now),
        )
        ui.html_block(f'<div class="cc-src">{note}</div>')
    if mode.kind is data.ModeKind.LIVE:
        with ui.guard("Ticks recientes"):  # si falla o agota su plazo, solo cae la gráfica
            _recent_chart(product, obs)


def render() -> None:
    product = st.session_state.get(SYMBOL_KEY) or data.PRODUCTS[0]

    def live_part(obs: runtime.Observation) -> None:
        if not obs.forced:  # lo que puede cambiar entre refrescos va junto a la cabecera
            _live_panel(product, obs)

    # Cabecera, título y estado vivo en un mismo fragmento: comparten observación y hora.
    shell.page_top("Mercado", live_part)
    obs = runtime.observation()
    if not obs.forced:
        st.markdown("### Captura histórica")
    with ui.guard("Barras de la captura"):
        bars = runtime.bars()
        cap = runtime.capture()
        summary = data.market_summary(bars)
        age = (datetime.now(UTC) - cap.end).total_seconds()
        ui.banner(
            f"<b>Captura histórica:</b> {cap.start:%Y-%m-%d %H:%M:%S}–{cap.end:%H:%M:%S} UTC · "
            f"{ui.fmt_int(cap.valid_tickers)} tickers válidos · {cap.events_per_second:.1f} ev/s · "
            f"último evento observado {data.human_age(age)}. Los precios de esta sección "
            "<b>no son actuales</b>.",
            "hist",
        )
        _tiles(summary, runtime.csv("q4_spread_vs_vol.csv"), runtime.etl_summary()["bar_seconds"])
        st.write("")
        options = list(summary["product_id"])
        product = (
            st.segmented_control(
                "Activo",
                options,
                default=options[0],
                key=SYMBOL_KEY,
                format_func=lambda p: p.split("-")[0],
            )
            or options[0]
        )
        main, side = st.columns([2.3, 1])
        with main:
            ui.chart(_price_chart(bars, product))
            ui.html_block(
                f'<div class="cc-src">{ui.source_note("results/bars_10s.csv (gold, Spark) · spread de las tarjetas: results/q4_spread_vs_vol.csv")} · '
                "barras sin ticks quedan en blanco: no se rellenan</div>"
            )
        with side:
            _asset_panel(bars, product, cap)
    if (
        obs.forced
    ):  # grabado forzado: no cambia sin una ejecución completa; la captura abre la vista
        _live_panel(product, obs)


if __name__ == "__main__":  # Streamlit ejecuta cada página como script
    render()
