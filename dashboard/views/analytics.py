"""Vista C · Analítica Spark: capas bronze → silver → gold y los cinco análisis Q1–Q5.

Todo se lee de `results/` (salida de `spark_jobs/analytics.py`); aquí no se recalcula ninguna métrica.
"""

from __future__ import annotations

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from dashboard import components as ui
from dashboard import data, runtime

LIMIT = (
    "Ventana de 12 min de un solo día (barras de 10 s): las cifras describen esta captura, "
    "no un régimen de mercado."
)


def _caption(path: str, extra: str = "") -> None:
    ui.html_block(
        f'<div class="cc-src">{ui.source_note(path)}{" · " + extra if extra else ""}</div>'
    )


def _layers() -> None:
    etl = runtime.etl_summary()
    counts = etl["counts"]
    st.markdown("#### Del registro crudo al dato analítico")
    steps = [
        ("Cassandra", "todas las corridas", counts["bronze_all_runs"], "SCC 3.5.1 · LOCAL_QUORUM · cb_analytics"),
        ("Bronze", f"ingest_run_id = {etl['ingest_run_id']}", counts["bronze"], "lectura sin transformar"),
        ("Silver", "decimal(38,18), UTC, dedup, banderas, assets.csv", counts["silver"], f"{counts['duplicates_removed']} duplicados · {counts['quarantine']} en cuarentena"),
        ("Gold", "barras de 10 s, rejilla completa", counts["gold_bars"], f"{counts['gold_empty_bars']} vacías quedan en null"),
    ]  # fmt: skip
    cells = []
    for i, (t, d, n, m) in enumerate(steps):
        if i:
            cells.append('<div class="cc-arrow" aria-hidden="true">→</div>')
        unit = "barras" if t == "Gold" else "filas"
        cells.append(
            f'<div class="cc-node{" hl" if t == "Silver" else ""}"><div class="t">{ui.esc(t)}</div>'
            f'<div class="d">{ui.esc(d)}</div>'
            f'<div class="cc-value sm">{ui.fmt_int(n)} <span style="font-size:.75rem;color:var(--muted)">{unit}</span></div>'
            f'<div class="m">{ui.esc(m)}</div></div>'
        )
    ui.html_block(f'<div class="cc-flow">{"".join(cells)}</div>')
    flags = counts["quality_flags"]
    ui.html_block(
        '<div class="cc-sub2" style="margin-top:8px">Banderas de calidad en silver: '
        + " · ".join(f"<code>{ui.esc(k)}</code> = {v}" for k, v in flags.items())
        + f". Fuera del análisis: {counts['bronze_all_runs'] - counts['bronze']} filas de otras corridas "
        "(humo y la fila de prueba <code>ZZTEST-USD</code>).</div>"
    )
    by = counts["silver_by_product"]
    fig = go.Figure(
        go.Bar(
            x=[by[p] for p in data.PRODUCTS],
            y=list(data.PRODUCTS),
            orientation="h",
            marker=dict(color=[ui.ASSET_COLORS[p] for p in data.PRODUCTS]),
            text=[ui.fmt_int(by[p]) for p in data.PRODUCTS],
            textposition="outside",
            hovertemplate="%{y}: %{x:,} ticks<extra></extra>",
        )
    )
    ui.style_fig(fig, height=230)
    fig.update_layout(
        hovermode="closest", title=dict(text="Ticks por activo en silver", font=dict(size=12))
    )
    fig.update_traces(cliponaxis=False, textfont=dict(color=ui.INK_2))
    fig.update_yaxes(autorange="reversed")
    ui.chart(fig)
    _caption(
        "results/etl_summary.json", f"Spark {etl['spark_version']} · conector {etl['scc_version']}"
    )


def _q1() -> None:
    q1 = runtime.csv("q1_volatility.csv")
    st.markdown(
        "**Volatilidad realizada.** Desviación estándar de los retornos logarítmicos de 10 s por activo. "
        "Más alta = el precio se mueve más entre barras consecutivas."
    )
    fig = go.Figure(
        go.Bar(
            x=q1["product_id"],
            y=q1["std_10s"] * 1e4,
            marker=dict(color=[ui.ASSET_COLORS[p] for p in q1["product_id"]]),
            text=[
                f"{v * 1e4:.2f} bps · n={n}"
                for v, n in zip(q1["std_10s"], q1["n_returns"], strict=True)
            ],
            textposition="outside",
            customdata=q1[["n_returns", "annualized_illustrative"]].to_numpy(),
            hovertemplate="%{x}<br>σ 10 s = %{y:.3f} bps<br>n = %{customdata[0]} retornos"
            "<br>anualizada (ilustrativa) %{customdata[1]:.1%}<extra></extra>",
        )
    )
    ui.style_fig(fig, height=330)
    fig.update_layout(hovermode="closest")
    fig.update_traces(cliponaxis=False, textfont=dict(color=ui.INK_2))
    fig.update_yaxes(title=dict(text="σ de retornos de 10 s (bps)", font=dict(size=11)))
    ui.chart(fig)
    ui.banner(
        "La columna anualizada (√(segundos por año / 10) × σ) es <b>solo ilustrativa</b>: extrapola "
        "minutos a un año suponiendo retornos i.i.d. DOGE tiene n=29 porque cotiza poco.",
        "warn",
    )
    _caption("results/q1_volatility.csv")


def _q2() -> None:
    corr = runtime.csv("q2_correlation.csv").set_index("product_id")
    pair_n = runtime.csv("q2_pair_n.csv").set_index("product_id")
    order = list(corr.index)
    st.markdown(
        "**Correlación de retornos.** Pearson por pares sobre barras donde ambos activos tienen "
        "retorno (sin forward fill). Cerca de 1 = se mueven juntos."
    )
    text = [
        [
            f"{corr.loc[a, b]:.2f}<br><span style='font-size:10px'>n={pair_n.loc[a, b]}</span>"
            for b in order
        ]
        for a in order
    ]
    fig = go.Figure(
        go.Heatmap(
            z=corr.loc[order, order].to_numpy(),
            x=[p.split("-")[0] for p in order],
            y=[p.split("-")[0] for p in order],
            zmin=0,
            zmax=1,
            colorscale=[[0, "#0f1726"], [0.5, "#256abf"], [1, "#b7d3f6"]],
            text=text,
            texttemplate="%{text}",
            textfont=dict(size=12),
            customdata=pair_n.loc[order, order].to_numpy(),
            hovertemplate="%{y}–%{x}: ρ = %{z:.3f} · n = %{customdata}<extra></extra>",
            xgap=2,
            ygap=2,
            colorbar=dict(thickness=10, outlinewidth=0, tickfont=dict(color=ui.MUTED, size=10)),
        )
    )
    ui.style_fig(fig, height=400)
    fig.update_layout(hovermode="closest")
    fig.update_yaxes(autorange="reversed", showgrid=False)
    fig.update_xaxes(showgrid=False, side="top")
    left, right = st.columns([1.4, 1])
    with left:
        ui.chart(fig)
    with right:
        ui.banner(
            "BTC–ETH es el par más correlacionado (0.83). Los pares con DOGE usan solo n=29 barras: "
            "su error es amplio. A 10 s aparece el <b>efecto Epps</b> (correlación subestimada en "
            "frecuencias altas).",
            "gold",
        )
        _caption("results/q2_correlation.csv · results/q2_pair_n.csv")


def _q3() -> None:
    z = runtime.series("q3_zscore_series.csv")
    by = runtime.csv("q3_abrupt_by_product.csv")
    meta = data.load_json(data.RESULTS / "analytics_meta.json")["q3"]
    st.markdown(
        f"**Movimientos abruptos.** z de cada retorno contra hasta {meta['window_rows']} retornos previos "
        f"(mínimo {meta['min_obs']}). Abrupto = |z| > {meta['threshold']:g}."
    )
    fig = go.Figure()
    for p in data.PRODUCTS:
        sub = z[(z["product_id"] == p) & z["z"].notna()]
        fig.add_trace(
            go.Scatter(
                x=sub["bar_start"], y=sub["z"], name=p.split("-")[0], mode="lines+markers",
                line=dict(color=ui.ASSET_COLORS[p], width=1.6), marker=dict(size=5),
                hovertemplate=f"{p.split('-')[0]} z = %{{y:.2f}}<extra></extra>",
            )
        )  # fmt: skip
    for sign in (1, -1):
        fig.add_hline(
            y=sign * meta["threshold"], line=dict(color=ui.CRIT, dash="dash", width=1),
            annotation_text=f"|z| = {meta['threshold']:g}", annotation_font=dict(color=ui.MUTED, size=10),
        )  # fmt: skip
    ui.style_fig(fig, height=360, legend=True)
    fig.update_xaxes(tickformat="%H:%M", hoverformat="%H:%M:%S UTC")
    fig.update_yaxes(range=[-3.6, 3.6], title=dict(text="z", font=dict(size=11)))
    ui.chart(fig)
    worst = by.loc[by["max_abs_z"].idxmax()]
    total = int(by["n_abs_z_gt_3"].sum())
    c1, c2, c3 = st.columns(3)
    c1.markdown(ui.kpi("Eventos |z| > 3", str(total), "en los 5 activos"), unsafe_allow_html=True)
    c2.markdown(
        ui.kpi("Máximo |z|", f"{worst['max_abs_z']:.2f}", worst["product_id"]),
        unsafe_allow_html=True,
    )
    c3.markdown(
        ui.kpi("Retornos evaluados", ui.fmt_int(by["n_scored"].sum()), "DOGE: 9 (pocos datos)"),
        unsafe_allow_html=True,
    )
    ui.banner(
        "Resultado negativo legítimo: en esta ventana tranquila no hubo movimientos abruptos. "
        "El detector evaluó cada retorno con al menos 20 previos; no se inventan alertas.",
        "hist",
    )
    _caption("results/q3_zscore_series.csv · results/q3_abrupt_by_product.csv")


def _q4() -> None:
    q4 = runtime.csv("q4_spread_vs_vol.csv")
    st.markdown(
        "**Spread relativo bid-ask** (bps sobre el precio medio): costo implícito de operar. "
        "Mediana y percentil 95 por activo, contra su volatilidad."
    )
    left, right = st.columns(2)
    with left:
        fig = go.Figure()
        fig.add_trace(go.Bar(
            x=q4["product_id"].str.split("-").str[0], y=q4["median_bps"], name="mediana",
            marker=dict(color=[ui.ASSET_COLORS[p] for p in q4["product_id"]]),
            customdata=q4[["n_quotes"]].to_numpy(),
            hovertemplate="%{x} mediana %{y:.4f} bps · n=%{customdata[0]:,}<extra></extra>",
        ))  # fmt: skip
        fig.add_trace(go.Scatter(
            x=q4["product_id"].str.split("-").str[0], y=q4["p95_bps"], name="p95", mode="markers",
            marker=dict(symbol="line-ew-open", size=26, color=ui.INK_2, line=dict(width=2)),
            hovertemplate="%{x} p95 %{y:.3f} bps<extra></extra>",
        ))  # fmt: skip
        ui.style_fig(fig, height=330, legend=True)
        fig.update_layout(hovermode="closest")
        fig.update_yaxes(title=dict(text="bps", font=dict(size=11)))
        ui.chart(fig)
    with right:
        fig = go.Figure()
        for row in q4.itertuples():
            fig.add_trace(go.Scatter(
                x=[row.std_10s * 1e4], y=[row.median_bps], mode="markers+text",
                marker=dict(size=12, color=ui.ASSET_COLORS[row.product_id], line=dict(color=ui.SURFACE, width=2)),
                text=[row.product_id.split("-")[0]], textposition="top center",
                textfont=dict(color=ui.INK_2, size=11), name=row.product_id,
                hovertemplate=f"{row.product_id}<br>σ %{{x:.2f}} bps · spread mediano %{{y:.3f}} bps<extra></extra>",
            ))  # fmt: skip
        ui.style_fig(fig, height=330)
        fig.update_layout(hovermode="closest")
        fig.update_xaxes(title=dict(text="σ de retornos de 10 s (bps)", font=dict(size=11)))
        fig.update_yaxes(title=dict(text="spread mediano (bps)", font=dict(size=11)))
        ui.chart(fig)
    btc = q4.set_index("product_id").loc["BTC-USD"]
    btc_close = runtime.bars().query("product_id == 'BTC-USD'")["close"].dropna().iloc[-1]
    usd = btc["median_bps"] * 1e-4 * float(btc_close)
    ui.banner(
        f"BTC tiene el spread más ajustado: mediana {btc['median_bps']:.4f} bps, unos "
        f"{usd:.2f} USD sobre un precio de ~{float(btc_close):,.0f} USD. "
        "La relación spread–volatilidad entre activos es descriptiva: n = 5.",
        "gold",
    )
    _caption("results/q4_spread_vs_vol.csv")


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
    ma = runtime.series("q5_ma_series.csv")
    cross = runtime.csv("q5_crossovers.csv").set_index("product_id")
    meta = data.load_json(data.RESULTS / "analytics_meta.json")["q5"]
    st.markdown(
        f"**Regímenes por medias móviles.** SMA{meta['fast']} vs SMA{meta['slow']} sobre cierres de 10 s: "
        "rápida sobre lenta = régimen alcista; cada cruce es un cambio de régimen."
    )
    product = st.segmented_control(
        "Activo", list(data.PRODUCTS), default="BTC-USD", key="q5_asset",
        format_func=lambda p: p.split("-")[0],
    ) or "BTC-USD"  # fmt: skip
    sub = ma[ma["product_id"] == product]
    color = ui.ASSET_COLORS[product]
    fig = go.Figure()
    regime = sub.dropna(subset=["regime_sma"])
    # Bandas de régimen: cada tramo va del inicio de su primera barra al inicio del siguiente
    # tramo (o al fin de la última barra), así un régimen de una sola barra también se ve.
    for x0, x1, sign in regime_runs(regime, meta_bar_s=10):
        fig.add_vrect(
            x0=x0, x1=x1, line_width=0, layer="below",
            fillcolor="rgba(12,163,12,0.08)" if sign > 0 else "rgba(208,59,59,0.08)",
        )  # fmt: skip
    fig.add_trace(go.Scatter(x=sub["bar_start"], y=sub["close"], name="cierre", line=dict(color=color, width=1.6),
                             hovertemplate="cierre %{y:$,.5~f}<extra></extra>"))  # fmt: skip
    fig.add_trace(go.Scatter(x=sub["bar_start"], y=sub["sma_fast"], name=f"SMA{meta['fast']}",
                             line=dict(color=ui.INK, width=1.5), hovertemplate=f"SMA{meta['fast']} %{{y:$,.5~f}}<extra></extra>"))  # fmt: skip
    fig.add_trace(go.Scatter(x=sub["bar_start"], y=sub["sma_slow"], name=f"SMA{meta['slow']}",
                             line=dict(color=ui.GOLD, width=1.5, dash="dot"), hovertemplate=f"SMA{meta['slow']} %{{y:$,.5~f}}<extra></extra>"))  # fmt: skip
    ui.style_fig(fig, height=380, legend=True)
    fig.update_xaxes(tickformat="%H:%M", hoverformat="%H:%M:%S UTC")
    fig.update_yaxes(tickprefix="$")
    ui.chart(fig)
    c = cross.loc[product]
    k1, k2, k3, k4 = st.columns(4)
    k1.markdown(
        ui.kpi(
            "Cruces SMA",
            str(int(c["sma_crossovers"])),
            f"{int(c['sma_up'])} al alza · {int(c['sma_down'])} a la baja",
        ),
        unsafe_allow_html=True,
    )
    k2.markdown(
        ui.kpi("Barras alcistas", str(int(c["bull_bars"])), "fondo verde"), unsafe_allow_html=True
    )
    k3.markdown(
        ui.kpi("Barras bajistas", str(int(c["bear_bars"])), "fondo rojo"), unsafe_allow_html=True
    )
    k4.markdown(
        ui.kpi(
            "Cruces EMA",
            str(int(c["ema_crossovers"])),
            f"{int(c['n_regime_bars'])} barras con régimen",
        ),
        unsafe_allow_html=True,
    )
    ui.html_block(
        '<div class="cc-sub2" style="margin-top:8px">Cruces SMA por activo: '
        + " · ".join(
            f"{p.split('-')[0]} {int(cross.loc[p, 'sma_crossovers'])}" for p in data.PRODUCTS
        )
        + "</div>"
    )
    _caption("results/q5_ma_series.csv · results/q5_crossovers.csv")


def render() -> None:
    st.markdown("## Analítica Spark")
    ui.banner(
        f"<b>HISTÓRICO.</b> Resultados de Spark 3.5.8 sobre la captura del 2026-11-23, leídos tal cual "
        f"de <code>results/</code>. {LIMIT}",
        "hist",
    )
    tabs = st.tabs(
        [
            "Capas",
            "Q1 · Volatilidad",
            "Q2 · Correlación",
            "Q3 · Abruptos",
            "Q4 · Spread",
            "Q5 · Regímenes",
        ]
    )
    for tab, (title, fn) in zip(
        tabs,
        [("Capas", _layers), ("Q1", _q1), ("Q2", _q2), ("Q3", _q3), ("Q4", _q4), ("Q5", _q5)],
        strict=True,
    ):
        with tab, ui.guard(title):
            fn()


if __name__ == "__main__":  # Streamlit ejecuta cada página como script
    render()
