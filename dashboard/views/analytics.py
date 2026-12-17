"""Vista 03 · Spark: de las filas crudas de Cassandra a dos hallazgos, con Q1–Q5 bajo demanda.

Todo se lee de `results/` (salida de `spark_jobs/analytics.py`); aquí no se recalcula ninguna
métrica. Lo principal (capas y dos hallazgos) cabe en una pantalla de 1920 × 1080; las cinco
consultas completas, con sus notas metodológicas, quedan en pestañas dentro de un expansor.
"""

from __future__ import annotations

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from dashboard import claims, data, runtime, shell, visuals
from dashboard import components as ui

# Rampa neutra para el mapa de calor: el azul se leía como «BTC» (el color sigue al activo).
# Va de la superficie a un gris medio: la tinta clara se lee sobre cualquier celda (≥ 4.5:1).
_HEAT_SCALE = [[0, "#15171C"], [1, "#686C76"]]
# Régimen alcista con un velo de tinta y bajista sin velo: verde y rojo ya tienen otro significado
# (EN VIVO y falla), así que el régimen se distingue por presencia/ausencia, no por tono. Antes
# de la primera barra con régimen tampoco hay velo: una línea vertical marca dónde empieza.
_BULL_FILL = "rgba(243,240,232,0.10)"


def _short(product: str) -> str:
    return product.split("-")[0]


def _run():
    """La corrida elegida en la sesión: todo lo de esta página sale de sus resultados."""
    return runtime.bundle()


def _src(text: str) -> str:
    """Cita con el directorio de resultados de la corrida en lugar de `results/`."""
    res = data.rel(data.resolve(_run()).results)
    return text if res == "results" else text.replace("results/", f"{res}/")


def _caption(path: str, extra: str = "") -> None:
    ui.html_block(
        f'<div class="cc-src">{ui.source_note(_src(path))}{" · " + ui.esc(_src(extra)) if extra else ""}</div>'
    )


def _meta() -> dict:
    return runtime.result_json("analytics_meta.json", _run())


def _q1_or_none() -> pd.DataFrame | None:
    # El total de retornos (Q1) solo acota el texto de Q3; sin Q1, se dice solo lo evaluado.
    try:
        return runtime.csv("q1_volatility.csv", _run())
    except data.SourceMissing:
        return None


# --- Principal ----------------------------------------------------------------------------------


def _layers() -> None:
    etl = runtime.etl_summary(_run())
    counts = etl["counts"]
    # Todo se arma antes de dibujar: si falta una clave, cae el panel entero, no medio panel.
    layers, links = claims.layer_cards(etl)
    flags = " · ".join(
        f"<code>{ui.esc(k)}</code> = {ui.esc(v)}" for k, v in counts["quality_flags"].items()
    )
    svg = visuals.layers_svg(layers, links)
    detail = (
        f"{ui.esc(claims.outside_rows(etl))} Banderas de calidad en silver: {flags}.<br>"
        f"{ui.esc(claims.analytics_limit(etl))}<br>"
        f"{ui.source_note(_src('results/etl_summary.json'))} · "
        f"Spark {ui.esc(etl['spark_version'])} · conector {ui.esc(etl['scc_version'])}"
    )
    ui.html_block(f'<div style="margin:2px 0 0">{svg}</div><div class="cc-src">{detail}</div>')


def _spread_vs_vol(q4: pd.DataFrame, q1: pd.DataFrame, bar_s: int) -> tuple[go.Figure, str, str]:
    """Hallazgo (a): σ de los retornos por barra (Q1) contra spread mediano (Q4), un punto por activo."""
    both = q4[["product_id", "median_bps"]].merge(
        q1[["product_id", "std_10s"]], on="product_id", how="inner", validate="one_to_one"
    )
    if len(both) != len(q4):
        raise data.InvalidSource("Q4 y Q1 no tienen los mismos activos")
    both["sigma_bps"] = both["std_10s"] * 1e4
    # Título neutro aunque el orden coincida: el spread mediano de casi todos los activos es de 1–2
    # ticks, así que el orden también refleja el tamaño del tick frente al precio, y con n = 5 no
    # se separan las dos explicaciones.
    title = "Spread y volatilidad por activo"
    sub = (
        f"Spread mediano (Q4) contra σ de retornos de {bar_s} s (Q1) · n = {len(both)}, descriptivo: "
        "con spreads de pocos ticks, el orden puede reflejar el tamaño del tick frente al precio"
    )
    fig = go.Figure()
    for row in both.itertuples():
        fig.add_trace(
            go.Scatter(
                x=[row.median_bps],
                y=[row.sigma_bps],
                mode="markers+text",
                marker=dict(
                    size=16,
                    color=ui.ASSET_COLORS.get(row.product_id, ui.MUTED),
                    line=dict(color=ui.BG, width=2),
                ),
                text=[_short(row.product_id)],
                textposition="middle right",
                textfont=dict(color=ui.INK, size=16),
                name=row.product_id,
                hovertemplate=f"{row.product_id}<br>spread mediano %{{x:.4f}} bps"
                f"<br>σ {bar_s} s %{{y:.2f}} bps<extra></extra>",
            )
        )
    ui.style_fig(fig, height=224)
    span_x = float(both["median_bps"].max())
    lo_y, hi_y = float(both["sigma_bps"].min()), float(both["sigma_bps"].max())
    pad_y = (hi_y - lo_y) * 0.15 or 0.5
    fig.update_layout(hovermode="closest", margin=dict(l=8, r=12, t=8, b=8))
    # Margen a la derecha para la etiqueta del punto más alejado y a la izquierda para BTC (~0).
    fig.update_xaxes(
        range=[-span_x * 0.06, span_x * 1.18],
        title=dict(text="spread mediano (bps)", font=dict(size=15)),
    )
    fig.update_yaxes(
        range=[lo_y - pad_y, hi_y + pad_y],
        title=dict(text=f"σ {bar_s} s (bps)", font=dict(size=15)),
    )
    return fig, title, sub


def _end_labels(
    fig: go.Figure, ends: list[tuple[str, float, object, str]], gap: float, ceiling: float
) -> None:
    """Etiquetas directas al final de cada serie (texto, y, x, color), repartidas sin encimarse.

    Se ordenan por su valor final y se separan al menos `gap`; si la última rebasa `ceiling`,
    todas bajan juntas, así conservan el orden vertical de las líneas.
    """
    if not ends:
        return
    ends = sorted(ends, key=lambda e: e[1])
    ys = [e[1] for e in ends]
    for i in range(1, len(ys)):
        ys[i] = max(ys[i], ys[i - 1] + gap)
    shift = max(0.0, ys[-1] - ceiling)
    for (label, _, x, color), y in zip(ends, ys, strict=True):
        fig.add_annotation(
            x=x,
            y=y - shift,
            text=ui.esc(label),
            showarrow=False,
            xanchor="left",
            xshift=8,
            font=dict(color=color, size=15),
        )


def _chart(fig: go.Figure) -> None:
    """Gráfica del bloque principal sin barra de herramientas: tapaba etiquetas al proyectar."""
    st.plotly_chart(fig, width="stretch", config={**ui.PLOTLY_CONFIG, "displayModeBar": False})


def _with_gaps(sub: pd.DataFrame, bar_s: int) -> pd.DataFrame:
    """Rejilla completa de barras desde el primer z: una barra sin retorno queda en NaN.

    Así la línea se corta donde no hubo dato (DOGE cotiza poco) en vez de unir puntos lejanos.
    """
    scored = sub[sub["z"].notna()]
    if scored.empty:
        return scored
    grid = pd.date_range(
        scored["bar_start"].iloc[0], scored["bar_start"].iloc[-1], freq=f"{bar_s}s"
    )
    full = scored.set_index("bar_start")[["z"]].reindex(grid)
    return full.rename_axis("bar_start").reset_index()


def _zscore_fig(z: pd.DataFrame, meta: dict, *, bar_s: int, height: int, labels: bool) -> go.Figure:
    """Q3: z por activo con el umbral ±|z| en línea neutra (el bermellón es solo para fallas)."""
    fig = go.Figure()
    ends = []
    for p in data.PRODUCTS:
        sub = _with_gaps(z[z["product_id"] == p].sort_values("bar_start"), bar_s)
        if sub.empty:
            continue
        fig.add_trace(
            go.Scatter(
                x=sub["bar_start"],
                y=sub["z"],
                name=_short(p),
                mode="lines+markers",
                line=dict(color=ui.ASSET_COLORS[p], width=2),
                marker=dict(size=4),
                hovertemplate=f"{_short(p)} z = %{{y:.2f}}<extra></extra>",
            )
        )
        ends.append(
            (_short(p), float(sub["z"].iloc[-1]), sub["bar_start"].iloc[-1], ui.ASSET_COLORS[p])
        )
    threshold = float(meta["threshold"])
    for sign in (1, -1):
        fig.add_hline(
            y=sign * threshold,
            line=dict(color=ui.INK_2, dash="dash", width=1.5),
            annotation_text=f"{'+' if sign > 0 else '−'}{threshold:g}",
            annotation_position="top left" if sign > 0 else "bottom left",
            annotation_font=dict(color=ui.INK_2, size=14),
        )
    lo, hi = claims.q3_range(z["z"].dropna(), threshold)
    ui.style_fig(fig, height=height)
    fig.update_layout(hovermode="closest", margin=dict(l=8, r=60 if labels else 12, t=8, b=8))
    fig.update_xaxes(tickformat="%H:%M", hoverformat="%H:%M:%S UTC")
    fig.update_yaxes(range=[lo, hi], title=dict(text="z", font=dict(size=15)))
    if labels:
        _end_labels(fig, ends, gap=hi * 0.2, ceiling=hi * 0.92)
    return fig


def _findings() -> None:
    q4 = runtime.csv("q4_spread_vs_vol.csv", _run())
    q1 = runtime.csv("q1_volatility.csv", _run())
    z = runtime.series("q3_zscore_series.csv", _run())
    by = runtime.csv("q3_abrupt_by_product.csv", _run())
    full_meta = _meta()
    meta = full_meta["q3"]
    bar_s = int(full_meta["bar_seconds"])
    scatter, a_title, a_sub = _spread_vs_vol(q4, q1, bar_s)
    k = claims.q3_kpis(by, meta, q1)
    scope = claims.q3_scope(by, meta, q1)
    exceeded = claims.q3_counts(by, q1)["exceeded"]
    b_title = (
        "Ninguna alerta de movimiento abrupto"
        if exceeded == 0
        else "Movimientos abruptos por encima del umbral"
    )
    b_sub = (
        f"z de los retornos de {bar_s} s con al menos {meta['min_obs']} previos · "
        f"abrupto = |z| > {meta['threshold']:g}"
    )
    zfig = _zscore_fig(z, meta, bar_s=bar_s, height=224, labels=True)

    left, right = st.columns(2, gap="large")
    with left:
        ui.html_block(f'<div style="margin-top:10px">{ui.heading(a_title, a_sub)}</div>')
        _chart(scatter)
        _caption("results/q4_spread_vs_vol.csv · results/q1_volatility.csv")
    with right:
        ui.html_block(f'<div style="margin-top:10px">{ui.heading(b_title, b_sub)}</div>')
        fig_col, chart_col = st.columns([1, 4.2], gap="small")
        with fig_col:
            ui.html_block(
                ui.figure(k["events_value"], k["events_label"], size="lg")
                + f'<div class="cc-src" style="margin-top:6px">{ui.esc(k["events_sub"])}</div>'
            )
        with chart_col:
            _chart(zfig)
        ui.html_block(
            f'<div class="cc-figlabel" style="margin-top:0">{ui.esc(scope)}</div>'
            f'<div class="cc-src" style="margin-top:2px">'
            f"{ui.source_note(_src('results/q3_zscore_series.csv'))} · "
            f"<code>{ui.esc(_src('results/q3_abrupt_by_product.csv'))}</code></div>"
        )


# --- Técnico: las cinco consultas ---------------------------------------------------------------


def _q1() -> None:
    q1 = runtime.csv("q1_volatility.csv", _run())
    meta = _meta()
    note = claims.q1_note(q1, meta)
    bar_label = f"{meta['bar_seconds']} s"
    ui.html_block(
        ui.heading(
            "Volatilidad realizada",
            f"Desviación estándar de los retornos logarítmicos de {meta['bar_seconds']} s por "
            "activo: más alta, "
            "el precio se mueve más entre barras consecutivas.",
        )
    )
    q1 = q1.sort_values("std_10s", ascending=False)
    fig = go.Figure(
        go.Bar(
            x=q1["product_id"].map(_short),
            y=q1["std_10s"] * 1e4,
            marker=dict(color=[ui.ASSET_COLORS[p] for p in q1["product_id"]]),
            text=[
                f"{v * 1e4:.2f} bps · n = {n}"
                for v, n in zip(q1["std_10s"], q1["n_returns"], strict=True)
            ],
            textposition="outside",
            customdata=q1[["n_returns", "annualized_illustrative"]].to_numpy(),
            hovertemplate=f"%{{x}}<br>σ {bar_label} = %{{y:.3f}} bps<br>n = %{{customdata[0]}} retornos"
            "<br>anualizada (ilustrativa) %{customdata[1]:.1%}<extra></extra>",
        )
    )
    ui.style_fig(fig, height=340)
    fig.update_layout(hovermode="closest")
    fig.update_traces(cliponaxis=False, textfont=dict(color=ui.INK_2, size=15))
    fig.update_yaxes(title=dict(text=f"σ de retornos de {bar_label} (bps)", font=dict(size=15)))
    ui.chart(fig)
    ui.banner(ui.esc(note), "warn")
    _caption("results/q1_volatility.csv")


def _q2() -> None:
    corr = runtime.csv("q2_correlation.csv", _run()).set_index("product_id")
    pair_n = runtime.csv("q2_pair_n.csv", _run()).set_index("product_id")
    note = claims.q2_note(corr, pair_n)
    order = list(corr.index)
    text = [
        [
            f"<b>{corr.loc[a, b]:.2f}</b><br><span style='font-size:14px'>n = {pair_n.loc[a, b]}</span>"
            for b in order
        ]
        for a in order
    ]
    fig = go.Figure(
        go.Heatmap(
            z=corr.loc[order, order].to_numpy(),
            x=[_short(p) for p in order],
            y=[_short(p) for p in order],
            zmin=0,
            zmax=1,
            colorscale=_HEAT_SCALE,
            text=text,
            texttemplate="%{text}",
            textfont=dict(size=17, color=ui.INK),
            customdata=pair_n.loc[order, order].to_numpy(),
            hovertemplate="%{y}–%{x}: ρ = %{z:.3f} · n = %{customdata}<extra></extra>",
            xgap=3,
            ygap=3,
            colorbar=dict(thickness=10, outlinewidth=0, tickfont=dict(color=ui.MUTED, size=14)),
        )
    )
    ui.style_fig(fig, height=430)
    fig.update_layout(hovermode="closest")
    fig.update_yaxes(autorange="reversed", showgrid=False, tickfont=dict(color=ui.INK_2, size=15))
    fig.update_xaxes(showgrid=False, side="top", tickfont=dict(color=ui.INK_2, size=15))
    left, right = st.columns([1.3, 1], gap="large")
    with left:
        ui.chart(fig)
    with right:
        ui.html_block(
            ui.heading(
                "Correlación de retornos",
                "Pearson por pares sobre las barras donde ambos activos tienen retorno "
                "(sin forward fill). Cerca de 1: se mueven juntos.",
            )
        )
        ui.banner(ui.esc(note), "gold")
        _caption("results/q2_correlation.csv · results/q2_pair_n.csv")


def _q3() -> None:
    z = runtime.series("q3_zscore_series.csv", _run())
    by = runtime.csv("q3_abrupt_by_product.csv", _run())
    full_meta = _meta()
    meta = full_meta["q3"]
    q1 = _q1_or_none()
    k = claims.q3_kpis(by, meta, q1)
    note = claims.q3_note(by, meta, q1)
    fig = _zscore_fig(z, meta, bar_s=int(full_meta["bar_seconds"]), height=340, labels=True)
    ui.html_block(
        ui.heading(
            "Movimientos abruptos",
            f"z de los retornos con al menos {meta['min_obs']} previos, contra hasta "
            f"{meta['window_rows']} retornos previos; los primeros de cada activo no se evalúan. "
            f"Abrupto = |z| > {meta['threshold']:g}.",
        )
    )
    ui.chart(fig)
    c1, c2, c3 = st.columns(3)
    c1.markdown(
        ui.kpi(k["events_label"], k["events_value"], ui.esc(k["events_sub"])),
        unsafe_allow_html=True,
    )
    c2.markdown(ui.kpi("Máximo |z|", k["max_value"], ui.esc(k["max_sub"])), unsafe_allow_html=True)
    c3.markdown(
        ui.kpi("Retornos evaluados", k["scored_value"], ui.esc(k["scored_sub"])),
        unsafe_allow_html=True,
    )
    ui.banner(ui.esc(note), "hist")
    _caption("results/q3_zscore_series.csv · results/q3_abrupt_by_product.csv")


def _q4() -> None:
    q4 = runtime.csv("q4_spread_vs_vol.csv", _run())
    closes = (
        data.market_summary(runtime.bars(_run())).set_index("product_id")["last_close"].to_dict()
    )
    note = claims.q4_note(q4, closes)
    ui.html_block(
        ui.heading(
            "Spread relativo bid-ask",
            "En bps sobre el precio medio: el costo implícito de operar. Mediana (barra) y "
            "percentil 95 (marca) por activo.",
        )
    )
    tick = q4["product_id"].map(_short)
    fig = go.Figure()
    fig.add_trace(
        go.Bar(
            x=tick,
            y=q4["median_bps"],
            name="mediana",
            marker=dict(color=[ui.ASSET_COLORS[p] for p in q4["product_id"]]),
            customdata=q4[["n_quotes"]].to_numpy(),
            hovertemplate="%{x} mediana %{y:.4f} bps · n=%{customdata[0]:,}<extra></extra>",
        )
    )
    fig.add_trace(
        go.Scatter(
            x=tick,
            y=q4["p95_bps"],
            name="p95",
            mode="markers+text",
            marker=dict(symbol="line-ew-open", size=30, color=ui.INK_2, line=dict(width=2.5)),
            text=["p95" if i == 0 else "" for i in range(len(q4))],
            textposition="top center",
            textfont=dict(color=ui.INK_2, size=14),
            hovertemplate="%{x} p95 %{y:.3f} bps<extra></extra>",
        )
    )
    ui.style_fig(fig, height=340)
    fig.update_layout(hovermode="closest")
    fig.update_yaxes(title=dict(text="bps", font=dict(size=15)))
    left, right = st.columns([1.3, 1], gap="large")
    with left:
        ui.chart(fig)
    with right:
        ui.banner(ui.esc(note), "gold")
        _caption("results/q4_spread_vs_vol.csv", "equivalente en USD: results/bars_10s.csv")


def regime_runs(regime, meta_bar_s: int = 10) -> list[tuple]:
    """Tramos contiguos con el mismo `regime_sma`: (inicio, fin, signo)."""
    rows = list(regime[["bar_start", "regime_sma"]].itertuples(index=False))
    runs = []
    for i, (start, sign) in enumerate(rows):
        if i and sign == rows[i - 1][1]:
            continue
        nxt = next((r[0] for r in rows[i + 1 :] if r[1] != sign), None)
        end = nxt if nxt is not None else rows[-1][0] + pd.Timedelta(seconds=meta_bar_s)
        runs.append((start, end, sign))
    return runs


def _q5() -> None:
    ma = runtime.series("q5_ma_series.csv", _run())
    cross = runtime.csv("q5_crossovers.csv", _run()).set_index("product_id")
    full_meta = _meta()
    meta = full_meta["q5"]
    fast, slow = meta["fast"], meta["slow"]
    bar_s = int(full_meta["bar_seconds"])
    ui.html_block(
        ui.heading(
            "Regímenes por medias móviles",
            f"SMA{fast} contra SMA{slow} sobre cierres de {bar_s} s: rápida sobre lenta = régimen "
            "alcista (fondo claro); cada cruce es un cambio de régimen.",
        )
    )
    product = st.segmented_control(
        "Activo", list(data.PRODUCTS), default="BTC-USD", key="q5_asset",
        format_func=lambda p: p.split("-")[0],
    ) or "BTC-USD"  # fmt: skip
    # Sin rejilla de tiempo aquí: Spark calcula las SMA sobre las barras con cierre (no sobre el
    # reloj), así que cortar la línea en los huecos de DOGE dibujaría algo que el análisis no hizo.
    sub = ma[ma["product_id"] == product].sort_values("bar_start")
    color = ui.ASSET_COLORS[product]
    fig = go.Figure()
    regime = sub.dropna(subset=["regime_sma"])
    # Bandas de régimen: cada tramo va del inicio de su primera barra al inicio del siguiente
    # tramo (o al fin de la última barra), así un régimen de una sola barra también se ve.
    for x0, x1, sign in regime_runs(regime, meta_bar_s=bar_s):
        if sign > 0:
            fig.add_vrect(x0=x0, x1=x1, line_width=0, layer="below", fillcolor=_BULL_FILL)
    fig.add_trace(
        go.Scatter(
            x=sub["bar_start"], y=sub["close"], name="cierre",
            line=dict(color=color, width=2), hovertemplate="cierre %{y:$,.5~f}<extra></extra>",
        )
    )  # fmt: skip
    fig.add_trace(
        go.Scatter(
            x=sub["bar_start"], y=sub["sma_fast"], name=f"SMA{fast}",
            line=dict(color=ui.INK, width=1.5),
            hovertemplate=f"SMA{fast} %{{y:$,.5~f}}<extra></extra>",
        )
    )  # fmt: skip
    fig.add_trace(
        go.Scatter(
            x=sub["bar_start"], y=sub["sma_slow"], name=f"SMA{slow}",
            line=dict(color=ui.MUTED, width=1.5, dash="dot"),
            hovertemplate=f"SMA{slow} %{{y:$,.5~f}}<extra></extra>",
        )
    )  # fmt: skip
    ui.style_fig(fig, height=380)
    fig.update_layout(margin=dict(l=8, r=78, t=28, b=8))
    fig.update_xaxes(tickformat="%H:%M", hoverformat="%H:%M:%S UTC")
    fig.update_yaxes(tickprefix="$")
    if not regime.empty:
        # La línea va en la primera barra con `regime_sma`: antes no hay régimen, así que ahí
        # «sin velo» no significa «bajista».
        fig.add_vline(x=regime["bar_start"].iloc[0], line=dict(color=ui.MUTED, width=1, dash="dot"))
        fig.add_annotation(
            x=regime["bar_start"].iloc[0], y=1, yref="paper", yanchor="bottom", xanchor="left",
            text="régimen definido desde aquí", showarrow=False, font=dict(color=ui.MUTED, size=14),
        )  # fmt: skip
    # Etiquetas directas en vez de leyenda: tres series, cada una nombrada al final de su línea.
    series = [("cierre", "close", color), (f"SMA{fast}", "sma_fast", ui.INK),
              (f"SMA{slow}", "sma_slow", ui.MUTED)]  # fmt: skip
    ends = []
    for label, column, tone in series:
        last = sub.dropna(subset=[column])
        if not last.empty:
            ends.append((label, float(last[column].iloc[-1]), last["bar_start"].iloc[-1], tone))
    span = float(sub["close"].max() - sub["close"].min()) or 1.0
    _end_labels(fig, ends, gap=span * 0.07, ceiling=float(sub["close"].max()) + span)
    c = cross.loc[product]
    kpis = [
        (
            "Cruces SMA",
            str(int(c["sma_crossovers"])),
            f"{int(c['sma_up'])} al alza · {int(c['sma_down'])} a la baja",
        ),
        ("Barras alcistas", str(int(c["bull_bars"])), "fondo claro"),
        ("Barras bajistas", str(int(c["bear_bars"])), "sin fondo"),
        (
            "Cruces EMA",
            str(int(c["ema_crossovers"])),
            f"{int(c['n_regime_bars'])} barras con régimen",
        ),
    ]
    others = " · ".join(f"{_short(p)} {int(cross.loc[p, 'sma_crossovers'])}" for p in data.PRODUCTS)
    ui.chart(fig)
    for col, (label, value, sub_text) in zip(st.columns(4), kpis, strict=True):
        col.markdown(ui.kpi(label, value, ui.esc(sub_text)), unsafe_allow_html=True)
    ui.html_block(
        f'<div class="cc-sub2" style="margin-top:8px">Cruces SMA por activo: {ui.esc(others)}</div>'
    )
    _caption("results/q5_ma_series.csv · results/q5_crossovers.csv")


QUERIES = [
    ("Q1 · Volatilidad", "Q1", _q1),
    ("Q2 · Correlación", "Q2", _q2),
    ("Q3 · Abruptos", "Q3", _q3),
    ("Q4 · Spread", "Q4", _q4),
    ("Q5 · Regímenes", "Q5", _q5),
]


def _answer() -> str:
    return claims.spark_answer(runtime.etl_summary(_run()))


def render() -> None:
    shell.page_top(
        "Analítica Spark",
        number="03 · Spark",
        question="¿Cómo convertimos datos crudos en información?",
        answer=_answer,
        run=True,
    )
    with ui.guard("Capas"):
        _layers()
    with ui.guard("Hallazgos"):
        _findings()
    ui.html_block('<div class="cc-fold"></div>')
    with st.expander("Explorar las cinco consultas"):
        tabs = st.tabs([label for label, _, _ in QUERIES])
        for tab, (_, title, fn) in zip(tabs, QUERIES, strict=True):
            with tab, ui.guard(title):
                fn()


if __name__ == "__main__":  # Streamlit ejecuta cada página como script
    render()
