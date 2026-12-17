"""Vista 03 · Spark: una pregunta analítica a la vez, con los CSV de Spark de la corrida elegida.

Siete preguntas en una navegación numerada (Correlación abre por omisión): cada una tiene su
pregunta, UNA gráfica protagonista, UNA frase de conclusión (de `claims.py`), a lo más cuatro
cifras clave y la metodología dentro de un expansor. Todo se lee de los resultados de Spark del
bundle seleccionado (`runtime.bundle()`: Q1–Q5 en `results/`, x1–x6 en `extra`); aquí solo se
ordena, filtra, pivotea para dibujar y formatea, nunca se recalcula una métrica.

Lo principal de cada pregunta cabe en 1920 × 1080; debajo del borde (`.cc-fold`) quedan las tablas
de Q1–Q5 tal cual, en pestañas.
"""

from __future__ import annotations

from collections.abc import Callable

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from dashboard import claims, data, runtime, shell, visuals
from dashboard import components as ui

# Escala divergente centrada en 0 para el mapa de correlación: gris oscuro en 0 («nada»), acero
# apagado hacia −1 y ocre apagado hacia +1. Sin rojo ni verde (falla y EN VIVO) y lejos de los
# colores de los activos; las dos puntas mantienen la tinta clara de las celdas ≥ 4.5:1.
_NEG, _MID, _POS = "#4B6283", "#1C1F25", "#86683E"
_DIVERGING = [[0.0, _NEG], [0.5, _MID], [1.0, _POS]]
# La diagonal (ρ = 1 por definición) no compite con los pares: superficie plana y guion tenue.
_DIAG = "#14161B"
# Régimen alcista con un velo de tinta y bajista sin velo: verde y rojo ya tienen otro significado
# (EN VIVO y falla), así que el régimen se distingue por presencia/ausencia, no por tono. Antes
# de la primera barra con régimen tampoco hay velo: una línea vertical marca dónde empieza.
_BULL_FILL = "rgba(243,240,232,0.10)"

CHART_H = 470  # alto de la gráfica protagonista: la pregunta completa cabe en 1080 px

NAV_KEY = "an_q"
NAV = {
    "corr": "1 · Correlación",
    "vol": "2 · Volatilidad",
    "perf": "3 · Rendimiento",
    "liq": "4 · Liquidez",
    "abrupt": "5 · Movimientos abruptos",
    "trend": "6 · Tendencias",
    "layers": "7 · Capas",
}


def _short(product: str) -> str:
    return product.split("-")[0]


def _run():
    """La corrida elegida en la sesión: todo lo de esta página sale de sus resultados."""
    return runtime.bundle()


def _src(text: str) -> str:
    """Cita con el directorio de resultados de la corrida en lugar de `results/`."""
    res = data.rel(data.resolve(_run()).results)
    return text if res == "results" else text.replace("results/", f"{res}/")


def _extra_src(name: str) -> str:
    extra = data.resolve(_run()).extra
    return data.rel(extra / name) if extra is not None else name


def _sources(*paths: str) -> str:
    """Pie de procedencia con una o varias rutas (ya resueltas a la corrida)."""
    first, *rest = paths
    tail = "".join(f" · <code>{ui.esc(p)}</code>" for p in rest)
    return f'<div class="cc-src">{ui.source_note(first)}{tail}</div>'


def _meta() -> dict:
    return runtime.result_json("analytics_meta.json", _run())


def _q1_or_none() -> pd.DataFrame | None:
    # El total de retornos (Q1) solo acota el texto de Q3; sin Q1, se dice solo lo evaluado.
    try:
        return runtime.csv("q1_volatility.csv", _run())
    except data.SourceMissing:
        return None


def _extra(name: str) -> tuple[pd.DataFrame | None, str]:
    """(frame, motivo): la corrida sin ese extra devuelve (None, motivo) y la vista lo dice en
    tono neutro. Un archivo presente pero roto sí lanza (`InvalidSource`) y lo atrapa el guard."""
    try:
        return runtime.extra_csv(name, _run()), ""
    except data.ExtraMissing as exc:
        return None, str(exc)


def _optional_extra(name: str) -> tuple[pd.DataFrame | None, str]:
    """Extra secundario de una pregunta (x3, x4 en la matriz Q2, x5, x6): (frame, aviso).

    Si falta, (None, ""): esa parte simplemente no se dibuja. Si está presente pero roto, (None,
    aviso neutro) y la pregunta sigue con los datos centrales de Spark (Q1–Q5): un archivo
    auxiliar no tumba la conclusión principal. Solo los extras protagonistas (x1, x2) dejan caer
    el panel con `_extra`."""
    try:
        return runtime.extra_csv(name, _run()), ""
    except data.ExtraMissing:
        return None, ""
    except data.InvalidSource as exc:
        return None, ui.extra_invalid(name, str(exc))
    except ValueError as exc:  # p. ej. un CSV que pandas no puede leer
        return None, ui.extra_invalid(name, data.describe_error(exc))


def _extra_meta() -> tuple[dict, str]:
    """(meta de x2/x3, aviso). Sin meta (o rota) se usan los parámetros de analytics_extra.py y la
    metodología lo dice: no se presentan como leídos del archivo."""
    try:
        return runtime.extra_meta(_run()), ""
    except data.ExtraMissing:
        return {}, ""
    except data.InvalidSource as exc:
        return {}, ui.extra_invalid("analytics_extra_meta.json", str(exc))


def _window_label(meta_x: dict, bar_s: int) -> tuple[str, int]:
    """Ventana móvil de x2/x3 en texto («5 min») y su mínimo de observaciones (de su meta)."""
    bars = int(meta_x.get("roll_bars", 30))
    return claims.span_text(bars * int(meta_x.get("bar_seconds", bar_s))), int(
        meta_x.get("roll_min_obs", claims.MIN_N)
    )


def _meta_caveat(meta_x: dict) -> str:
    return (
        ""
        if meta_x
        else " (Ventana y mínimo por omisión de analytics_extra.py: la corrida no trae un "
        "analytics_extra_meta.json legible.)"
    )


def _need(frame: pd.DataFrame, columns: tuple[str, ...], path: str) -> None:
    """Columnas que esta vista lee fuera del contrato común (`data.CSV_CONTRACT`)."""
    missing = [c for c in columns if c not in frame.columns]
    if missing:
        raise data.InvalidSource(f"{path}: faltan columnas {', '.join(missing)}")


# --- Piezas comunes ------------------------------------------------------------------------------


def _chart(fig: go.Figure) -> None:
    """Gráfica sin barra de herramientas: tapaba etiquetas al proyectar."""
    st.plotly_chart(fig, width="stretch", config={**ui.PLOTLY_CONFIG, "displayModeBar": False})


def _question(text: str, sub: str = "") -> None:
    sub_html = f'<div class="cc-aq-sub">{ui.esc(sub)}</div>' if sub else ""
    ui.html_block(
        f'<div class="cc-aq" role="heading" aria-level="2">{ui.esc(text)}</div>{sub_html}'
    )


def _columns():
    return st.columns([2.15, 1], gap="large")


def _keep(key: str, options: list, default, scope: str | None = None) -> None:
    """Fija el valor del widget `key` antes de dibujarlo y lo recuerda en una clave aparte.

    Streamlit borra el estado de un widget que no se dibuja en una ejecución (otra pregunta, otra
    página): la copia `_keep_<key>` (no es widget) lo restituye al volver. Un valor que ya no es
    opción (otra corrida) cae al de por omisión.

    Con `scope` (la clave de la corrida), el valor vale solo dentro de esa corrida: si la corrida
    cambia, el control vuelve a su valor por omisión aunque el anterior siga siendo opción. Es
    para los controles cuyo valor por omisión sale de los datos (el activo de mayor |z|): sin
    esto, al cambiar de corrida la gráfica seguiría en el activo de la anterior y no coincidiría
    con la conclusión. La primera vez (sin alcance registrado) se respeta un valor ya puesto.
    """
    state = st.session_state
    dflt = default if default in options else options[0]
    seen = state.get(f"_scope_{key}")
    if scope is not None and seen is not None and seen != scope:
        state[key] = dflt
    elif state.get(key) not in options:
        saved = state.get(f"_keep_{key}")
        state[key] = saved if saved in options and seen in (None, scope) else dflt
    if scope is not None:
        state[f"_scope_{key}"] = scope
    state[f"_keep_{key}"] = state[key]


def _control(
    label: str,
    options: list,
    key: str,
    default,
    fmt: Callable = str,
    box: str = "",
    scope: str | None = None,
):
    """Control segmentado compacto con su clave en session_state (sobrevive a los reruns)."""
    _keep(key, options, default, scope)
    with st.container(key=f"an_ctl_{box or key}"):
        return st.segmented_control(
            label, options, key=key, format_func=fmt, required=True, label_visibility="collapsed"
        )


def _method(markup: str) -> None:
    with st.expander("Metodología y fuente"):
        ui.html_block(f'<div class="cc-method">{markup}</div>')


def _end_labels(
    fig: go.Figure, ends: list[tuple[str, float, object, str]], gap: float, ceiling: float
) -> None:
    """Etiquetas directas al final de cada serie (texto, y, x, color), repartidas sin encimarse.

    Se ordenan por su valor final y se separan al menos `gap`; si la última rebasa `ceiling`,
    todas bajan juntas, así conservan el orden vertical de las líneas. Van en el margen derecho
    (x en coordenadas del papel): en coordenadas de datos, Plotly ensancha el eje de tiempo para
    que quepa el texto y las líneas dejan de llegar al borde.
    """
    if not ends:
        return
    ends = sorted(ends, key=lambda e: e[1])
    ys = [e[1] for e in ends]
    for i in range(1, len(ys)):
        ys[i] = max(ys[i], ys[i - 1] + gap)
    shift = max(0.0, ys[-1] - ceiling)
    for (label, _, _x, color), y in zip(ends, ys, strict=True):
        fig.add_annotation(
            x=1,
            xref="paper",
            y=y - shift,
            text=ui.esc(label),
            showarrow=False,
            xanchor="left",
            xshift=8,
            font=dict(color=color, size=15),
        )


def _time_axes(fig: go.Figure) -> None:
    fig.update_xaxes(tickformatstops=ui.TIME_TICKSTOPS, hoverformat="%H:%M:%S UTC")


def _lines_fig(
    frame: pd.DataFrame, column: str, *, scale: float = 1.0, hover: str, height: int = CHART_H
) -> go.Figure:
    """Una línea por activo (color del activo) con su nombre al final; los nulos quedan en hueco."""
    fig = go.Figure()
    ends = []
    for p in data.PRODUCTS:
        sub = frame[frame["product_id"] == p].sort_values("bar_start")
        if sub.empty:
            continue
        y = (sub[column] * scale).reset_index(drop=True)
        # Un valor con hueco a ambos lados no forma segmento y una línea sola no lo dibuja: lleva
        # un punto, como en Mercado (el resto de la serie, sin marcadores).
        alone = y.notna() & y.shift(1).isna() & y.shift(-1).isna()
        fig.add_trace(
            go.Scatter(
                x=sub["bar_start"],
                y=y,
                name=_short(p),
                mode="lines+markers",
                connectgaps=False,
                line=dict(color=ui.ASSET_COLORS[p], width=2),
                marker=dict(color=ui.ASSET_COLORS[p], size=[6 if a else 0 for a in alone]),
                hovertemplate=f"{_short(p)} {hover}<extra></extra>",
            )
        )
        last = sub[sub[column].notna()]
        if not last.empty:
            ends.append(
                (_short(p), float(last[column].iloc[-1] * scale), last["bar_start"].iloc[-1],
                 ui.ASSET_COLORS[p])
            )  # fmt: skip
    ui.style_fig(fig, height=height)
    _time_axes(fig)
    values = frame[column].dropna() * scale
    early = False
    if ends and not values.empty:
        span = float(values.max() - values.min()) or 1.0
        # Todas las etiquetas van en la pila del borde derecho, ordenadas por su último valor. Una
        # serie que acaba antes (DOGE) dice hasta cuándo llega: con su nombre a media gráfica caía
        # encima de las otras líneas.
        last_x = max(e[2] for e in ends)
        stack = []
        for label, y, x, color in ends:
            if x != last_x:
                early = True
                label = f"{label} (hasta {pd.Timestamp(x):%H:%M})"
            stack.append((label, y, last_x, color))
        _end_labels(fig, stack, gap=span * 0.055, ceiling=float(values.max()) + span * 0.05)
    # Margen derecho a la medida de la etiqueta más larga de la pila.
    fig.update_layout(hovermode="x unified", margin=dict(l=8, r=168 if early else 64, t=12, b=8))
    return fig


def _rank_table(rows: list[tuple[str, str, str]]) -> str:
    """Tabla mínima (activo con su color, cifra, detalle), ya ordenada por quien llama."""
    body = "".join(
        f"<tr><td>{ui.asset_label(p)}</td><td class='n'>{ui.esc(v)}</td>"
        f"<td class='m'>{ui.esc(d)}</td></tr>"
        for p, v, d in rows
    )
    return f'<table class="cc-rank">{body}</table>'


# --- 1 · Correlación -----------------------------------------------------------------------------


def corr_heatmap(corr: pd.DataFrame, pair_n: pd.DataFrame, *, height: int = CHART_H) -> go.Figure:
    """Mapa de calor ρ con n por celda, escala divergente centrada en 0 y diagonal atenuada.

    `corr` y `pair_n` son cuadradas con el mismo orden de filas y columnas; cada celda muestra su
    propio valor (fila, columna) tal cual, con el formato de `claims.fmt_rho`.
    """
    order = list(corr.index)
    labels = [_short(p) for p in order]
    z, text, diag_z, diag_t = [], [], [], []
    for a in order:
        z_row, t_row, dz, dt = [], [], [], []
        for b in order:
            if a == b:
                z_row.append(None)
                t_row.append("")
                dz.append(0)
                dt.append("—")
                continue
            rho, n = corr.loc[a, b], pair_n.loc[a, b]
            ok = pd.notna(rho)
            z_row.append(float(rho) if ok else None)
            n_txt = claims.fmt_n(n)
            t_row.append(
                f"<b>{claims.fmt_rho(float(rho))}</b><br><span style='font-size:14px'>n = {n_txt}</span>"
                if ok
                else f"sin ρ<br><span style='font-size:14px'>n = {n_txt}</span>"
            )
            dz.append(None)
            dt.append("")
        z.append(z_row)
        text.append(t_row)
        diag_z.append(dz)
        diag_t.append(dt)
    n_grid = [[claims.fmt_n(pair_n.loc[a, b]) for b in order] for a in order]
    fig = go.Figure()
    fig.add_trace(
        go.Heatmap(
            z=z,
            x=labels,
            y=labels,
            zmin=-1,
            zmax=1,
            zmid=0,
            colorscale=_DIVERGING,
            text=text,
            texttemplate="%{text}",
            textfont=dict(size=18, color=ui.INK),
            customdata=n_grid,
            hovertemplate="%{y}–%{x}: ρ = %{z:.3f} · n = %{customdata}<extra></extra>",
            hoverongaps=False,
            xgap=3,
            ygap=3,
            colorbar=dict(
                thickness=10,
                len=0.8,
                outlinewidth=0,
                tickvals=[-1, -0.5, 0, 0.5, 1],
                ticktext=["−1", "−0.5", "0", "0.5", "1"],
                tickfont=dict(color=ui.MUTED, size=14),
                title=dict(text="ρ", font=dict(color=ui.MUTED, size=15)),
            ),
        )
    )
    fig.add_trace(
        go.Heatmap(
            z=diag_z,
            x=labels,
            y=labels,
            colorscale=[[0, _DIAG], [1, _DIAG]],
            showscale=False,
            text=diag_t,
            texttemplate="%{text}",
            textfont=dict(size=16, color=ui.MUTED),
            hoverinfo="skip",
            xgap=3,
            ygap=3,
        )
    )
    ui.style_fig(fig, height=height)
    fig.update_layout(hovermode="closest", margin=dict(l=8, r=8, t=8, b=8))
    fig.update_yaxes(autorange="reversed", showgrid=False, tickfont=dict(color=ui.INK_2, size=16))
    fig.update_xaxes(showgrid=False, side="top", tickfont=dict(color=ui.INK_2, size=16))
    return fig


def freq_matrix(by_freq: pd.DataFrame, freq: int, order: list[str]):
    """Pivotea x4 (formato largo, triángulo superior) a matrices cuadradas para dibujar.

    Cada par aparece una vez en el CSV; para el dibujo se coloca en (a, b) y en (b, a) con el
    mismo valor. La diagonal queda vacía (no hay ρ consigo mismo en x4).
    """
    corr = pd.DataFrame(float("nan"), index=order, columns=order)
    # Un par ausente de x4 queda «sin ρ / n sin dato», nunca n = 0.
    n = pd.DataFrame(float("nan"), index=order, columns=order)
    for a, b, rho, n_obs in claims.freq_pairs(by_freq, freq):
        if a in corr.index and b in corr.index:
            corr.loc[a, b] = corr.loc[b, a] = rho
            n.loc[a, b] = n.loc[b, a] = float("nan") if n_obs is None else n_obs
    return corr, n


def rolling_corr_fig(sub: pd.DataFrame, a: str, b: str, ref: float | None) -> go.Figure:
    """x2: ρ móvil de un par; una ventana bajo el mínimo queda como hueco (nunca 0)."""
    sub = sub.sort_values("bar_start")
    fig = go.Figure()
    fig.add_hline(y=0, line=dict(color=ui.AXIS, width=1))
    if ref is not None:
        fig.add_hline(
            y=ref,
            line=dict(color=ui.MUTED, width=1.5, dash="dot"),
            annotation_text=f"toda la ventana (Q2) {claims.fmt_rho(ref)}",
            annotation_position="bottom left",
            annotation_font=dict(color=ui.MUTED, size=14),
        )
    fig.add_trace(
        go.Scatter(
            x=sub["bar_start"],
            y=sub["corr"],
            mode="lines",
            connectgaps=False,
            line=dict(color=ui.INK, width=2),
            customdata=sub[["n_obs"]].to_numpy(),
            name=claims.pair_label(a, b),
            hovertemplate="ρ móvil %{y:.3f} · n_obs = %{customdata[0]}<extra></extra>",
        )
    )
    ui.style_fig(fig, height=CHART_H)
    fig.update_layout(hovermode="x unified", margin=dict(l=8, r=16, t=12, b=8))
    _time_axes(fig)
    # De 0 (o del mínimo, si hay ρ negativos) a 1: el 0 siempre queda como referencia.
    values = sub["corr"].dropna()
    low = min(0.0, float(values.min()) - 0.1) if len(values) else -1.0
    fig.update_yaxes(range=[low, 1.02], title=dict(text="ρ móvil", font=dict(size=15)))
    return fig


CORR_MODES = {"q2": "Matriz Q2", "freq": "Por frecuencia", "roll": "Móvil"}


def _corr() -> None:
    corr = runtime.csv("q2_correlation.csv", _run()).set_index("product_id")
    pair_n = runtime.csv("q2_pair_n.csv", _run()).set_index("product_id")
    bar_s = int(_meta()["bar_seconds"])
    order = list(corr.index)
    subtitles = {
        "q2": f"Correlación de Pearson entre los retornos de {bar_s} s de cada par de activos (Q2); "
        "n = barras donde ambos tienen retorno.",
        "freq": "Correlación de Pearson con retornos por cubeta de la frecuencia elegida (x4); "
        "n = cubetas donde ambos tienen retorno.",
        "roll": "Correlación de Pearson en ventanas móviles por tiempo (x2); n_obs = barras con "
        "retorno de ambos dentro de cada ventana.",
    }
    _keep("an_corr_mode", list(CORR_MODES), "q2")
    _question("¿Qué activos se mueven juntos?", subtitles[st.session_state["an_corr_mode"]])
    left, right = _columns()
    with right:
        mode = _control("Vista", list(CORR_MODES), "an_corr_mode", "q2", CORR_MODES.get)
        notice = ""
        if mode == "q2":
            # x4 solo aporta la cláusula de frecuencias: si está roto, se omite esa cláusula y Q2
            # sigue en pie.
            by_freq, notice = _optional_extra("x4_corr_by_freq.csv")
            pairs = claims.matrix_pairs(corr, pair_n)
            fig = corr_heatmap(corr, pair_n)
            text = claims.corr_answer(corr, pair_n, by_freq, bar_s=bar_s)
            figures = _pair_figures(pairs, "barras comunes")
            method = (
                f"ρ de Pearson de los retornos logarítmicos de {bar_s} s, por par, sobre las barras "
                "donde ambos activos tienen retorno (unión interna, sin forward fill). Cada celda "
                f"muestra su valor y su n tal cual del CSV. Los extremos de la conclusión solo "
                f"consideran pares con n ≥ {claims.MIN_N}. ρ describe esta ventana: no implica "
                "causalidad."
            )
            sources = (
                _src("results/q2_correlation.csv"),
                _src("results/q2_pair_n.csv"),
                *([_extra_src("x4_corr_by_freq.csv")] if by_freq is not None else []),
            )
        elif mode == "freq":
            by_freq, why = _extra("x4_corr_by_freq.csv")
            if by_freq is None:
                with left:
                    ui.html_block(ui.not_in_run("Correlación por frecuencia (x4)", why))
                return
            freqs = sorted(int(f) for f in by_freq["freq_s"].unique())
            # Abre en la frecuencia intermedia (30 s): a 60 s la captura corta tiene n = 12.
            freq = _control(
                "Frecuencia", freqs, "an_freq", freqs[len(freqs) // 2], lambda f: f"{f} s"
            )
            mat, nmat = freq_matrix(by_freq, freq, order)
            pairs = claims.freq_pairs(by_freq, freq)
            fig = corr_heatmap(mat, nmat)
            text = claims.freq_answer(by_freq, freq)
            figures = _pair_figures(pairs, "cubetas comunes")
            method = (
                f"Retornos logarítmicos de cierres por cubeta de {', '.join(map(str, freqs))} s "
                "construidos desde silver (último precio de cada cubeta; retorno nulo si la "
                "cubeta o la anterior están vacías). A 10 s reproduce Q2 salvo redondeo. Menos "
                "barras a frecuencias bajas: n cae y el error crece; con n < "
                f"{claims.MIN_N} un par no se compara en la conclusión."
            )
            sources = (_extra_src("x4_corr_by_freq.csv"),)
        else:
            x2, why = _extra("x2_rolling_corr.csv")
            if x2 is None:
                with left:
                    ui.html_block(ui.not_in_run("Correlación móvil (x2)", why))
                return
            meta_x, notice = _extra_meta()
            window, min_obs = _window_label(meta_x, bar_s)
            keys = list(dict.fromkeys(zip(x2["product_a"], x2["product_b"], strict=True)))
            labels = {f"{a}|{b}": claims.pair_label(a, b) for a, b in keys}
            options = list(labels)
            _keep("an_pair", options, options[0])
            with st.container(key="an_ctl_pair"):
                chosen = st.selectbox(
                    "Par", options, key="an_pair", format_func=labels.get,
                    label_visibility="collapsed",
                )  # fmt: skip
            a, b = chosen.split("|")
            sub = x2[(x2["product_a"] == a) & (x2["product_b"] == b)]
            ref = corr.loc[a, b] if a in corr.index and b in corr.columns else None
            fig = rolling_corr_fig(sub, a, b, None if pd.isna(ref) else float(ref))
            text = claims.rolling_corr_answer(sub, a, b, window_text_=window, min_obs=min_obs)
            ok, total = claims.rolling_coverage(sub, "corr")
            figures = [
                (f"{claims.fmt_int(ok)} / {claims.fmt_int(total)}", "ventanas con ρ",
                 f"n_obs ≥ {min_obs}"),
                (window, "ventana móvil", "por tiempo, sobre la rejilla de gold"),
            ]  # fmt: skip
            method = (
                f"Para cada barra, ρ de Pearson de los retornos de {bar_s} s de ambos activos en las "
                f"barras de los últimos {window} (ventana por tiempo, no por filas). Solo cuentan "
                f"las barras donde ambos tienen retorno (n_obs); con n_obs < {min_obs} la ventana "
                "queda nula y se dibuja como hueco. La línea punteada es ρ de toda la ventana (Q2)."
                + _meta_caveat(meta_x)
            )
            sources = (_extra_src("x2_rolling_corr.csv"), _src("results/q2_correlation.csv"))
        ui.html_block(ui.conclusion(text) + ui.key_figures(figures) + notice)
        _method(ui.esc(method) + _sources(*sources))
    with left:
        _chart(fig)


def _pair_figures(pairs, unit: str) -> list[tuple[str, str, str]]:
    """Cifras clave de un mapa de pares; `unit` dice qué cuenta n («barras» en Q2, «cubetas» en
    x4). Un n nulo no entra al rango (no es 0)."""
    ext = claims.extreme_pairs(pairs)
    ns = [p[3] for p in pairs if p[3] is not None]
    out = []
    if ext is not None:
        hi, lo = ext
        out += [
            (claims.fmt_rho(hi[2]), f"más correlacionado · {claims.pair_label(hi[0], hi[1])}",
             f"n = {claims.fmt_int(hi[3])}"),
            (claims.fmt_rho(lo[2]), f"menos correlacionado · {claims.pair_label(lo[0], lo[1])}",
             f"n = {claims.fmt_int(lo[3])}"),
        ]  # fmt: skip
    if ns:
        span = (
            claims.fmt_int(min(ns))
            if min(ns) == max(ns)
            else f"{claims.fmt_int(min(ns))}–{claims.fmt_int(max(ns))}"
        )
        out.append((span, "n por par", unit))
        out.append((str(len(pairs)), "pares", ""))
    return out


# --- 2 · Volatilidad -----------------------------------------------------------------------------


def q1_bars(q1: pd.DataFrame, *, height: int, bar_s: int) -> go.Figure:
    """σ de Q1 por activo en barras horizontales ordenadas (la mayor arriba), en bps, con n."""
    q1 = q1.sort_values("std_10s", ascending=True)
    # Con menos de MIN_N retornos la barra va en gris y lo dice: la conclusión no la compara.
    thin = [not (pd.notna(n) and n >= claims.MIN_N) for n in q1["n_returns"]]
    fig = go.Figure(
        go.Bar(
            y=q1["product_id"].map(_short),
            x=q1["std_10s"] * 1e4,
            orientation="h",
            marker=dict(
                color=[
                    ui.MUTED if t else ui.ASSET_COLORS.get(p, ui.MUTED)
                    for p, t in zip(q1["product_id"], thin, strict=True)
                ]
            ),
            text=[
                f"{claims.fmt_num(v * 1e4, '.2f', ' bps')} · n = {claims.fmt_n(n)}"
                + (" · pocos datos" if t else "")
                for v, n, t in zip(q1["std_10s"], q1["n_returns"], thin, strict=True)
            ],
            textposition="outside",
            cliponaxis=False,
            textfont=dict(color=ui.INK_2, size=15),
            hovertemplate=f"%{{y}} σ {bar_s} s = %{{x:.3f}} bps<extra></extra>",
        )
    )
    ui.style_fig(fig, height=height)
    top = (q1["std_10s"] * 1e4).max()
    span = float(top) if pd.notna(top) and top > 0 else 1.0
    fig.update_layout(hovermode="closest", margin=dict(l=8, r=12, t=8, b=8), bargap=0.35)
    fig.update_xaxes(range=[0, span * 1.65], showgrid=False, showticklabels=False)
    fig.update_yaxes(tickfont=dict(color=ui.INK_2, size=15))
    return fig


def _vol() -> None:
    q1 = runtime.csv("q1_volatility.csv", _run())
    meta = _meta()
    bar_s = int(meta["bar_seconds"])
    # x3 es la gráfica protagonista, pero Q1 la sustituye si falta o está roto; x5 es secundario.
    x3, bad3 = _optional_extra("x3_rolling_vol.csv")
    x5, bad5 = _optional_extra("x5_activity_vs_vol.csv")
    _question(
        "¿Cuál activo varió más entre barras?",
        f"Desviación estándar (σ) de los retornos logarítmicos de {bar_s} s, en puntos básicos.",
    )
    left, right = _columns()
    meta_x, bad_meta = _extra_meta()
    window, min_obs = _window_label(meta_x, bar_s)
    gaps = (
        claims.rolling_gap_lines(x3, "std_10s", window_text_=window, min_obs=min_obs)
        if x3 is not None
        else []
    )
    ok, total = claims.rolling_coverage(x3, "std_10s") if x3 is not None else (0, 0)
    # Sin ninguna ventana válida (captura corta) x3 sería un eje vacío: Q1 vuelve a ser la
    # gráfica principal y los huecos se dicen en una sola línea.
    lines = x3 is not None and ok > 0
    with right:
        ui.html_block(ui.conclusion(claims.vol_answer(q1, bar_s=bar_s)))
        if x3 is not None and not lines:
            ui.html_block(
                ui.key_figures(
                    [
                        (f"0 / {claims.fmt_int(total)}", "ventanas con σ móvil",
                         f"n_obs ≥ {min_obs}; todas en hueco"),
                        (window, "ventana móvil", "por tiempo"),
                    ]
                )
            )  # fmt: skip
        elif x3 is not None:
            ui.html_block('<div class="cc-label">σ de toda la ventana (Q1)</div>')
            _chart(q1_bars(q1, height=200, bar_s=bar_s))
            assets = x3["product_id"].nunique()
            who = f"{assets - len(gaps)} de {assets} activos" if gaps else f"{assets} activos"
            ui.html_block(
                ui.key_figures(
                    [
                        (f"{claims.fmt_int(ok)} / {claims.fmt_int(total)}", f"ventanas con σ · {who}",
                         f"n_obs ≥ {min_obs}; el resto, hueco"),
                        (window, "ventana móvil", "por tiempo"),
                    ]
                )
            )  # fmt: skip
        elif bad3:
            ui.html_block(bad3)
        else:
            ui.html_block(
                ui.not_in_run(
                    "Volatilidad móvil (x3)", "Sin x3_rolling_vol.csv; se muestra la σ de Q1."
                )
            )
        ui.html_block(bad5 + bad_meta)
        annual = " · ".join(
            f"{_short(r.product_id)} {claims.fmt_num(r.annualized_illustrative, '.0%')}"
            if pd.notna(r.n_returns) and r.n_returns >= claims.MIN_N
            else f"{_short(r.product_id)} sin dato (n = {claims.fmt_n(r.n_returns)} < {claims.MIN_N})"
            for r in q1.sort_values("std_10s", ascending=False).itertuples()
        )
        activity = ""
        if x5 is not None:
            rows = "".join(
                f"<tr><td>{ui.asset_label(r.product_id)}</td>"
                f"<td class='n'>{claims.fmt_num(r.mean_ticks_per_bar, '.1f')}</td>"
                f"<td class='m'>{'—' if pd.isna(r.corr_ticks_absret) else claims.fmt_rho(r.corr_ticks_absret)}"
                f" · n = {claims.fmt_n(r.n_obs)}</td></tr>"
                for r in x5.itertuples()
            )
            activity = (
                f"<br><br>{ui.esc(claims.activity_answer(x5))}"
                "<table class='cc-rank'><tr><td>activo</td><td class='n'>mensajes ticker por barra</td>"
                f"<td class='m'>ρ con |retorno|</td></tr>{rows}</table>"
            )
        method = (
            f"σ muestral de los retornos log de {bar_s} s de cada activo (Q1; n = retornos, sin "
            f"barras vacías). Las líneas (x3) son la misma σ en ventanas móviles de {window} por "
            f"tiempo; con n_obs < {min_obs} la ventana queda en hueco, sin rellenar. "
            f"Anualizada, solo ilustrativa (√(segundos por año / {bar_s}) × σ, supone retornos "
            f"i.i.d.; extrapola minutos a un año): {annual}." + _meta_caveat(meta_x)
        )
        sources = [_src("results/q1_volatility.csv")]
        if x3 is not None:
            sources.append(_extra_src("x3_rolling_vol.csv"))
        if x5 is not None:
            sources.append(_extra_src("x5_activity_vs_vol.csv"))
        _method(ui.esc(method) + activity + _sources(*sources))
    with left:
        if lines:
            fig = _lines_fig(x3, "std_10s", scale=1e4, hover="σ %{y:.2f} bps")
            fig.update_yaxes(
                rangemode="tozero",
                title=dict(text=f"σ móvil de {window} (bps)", font=dict(size=15)),
            )
            _chart(fig)
            # Un activo sin ninguna ventana válida no tiene línea: se dice por qué, en gris.
            if gaps:
                ui.html_block(
                    '<div class="cc-src cc-gap">' + "<br>".join(ui.esc(g) for g in gaps) + "</div>"
                )
        else:
            _chart(q1_bars(q1, height=CHART_H, bar_s=bar_s))
            if x3 is not None:
                line = claims.rolling_none_line(x3, "std_10s", window_text_=window, min_obs=min_obs)
                ui.html_block(f'<div class="cc-src cc-gap">{ui.esc(line)}</div>')


# --- 3 · Rendimiento -----------------------------------------------------------------------------


def _perf() -> None:
    x1, why = _extra("x1_normalized.csv")
    x6, bad6 = _optional_extra("x6_drawdown.csv")
    _question(
        "¿Cómo se movió cada precio desde el inicio?",
        "Cierres de cada activo con base 100 en su primer cierre de la ventana: un eje común.",
    )
    left, right = _columns()
    if x1 is None:
        with left:
            ui.html_block(ui.not_in_run("Precios normalizados (x1)", why))
        return
    ends = claims.last_index(x1)
    with right:
        ui.html_block(ui.conclusion(claims.perf_answer(x1, x6)))
        if ends:
            hi = max(ends, key=lambda p: ends[p][0])
            lo = min(ends, key=lambda p: ends[p][0])
            ui.html_block(
                ui.key_figures(
                    [
                        (f"{ends[hi][0]:.2f}", f"final más alto · {_short(hi)}", "base 100"),
                        (f"{ends[lo][0]:.2f}", f"final más bajo · {_short(lo)}", "base 100"),
                    ]
                )
            )
        if x6 is not None:
            x6s = x6.sort_values("max_drawdown_pct")
            rows = [
                (
                    r.product_id,
                    claims.fmt_num(r.max_drawdown_pct, ".2f", " %"),
                    f"{claims.fmt_hhmm(r.peak_bar_start)}→{claims.fmt_hhmm(r.trough_bar_start)}",
                )
                for r in x6s.itertuples()
            ]
            ui.html_block(
                '<div class="cc-label" style="margin-bottom:4px">Caída máxima desde un pico (x6)</div>'
                + _rank_table(rows)
            )
        ui.html_block(bad6)
        method = (
            "Índice = cierre / primer cierre no nulo del activo × 100 (x1; la base de cada activo "
            "es su primer cierre, en base_bar_start). Las barras sin cierre quedan como hueco. "
            "Caída máxima (x6): la peor caída porcentual de un cierre frente al máximo previo, "
            "con la hora del pico y del valle (UTC). Describe la ventana; no es un rendimiento "
            "anualizado ni una recomendación."
        )
        sources = [_extra_src("x1_normalized.csv")]
        if x6 is not None:
            sources.append(_extra_src("x6_drawdown.csv"))
        _method(ui.esc(method) + _sources(*sources))
    with left:
        fig = _lines_fig(x1, "index_100", hover="%{y:.3f}")
        fig.add_hline(y=100, line=dict(color=ui.MUTED, width=1, dash="dot"))
        fig.update_yaxes(title=dict(text="índice (base 100)", font=dict(size=15)))
        _chart(fig)


# --- 4 · Liquidez --------------------------------------------------------------------------------


def _bps(value) -> str:
    """bps de Q4 con `claims.fmt_bps`; un nulo se escribe «sin dato», nunca «nan»."""
    return "sin dato" if pd.isna(value) else claims.fmt_bps(value)


def spread_fig(q4: pd.DataFrame, *, height: int = CHART_H) -> go.Figure:
    """Q4: mediana (barra), media (rombo) y p95 (marca) del spread relativo por activo."""
    q4 = q4.sort_values("median_bps")
    tick = q4["product_id"].map(_short)
    fig = go.Figure()
    fig.add_trace(
        go.Bar(
            x=tick,
            y=q4["median_bps"],
            name="mediana",
            # Sin entrada en la leyenda: su muestra tomaría el color de un activo; la mediana va
            # escrita bajo cada barra.
            showlegend=False,
            marker=dict(color=[ui.ASSET_COLORS.get(p, ui.MUTED) for p in q4["product_id"]]),
            customdata=q4[["n_quotes"]].to_numpy(),
            hovertemplate="%{x} mediana %{y:.4f} bps · n = %{customdata[0]:,}<extra></extra>",
        )
    )
    fig.add_trace(
        go.Scatter(
            x=tick,
            y=q4["mean_bps"],
            name="media",
            mode="markers",
            marker=dict(symbol="diamond-open", size=11, color=ui.INK, line=dict(width=2)),
            hovertemplate="%{x} media %{y:.3f} bps<extra></extra>",
        )
    )
    fig.add_trace(
        go.Scatter(
            x=tick,
            y=q4["p95_bps"],
            name="p95",
            mode="markers",
            marker=dict(symbol="line-ew-open", size=34, color=ui.INK_2, line=dict(width=2.5)),
            hovertemplate="%{x} p95 %{y:.3f} bps<extra></extra>",
        )
    )
    ui.style_fig(fig, height=height, legend=True)
    fig.update_layout(hovermode="closest", margin=dict(l=8, r=12, t=36, b=8), bargap=0.45)
    fig.update_yaxes(
        rangemode="tozero", title=dict(text="spread relativo (bps)", font=dict(size=15))
    )
    # La mediana va escrita bajo cada activo: dentro de la gráfica chocaba con la media y el p95.
    fig.update_xaxes(
        tickfont=dict(color=ui.INK_2, size=16),
        tickmode="array",
        tickvals=list(tick),
        ticktext=[
            f"{t}<br><span style='font-size:14px;color:{ui.MUTED}'>mediana {_bps(v)}</span>"
            for t, v in zip(tick, q4["median_bps"], strict=True)
        ],
    )
    return fig


def spread_vs_vol(q4: pd.DataFrame, q1: pd.DataFrame, bar_s: int) -> go.Figure:
    """σ de los retornos (Q1) contra spread mediano (Q4), un punto por activo. Título neutro."""
    both = q4[["product_id", "median_bps"]].merge(
        q1[["product_id", "std_10s"]], on="product_id", how="inner", validate="one_to_one"
    )
    if len(both) != len(q4):
        raise data.InvalidSource("Q4 y Q1 no tienen los mismos activos")
    fig = go.Figure()
    for row in both.itertuples():
        fig.add_trace(
            go.Scatter(
                x=[row.median_bps],
                y=[row.std_10s * 1e4],
                mode="markers+text",
                marker=dict(size=14, color=ui.ASSET_COLORS.get(row.product_id, ui.MUTED),
                            line=dict(color=ui.BG, width=2)),
                text=[_short(row.product_id)],
                textposition="middle right",
                textfont=dict(color=ui.INK, size=15),
                hovertemplate=f"{row.product_id}<br>spread mediano %{{x:.4f}} bps"
                f"<br>σ {bar_s} s %{{y:.2f}} bps<extra></extra>",
            )
        )  # fmt: skip
    ui.style_fig(fig, height=260)
    span_x = float(both["median_bps"].max()) or 1.0
    fig.update_layout(hovermode="closest", margin=dict(l=8, r=12, t=8, b=8))
    fig.update_xaxes(
        range=[-span_x * 0.06, span_x * 1.25],
        title=dict(text="spread mediano (bps)", font=dict(size=14)),
    )
    fig.update_yaxes(title=dict(text=f"σ {bar_s} s (bps)", font=dict(size=14)))
    return fig


def _liq() -> None:
    q4 = runtime.csv("q4_spread_vs_vol.csv", _run())
    _need(q4, ("mean_bps",), _src("results/q4_spread_vs_vol.csv"))
    q1 = _q1_or_none()
    bar_s = int(_meta()["bar_seconds"])
    _question(
        "¿Cuánto cuesta cruzar el bid-ask en cada activo?",
        "Spread relativo = (ask − bid) / precio medio, en puntos básicos, sobre cada cotización.",
    )
    left, right = _columns()
    ok = q4[(q4["n_quotes"] > 0) & q4["median_bps"].notna()]
    with right:
        ui.html_block(ui.conclusion(claims.liquidity_answer(q4)))
        if len(ok):
            lo = ok.loc[ok["median_bps"].idxmin()]
            hi = ok.loc[ok["median_bps"].idxmax()]
            ui.html_block(
                ui.key_figures(
                    [
                        (claims.fmt_bps(lo["median_bps"]), f"mediana más baja · {_short(lo['product_id'])}",
                         f"p95 {_bps(lo['p95_bps'])} bps"),
                        (claims.fmt_bps(hi["median_bps"]), f"mediana más alta · {_short(hi['product_id'])}",
                         f"p95 {_bps(hi['p95_bps'])} bps"),
                        (claims.fmt_int(ok["n_quotes"].sum()), "cotizaciones", "con bid y ask"),
                    ],
                    unit={0: "bps", 1: "bps"},
                )
            )  # fmt: skip
        method = (
            "Por cada tick con bid y ask: (best_ask − best_bid) / punto medio × 10 000. Por activo: "
            "media (rombo), mediana (barra) y percentil 95 (marca); n = cotizaciones. Con spreads "
            "de uno o dos ticks de precio, el orden también refleja el tamaño del tick frente al "
            "precio."
        )
        with st.expander("Metodología y fuente"):
            ui.html_block(f'<div class="cc-method">{ui.esc(method)}</div>')
            if q1 is not None:
                ui.html_block(
                    ui.heading(
                        "Spread mediano y σ por activo",
                        f"Descriptivo, n = {len(q4)} activos: no se afirma una relación.",
                    )
                )
                _chart(spread_vs_vol(q4, q1, bar_s))
            ui.html_block(
                _sources(_src("results/q4_spread_vs_vol.csv"), _src("results/q1_volatility.csv"))
            )
    with left:
        _chart(spread_fig(q4))


# --- 5 · Movimientos abruptos --------------------------------------------------------------------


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


def zscore_fig(z: pd.DataFrame, product: str, threshold: float, *, bar_s: int) -> go.Figure:
    """Q3 de un activo: z con el umbral ±|z| (línea neutra), eventos marcados y, abajo, una marca
    por cada retorno sin z (no evaluado): nunca se dibuja en 0 lo que no se calculó."""
    sub = z[z["product_id"] == product].sort_values("bar_start")
    color = ui.ASSET_COLORS.get(product, ui.INK)
    line = _with_gaps(sub, bar_s)
    lo, hi = claims.q3_range(sub["z"].dropna(), threshold)
    fig = go.Figure()
    fig.add_trace(
        go.Scatter(
            x=line["bar_start"], y=line["z"], name="z", mode="lines",
            line=dict(color=color, width=1.8), connectgaps=False,
            hovertemplate="z = %{y:.2f}<extra></extra>",
        )
    )  # fmt: skip
    events = sub[sub["z"].abs() > threshold]
    fig.add_trace(
        go.Scatter(
            x=events["bar_start"], y=events["z"], name=f"|z| > {threshold:g}", mode="markers+text",
            marker=dict(symbol="circle-open", size=14, color=ui.INK, line=dict(width=2.5)),
            text=[f"{v:+.2f}" for v in events["z"]],
            textposition="middle right",
            textfont=dict(color=ui.INK, size=14),
            hovertemplate="evento z = %{y:.2f}<extra></extra>",
        )
    )  # fmt: skip
    unscored = sub[sub["z"].isna() & sub["log_return"].notna()]
    fig.add_trace(
        go.Scatter(
            x=unscored["bar_start"], y=[lo * 0.96] * len(unscored), name="retorno sin z (no evaluado)",
            mode="markers", marker=dict(symbol="line-ns-open", size=12, color=ui.MUTED,
                                        line=dict(width=1.5)),
            hovertemplate="retorno no evaluado (sin historia suficiente o σ previa 0)<extra></extra>",
        )
    )  # fmt: skip
    for sign in (1, -1):
        fig.add_hline(
            y=sign * threshold,
            line=dict(color=ui.INK_2, dash="dash", width=1.3),
            annotation_text=f"{'+' if sign > 0 else '−'}{threshold:g}",
            annotation_position="top right" if sign > 0 else "bottom right",
            annotation_font=dict(color=ui.INK_2, size=14),
        )
    ui.style_fig(fig, height=CHART_H, legend=True)
    fig.update_layout(hovermode="closest", margin=dict(l=8, r=16, t=36, b=8))
    _time_axes(fig)
    fig.update_yaxes(range=[lo, hi], title=dict(text="z", font=dict(size=15)))
    return fig


def _abrupt() -> None:
    z = runtime.series("q3_zscore_series.csv", _run())
    by = runtime.csv("q3_abrupt_by_product.csv", _run())
    moves = runtime.csv("q3_abrupt_moves.csv", _run())
    full = _meta()
    meta, bar_s = full["q3"], int(full["bar_seconds"])
    threshold = float(meta["threshold"])
    q1 = _q1_or_none()
    _question(
        "¿Hubo movimientos fuera de lo habitual?",
        f"z de cada retorno de {bar_s} s contra la media y σ de hasta {meta['window_rows']} "
        f"retornos previos (mínimo {meta['min_obs']}); abrupto = |z| > {threshold:g}.",
    )
    left, right = _columns()
    # Los activos salen de la serie de z (todo activo con algún retorno observado), no solo de
    # Q3 por activo: Spark agrupa ahí solo los retornos evaluados, así que un activo sin ningún z
    # (pocos retornos previos) faltaría y no se podría elegir.
    listed = set(z["product_id"]) | set(by["product_id"])
    products = [p for p in data.PRODUCTS if p in listed]
    worst = (
        str(by.loc[by["max_abs_z"].idxmax(), "product_id"])
        if by["max_abs_z"].notna().any()
        else products[0]
    )
    with right:
        # El activo por omisión (mayor |z|) depende de la corrida: con otra corrida, vuelve a él.
        product = _control("Activo", products, "an_z_asset", worst, _short, scope=_run().key)
        k = claims.abrupt_asset_counts(by, q1, product)
        ui.html_block(ui.conclusion(claims.abrupt_answer(by, meta, q1)))
        figures = [
            # Sin retornos evaluados, 0 eventos se leería como «no hubo»: no se sabe.
            ("sin dato" if k["scored"] == 0 else claims.fmt_int(k["exceeded"]),
             f"eventos |z| > {threshold:g} · {_short(product)}", ""),
            ("—" if k["max_abs_z"] is None else f"{k['max_abs_z']:.2f}", f"máximo |z| · {_short(product)}", ""),
            (claims.fmt_int(k["scored"]), f"retornos evaluados · {_short(product)}",
             "con z calculado" if k["total"] is None
             else f"con z, de {claims.fmt_int(k['total'])} observados"),
            ("sin dato" if k["unscored"] is None else claims.fmt_int(k["unscored"]), f"no evaluados · {_short(product)}",
             f"sin {meta['min_obs']} previos o σ previa 0"),
        ]  # fmt: skip
        ui.html_block(ui.key_figures(figures))
        top = moves.sort_values("rank").head(10) if "rank" in moves.columns else moves.head(10)
        rows = "".join(
            f"<tr><td>{ui.asset_label(r.product_id)}</td>"
            f"<td class='m'>{pd.Timestamp(r.bar_start):%H:%M:%S}</td>"
            f"<td class='n'>{claims.fmt_num(r.z, '+.2f')}</td></tr>"
            for r in top.itertuples()
        )
        method = (
            f"Para cada retorno log de {bar_s} s: z = (r − media) / σ de hasta {meta['window_rows']} "
            f"retornos previos del mismo activo; se calcula solo con al menos {meta['min_obs']} "
            "previos y σ previa > 0 (si no, el retorno no se evalúa y aparece como marca gris "
            "abajo). Evaluados = filas con z (Q3); total = n_returns de Q1. Un |z| alto es "
            "inusual dentro de esta ventana, no una predicción."
        )
        _method(
            ui.esc(method)
            + "<div class='cc-label' style='margin-top:10px'>Los 10 |z| más altos (q3_abrupt_moves.csv)</div>"
            f"<table class='cc-rank'>{rows}</table>"
            + _sources(
                _src("results/q3_zscore_series.csv"),
                _src("results/q3_abrupt_by_product.csv"),
                _src("results/q3_abrupt_moves.csv"),
                _src("results/q1_volatility.csv"),
            )
        )
    with left:
        _chart(zscore_fig(z, product, threshold, bar_s=bar_s))


# --- 6 · Tendencias ------------------------------------------------------------------------------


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


def trend_fig(
    sub: pd.DataFrame, product: str, kind: str, fast: int, slow: int, bar_s: int
) -> go.Figure:
    """Q5: cierres, media rápida y lenta (SMA o EMA), velo de régimen alcista y cruces marcados."""
    prefix = kind.lower()
    regime_col = f"regime_{prefix}"
    color = ui.ASSET_COLORS.get(product, ui.INK)
    fig = go.Figure()
    # Sin rejilla de tiempo aquí: Spark calcula las medias sobre las barras con cierre (no sobre el
    # reloj), así que cortar la línea en los huecos de DOGE dibujaría algo que el análisis no hizo.
    regime = sub.dropna(subset=[regime_col])
    # `regime_runs` lee la columna `regime_sma`: para la EMA se le pasa la suya con ese nombre.
    runs = regime_runs(
        pd.DataFrame({"bar_start": regime["bar_start"], "regime_sma": regime[regime_col]}),
        meta_bar_s=bar_s,
    )
    for x0, x1, sign in runs:
        if sign > 0:
            fig.add_vrect(x0=x0, x1=x1, line_width=0, layer="below", fillcolor=_BULL_FILL)
    fast_col, slow_col = f"{prefix}_fast", f"{prefix}_slow"
    fig.add_trace(go.Scatter(x=sub["bar_start"], y=sub["close"], name="cierre",
                             line=dict(color=color, width=2),
                             hovertemplate="cierre %{y:$,.5~f}<extra></extra>"))  # fmt: skip
    fig.add_trace(go.Scatter(x=sub["bar_start"], y=sub[fast_col], name=f"{kind}{fast}",
                             line=dict(color=ui.INK, width=1.5),
                             hovertemplate=f"{kind}{fast} %{{y:$,.5~f}}<extra></extra>"))  # fmt: skip
    fig.add_trace(go.Scatter(x=sub["bar_start"], y=sub[slow_col], name=f"{kind}{slow}",
                             line=dict(color=ui.MUTED, width=1.5, dash="dot"),
                             hovertemplate=f"{kind}{slow} %{{y:$,.5~f}}<extra></extra>"))  # fmt: skip
    # Cruces: el inicio de cada tramo de régimen después del primero (filtrar, no recalcular).
    starts = [r[0] for r in runs[1:]]
    at = regime.set_index("bar_start").loc[starts] if starts else regime.iloc[0:0]
    fig.add_trace(
        go.Scatter(
            x=list(at.index), y=at[fast_col] if len(at) else [], name="cruce", mode="markers",
            marker=dict(symbol="x-thin-open", size=11, color=ui.INK, line=dict(width=2)),
            hovertemplate="cruce %{x|%H:%M:%S} UTC<extra></extra>",
        )
    )  # fmt: skip
    ui.style_fig(fig, height=CHART_H, legend=True)
    fig.update_layout(margin=dict(l=8, r=16, t=36, b=8))
    _time_axes(fig)
    fig.update_yaxes(tickprefix="$")
    if not regime.empty:
        # La línea va en la primera barra con régimen: antes no hay régimen, así que ahí
        # «sin velo» no significa «bajista».
        first = regime["bar_start"].iloc[0]
        fig.add_vline(x=first, line=dict(color=ui.MUTED, width=1, dash="dot"))
        fig.add_annotation(
            x=first, y=0.02, yref="paper", yanchor="bottom", xanchor="left", xshift=4,
            text="régimen definido desde aquí", showarrow=False, font=dict(color=ui.MUTED, size=14),
        )  # fmt: skip
    return fig


MA_KINDS = ["SMA", "EMA"]


def _trend() -> None:
    ma = runtime.series("q5_ma_series.csv", _run())
    cross = runtime.csv("q5_crossovers.csv", _run())
    full = _meta()
    fast, slow = full["q5"]["fast"], full["q5"]["slow"]
    bar_s = int(full["bar_seconds"])
    _question(
        "¿Hubo tendencias o solo vaivén?",
        f"Media móvil rápida ({fast} barras) contra lenta ({slow}) sobre cierres de {bar_s} s: "
        "rápida sobre lenta = régimen alcista (fondo claro); cada cruce cambia el régimen.",
    )
    left, right = _columns()
    products = [p for p in data.PRODUCTS if p in set(cross["product_id"])]
    with right:
        c1, c2 = st.columns([1.9, 1], gap="small")
        with c1:
            product = _control("Activo", products, "an_trend_asset", "BTC-USD", _short)
        with c2:
            kind = _control("Media", MA_KINDS, "an_ma_kind", "SMA")
        if kind == "EMA":
            _need(ma, ("ema_fast", "ema_slow", "regime_ema"), _src("results/q5_ma_series.csv"))
        ui.html_block(ui.conclusion(claims.trend_answer(cross, full["q5"], product, kind)))
        column = f"{kind.lower()}_crossovers"
        ranked = cross.sort_values(column, ascending=False)
        # Sin barras con régimen no hubo nada que cruzar: «—», no un 0 que diga «sin cruces».
        rows = [
            (r["product_id"],
             "—" if not r["n_regime_bars"] > 0 else claims.fmt_n(r[column]),
             f"{claims.fmt_n(r['n_regime_bars'])} barras con régimen")
            for _, r in ranked.iterrows()
        ]  # fmt: skip
        ui.html_block(
            f'<div class="cc-label" style="margin-bottom:4px">Cruces {kind}{fast}/{kind}{slow} por activo</div>'
            + _rank_table(rows)
        )
        method = (
            f"SMA = media simple de los últimos {fast} y {slow} cierres; EMA = media exponencial "
            f"con los mismos periodos. Régimen = signo de rápida − lenta desde que existe la "
            f"lenta ({slow} cierres); cruce = cambio de régimen. Se calcula sobre las barras con "
            "cierre (las vacías no se rellenan). Describe la serie grabada: no anticipa el siguiente "
            "movimiento."
        )
        _method(
            ui.esc(method)
            + _sources(_src("results/q5_ma_series.csv"), _src("results/q5_crossovers.csv"))
        )
    with left:
        sub = ma[ma["product_id"] == product].sort_values("bar_start")
        _chart(trend_fig(sub, product, kind, fast, slow, bar_s))


# --- 7 · Capas -----------------------------------------------------------------------------------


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
    _question(
        "¿Por qué capas pasa cada fila antes de llegar a estas preguntas?",
        "Bronze (tal cual de Cassandra) → silver (tipado y limpio) → gold (barras); el spread y la "
        "correlación por frecuencia salen de silver y las demás preguntas, de gold.",
    )
    ui.html_block(f'<div style="margin:6px 0 0">{svg}</div><div class="cc-src">{detail}</div>')


QUESTIONS: dict[str, tuple[str, Callable[[], None]]] = {
    "corr": ("Correlación", _corr),
    "vol": ("Volatilidad", _vol),
    "perf": ("Rendimiento", _perf),
    "liq": ("Liquidez", _liq),
    "abrupt": ("Movimientos abruptos", _abrupt),
    "trend": ("Tendencias", _trend),
    "layers": ("Capas", _layers),
}


# --- Tablas tal cual (bajo el borde): Q1–Q5 de results/ --------------------------------------------


def _table(frame: pd.DataFrame) -> None:
    st.dataframe(frame, hide_index=True, width="stretch", height="content")


def _t_q1() -> None:
    q1 = runtime.csv("q1_volatility.csv", _run())
    bar_s = _meta()["bar_seconds"]
    ui.html_block(f'<div class="cc-src">σ de retornos log de {ui.esc(bar_s)} s por activo.</div>')
    _table(q1)
    ui.html_block(_sources(_src("results/q1_volatility.csv")))


def _t_q2() -> None:
    _table(runtime.csv("q2_correlation.csv", _run()))
    _table(runtime.csv("q2_pair_n.csv", _run()))
    ui.html_block(_sources(_src("results/q2_correlation.csv"), _src("results/q2_pair_n.csv")))


def _t_q3() -> None:
    q3 = _meta()["q3"]
    ui.html_block(
        f'<div class="cc-src">Ventana de hasta {ui.esc(q3["window_rows"])} retornos, mínimo '
        f"{ui.esc(q3['min_obs'])}, umbral |z| &gt; {ui.esc(q3['threshold'])}.</div>"
    )
    _table(runtime.csv("q3_abrupt_by_product.csv", _run()))
    _table(runtime.csv("q3_abrupt_moves.csv", _run()))
    ui.html_block(
        _sources(_src("results/q3_abrupt_by_product.csv"), _src("results/q3_abrupt_moves.csv"))
    )


def _t_q4() -> None:
    _table(runtime.csv("q4_spread_vs_vol.csv", _run()))
    ui.html_block(_sources(_src("results/q4_spread_vs_vol.csv")))


def _t_q5() -> None:
    q5 = _meta()["q5"]
    ui.html_block(
        f'<div class="cc-src">Medias de {ui.esc(q5["fast"])} y {ui.esc(q5["slow"])} barras.</div>'
    )
    _table(runtime.csv("q5_crossovers.csv", _run()))
    ui.html_block(_sources(_src("results/q5_crossovers.csv")))


TABLES = [
    ("Q1 · Volatilidad", "Q1", _t_q1),
    ("Q2 · Correlación", "Q2", _t_q2),
    ("Q3 · Abruptos", "Q3", _t_q3),
    ("Q4 · Spread", "Q4", _t_q4),
    ("Q5 · Regímenes", "Q5", _t_q5),
]


# --- Página --------------------------------------------------------------------------------------


def _answer() -> str:
    return claims.spark_questions_answer(runtime.etl_summary(_run()))


def _scope() -> None:
    etl = runtime.etl_summary(_run())
    ui.html_block(f'<div class="cc-scope">{ui.esc(claims.scope_line(etl, _run().label))}</div>')


def render() -> None:
    shell.page_top(
        "Analítica Spark",
        number="03 · Spark",
        question="¿Cómo convertimos datos crudos en información?",
        answer=_answer,
        run=True,
    )
    st.html(ui.ANALYTICS_CSS)
    _keep(NAV_KEY, list(NAV), "corr")
    with st.container(key="an_nav"):
        choice = st.segmented_control(
            "Pregunta",
            list(NAV),
            key=NAV_KEY,
            format_func=NAV.get,
            required=True,
            label_visibility="collapsed",
        )
    # Qué corrida y ventana respaldan las cifras (y cuántas barras de gold): una línea discreta.
    # Se aísla con el nombre «Capas» a propósito: sale del mismo etl_summary.json que la pregunta
    # 7, así que si ese archivo está roto la caja nombra la fuente que falló (lo fija
    # test_dashboard.py::test_broken_metadata_takes_down_only_its_panel).
    with ui.guard("Capas"):
        _scope()
    title, fn = QUESTIONS.get(choice or "corr", QUESTIONS["corr"])
    with ui.guard(title):
        fn()
    ui.html_block('<div class="cc-fold"></div>')
    with st.expander("Tablas de Spark tal cual (Q1–Q5)"):
        tabs = st.tabs([label for label, _, _ in TABLES])
        for tab, (_, short_title, fn_t) in zip(tabs, TABLES, strict=True):
            with tab, ui.guard(short_title):
                fn_t()


if __name__ == "__main__":  # Streamlit ejecuta cada página como script
    render()
