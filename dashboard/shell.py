"""La cabecera de cada página y los paneles vivos que dependen de ella, en UN solo fragmento.

Antes la cabecera (en `app.py`) y los paneles vivos eran fragmentos con temporizadores propios:
cada uno pedía su observación y su hora, así que en el mismo instante podían mostrar fotos
distintas o cruzar un umbral de frescura entre uno y otro (hallazgo F07). Ahora cada página llama
a `page_top` primero: una observación por ciclo, compartida por la cabecera, el título y los
paneles vivos de esa página; el resto de la página se dibuja solo en ejecuciones completas y lee
la misma observación guardada (`runtime.observation`).
"""

from __future__ import annotations

from collections.abc import Callable

import streamlit as st

from dashboard import components as ui
from dashboard import runs, runtime
from dashboard.data import ModeKind

MODE_PILL = {ModeKind.LIVE: "live", ModeKind.CONNECTED: "connected", ModeKind.RECORDED: "recorded"}


def run_line(b: runs.RunBundle | None) -> str:
    """Qué corrida respalda la página: run_id y ventana de eventos, salidos de los datos.

    Con `b=None` la página usa la evidencia histórica fija (Resiliencia: los experimentos de nodos
    caídos ocurrieron durante la captura original) y así se dice, sea cual sea la corrida elegida.
    """
    try:
        cap = runtime.capture(b)
    except Exception:
        return "Captura no disponible" if b is not None else "Evidencia histórica no disponible"
    window = f"{cap.start:%Y-%m-%d %H:%M}–{cap.end:%H:%M} UTC"
    if b is None:
        return f"Evidencia del experimento histórico · captura {window} · {cap.run_id}"
    return f"Captura {window} · {cap.run_id}"


def header(obs: runtime.Observation, b: runs.RunBundle | None = None) -> None:
    window = run_line(b)
    mode = obs.mode
    decided = "" if obs.forced else f"decidido {obs.now:%H:%M:%S} UTC"
    # Un solo elemento: la píldora, el detalle del modo y la hora de decisión viajan juntos (F07).
    ui.html_block(
        f"""<div class="cc-top"><div class="l">
        <div class="cc-brand">Monitor de mercado cripto</div>
        <div class="cc-title">Coinbase → colector → Cassandra (3 nodos, RF=3) → Spark 3.5 · Proyecto final de Bases de Datos No Relacionales, ITAM</div>
        </div><div class="r">{ui.pill(MODE_PILL[mode.kind], mode.label)}
        <div class="cc-sub">{ui.esc(mode.detail)}</div>
        <div class="cc-sub">{ui.esc(window)}</div>
        <div class="cc-sub" data-cycle="{obs.now.isoformat()}">{ui.esc(decided)}</div></div></div>"""
    )


def page_top(
    title: str,
    live_body: Callable[[runtime.Observation], None] | None = None,
    *,
    number: str = "",
    question: str = "",
    answer: Callable[[], str] | None = None,
    run: bool = False,
) -> None:
    """Cabecera + pregunta + paneles vivos, refrescados juntos cada `REFRESH_S` (no en grabado forzado).

    `answer` devuelve texto plano (de `claims.py`); se escapa aquí y, si su fuente falla, solo esa
    línea queda «no disponible».

    `run=True` (Mercado, Spark, Trazabilidad): la página lee la corrida elegida; si hay más de
    una, el selector va arriba, FUERA del fragmento (un cambio reejecuta la página entera, no solo
    la cabecera), y la cabecera dice qué corrida es. Sin `run`, la página es evidencia histórica.
    """
    if run:
        # Una sola resolución por ejecución completa: todo lo de la página (y los refrescos del
        # fragmento de abajo) lee esta misma corrida (`runtime.PIN_KEY`).
        runtime.pin_bundle()
        dropped_notice()
        run_selector()
    every = None if runtime.forced_recorded() else runtime.REFRESH_S

    @st.fragment(run_every=every)
    def top() -> None:
        if run and not runtime.pin_is_current():
            # La corrida de esta página dejó de ser válida (o cambiaron sus artefactos) entre dos
            # refrescos: se rehace la página entera, que la vuelve a resolver y dice por qué.
            st.rerun()
        obs = runtime.observation(refresh=True)
        header(obs, runtime.bundle() if run else None)
        text, failed = "", None
        if answer is not None:
            try:
                text = ui.esc(answer())
            except Exception as exc:  # se informa abajo, con el formato del guard
                failed = exc
        ui.html_block(ui.question(number, question or title, text))
        if failed is not None:
            # La pregunta queda arriba; el «no disponible» va donde iría la respuesta.
            with ui.guard(title):
                raise failed
        if live_body is not None:
            live_body(obs)

    top()


def dropped_notice() -> None:
    """Aviso visible cuando la corrida elegida dejó de ser válida y se pasó a la de por omisión.

    Va fuera del selector a propósito: si la corrida que cayó era la única otra, el selector (que
    solo se dibuja con dos o más) desaparece justo en este caso.
    """
    dropped = st.session_state.pop(runtime.DROPPED_KEY, None)
    if not dropped:
        return
    wanted, why, shown = dropped
    ui.banner(
        f"<b>La corrida <code>{ui.esc(wanted)}</code> ya no está disponible</b> ({ui.esc(why)}). "
        f"Se muestra <code>{ui.esc(shown)}</code>.",
        "warn",
    )


SELECT_KEY = "_cb_run_select"  # clave del widget; la selección de verdad es `runtime.RUN_KEY`
SELECTOR_BOX = "cb_run_selector"
# El selector va fijo en la barra de navegación superior, a la derecha (antes del menú ⋮): una fila
# propia empujaba 60 px el bloque principal y Spark se salía de 1080 px (medido: 1025 → 1084).
# 400 px: con 300 la etiqueta «Grabación de 2 min desde el tablero · 17 dic 2026» quedaba cortada.
_SELECTOR_CSS = f"""<style>
.st-key-{SELECTOR_BOX} {{ position: fixed; top: 12px; right: 72px; width: 400px; z-index: 999991; }}
</style>"""


def run_selector() -> None:
    """Selector compacto de corrida. Con una sola corrida válida no se dibuja (nada que elegir).

    Las opciones son run_ids y se muestran con la etiqueta del manifiesto. Si la corrida guardada
    dejó de ser válida, se vuelve a la de por omisión.
    """
    bundles, skipped = runtime.run_choices()
    if len(bundles) < 2:
        return
    current = runtime.bundle()
    labels = {b.run_id: b.label for b in bundles}
    ids = list(labels)
    # La selección de verdad es `runtime.RUN_KEY` (persiste entre páginas; la clave del widget no):
    # el widget se alinea con ella antes de dibujarse y la cambia solo por su callback.
    st.session_state[SELECT_KEY] = current.run_id

    def changed() -> None:
        runtime.select_run(st.session_state[SELECT_KEY])

    st.html(_SELECTOR_CSS)
    with st.container(key=SELECTOR_BOX):
        st.selectbox(
            "Corrida",
            ids,
            key=SELECT_KEY,
            format_func=lambda run_id: labels.get(run_id, run_id),
            on_change=changed,
            label_visibility="collapsed",
            help="Grabación que leen Mercado, Spark y Trazabilidad. Resiliencia es siempre el "
            "experimento histórico." + (f" Omitidas: {'; '.join(skipped)}" if skipped else ""),
        )
