"""01 · Mercado: qué datos capturamos (histórico) y, si hay conexión, lo último almacenado.

La portada responde una sola pregunta con una gráfica protagonista (los cinco activos en una misma
base) y un libro de registro al lado; el detalle por activo queda bajo demanda en un expansor.
"""

from __future__ import annotations

import re
from datetime import datetime

import pandas as pd
import plotly.graph_objects as go
import streamlit as st
from plotly.subplots import make_subplots

from dashboard import claims, data, live, runtime, shell
from dashboard import components as ui

SYMBOL_KEY = "market_symbol"
# Meses en español escritos a mano: `%b` depende del locale del sistema y saldría en inglés.
MONTHS = ("ene", "feb", "mar", "abr", "may", "jun", "jul", "ago", "sep", "oct", "nov", "dic")
# Alto de la gráfica protagonista: medido en las capturas a 1920×1080 para que el bloque
# principal (banda, pregunta, aviso, gráfica y rótulo) termine antes del borde inferior y la
# entrada «Explorar un activo» siga a la vista sin desplazar.
HERO_HEIGHT = 540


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


def _sources() -> tuple[str, str]:
    """(resultados, reporte del colector) de la corrida elegida, relativos, para citar la fuente."""
    paths = data.resolve(runtime.bundle())
    return data.rel(paths.results), data.rel(paths.capture_report)


def _day(moment: datetime) -> str:
    return f"{moment.day} {MONTHS[moment.month - 1]} {moment.year}"


def _span_markup(text: str) -> str:
    """«12 min 12 s» con las cifras en serif y las unidades pequeñas (el texto viene de claims)."""
    return re.sub(r"(\d+) (min|s)\b", r"\1<small>\2</small> ", ui.esc(text)).strip()


# --- Bloque principal: la captura en una base común ----------------------------------------------


def _spread_labels(ends: dict[str, float], gap: float) -> dict[str, float]:
    """Separa las etiquetas finales que caerían encimadas (BTC y ETH terminan a 1.5 bps).

    Solo mueve la posición del texto, nunca el dato: cada etiqueta sigue diciendo su valor real.
    """
    order = sorted(ends, key=ends.get)
    placed: dict[str, float] = {}
    last = None
    for product in order:
        y = ends[product]
        if last is not None and y - last < gap:
            y = last + gap
        placed[product] = y
        last = y
    return placed


def _hero_chart(ix: pd.DataFrame, ticks: pd.DataFrame) -> go.Figure:
    """Cinco activos indexados a su primer cierre (bps) y, debajo, ticks por barra apilados."""
    fig = make_subplots(
        rows=2, cols=1, shared_xaxes=True, row_heights=[0.74, 0.26], vertical_spacing=0.05
    )
    ends: dict[str, float] = {}
    last_x = None
    for product in data.PRODUCTS:
        sub = ix[ix["product_id"] == product]
        if sub.empty:
            continue
        color = ui.ASSET_COLORS[product]
        y = sub["bps"]
        # Un punto aislado entre barras vacías no dibuja línea: se marca para que no desaparezca.
        alone = y.notna() & y.shift(1).isna() & y.shift(-1).isna()
        fig.add_trace(
            go.Scatter(
                x=sub["bar_start"], y=y, mode="lines+markers", name=claims.short(product),
                connectgaps=False, line=dict(color=color, width=2),
                marker=dict(color=color, size=[5 if a else 0 for a in alone]),
                hovertemplate="%{y:+.1f} bps",
            ),
            row=1, col=1,
        )  # fmt: skip
        valid = sub[y.notna()]
        ends[product] = float(valid["bps"].iloc[-1])
        last_x = (
            valid["bar_start"].iloc[-1]
            if last_x is None
            else max(last_x, valid["bar_start"].iloc[-1])
        )
    span = (max(ends.values()) - min(ends.values())) if ends else 0.0
    lo = float(ix["bps"].min()) if not ix.empty else 0.0
    hi = float(ix["bps"].max()) if not ix.empty else 0.0
    placed = _spread_labels(ends, max(hi - lo, span, 1.0) * 0.075)
    for product, value in ends.items():
        fig.add_annotation(
            x=last_x, y=placed[product], xref="x", yref="y", xanchor="left", xshift=10,
            showarrow=False, text=f"<b>{claims.short(product)}</b> {value:+.0f} bps",
            font=dict(color=ui.ASSET_COLORS[product], size=16, family=ui.PLOT_FONT),
        )  # fmt: skip
    for product in ticks.columns:
        fig.add_trace(
            go.Bar(
                x=ticks.index, y=ticks[product], name=claims.short(product),
                marker=dict(color=ui.ASSET_COLORS[product], line=dict(width=0)),
                hovertemplate="%{y:.0f} ticks",
            ),
            row=2, col=1,
        )  # fmt: skip
    ui.style_fig(fig, height=HERO_HEIGHT)
    fig.update_layout(barmode="stack", bargap=0.12, margin=dict(l=8, r=118, t=10, b=8))
    fig.update_xaxes(tickformat="%H:%M", hoverformat="%H:%M:%S UTC", showspikes=False)
    if len(ticks.index):
        # Rango ceñido a las barras: sin el relleno automático, las etiquetas finales quedan
        # pegadas a sus líneas, en el margen derecho, y no en un hueco sin datos.
        pad = pd.Timedelta(seconds=6)
        fig.update_xaxes(range=[ticks.index.min() - pad, ticks.index.max() + pad])
    fig.update_yaxes(
        row=1, col=1, title=dict(text="puntos básicos (bps) frente al primer cierre", font=dict(size=15)),
        zeroline=True, zerolinecolor="rgba(243,240,232,0.30)", zerolinewidth=1, ticksuffix=" ",
    )  # fmt: skip
    fig.update_yaxes(
        row=2, col=1, title=dict(text="ticks", font=dict(size=15)), nticks=3, showgrid=False
    )
    return fig


def _rail(cap: data.Capture, summary: pd.DataFrame, share: dict[str, float]) -> str:
    """Riel derecho: tres cifras de la captura y un libro de registro de cinco filas (no tarjetas)."""
    window = claims.span_text((cap.end - cap.start).total_seconds())
    figs = (
        f'<div class="cc-fig md">{ui.esc(claims.fmt_int(cap.valid_tickers))}</div>'
        '<div class="cc-figlabel">eventos válidos</div>',
        f'<div class="cc-fig md">{_span_markup(window)}</div>'
        '<div class="cc-figlabel">ventana de eventos</div>',
        f'<div class="cc-fig md">{cap.events_per_second:.1f}<small>ev/s</small></div>'
        # El colector divide entre su duración observada, no entre la ventana de eventos: se dice.
        f'<div class="cc-figlabel">en {ui.esc(claims.span_text(cap.duration_s))} observados</div>',
    )
    top = (
        '<div style="display:flex;justify-content:space-between;gap:18px;flex-wrap:wrap">'
        + "".join(f"<div>{f}</div>" for f in figs)
        + "</div>"
    )
    integrity = (
        '<div class="cc-sub2" style="margin:14px 0 18px;font-size:1.02rem">'
        f"{ui.esc(claims.capture_integrity(cap))}</div>"
    )
    rows = []
    for row in summary.itertuples():
        color = ui.ASSET_COLORS[row.product_id]
        pct = share[row.product_id]
        rows.append(
            '<div style="padding:11px 0 12px;border-top:1px solid var(--line)">'
            '<div style="display:flex;justify-content:space-between;align-items:baseline;gap:12px">'
            f"{ui.asset_label(row.product_id)}"
            f'<span class="cc-value sm" style="margin:0">{ui.esc(ui.fmt_price(row.last_close))}</span></div>'
            '<div style="display:flex;align-items:center;gap:14px;margin-top:7px;color:var(--ink-2);'
            'font-size:.98rem;font-variant-numeric:tabular-nums">'
            '<span style="flex:1;height:6px;background:rgba(243,240,232,.08);border-radius:1px">'
            f'<span style="display:block;height:6px;width:{pct:.2f}%;background:{color};border-radius:1px"></span></span>'
            f'<span style="min-width:62px;text-align:right">{pct:.1f} %</span></div></div>'
        )
    head = (
        '<div style="display:flex;justify-content:space-between;color:var(--muted);font-size:.92rem;'
        'margin-bottom:6px"><span>último cierre</span>'
        "<span>parte de los eventos</span></div>"
    )
    res, report = _sources()
    src = ui.source_note(f"{res}/bars_10s.csv · {report} · {res}/etl_summary.json")
    return (
        f"<div>{top}{integrity}{head}{''.join(rows)}"
        f'<div class="cc-src" style="border-top:1px solid var(--line);padding-top:8px;margin-top:0">{src}</div></div>'
    )


# --- Capa técnica: explorar un activo --------------------------------------------------------------


def _price_chart(bars: pd.DataFrame, product: str) -> go.Figure:
    sub = bars[bars["product_id"] == product]
    color = ui.ASSET_COLORS[product]
    fig = make_subplots(
        rows=2,
        cols=1,
        shared_xaxes=True,
        row_heights=[0.72, 0.28],
        vertical_spacing=0.08,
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
    fig.update_annotations(font=dict(size=15, color=ui.INK_2), x=0, xanchor="left")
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
        f'<div>{ui.asset_label(product)}<div style="margin-top:10px">'
        f"{ui.kv_table(rows)}</div>"
        f'<div class="cc-src">{ui.source_note(f"{_sources()[0]}/bars_10s.csv · {_sources()[0]}/etl_summary.json · {_sources()[1]}")}</div></div>'
    )


def _explore(bars: pd.DataFrame, summary: pd.DataFrame, cap: data.Capture) -> None:
    """Detalle bajo demanda: cierre con banda máx./mín., spread y tabla de un activo."""
    with st.expander("Explorar un activo"):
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
        main, side = st.columns([2.3, 1], gap="large")
        with main:
            ui.chart(_price_chart(bars, product))
            ui.html_block(
                f'<div class="cc-src">{ui.source_note(f"{_sources()[0]}/bars_10s.csv (gold, Spark)")} · '
                "barras sin ticks quedan en blanco: no se rellenan</div>"
            )
        with side:
            _asset_panel(bars, product, cap)


# --- Estado vivo (solo con conexión; dentro del fragmento de la cabecera) -------------------------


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
    ui.html_block(
        f'<div class="cc-h" style="font-size:1.25rem;margin-top:14px">{ui.esc(product)} · '
        f"{ui.esc(span)} · {ui.esc(tag)}</div>"
    )
    ui.chart(fig)


def _live_panel(product: str, obs: runtime.Observation) -> None:
    """Estado vivo; se dibuja dentro del fragmento de cabecera (`shell.page_top`): misma observación."""
    mode, snap, now = obs.mode, obs.snap, obs.now
    if mode.kind is data.ModeKind.RECORDED:
        try:
            day = f" del {runtime.capture(runtime.bundle()).start:%Y-%m-%d}"
        except Exception:  # este aviso no depende de que el reporte de captura cargue
            day = ""
        # Una línea: la cabecera ya dice GRABADO y su motivo; aquí solo se aclara qué sigue.
        ui.html_block(
            f'<div class="cc-src" style="margin:-8px 0 12px"><b>Sin datos en vivo</b> · '
            f"{ui.esc(mode.detail)}. Abajo, la captura histórica{day}; ningún precio se "
            "presenta como actual.</div>"
        )
        return
    ui.html_block(ui.heading("Ahora", "Lo último que publicó el colector y escribió en Cassandra"))
    c_state, c_age, row = live.collector_freshness(snap, now)
    # Datos reutilizados de una lectura anterior (la de este ciclo falló): se rotulan como tales.
    status_reused = snap.status_at is not None and snap.status_at < snap.fetched_at
    left, right = st.columns([1, 2], gap="large")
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
                f'<div style="margin-top:6px">{ui.pill("live" if fresh else "connected", label, data.human_age(c_age))}</div>'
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
            # Hijos planos, sin envoltorios anidados: cada tarjeta cierra con un solo </div></div>.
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
            f'<div data-cycle="{now.isoformat()}" style="display:grid;grid-template-columns:repeat(auto-fit,minmax(170px,1fr));gap:10px">'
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


# --- Página -----------------------------------------------------------------------------------------


def render() -> None:
    product = st.session_state.get(SYMBOL_KEY) or data.PRODUCTS[0]

    def live_part(obs: runtime.Observation) -> None:
        if not obs.forced:  # lo que puede cambiar entre refrescos va junto a la cabecera
            _live_panel(product, obs)

    # Cabecera, pregunta y estado vivo en un mismo fragmento: comparten observación y hora.
    shell.page_top(
        "Mercado",
        live_part,
        number="01 · Mercado",
        question="¿Qué datos estamos capturando?",
        answer=lambda: claims.market_answer(runtime.capture(runtime.bundle())),
        run=True,
    )
    run = runtime.bundle()
    obs = runtime.observation()
    with ui.guard("Barras de la captura"):
        # Todo se carga antes de dibujar: si una fuente falla, queda un solo «no disponible».
        bars = runtime.bars(run)
        cap = runtime.capture(run)
        summary = data.market_summary(bars)
        ix = data.indexed_bps(bars)
        ticks = data.ticks_per_bar(bars)
        share = claims.asset_share(cap)
        note = claims.activity_note(runtime.etl_summary(run)["bar_seconds"])
        hero = _hero_chart(ix, ticks)
        rail = _rail(cap, summary, share)
        # Con paneles vivos posibles arriba, se separa. Depende de `forced` (no del modo del ciclo),
        # que es lo mismo que decide si el fragmento puede dibujar paneles vivos.
        if not obs.forced:
            ui.html_block(ui.heading("Captura histórica"))
        main, side = st.columns([2.35, 1], gap="large")
        with main:
            # Sin «hace N d»: este bloque no se refresca y una edad relativa quedaría vieja.
            ui.banner(
                f"<b>HISTÓRICO</b> · Captura del {_day(cap.start)}, "
                f"{cap.start:%H:%M:%S}–{cap.end:%H:%M:%S} UTC · <b>ningún precio es actual</b>",
                "hist",
            )
            ui.chart(hero)
            ui.html_block(
                f'<div class="cc-src" style="margin-top:0">{ui.esc(note)}<br>'
                f"{ui.source_note(f'{_sources()[0]}/bars_10s.csv (gold, Spark)')}</div>"
            )
        with side:
            ui.html_block(rail)
        ui.html_block('<div class="cc-fold"></div>')
        with ui.guard("Explorar un activo"):  # lo técnico no arrastra al bloque principal
            _explore(bars, summary, cap)


if __name__ == "__main__":  # Streamlit ejecuta cada página como script
    render()
