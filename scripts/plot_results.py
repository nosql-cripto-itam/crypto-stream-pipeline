# ruff: noqa: E501, RUF001  (plantillas de títulos y Markdown en español)
"""Dibuja las gráficas de Q1-Q5 a partir de los CSV que escribe ``spark_jobs/analytics.py``.

Se ejecuta en el host porque la imagen Spark no incluye matplotlib:

    uv run --with matplotlib --with pandas python scripts/plot_results.py \
        --results results --img docs/img

Estilo pensado para diapositivas: fondo oscuro, 16:9 (12 x 6.75 in, 150 dpi).
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import pandas as pd

BG = "#0B1220"
PANEL = "#111A2E"
FG = "#E5E7EB"
MUTED = "#94A3B8"
GRID = "#24314D"
GOLD = "#D4A72C"
BLUE = "#3B82F6"
COLORS = {
    "BTC-USD": GOLD,
    "ETH-USD": BLUE,
    "XRP-USD": "#2DD4BF",
    "SOL-USD": "#A78BFA",
    "DOGE-USD": "#F87171",
}
PRODUCTS = list(COLORS)
SIZE = (12, 6.75)

plt.rcParams.update(
    {
        "figure.facecolor": BG,
        "axes.facecolor": PANEL,
        "axes.edgecolor": GRID,
        "axes.labelcolor": FG,
        "axes.titlecolor": FG,
        "text.color": FG,
        "xtick.color": MUTED,
        "ytick.color": MUTED,
        "grid.color": GRID,
        "font.size": 13,
        "axes.titlesize": 17,
        "axes.labelsize": 14,
        "legend.facecolor": PANEL,
        "legend.edgecolor": GRID,
        "savefig.facecolor": BG,
        "axes.axisbelow": True,
    }
)


def _window(meta: dict) -> str:
    w = meta["gold_window"]
    return f"{w['min'][:16].replace('T', ' ')}–{w['max'][11:16]} UTC"


def _save(fig, path: Path) -> None:
    fig.tight_layout()
    fig.savefig(path, dpi=150)
    plt.close(fig)
    print(f"escrito {path}")


def q1(res: Path, img: Path, meta: dict) -> None:
    d = pd.read_csv(res / "q1_volatility.csv").sort_values("std_10s")
    fig, ax = plt.subplots(figsize=SIZE)
    bps = d["std_10s"] * 1e4
    ax.barh(d["product_id"], bps, color=[COLORS.get(p, BLUE) for p in d["product_id"]])
    for y, (v, ann, n) in enumerate(
        zip(bps, d["annualized_illustrative"], d["n_returns"], strict=True)
    ):
        ax.text(
            v,
            y,
            f"  {v:.2f} bps  (anualizada ilustrativa {ann:.0%}, n={n})",
            va="center",
            color=FG,
            fontsize=12,
        )
    ax.set_xlim(0, bps.max() * 1.9)
    ax.set_xlabel("Desviación estándar del retorno log de 10 s (bps)")
    ax.set_title(
        f"Q1 · Volatilidad realizada por activo\n{_window(meta)} · n={int(d['n_returns'].sum())} retornos"
    )
    ax.grid(axis="x", alpha=0.5)
    _save(fig, img / "q1_volatility.png")


def q2(res: Path, img: Path, meta: dict) -> None:
    d = pd.read_csv(res / "q2_correlation.csv", index_col=0).loc[PRODUCTS, PRODUCTS]
    n = pd.read_csv(res / "q2_pair_n.csv", index_col=0).loc[PRODUCTS, PRODUCTS]
    fig, ax = plt.subplots(figsize=SIZE)
    im = ax.imshow(d.values, cmap="cividis", vmin=0, vmax=1, aspect="auto")
    ax.set_xticks(range(len(PRODUCTS)), PRODUCTS)
    ax.set_yticks(range(len(PRODUCTS)), PRODUCTS)
    for i in range(len(PRODUCTS)):
        for j in range(len(PRODUCTS)):
            v = d.values[i, j]
            txt = "n/d" if pd.isna(v) else f"{v:.2f}"
            col = BG if (not pd.isna(v) and v > 0.6) else FG
            ax.text(j, i - 0.1, txt, ha="center", va="center", color=col, fontsize=15)
            if i != j:
                ax.text(
                    j,
                    i + 0.25,
                    f"n={int(n.values[i, j])}",
                    ha="center",
                    va="center",
                    color=col,
                    fontsize=10,
                )
    cb = fig.colorbar(im, ax=ax, fraction=0.04)
    cb.ax.yaxis.set_tick_params(color=MUTED)
    off_diag = [int(n.values[i, j]) for i in range(len(n)) for j in range(len(n)) if i != j]
    lo = min(off_diag)
    ax.set_title(
        "Q2 · Correlación por pares de retornos de 10 s (sin relleno)\n"
        f"{_window(meta)} · n por par en cada celda (mín. {lo})"
    )
    _save(fig, img / "q2_correlation.png")


def q3(res: Path, img: Path, meta: dict) -> None:
    s = pd.read_csv(res / "q3_zscore_series.csv", parse_dates=["bar_start"]).dropna(subset=["z"])
    top = pd.read_csv(res / "q3_abrupt_moves.csv", parse_dates=["bar_start"])
    n_abrupt = int(top["exceeds_threshold"].astype(str).str.lower().eq("true").sum())
    fig, ax = plt.subplots(figsize=SIZE)
    for p in PRODUCTS:
        g = s[s["product_id"] == p]
        ax.plot(g["bar_start"], g["z"], color=COLORS[p], lw=1.4, alpha=0.85, label=p)
    for t in (3, -3):
        ax.axhline(t, color=MUTED, ls="--", lw=1)
    if len(top):
        ax.scatter(
            top["bar_start"],
            top["z"],
            s=110,
            facecolors="none",
            edgecolors=FG,
            lw=2,
            zorder=5,
            label="top 10 |z|",
        )
    ax.set_ylabel("z-score vs. 30 retornos previos")
    lim = max(4.0, float(s["z"].abs().max()) * 1.1)
    ax.set_ylim(-lim, lim * 1.35)  # espacio arriba para la leyenda
    ax.legend(ncol=6, loc="upper center", fontsize=11)
    ax.grid(alpha=0.5)
    ax.set_title(
        f"Q3 · Movimientos abruptos: {n_abrupt} con |z| > 3 (círculos: top 10 |z|)\n{_window(meta)} · n={len(s)} barras puntuadas"
    )
    _save(fig, img / "q3_abrupt_moves.png")


def q4(res: Path, img: Path, meta: dict) -> None:
    d = pd.read_csv(res / "q4_spread_vs_vol.csv")
    fig, ax = plt.subplots(figsize=SIZE)
    d = d.sort_values("std_10s").reset_index(drop=True)
    for i, r in d.iterrows():
        c = COLORS.get(r["product_id"], BLUE)
        x, y = r["median_bps"], r["std_10s"] * 1e4
        ax.errorbar(
            x, y, xerr=[[0], [r["p95_bps"] - x]], fmt="o", color=c, ms=13, capsize=5, lw=1.5
        )
        ax.annotate(
            f"{r['product_id']}\nmedia {r['mean_bps']:.2f} · p95 {r['p95_bps']:.2f}",
            (x, y),
            # Etiquetas alternadas arriba/abajo para que activos con volatilidad
            # parecida no se encimen.
            xytext=(12, 10 if i % 2 == 1 else -34),
            textcoords="offset points",
            color=FG,
            fontsize=11,
        )
    ax.set_xlabel("Spread relativo bid-ask, mediana (bps); barra hasta p95")
    ax.set_ylabel("Volatilidad de 10 s (bps)")
    ax.margins(x=0.08, y=0.18)
    ax.grid(alpha=0.5)
    ax.set_title(
        f"Q4 · Spread relativo vs. volatilidad\n{_window(meta)} · n={int(d['n_quotes'].sum())} cotizaciones"
    )
    _save(fig, img / "q4_spread_vs_vol.png")


def q5(res: Path, img: Path, meta: dict, product: str = "BTC-USD") -> None:
    s = pd.read_csv(res / "q5_ma_series.csv", parse_dates=["bar_start"])
    c = pd.read_csv(res / "q5_crossovers.csv").set_index("product_id")
    g = s[s["product_id"] == product].copy()
    fig, ax = plt.subplots(figsize=SIZE)
    ax.plot(g["bar_start"], g["close"], color=FG, lw=1.2, alpha=0.7, label="cierre (barra 10 s)")
    ax.plot(g["bar_start"], g["sma_fast"], color=GOLD, lw=2.2, label=f"SMA {meta['q5']['fast']}")
    ax.plot(g["bar_start"], g["sma_slow"], color=BLUE, lw=2.2, label=f"SMA {meta['q5']['slow']}")
    reg = g["regime_sma"]
    cross = g[(reg != reg.shift()) & reg.notna() & reg.shift().notna()]
    ax.scatter(
        cross["bar_start"],
        cross["sma_fast"],
        s=140,
        color=GOLD,
        edgecolors=FG,
        zorder=5,
        label="cruce",
    )
    lo, hi = g["close"].min(), g["close"].max()
    ax.fill_between(g["bar_start"], lo, hi, where=reg == 1, color=GOLD, alpha=0.08, step="post")
    ax.fill_between(g["bar_start"], lo, hi, where=reg == -1, color=BLUE, alpha=0.08, step="post")
    ax.set_ylabel(f"{product} (USD)")
    ax.legend(loc="best", fontsize=11)
    ax.grid(alpha=0.5)
    n_x = int(c.loc[product, "sma_crossovers"])
    ax.set_title(
        f"Q5 · {product}: cruces SMA {meta['q5']['fast']}/{meta['q5']['slow']} ({n_x})\n{_window(meta)} · n={len(g)} barras"
    )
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
