# ruff: noqa: E501, RUF001  (plantillas de títulos y Markdown en español)
"""Dibuja las gráficas de Q1-Q5 a partir de los CSV que escribe ``spark_jobs/analytics.py``.

Se ejecuta en el host porque la imagen Spark no incluye matplotlib:

    uv run --with matplotlib --with pandas python scripts/plot_results.py \
        --results results --img docs/img

Estilo pensado para diapositivas: fondo oscuro y figuras del tamaño exacto de su hueco en la
presentación (5.9 x 3.2 in, 200 dpi), para que el texto mida en la diapositiva lo mismo que aquí
(11-12 pt) en lugar de encogerse al insertarla. Sin título dentro de la imagen: el encabezado
(Q1-Q5) y la ventana van en la diapositiva y en el README.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import pandas as pd
from matplotlib import font_manager
from matplotlib.colors import LinearSegmentedColormap
from matplotlib.patches import Patch
from matplotlib.ticker import FuncFormatter

BG = "#0B1220"
PANEL = "#111A2E"
FG = "#E5E7EB"
MUTED = "#94A3B8"
GRID = "#24314D"
GOLD = "#D4A72C"
BLUE = "#3B82F6"
GREEN = "#34C785"
RED = "#E5484D"
COLORS = {
    "BTC-USD": GOLD,
    "ETH-USD": BLUE,
    "XRP-USD": "#2DD4BF",
    "SOL-USD": "#A78BFA",
    "DOGE-USD": "#F87171",
}
PRODUCTS = list(COLORS)
SIZE = (5.9, 3.2)  # mismo ancho y alto que el hueco de la gráfica en build_deck.py
DPI = 200
# Escala secuencial en azules: el amarillo de cividis competía con el oro de la presentación.
CMAP = LinearSegmentedColormap.from_list("cb_blues", ["#16233F", "#1E4FA8", "#60A5FA", "#DBEAFE"])

# La caché de fuentes de matplotlib puede no ver Liberation Sans aunque esté instalada: se registra
# a mano si existe, para que el texto de las gráficas use la métrica de Arial como la presentación.
for _ttf in sorted(Path("/usr/share/fonts/truetype/liberation").glob("LiberationSans-*.ttf")):
    font_manager.fontManager.addfont(str(_ttf))
# Solo familias presentes: con una lista, matplotlib avisa por cada familia faltante en cada texto.
_HAVE = {f.name for f in font_manager.fontManager.ttflist}
FAMILIES = [f for f in ("Liberation Sans", "Arial") if f in _HAVE] + ["DejaVu Sans"]

plt.rcParams.update(
    {
        "figure.facecolor": BG,
        "axes.facecolor": PANEL,
        "axes.edgecolor": GRID,
        "axes.labelcolor": FG,
        "text.color": FG,
        "xtick.color": MUTED,
        "ytick.color": MUTED,
        "grid.color": GRID,
        # Liberation Sans (métrica de Arial) en Linux; Arial en Windows; DejaVu como último recurso.
        "font.family": FAMILIES,
        "font.size": 12,
        "axes.labelsize": 11,
        "xtick.labelsize": 11,
        "ytick.labelsize": 11,
        "legend.fontsize": 10,
        "legend.facecolor": PANEL,
        "legend.edgecolor": GRID,
        "savefig.facecolor": BG,
        "axes.axisbelow": True,
    }
)


def _save(fig, path: Path) -> None:
    fig.tight_layout(pad=0.4)
    fig.savefig(path, dpi=DPI)
    plt.close(fig)
    print(f"escrito {path}")


def q1(res: Path, img: Path, meta: dict) -> None:
    d = pd.read_csv(res / "q1_volatility.csv").sort_values("std_10s")
    fig, ax = plt.subplots(figsize=SIZE)
    pb = d["std_10s"] * 1e4
    ax.barh(d["product_id"], pb, color=[COLORS.get(p, BLUE) for p in d["product_id"]], height=0.62)
    for y, (v, n) in enumerate(zip(pb, d["n_returns"], strict=True)):
        ax.text(v, y, f"  {v:.2f} pb  (n = {n})", va="center", color=FG, fontsize=11)
    ax.set_xlim(0, pb.max() * 1.55)
    ax.set_xlabel("Desv. estándar del retorno log de 10 s (pb)")
    ax.grid(axis="x", alpha=0.5)
    ax.tick_params(axis="y", length=0)
    _save(fig, img / "q1_volatility.png")


def q2(res: Path, img: Path, meta: dict) -> None:
    d = pd.read_csv(res / "q2_correlation.csv", index_col=0).loc[PRODUCTS, PRODUCTS]
    shown = d.copy()
    for p in PRODUCTS:  # la diagonal (1.00) no informa y era la celda más llamativa
        shown.loc[p, p] = float("nan")
    fig, ax = plt.subplots(figsize=SIZE)
    im = ax.imshow(shown.values, cmap=CMAP, vmin=0.4, vmax=0.9, aspect="auto")
    labels = [p.replace("-USD", "") for p in PRODUCTS]
    ax.set_xticks(range(len(PRODUCTS)), labels)
    ax.set_yticks(range(len(PRODUCTS)), labels)
    ax.tick_params(length=0)
    for i in range(len(PRODUCTS)):
        for j in range(len(PRODUCTS)):
            v = shown.values[i, j]
            if pd.isna(v):
                ax.text(j, i, "—", ha="center", va="center", color=MUTED, fontsize=12)
                continue
            col = BG if v > 0.72 else FG
            ax.text(j, i, f"{v:.2f}", ha="center", va="center", color=col, fontsize=12)
    cb = fig.colorbar(im, ax=ax, fraction=0.05, pad=0.03)
    cb.ax.tick_params(color=MUTED, labelsize=11)
    cb.outline.set_edgecolor(GRID)
    _save(fig, img / "q2_correlation.png")


def q3(res: Path, img: Path, meta: dict) -> None:
    s = pd.read_csv(res / "q3_zscore_series.csv", parse_dates=["bar_start"])
    top = pd.read_csv(res / "q3_abrupt_moves.csv", parse_dates=["bar_start"])
    w = meta["gold_window"]
    grid = pd.date_range(w["min"], w["max"], freq=f"{meta['bar_seconds']}s")
    fig, ax = plt.subplots(figsize=SIZE)
    for p in PRODUCTS:
        # Reindexar a la rejilla completa: una barra sin retorno queda como hueco en la línea,
        # en vez de un segmento recto que sugiere valores que no existen.
        g = s[s["product_id"] == p].set_index("bar_start")["z"].reindex(grid)
        # marker: un punto con vecinos nulos no tiene segmento y, sin marcador, no se vería.
        ax.plot(
            g.index,
            g.values,
            color=COLORS[p],
            lw=1.2,
            alpha=0.9,
            marker="o",
            ms=1.8,
            label=p.replace("-USD", ""),
        )
    thr = meta["q3"]["threshold"]
    for t in (thr, -thr):
        ax.axhline(t, color=MUTED, ls="--", lw=1)
    ax.text(grid[0], thr + 0.15, f"|z| = {thr:g}", color=MUTED, fontsize=10, va="bottom")
    if len(top):
        n_over = int(top["exceeds_threshold"].astype(str).str.lower().eq("true").sum())
        ax.scatter(
            top["bar_start"],
            top["z"],
            s=40,
            facecolors="none",
            edgecolors=FG,
            lw=1.2,
            zorder=5,
            label=f"10 mayores |z| ({n_over} > {thr:g})",
        )
    ax.set_ylabel("z vs. 30 retornos previos")
    lim = max(4.0, float(s["z"].abs().max()) * 1.1)
    ax.set_ylim(-lim, lim * 1.75)  # espacio arriba para la leyenda (dos filas)
    ax.legend(ncol=3, loc="upper center", fontsize=10, handlelength=1.2, columnspacing=0.9)
    ax.xaxis.set_major_formatter(plt.matplotlib.dates.DateFormatter("%H:%M"))
    ax.grid(alpha=0.5)
    _save(fig, img / "q3_abrupt_moves.png")


def q4(res: Path, img: Path, meta: dict) -> None:
    d = pd.read_csv(res / "q4_spread_vs_vol.csv").sort_values("std_10s").reset_index(drop=True)
    fig, ax = plt.subplots(figsize=SIZE)
    for _, r in d.iterrows():
        c = COLORS.get(r["product_id"], BLUE)
        x, y = r["mean_bps"], r["std_10s"] * 1e4
        ax.plot(x, y, "o", color=c, ms=10)
        ax.annotate(
            f"{r['product_id'].replace('-USD', '')}  {x:.2f}",
            (x, y),
            xytext=(9, -4),
            textcoords="offset points",
            color=FG,
            fontsize=11,
        )
    ax.set_xlabel("Spread relativo medio (pb)")
    ax.set_ylabel("Volatilidad de 10 s (pb)")
    ax.set_xlim(-0.2, d["mean_bps"].max() * 1.35)
    ax.margins(y=0.15)
    ax.grid(alpha=0.5)
    _save(fig, img / "q4_spread_vs_vol.png")


def q5(res: Path, img: Path, meta: dict, product: str = "BTC-USD") -> None:
    s = pd.read_csv(res / "q5_ma_series.csv", parse_dates=["bar_start"])
    g = s[s["product_id"] == product].copy()
    fast, slow = meta["q5"]["fast"], meta["q5"]["slow"]
    fig, ax = plt.subplots(figsize=SIZE)
    reg = g["regime_sma"]
    lo, hi = g["close"].min(), g["close"].max()
    # Una franja por barra de 10 s: fill_between(step="post") dejaba sin sombrear la última barra
    # de cada régimen y los regímenes de una sola barra.
    step = pd.Timedelta(seconds=meta["bar_seconds"])
    for t, r in zip(g["bar_start"], reg, strict=True):
        if r in (1, -1):
            ax.axvspan(t, t + step, color=GREEN if r == 1 else RED, alpha=0.12, lw=0)
    ax.plot(g["bar_start"], g["close"], color=MUTED, lw=1.0, alpha=0.8)
    ax.plot(g["bar_start"], g["sma_fast"], color=GOLD, lw=2.0)
    ax.plot(g["bar_start"], g["sma_slow"], color=BLUE, lw=2.0)
    cross = g[(reg != reg.shift()) & reg.notna() & reg.shift().notna()]
    ax.scatter(cross["bar_start"], cross["sma_fast"], s=45, color=FG, edgecolors=BG, zorder=5)
    handles = [
        plt.Line2D([], [], color=GOLD, lw=2, label=f"SMA {fast}"),
        plt.Line2D([], [], color=BLUE, lw=2, label=f"SMA {slow}"),
        plt.Line2D([], [], color=MUTED, lw=1, label="cierre"),
        Patch(color=GREEN, alpha=0.35, label="alcista"),
        Patch(color=RED, alpha=0.35, label="bajista"),
    ]
    ax.legend(
        handles=handles,
        ncol=3,
        loc="upper center",
        fontsize=11,
        handlelength=1.1,
        columnspacing=0.8,
    )
    ax.set_ylim(
        lo - (hi - lo) * 0.05, hi + (hi - lo) * 0.6
    )  # espacio arriba para la leyenda (dos filas)
    ax.set_ylabel(f"{product} (USD)")
    ax.yaxis.set_major_formatter(FuncFormatter(lambda v, _: f"{v:,.0f}"))
    ax.xaxis.set_major_formatter(plt.matplotlib.dates.DateFormatter("%H:%M"))
    ax.grid(alpha=0.5)
    _save(fig, img / "q5_sma_crossover.png")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--results", default="results")
    ap.add_argument("--img", default="docs/img")
    a = ap.parse_args()
    res, img = Path(a.results), Path(a.img)
    if "lake_dev" in str(res) and "lake_dev" not in str(img):
        raise SystemExit("Resultados de desarrollo: sus gráficas van bajo data/lake_dev/")
    img.mkdir(parents=True, exist_ok=True)
    meta = json.loads((res / "analytics_meta.json").read_text())
    for f in (q1, q2, q3, q4, q5):
        f(res, img, meta)
    write_summary(res, meta)
    return 0


def _md(df: pd.DataFrame, floatfmt: str = "{:.4g}") -> str:
    cols = list(df.columns)
    out = ["| " + " | ".join(cols) + " |", "|" + "---|" * len(cols)]
    for _, r in df.iterrows():
        out.append(
            "| "
            + " | ".join(floatfmt.format(v) if isinstance(v, float) else str(v) for v in r)
            + " |"
        )
    return "\n".join(out)


def write_summary(res: Path, meta: dict) -> None:
    """Resumen en español con las cifras tal como salieron de los CSV (sin redondeo editorial)."""
    etl = json.loads((res / "etl_summary.json").read_text())
    c = etl["counts"]
    q1d = pd.read_csv(res / "q1_volatility.csv")
    q1d["std_10s_bps"] = q1d["std_10s"] * 1e4
    q2d = pd.read_csv(res / "q2_correlation.csv")
    q3t = pd.read_csv(res / "q3_abrupt_moves.csv")
    q3p = pd.read_csv(res / "q3_abrupt_by_product.csv")
    q4d = pd.read_csv(res / "q4_spread_vs_vol.csv")
    q4d["std_10s_bps"] = q4d["std_10s"] * 1e4
    q5c = pd.read_csv(res / "q5_crossovers.csv")
    corr = q4d[["mean_bps", "std_10s_bps"]].corr().iloc[0, 1] if len(q4d) > 2 else float("nan")
    win = etl["event_time_window_utc"]
    text = f"""# Resumen analítico (Q1–Q5)

Generado por `scripts/plot_results.py` a partir de `results/*.csv` (salida de `spark_jobs/analytics.py`).
Fuente del ETL: **{etl["source_mode"]}** (ingest_run_id `{etl.get("ingest_run_id")}`) · Spark {etl["spark_version"]} · conector Cassandra {etl["scc_version"]}.
Ventana de eventos: {win["min"]} → {win["max"]} UTC. Barras de {meta["bar_seconds"]} s.

## Datos

| capa | filas |
|---|---|
| bronze (toda la fuente, todas las corridas) | {c.get("bronze_all_runs", c["bronze"])} |
| bronze (corrida analizada) | {c["bronze"]} |
| silver | {c["silver"]} |
| quarantine | {c["quarantine"]} |
| duplicados eliminados `(product_id, trade_id)` | {c["duplicates_removed"]} |
| barras gold (rejilla completa) | {c["gold_bars"]} (vacías: {c["gold_empty_bars"]}) |

Ticks por producto en silver: {", ".join(f"{k} {v}" for k, v in c["silver_by_product"].items())}.
Banderas de calidad: {", ".join(f"{k} = {v}" for k, v in c["quality_flags"].items())}.

## Q1 · Volatilidad realizada (retornos log de 10 s)

{_md(q1d[["product_id", "n_returns", "std_10s_bps", "realized_vol_window", "annualized_illustrative"]])}

`annualized_illustrative` = std × √(segundos por año / 10) = std × {meta["annualize_factor"]:.1f}. Es **solo
ilustrativa**: extrapola minutos a un año suponiendo retornos independientes e idénticamente distribuidos.

## Q2 · Correlación de retornos alineados

Correlación **por pares**: cada celda usa las barras donde ambos activos tienen retorno
(inner join por par, sin forward fill). Barras con retorno en los cinco activos a la vez:
{meta["q2_aligned_observations_all5"]} (por eso no se usa un join de los cinco). n por par:

{_md(pd.read_csv(res / "q2_pair_n.csv"))}

Correlaciones:

{_md(q2d, "{:.3f}")}

## Q3 · Movimientos abruptos (|z| > {meta["q3"]["threshold"]}, ventana de {meta["q3"]["window_rows"]} retornos previos, mínimo {meta["q3"]["min_obs"]})

Retornos con |z| > umbral: **{int(q3t["exceeds_threshold"].astype(str).str.lower().eq("true").sum())}**. Los 10 mayores |z| (para contexto):

{_md(q3t[["rank", "product_id", "bar_start", "log_return", "z", "exceeds_threshold"]])}

Por producto:

{_md(q3p)}

## Q4 · Spread relativo bid-ask vs. volatilidad

{_md(q4d[["product_id", "n_quotes", "mean_bps", "median_bps", "p95_bps", "std_10s_bps"]])}

Correlación (entre los 5 activos) de spread medio y volatilidad de 10 s: {corr:.3f} (n = 5: descriptiva, no inferencial).

## Q5 · Cruces de medias móviles (SMA {meta["q5"]["fast"]} vs {meta["q5"]["slow"]} barras; EMA con los mismos periodos)

{_md(q5c)}

## Advertencias

- **Ventana corta:** son minutos de mercado; ninguna cifra describe el comportamiento habitual de estos activos.
- **Precios muestreados:** `high_sampled`/`low_sampled` y los cierres salen de mensajes del canal `ticker`,
  no del libro completo ni de todas las operaciones; `coverage` en gold mide qué fracción de los `trade_id`
  se observó en cada barra.
- **Efecto Epps:** a frecuencias de 10 s las correlaciones entre activos tienden a subestimarse porque las
  operaciones no son sincrónicas y los activos menos líquidos (p. ej. DOGE-USD) tienen barras sin operaciones.
- **Sin relleno:** las barras sin ticks quedan nulas; un retorno solo existe si la barra y la anterior tienen cierre.
- **Muestra desigual:** el activo con menos retornos es {q1d.sort_values("n_returns").iloc[0]["product_id"]}
  (n = {int(q1d["n_returns"].min())} frente a {int(q1d["n_returns"].max())} del más líquido); sus cifras de Q1, Q2 y Q5
  descansan en pocas observaciones y deben leerse como indicativas.
- **Spread en ticks:** un spread mediano cercano a 0 bps (BTC-USD) no significa spread nulo: en esta
  captura cerca de la mitad de las cotizaciones de BTC-USD (5 415 de 10 915) tenían ask - bid = 0.01 USD,
  un tick de precio; la media la elevan episodios de spread de ~1-2 USD.
- `volume_24h` es una métrica móvil del proveedor y no se suma entre ticks en ningún cálculo.
"""
    (res / "analytics_summary.md").write_text(text, encoding="utf-8")
    print(f"escrito {res / 'analytics_summary.md'}")


if __name__ == "__main__":
    raise SystemExit(main())
