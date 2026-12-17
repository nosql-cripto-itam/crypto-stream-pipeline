"""01 · Mercado: qué datos capturamos (histórico) y, si hay conexión, lo último almacenado.

La portada responde una sola pregunta con una gráfica protagonista (los cinco activos en una misma
base) y un libro de registro al lado; el detalle por activo queda bajo demanda en un expansor.

Con `CB_DASHBOARD_RECORDING=1` (`bash scripts/dashboard.sh grabar`) aparece, sobre la gráfica, una
franja para lanzar una grabación de duración fija (`dashboard/recording.py`); sin la bandera la
página es exactamente la de siempre.
"""

from __future__ import annotations

import contextlib
import dataclasses
import re
from collections.abc import Mapping
from datetime import UTC, datetime, timedelta
from typing import Any

import pandas as pd
import plotly.graph_objects as go
import streamlit as st
from plotly.subplots import make_subplots

from dashboard import claims, data, live, runtime, shell
from dashboard import components as ui
from dashboard import recording as rec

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


def _hero_chart(ix: pd.DataFrame, ticks: pd.DataFrame, height: int = HERO_HEIGHT) -> go.Figure:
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
    ui.style_fig(fig, height=height)
    fig.update_layout(barmode="stack", bargap=0.12, margin=dict(l=8, r=118, t=10, b=8))
    fig.update_xaxes(tickformat="%H:%M", hoverformat="%H:%M:%S UTC", showspikes=False)
    if len(ticks.index):
        # Rango ceñido a las barras: sin el relleno automático, las etiquetas finales quedan
        # pegadas a sus líneas, en el margen derecho, y no en un hueco sin datos.
        pad = pd.Timedelta(seconds=6)
        fig.update_xaxes(range=[ticks.index.min() - pad, ticks.index.max() + pad])
    # Con la gráfica recortada por la franja de grabación, el título largo ya no cabe en el eje.
    y_title = (
        "puntos básicos (bps) frente al primer cierre"
        if height >= 390
        else "bps frente al primer cierre"
    )
    fig.update_yaxes(
        row=1, col=1, title=dict(text=y_title, font=dict(size=15)),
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


# --- Grabación desde el tablero (solo con CB_DASHBOARD_RECORDING=1) --------------------------------
# La lógica (candado, fases, arranque) es de `dashboard/recording.py`; aquí solo se decide qué se
# muestra y se llama a `rec.start` / `rec.current`. Los directorios se pasan leyendo los atributos
# del módulo en cada llamada (no los valores por omisión de la firma) para que las pruebas y el
# arnés de capturas los dirijan a carpetas temporales.
#
# Lo que se muestra es una «forma» (`kind`), no directamente `rec.Phase`: además de las cinco fases
# hay `stale` (proceso vivo, pero su fila de collector_status dejó de actualizarse: no es terminal)
# e `idle` (nunca hubo grabación, o la última terminó hace más de TERMINAL_SHOW_S).

REC_MINUTES_KEY = "cb_rec_minutes"
REC_GO_KEY = "cb_rec_go"
REC_DETAILS_KEY = "cb_rec_details"
REC_MSG_KEY = "_cb_rec_msg"  # motivo del último intento rechazado, se muestra una vez
REC_STRIP = "cb_rec_strip"
REC_DEFAULT_MIN = 5
REC_EVERY_S = 3  # refresco de la franja SOLO mientras hay una grabación activa
REC_ACTIVE = frozenset({rec.Phase.STARTING, rec.Phase.RECORDING, rec.Phase.FINISHING})
STALE = "stale"
IDLE = "idle"
KIND_ACTIVE = frozenset({p.value for p in REC_ACTIVE} | {STALE})
KIND_TEXT = {
    rec.Phase.STARTING.value: "Iniciando",
    rec.Phase.RECORDING.value: "Grabando",
    rec.Phase.FINISHING.value: "Terminando",
    STALE: "Sin estado reciente",
    rec.Phase.DONE.value: "Completada",
    rec.Phase.FAILED.value: "Falló",
}
# Una grabación terminada se muestra como tal solo este rato desde que terminó; después, la franja
# vuelve a inactiva con una línea gris («última grabación: …»): una falla de hace días no puede
# quedarse en bermellón en la portada de la demo.
TERMINAL_SHOW_S = 30 * 60
NO_DATA = "sin dato"
# En grabado forzado la franja va dentro de la columna de la gráfica (no a todo lo ancho: empujaría
# el riel derecho y el pliegue pasaría de 1080 px) y la gráfica cede su alto; medido en las
# capturas a 1920×1080 (pliegue igual que sin bandera). `idle_last` = inactiva con la línea de la
# última grabación; done y failed incluyen la línea de por qué no se puede grabar otra.
HERO_TRIM = {"idle": 68, "idle_last": 94, "active": 112, "done": 170, "failed": 141}
ROW_REASON_CHARS = 90  # el motivo completo de una falla va en «Detalles»

_REC_CSS = f"""<style>
.st-key-{REC_STRIP} {{ background: var(--surface); border: 1px solid var(--line); border-radius: 6px;
  padding: 6px 14px 6px 16px; gap: 6px !important; margin-bottom: 2px; }}
/* Streamlit deja -17 px bajo cada bloque de markdown: en la franja encimaba las líneas. */
.st-key-{REC_STRIP} [data-testid="stMarkdownContainer"] {{ margin-bottom: 0 !important; }}
.st-key-{REC_STRIP} [data-testid="stMarkdownContainer"] p {{ margin: 0; }}
.st-key-{REC_STRIP} [data-testid="stExpander"] details {{ border: none !important; }}
.st-key-{REC_STRIP} [data-testid="stExpander"] summary {{ padding: 2px 0 4px !important; }}
.st-key-{REC_STRIP} [data-testid="stExpander"] summary p {{ font-size: .9rem; color: var(--muted); }}
.cc-rec {{ display: flex; align-items: center; gap: 16px; min-height: 40px; flex-wrap: wrap;
  font-variant-numeric: tabular-nums; color: var(--ink-2); font-size: .98rem; }}
.cc-rec code {{ font-size: .86rem; color: var(--ink-2); background: transparent; padding: 0; }}
.cc-rec .why {{ color: var(--muted); font-size: .94rem; }}
.cc-rec .k {{ color: var(--muted); }} .cc-rec .v {{ color: var(--ink); font-weight: 600; }}
.cc-rec .v.crit {{ color: var(--crit-ink); }} .cc-rec .v.zero {{ color: var(--ink-2); }} .cc-rec .v.nd {{ color: var(--muted); font-weight: 400; font-style: italic; }}
.cc-rec-ph {{ display: inline-flex; align-items: center; gap: 8px; font-weight: 650; font-size: .86rem;
  letter-spacing: .06em; text-transform: uppercase; color: var(--ink); white-space: nowrap; }}
.cc-rec-ph i {{ width: 10px; height: 10px; border-radius: 50%; display: inline-block; flex: none; }}
.cc-rec-ph.idle i {{ border: 2px solid var(--muted); }}
.cc-rec-ph.starting i {{ border: 2px solid var(--ink-2); }}
.cc-rec-ph.recording i {{ background: var(--ink); animation: cc-rec-pulse 1.6s ease-in-out infinite; }}
.cc-rec-ph.finishing i {{ background: var(--ink-2); border-radius: 2px; }}
.cc-rec-ph.done i {{ background: var(--ink); clip-path: polygon(14% 52%, 0 66%, 38% 100%, 100% 22%, 86% 8%, 38% 70%); border-radius: 0; width: 12px; }}
.cc-rec-ph.failed {{ color: var(--crit-ink); }} .cc-rec-ph.failed i {{ background: var(--crit); border-radius: 1px; }}
/* Sin estado reciente: aviso (no falla); el proceso sigue vivo y puede reanudarse o terminar. */
.cc-rec-ph.stale {{ color: var(--warn); }} .cc-rec-ph.stale i {{ border: 2px solid var(--warn); }}
.cc-rec-bar {{ display: inline-block; width: 160px; height: 6px; background: rgba(243,240,232,.10); border-radius: 1px; vertical-align: middle; }}
.cc-rec-bar span {{ display: block; height: 6px; background: var(--ink-2); border-radius: 1px; }}
.cc-rec-note {{ color: var(--muted); font-size: .88rem; line-height: 1.4; padding: 0 0 2px; }}
.cc-rec-note code {{ font-size: .86rem; color: var(--ink-2); background: transparent; padding: 0; }}
.cc-rec-note.refused {{ border-left: 2px solid var(--warn); padding-left: 10px; color: var(--ink-2); }}
/* Deshabilitado, el botón primario (tinta clara) quedaba con texto del color del fondo. */
.st-key-{REC_STRIP} button[kind^="primary"]:disabled,
.st-key-{REC_STRIP} button[kind^="primary"]:disabled p {{ color: var(--muted) !important; }}
@keyframes cc-rec-pulse {{ 0%, 100% {{ opacity: 1; }} 50% {{ opacity: .35; }} }}
</style>"""


def recording_inputs(obs: runtime.Observation) -> tuple[Mapping[str, Any] | None, bool, str | None]:
    """(fila más reciente de collector_status, status_ok, motivo por el que no se puede arrancar).

    `status_ok` exige una lectura de estado de ESTE ciclo: sin foto (grabado forzado o Cassandra
    caída), con la lectura fallida o reutilizada de un ciclo anterior, no se sabe si otro colector
    está escribiendo y `rec.start` no arranca.
    """
    if obs.forced:
        return None, False, "Requiere conexión a Cassandra (modo grabado forzado)"
    snap = obs.snap
    if snap is None or snap.status is None or snap.status_error is not None:
        return None, False, "Requiere conexión a Cassandra (sin lectura de collector_status)"
    if snap.status_at is None or snap.status_at < snap.fetched_at:
        return None, False, "Requiere una lectura actual de collector_status (la de ahora falló)"
    return live.collector_freshness(snap, obs.now)[2], True, None


def _parse_time(value: Any) -> datetime | None:
    if isinstance(value, datetime):
        return data.as_utc(value)
    if isinstance(value, str):
        try:
            return data.as_utc(datetime.fromisoformat(value))
        except ValueError:
            return None
    return None


def ended_at(view: rec.RecordingView) -> datetime | None:
    """Cuándo terminó: `finished_at` de su state.json; si murió sin estado final, la última
    escritura de su estado o su registro; si tampoco hay, el sello del run_id más su duración."""
    finished = _parse_time((rec.read_json(view.state_path) or {}).get("finished_at"))
    if finished is not None:
        return finished
    stamps = []
    for path in (view.state_path, view.log_path):
        with contextlib.suppress(OSError):  # puede no existir (o desaparecer al mirarlo)
            stamps.append(path.stat().st_mtime)
    if stamps:
        return datetime.fromtimestamp(max(stamps), UTC)
    try:
        started = datetime.strptime(view.run_id, "collect-%Y%m%dT%H%M%SZ").replace(tzinfo=UTC)
    except ValueError:
        return None
    return started + timedelta(minutes=view.minutes or 0)


def shown_kind(
    view: rec.RecordingView | None,
    process_view: rec.RecordingView | None = None,
    now: datetime | None = None,
) -> str:
    """Qué forma muestra la franja.

    `process_view` es la misma grabación juzgada solo por su proceso (`status_ok=False`): si así
    sigue activa pero con la fila de collector_status da «Falló», es una fila vieja con el proceso
    vivo, que aún puede volver a Grabando o terminar en Completada; se muestra como `stale`.
    """
    if view is None:
        return IDLE
    if (
        view.phase is rec.Phase.FAILED
        and process_view is not None
        and process_view.phase in REC_ACTIVE
    ):
        return STALE
    if view.phase in (rec.Phase.DONE, rec.Phase.FAILED):
        ended = ended_at(view)
        now = data.as_utc(now or datetime.now(UTC))
        # Sin forma de fecharla se muestra: es más seguro ver una falla de más que ocultarla.
        if ended is not None and (now - ended).total_seconds() > TERMINAL_SHOW_S:
            return IDLE
    return view.phase.value


def recording_view(obs: runtime.Observation) -> tuple[rec.RecordingView | None, str]:
    """(la grabación en curso o la más reciente, con la fila de collector_status de SU corrida;
    la forma que muestra la franja)."""
    _, ok, _ = recording_inputs(obs)
    # Primero sin fila: dice de qué corrida se trata y qué dice su proceso por sí solo.
    process_view = rec.current(control_dir=rec.CONTROL_DIR, status_ok=False, proc_root=rec.PROC)
    view = process_view
    if process_view is not None and ok:
        rows = (obs.snap.status or {}).get("collectors") or []
        view = rec.current(
            control_dir=rec.CONTROL_DIR,
            status_row=rec.pick_status_row(rows, process_view.run_id),
            status_ok=True,
            proc_root=rec.PROC,
        )
    kind = shown_kind(view, process_view)
    if kind == STALE:
        # `rec.current` deja de contar el tiempo cuando la fila da falla; el proceso sigue vivo y
        # su transcurrido es el que se mide sin la fila.
        view = dataclasses.replace(view, elapsed_s=process_view.elapsed_s)
    return view, kind


def strip_state(kind: str) -> str:
    """Forma de la franja que decide su alto: idle, active, done o failed."""
    return "active" if kind in KIND_ACTIVE else kind


def trim_key(view: rec.RecordingView | None, kind: str) -> str:
    """Clave de HERO_TRIM: la forma de la franja y, si está inactiva, si lleva la línea de la última."""
    shape = strip_state(kind)
    return "idle_last" if shape == IDLE and view is not None else shape


def refresh_every(kind: str) -> int | None:
    """Segundos entre refrescos propios de la franja: solo mientras hay una grabación activa."""
    return REC_EVERY_S if kind in KIND_ACTIVE else None


def _status_age(obs: runtime.Observation, row: Mapping[str, Any] | None) -> float | None:
    updated = _parse_time((row or {}).get("updated_at"))
    return None if updated is None else (obs.now - updated).total_seconds()


def start_blocked(obs: runtime.Observation, kind: str) -> str | None:
    """Por qué no se puede iniciar ahora, con los mismos criterios que `rec.start` (que vuelve a
    comprobarlos al hacer clic); None si se puede."""
    if kind in KIND_ACTIVE:
        return "Hay una grabación en curso"
    row, _, why = recording_inputs(obs)
    if why is not None:
        return why
    busy = rec.active_collectors(rec.PROC)
    if busy:
        return f"Ya hay un colector corriendo (pid {', '.join(str(c.pid) for c in busy)})"
    age = _status_age(obs, row)
    # Una marca en el futuro tampoco prueba que no haya nadie escribiendo (igual que `rec.start`).
    if age is not None and age < rec.STATUS_BUSY_S:
        return (
            f"collector_status se actualizó hace {max(age, 0):.0f} s: puede haber otro colector "
            f"escribiendo (espera {rec.STATUS_BUSY_S:.0f} s sin actualizaciones)"
        )
    return None


def _clock(seconds: float | None) -> str:
    if seconds is None:
        return "—"
    minutes, secs = divmod(int(max(seconds, 0)), 60)
    return f"{minutes}:{secs:02d}"


def _count(label: str, value: int | None, *, crit_if_positive: bool = False) -> str:
    """«recibidos 1 200»; None es «sin dato», nunca un cero inventado."""
    if value is None:
        shown = f'<span class="v nd">{NO_DATA}</span>'
    else:
        # Pendientes: en el acento solo si hay alguno; 0 va en gris (como en Resiliencia).
        tone = (" crit" if value > 0 else " zero") if crit_if_positive else ""
        shown = f'<span class="v{tone}">{ui.esc(claims.fmt_int(value))}</span>'
    return f'<span><span class="k">{ui.esc(label)}</span> {shown}</span>'


def _counts(received: int | None, written: int | None, pending: int | None) -> str:
    if received is None and written is None and pending is None:
        # Un solo «sin dato» para los tres: cabe en una línea junto al progreso.
        return (
            '<span><span class="k">recibidos · escritos · pendientes</span> '
            f'<span class="v nd">{NO_DATA}</span></span>'
        )
    return " · ".join(
        (
            _count("recibidos", received),
            _count("escritos", written),
            _count("pendientes", pending, crit_if_positive=True),
        )
    )


def _int(value: Any) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def final_totals(view: rec.RecordingView) -> tuple[int | None, int | None, int | None]:
    """(recibidos, escritos, pendientes) del collect_report.json que dejó la captura en su diario.

    Al terminar, la fila de collector_status ya no es reciente y la vista no trae contadores: los
    totales finales salen del informe del colector. Si falta, «sin dato».
    """
    report = rec.read_json(view.journal_dir / "collect_report.json") if view.journal_dir else None
    if not report:
        return None, None, None

    def part(source: Any, key: str) -> dict:
        value = source.get(key) if isinstance(source, dict) else None
        return value if isinstance(value, dict) else {}

    ingestion, tickers = part(report, "ingestion"), part(part(report, "stream"), "tickers")
    return (
        _int(tickers.get("received")),
        _int(ingestion.get("written_ok")),
        _int(ingestion.get("pending_total_for_replay")),
    )


def _phase_mark(kind: str) -> str:
    text = "Grabación" if kind == IDLE else KIND_TEXT[kind]
    return f'<span class="cc-rec-ph {kind}" role="status"><i aria-hidden="true"></i>{ui.esc(text)}</span>'


def _row(markup: str) -> None:
    st.markdown(f'<div class="cc-rec">{markup}</div>', unsafe_allow_html=True, width="content")


def _start_clicked(minutes: int) -> None:
    """Callback de «Iniciar»: se vuelve a mirar el estado y se llama a `rec.start` una sola vez.

    Es un `on_click` (corre antes de redibujar), así que corre aunque en la nueva pasada el botón
    ya salga deshabilitado: una segunda pestaña con el botón viejo ve el motivo del rechazo. Si ya
    hay una activa no se llama a `rec.start`; si dos llegan a la vez, la guarda y el candado de
    `rec.start` dejan pasar solo a una. El cambio de forma de la franja (alto de la gráfica,
    refresco) lo detecta el fragmento de la franja y pide una ejecución completa.
    """
    obs = runtime.observation()
    view, kind = recording_view(obs)
    if view is not None and kind in KIND_ACTIVE:
        st.session_state[REC_MSG_KEY] = f"Ya hay una grabación en curso ({view.run_id})."
        return
    row, ok, _ = recording_inputs(obs)
    result = rec.start(minutes, row, ok, control_dir=rec.CONTROL_DIR, proc_root=rec.PROC)
    if result.ok:
        st.session_state.pop(REC_MSG_KEY, None)
    else:
        st.session_state[REC_MSG_KEY] = result.reason


def _start_controls(blocked: str | None, *, label: str, inline_duration: bool) -> None:
    """Duración (2/5/15/60 min) y «Grabar» con confirmación en un popover."""

    def duration() -> int:
        picked = st.segmented_control(
            "Duración",
            list(rec.MINUTES),
            default=REC_DEFAULT_MIN,
            required=True,
            format_func=lambda m: f"{m} min",
            key=REC_MINUTES_KEY,
            disabled=blocked is not None,
            label_visibility="collapsed",
        )
        return picked if picked in rec.MINUTES else REC_DEFAULT_MIN

    minutes = duration() if inline_duration else None
    with st.popover(label, type="primary", disabled=blocked is not None, help=blocked):
        if minutes is None:
            minutes = duration()
        st.markdown(
            f"**Iniciar grabación de {minutes} min en Cassandra**\n\n"
            f"Lanza `cb collect` por {minutes} min con el rol de ingesta de `.env`. No se puede "
            "detener desde el tablero."
        )
        st.button(
            "Iniciar",
            key=REC_GO_KEY,
            type="primary",
            disabled=blocked is not None,
            on_click=_start_clicked,
            args=(minutes,),
        )


def _note(markup: str) -> None:
    st.markdown(f'<div class="cc-rec-note">{markup}</div>', unsafe_allow_html=True)


def _last_line(view: rec.RecordingView) -> str:
    """«Última grabación: <run_id> · completada/falló», en gris (ya no es noticia)."""
    outcome = "completada" if view.phase is rec.Phase.DONE else "falló"
    return f"Última grabación: <code>{ui.esc(view.run_id)}</code> · {outcome}"


def _draw_strip(view: rec.RecordingView | None, kind: str, obs: runtime.Observation) -> None:
    blocked = start_blocked(obs, kind)
    refused = st.session_state.pop(REC_MSG_KEY, None)
    st.html(_REC_CSS)
    with st.container(key=REC_STRIP):
        with st.container(horizontal=True, vertical_alignment="center", gap="medium"):
            if kind == IDLE:
                hint = blocked or "Captura nueva de los 5 activos, escrita en Cassandra"
                _row(f'{_phase_mark(IDLE)}<span class="why">{ui.esc(hint)}</span>')
                _start_controls(blocked, label="Grabar", inline_duration=True)
            elif kind in KIND_ACTIVE:
                _active_row(view, kind)
                # Visible pero deshabilitado: se ve que no se puede iniciar otra, y por qué.
                _start_controls(blocked, label="Grabar", inline_duration=False)
            else:
                _terminal_row(view)
                _start_controls(blocked, label="Grabar otra", inline_duration=False)
        if refused:
            st.markdown(
                f'<div class="cc-rec-note refused">No se inició: {ui.esc(refused)}</div>',
                unsafe_allow_html=True,
            )
        # Las líneas extra van debajo, no en la fila: en la columna de la gráfica (grabado forzado)
        # una fila más larga mandaba los controles a una segunda línea.
        if kind == IDLE and view is not None:
            _note(_last_line(view))
        elif kind in (rec.Phase.DONE.value, rec.Phase.FAILED.value) and blocked:
            # El motivo a la vista, no solo en el tooltip de un botón deshabilitado.
            _note(f"No se puede grabar otra: {ui.esc(blocked[:1].lower() + blocked[1:])}.")
        if view is not None and kind != IDLE:
            if kind == rec.Phase.DONE.value:
                _next_step(view)
            # El porqué de la fase viaja en el rótulo del expansor: una línea menos en la franja.
            # Clave fija: el rótulo cambia cada ciclo («hace N s») y sin clave el expansor abierto
            # se cerraría en cada refresco.
            with st.expander(_details_label(view, kind), key=REC_DETAILS_KEY):
                _details(view, kind)


def _active_row(view: rec.RecordingView, kind: str) -> None:
    total = view.duration_s
    pct = 0.0
    if total and view.elapsed_s is not None:
        pct = min(view.elapsed_s / total, 1.0) * 100
    progress = (
        f'<span class="cc-rec-bar" role="progressbar" aria-valuemin="0" aria-valuemax="100" '
        f'aria-valuenow="{pct:.0f}"><span style="width:{pct:.1f}%"></span></span>'
        f'<span><span class="v">{_clock(view.elapsed_s)}</span> '
        f'<span class="k">/ {_clock(total)}</span></span>'
    )
    _row(
        f"{_phase_mark(kind)}<code>{ui.esc(view.run_id)}</code>{progress}"
        f"{_counts(view.received, view.written, view.pending)}"
    )


def _terminal_row(view: rec.RecordingView) -> None:
    if view.phase is rec.Phase.DONE:
        body = _counts(*final_totals(view))
        took = (
            f'<span class="k">{ui.esc(claims.span_text(view.elapsed_s))}</span>'
            if view.elapsed_s
            else ""
        )
    else:
        reason = view.error or view.detail
        if len(reason) > ROW_REASON_CHARS:
            reason = reason[: ROW_REASON_CHARS - 1].rstrip() + "…"
        body = f'<span class="why">{ui.esc(reason)}</span>'
        took = ""
    _row(f"{_phase_mark(view.phase.value)}<code>{ui.esc(view.run_id)}</code>{took}{body}")


def _in_selector(run_id: str) -> bool:
    bundles, _ = runtime.run_choices()
    return any(b.run_id == run_id for b in bundles)


_MD_SPECIAL = re.compile(r"([\\`*_{}\[\]<>()#+!|~$-])")


def _kind_detail(view: rec.RecordingView, kind: str) -> str:
    if kind == STALE:
        return f"El proceso sigue vivo, pero {view.detail[:1].lower()}{view.detail[1:]}"
    return view.detail


def _details_label(view: rec.RecordingView, kind: str) -> str:
    """«Detalles · <por qué>» (los rótulos de Streamlit interpretan markdown: se escapa)."""
    if kind == rec.Phase.DONE.value:
        why = "registro e informe"
    elif kind == rec.Phase.FAILED.value:
        why = f"{view.detail} · motivo completo y registro"
    else:
        why = _kind_detail(view, kind)
    return "Detalles · " + _MD_SPECIAL.sub(r"\\\1", why)


def _next_step(view: rec.RecordingView) -> None:
    """Completada: qué sigue para verla en el tablero."""
    if _in_selector(view.run_id):
        text = "Ya está en el selector de corrida (arriba a la derecha)."
    else:
        text = (
            f"Para procesarla: <code>bash scripts/process_run.sh {ui.esc(view.run_id)}</code>"
            " · aparecerá en el selector de corrida cuando su manifiesto esté listo."
        )
    _note(text)


def _details(view: rec.RecordingView, kind: str) -> None:
    """Diagnóstico bajo demanda: estado, rutas y las últimas líneas del registro (saneadas)."""
    ui.html_block(
        ui.kv_table(
            {
                "fase": f"{KIND_TEXT[kind]} — {_kind_detail(view, kind)}",
                "duración": f"{view.minutes} min" if view.minutes else None,
                "código de salida": view.exit_code,
                "error": view.error,
                "diario": data.rel(view.journal_dir) if view.journal_dir else None,
                "estado": data.rel(view.state_path),
                "registro": data.rel(view.log_path),
            }
        )
    )
    tail = rec.log_tail(view.log_path)
    if tail:
        st.code(tail, language=None)
    else:
        ui.html_block('<div class="cc-rec-note">El registro aún está vacío.</div>')


def safe_view(obs: runtime.Observation) -> tuple[rec.RecordingView | None, str]:
    """`recording_view` sin propagar errores: si falla, la franja lo dirá al dibujarse."""
    try:
        return recording_view(obs)
    except Exception:
        return None, IDLE


def recording_strip(obs: runtime.Observation) -> None:
    """Franja de grabación; se refresca sola cada REC_EVERY_S solo mientras hay una activa.

    Sin grabado forzado va arriba, dentro del fragmento de cabecera (junto a «Ahora», a la vista):
    ahí además se redibuja con cada ciclo de la cabecera y su motivo de bloqueo sigue la foto viva.
    """
    view, kind = safe_view(obs)

    @st.fragment(run_every=refresh_every(kind))
    def strip() -> None:
        with ui.guard("Grabación"):  # st.rerun no es Exception: atraviesa la guarda
            now_obs = runtime.observation()
            now_view, now_kind = recording_view(now_obs)
            # Una grabación que acaba de empezar o terminar (también en otra pestaña) cambia el alto
            # de la franja y el refresco: una ejecución completa lo recalcula. No hay bucle: en esa
            # ejecución la forma de partida ya coincide con lo observado.
            if trim_key(now_view, now_kind) != trim_key(view, kind):
                st.rerun()
            _draw_strip(now_view, now_kind, now_obs)

    strip()


# --- Página -----------------------------------------------------------------------------------------


def render() -> None:
    product = st.session_state.get(SYMBOL_KEY) or data.PRODUCTS[0]

    # Grabación: opt-in. Sin la bandera no se crea ningún elemento y la página es la de siempre.
    recording = rec.enabled()

    def live_part(obs: runtime.Observation) -> None:
        if not obs.forced:  # lo que puede cambiar entre refrescos va junto a la cabecera
            if recording:
                recording_strip(obs)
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
    # En grabado forzado no hay paneles vivos arriba: la franja va sobre la gráfica, que cede su
    # alto para que el bloque principal siga cabiendo en 1080 px.
    in_main = recording and obs.forced
    hero_height, strip_shown = HERO_HEIGHT, False
    if in_main:
        hero_height = HERO_HEIGHT - HERO_TRIM[trim_key(*safe_view(obs))]
    with ui.guard("Barras de la captura"):
        # Todo se carga antes de dibujar: si una fuente falla, queda un solo «no disponible».
        bars = runtime.bars(run)
        cap = runtime.capture(run)
        summary = data.market_summary(bars)
        ix = data.indexed_bps(bars)
        ticks = data.ticks_per_bar(bars)
        share = claims.asset_share(cap)
        note = claims.activity_note(runtime.etl_summary(run)["bar_seconds"])
        hero = _hero_chart(ix, ticks, hero_height)
        rail = _rail(cap, summary, share)
        # Con paneles vivos posibles arriba, se separa. Depende de `forced` (no del modo del ciclo),
        # que es lo mismo que decide si el fragmento puede dibujar paneles vivos.
        if not obs.forced:
            ui.html_block(ui.heading("Captura histórica"))
        main, side = st.columns([2.35, 1], gap="large")
        with main:
            if in_main:
                strip_shown = True
                recording_strip(obs)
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
    if in_main and not strip_shown:
        # Las barras no cargaron (p. ej. una corrida sin resultados): grabar no depende de ellas.
        recording_strip(obs)


if __name__ == "__main__":  # Streamlit ejecuta cada página como script
    render()
