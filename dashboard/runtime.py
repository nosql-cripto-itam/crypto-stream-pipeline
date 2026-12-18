"""Accesores con caché acotada y el cálculo del modo (grabado / conectado / en vivo).

- Archivos versionados: `cache_data` con la corrida (`RunBundle.key`), las rutas y su fecha de
  modificación en la clave, sin TTL. La corrida elegida vive en `st.session_state["cb_run"]`;
  sin argumento, cada accesor lee la evidencia histórica (la que cita Resiliencia).
- Cassandra: una observación (`live.LiveClient.observe`) con TTL de 5 s, compartida por todas las
  vistas; el sondeo TCP, 3 s. El colector publica su estado cada 5 s.
- Una sola instancia de `LiveClient` por proceso (`cache_resource`), con roles de solo lectura;
  `on_release` la cierra.
- Por sesión del navegador, una `Observation` por ciclo (`observation`): la cabecera y los paneles
  vivos de la página la comparten, con una sola hora de decisión.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import streamlit as st

from dashboard import data, live, runs

FORCE_KEY = "forced_recorded"


RUN_KEY = "cb_run"  # run_id elegido en ESTA sesión del navegador (nunca un global de módulo)


def _mtime(*paths) -> tuple[float, ...]:
    return tuple(p.stat().st_mtime if p is not None and p.exists() else 0.0 for p in paths)


# --- Corridas ----------------------------------------------------------------------------------


@st.cache_data(ttl=5, show_spinner=False)
def _discover() -> tuple[list[runs.RunBundle], list[str]]:
    # 5 s: un manifiesto nuevo aparece sin reiniciar; los hashes tienen su propia caché.
    return runs.discover()


def run_choices() -> tuple[list[runs.RunBundle], list[str]]:
    """(corridas válidas, motivos de omisión). Nunca lanza: sin manifiestos, las rutas históricas."""
    try:
        bundles, skipped = _discover()
    except Exception as exc:  # un error inesperado no tumba la página: rutas históricas
        return [runs.DEFAULT_BUNDLE], [
            f"no se pudieron leer los manifiestos ({type(exc).__name__})"
        ]
    return (bundles or [runs.DEFAULT_BUNDLE]), skipped


# La corrida resuelta UNA vez por ejecución completa de la página (`pin_bundle`, desde
# `shell.page_top`). Todas las lecturas de esa ejecución, y los refrescos del fragmento de cabecera
# que la siguen, usan este mismo objeto: si el descubrimiento (TTL 5 s) cambia a media página, una
# vista nunca mezcla paneles de dos corridas.
PIN_KEY = "_cb_run_pinned"
# (run_id pedido, motivo, run_id que se muestra) cuando la corrida elegida dejó de ser válida.
DROPPED_KEY = "_cb_run_dropped"


# Preselección al arrancar: `CB_DASHBOARD_RUN=<run_id>` (o `bash scripts/dashboard.sh ...
# --corrida <run_id>`) fija la corrida de cada sesión nueva UNA vez; después manda el selector.
RUN_ENV = runs.RUN_ENV
RUN_ENV_APPLIED_KEY = "_cb_run_env_applied"


def _why_unavailable(run_id: str, skipped: list[str]) -> str:
    """El motivo de omisión del manifiesto de `run_id`, o uno genérico si no hay manifiesto."""
    prefix = f"{run_id}: "
    return next(
        (s.removeprefix(prefix) for s in skipped if s.startswith(prefix)),
        "ya no está entre las corridas válidas",
    )


def _preselect(store: Any, bundles: list[runs.RunBundle], skipped: list[str]) -> None:
    """Aplica `CB_DASHBOARD_RUN` la primera vez que la sesión resuelve su corrida.

    Solo si la sesión aún no eligió nada. Un run_id que no está entre las corridas válidas se
    ignora (no se guarda) y deja el aviso de «corrida no disponible» que muestra `page_top`.
    """
    if store.get(RUN_ENV_APPLIED_KEY):
        return
    store[RUN_ENV_APPLIED_KEY] = True
    wanted = os.environ.get(RUN_ENV, "").strip()
    if not wanted or store.get(RUN_KEY) is not None:
        return
    if any(b.run_id == wanted for b in bundles):
        store[RUN_KEY] = wanted
        return
    why = _why_unavailable(wanted, skipped)
    store[DROPPED_KEY] = (wanted, f"{why}; pedida con {RUN_ENV}", runs.choose(bundles, None).run_id)


def _resolve(store: Any) -> tuple[runs.RunBundle, list[str]]:
    bundles, skipped = run_choices()
    _preselect(store, bundles, skipped)
    return runs.choose(bundles, store.get(RUN_KEY)), skipped


def pin_bundle(store: Any = None) -> runs.RunBundle:
    """Resuelve la corrida de esta ejecución y la fija en la sesión (ver `PIN_KEY`).

    Si la corrida guardada en `cb_run` ya no es válida (p. ej. `process_run.sh` la marcó
    «processing» para reprocesarla), no se cae en silencio a otra: la sesión pasa a la de por
    omisión con `select_run` (suelta el `trade_id` del explorador, que era de la otra captura) y
    deja en `DROPPED_KEY` el motivo para que la página lo diga.
    """
    store = st.session_state if store is None else store
    wanted = store.get(RUN_KEY)
    chosen, skipped = _resolve(store)
    if wanted is not None and wanted != chosen.run_id:
        why = _why_unavailable(wanted, skipped)
        select_run(chosen.run_id, store)
        store[DROPPED_KEY] = (wanted, why, chosen.run_id)
    store[PIN_KEY] = chosen
    return chosen


def bundle(store: Any = None) -> runs.RunBundle:
    """La corrida de esta ejecución: la fijada por `pin_bundle` o, sin fijar, la elegida en la
    sesión (`st.session_state["cb_run"]`) o la de por omisión."""
    store = st.session_state if store is None else store
    pinned = store.get(PIN_KEY)
    if pinned is not None:
        return pinned
    return _resolve(store)[0]


def pin_is_current(store: Any = None) -> bool:
    """¿La corrida fijada sigue entre las válidas, con los mismos artefactos? (sin fijar: sí)."""
    store = st.session_state if store is None else store
    pinned = store.get(PIN_KEY)
    if pinned is None:
        return True
    bundles, _ = run_choices()
    return any(b.key == pinned.key for b in bundles)


def select_run(run_id: str, store: Any = None) -> None:
    """Cambia la corrida de la sesión y suelta lo que dependía de la anterior."""
    store = st.session_state if store is None else store
    if store.get(RUN_KEY) == run_id:
        return
    store[RUN_KEY] = run_id
    # La observación guardada se rehace en el siguiente ciclo; la corrida se vuelve a fijar en la
    # siguiente ejecución completa.
    for key in (*RUN_SCOPED_KEYS, OBSERVATION_KEY, PIN_KEY):
        store.pop(key, None)


# Estado de sesión que pertenece a una corrida: el trade_id del explorador es de esa captura.
RUN_SCOPED_KEYS = ("tr_tid", "tr_last")


def _key(b: runs.RunBundle | None, *paths) -> tuple:
    """Clave de caché: la corrida (o «histórico»), las rutas efectivas y sus fechas de modificación.

    Las rutas van en la clave porque las de la corrida histórica siguen a los atributos vigentes de
    `data` (las pruebas los sustituyen); `bundle.key` distingue corridas y versiones de una corrida.
    """
    return ("historico" if b is None else b.key, tuple(str(p) for p in paths), _mtime(*paths))


# --- Fuentes de la corrida (con `b=None`, la evidencia histórica) --------------------------------
# Las funciones cacheadas reciben la clave y el bundle con guion bajo (Streamlit no lo hashea): dos
# pestañas con corridas distintas nunca comparten un frame.


@st.cache_data(show_spinner=False)
def _bars(key, _b):
    return data.load_bars(_b)


def bars(b: runs.RunBundle | None = None):
    return _bars(_key(b, data.resolve(b).results / "bars_10s.csv"), b)


@st.cache_data(show_spinner=False)
def _csv(name: str, key, _b):
    return data.load_csv(name, _b)


def csv(name: str, b: runs.RunBundle | None = None):
    return _csv(name, _key(b, data.resolve(b).results / name), b)


@st.cache_data(show_spinner=False)
def _series(name: str, key, _b):
    return data.load_series(name, _b)


def series(name: str, b: runs.RunBundle | None = None):
    return _series(name, _key(b, data.resolve(b).results / name), b)


@st.cache_data(show_spinner=False)
def _capture(key, _b) -> data.Capture:
    return data.load_capture(_b)


def capture(b: runs.RunBundle | None = None) -> data.Capture:
    """Resumen de la captura. Sin argumento, la captura histórica (la de los experimentos)."""
    paths = data.resolve(b)
    return _capture(_key(b, paths.capture_report, paths.results / "etl_summary.json"), b)


@st.cache_data(show_spinner=False)
def _run_reconcile(key, _b) -> dict:
    return data.load_run_reconcile(_b)


def run_reconcile(b: runs.RunBundle | None = None) -> dict:
    """Reconciliación de la captura de la corrida (cabecera); no la del experimento."""
    return _run_reconcile(_key(b, data.resolve(b).reconcile), b)


@st.cache_data(show_spinner=False)
def _experiments(stamp):
    return data.load_experiments()


def experiments():
    """Experimentos de nodos caídos: evidencia histórica fija, sea cual sea la corrida elegida."""
    return _experiments(
        _mtime(
            data.EVIDENCE / "cassandra_node_down.txt",
            data.EVIDENCE / "cassandra_two_nodes_down.txt",
        )
    )


@st.cache_data(show_spinner=False)
def _reconcile(stamp):
    return data.load_reconcile()


def reconcile():
    """Diario contra Cassandra antes y después del replay del experimento 2 (histórico fijo)."""
    return _reconcile(
        _mtime(
            data.EVIDENCE / "reconcile_capture_before_replay.json",
            data.EVIDENCE / "reconcile_capture.json",
        )
    )


@st.cache_data(show_spinner=False)
def _trace_sections(key, _b):
    return data.parse_trace_md(bundle=_b)


def trace_sections(b: runs.RunBundle | None = None):
    path = data.resolve(b).trace_md
    if path is None:  # la corrida no tiene traza: no se cae a la histórica (es de otra corrida)
        return data.parse_trace_md(bundle=b)
    return _trace_sections(_key(b, path), b)


@st.cache_data(show_spinner=False)
def _result_json(name: str, key, _b):
    return data.result_json(name, _b)


def result_json(name: str, b: runs.RunBundle | None = None):
    """Un JSON de los resultados de la corrida (p. ej. `analytics_meta.json`)."""
    return _result_json(name, _key(b, data.resolve(b).results / name), b)


def etl_summary(b: runs.RunBundle | None = None):
    return result_json("etl_summary.json", b)


# --- Análisis adicionales (x1..x6): `data.ExtraMissing` si la corrida no los trae --------------


@st.cache_data(show_spinner=False)
def _extra_csv(name: str, key, _b):
    return data.load_extra_csv(name, _b)


def extra_csv(name: str, b: runs.RunBundle | None = None):
    """Un CSV de `analytics_extra.py` de la corrida; la ausencia no se guarda en caché."""
    return _extra_csv(name, _key(b, data.extra_path(name, b)), b)


@st.cache_data(show_spinner=False)
def _extra_meta(key, _b):
    return data.load_extra_json("analytics_extra_meta.json", _b)


def extra_meta(b: runs.RunBundle | None = None) -> dict:
    return _extra_meta(_key(b, data.extra_path("analytics_extra_meta.json", b)), b)


@st.cache_resource(show_spinner=False)
def _journal_index(key):
    return data.build_journal_index(Path(key[1][0]))


def journal_index(b: runs.RunBundle | None = None):
    """Índice del diario local de la corrida. Un fallo no se guarda en caché."""
    try:
        directory = data.journal_dir(b)
        files = sorted(directory.glob("*.ndjson")) if directory.is_dir() else []
        if not files and not directory.is_dir():
            raise data.SourceMissing(f"No existe {data.rel(directory)} (data/ no se versiona)")
        return _journal_index(_key(b, directory, *files)), None
    except data.SourceMissing as exc:
        return None, str(exc)


@st.cache_resource(show_spinner=False, on_release=lambda client: client.close())
def live_client() -> live.LiveClient:
    """Un cliente por proceso. Al liberarse el recurso (caché limpiada) se cierra: no acepta más
    aperturas y sus sesiones se cierran en segundo plano. Streamlit no garantiza `on_release` al
    apagar el servidor; ahí el proceso termina y el sistema libera sockets e hilos."""
    return live.LiveClient()


@st.cache_data(ttl=3, show_spinner=False)
def node_probe() -> list[live.NodeProbe]:
    return live.probe_nodes()


@st.cache_resource(show_spinner=False)
def _last_good() -> dict[str, Any]:
    """Últimas lecturas válidas (por proceso), para no parpadear a GRABADO por un fallo aislado."""
    return {}


@st.cache_data(ttl=5, show_spinner=False)
def recent_ticks(product: str):
    """Ticks de los últimos 15 min de un producto (solo en modo EN VIVO), 5 s de caché."""
    return live_client().recent_ticks(product)


def live_snapshot() -> live.LiveSnapshot:
    """Foto viva; cualquier fallo inesperado degrada a GRABADO en lugar de tumbar la página."""
    try:
        return _live_snapshot()
    except Exception as exc:
        return live.LiveSnapshot(
            fetched_at=datetime.now(UTC), status_error=data.describe_error(exc)
        )


@st.cache_data(ttl=5, show_spinner=False)
def _live_snapshot() -> live.LiveSnapshot:
    """Una observación compartida por todas las vistas y sesiones durante 5 s.

    Si ningún puerto CQL acepta TCP, ni siquiera intenta conectar (respuesta inmediata). Si una
    lectura falla, se rellena con la última válida (≤30 s) y queda marcada como reutilizada: el
    modo deja de ser EN VIVO (`data.overall_mode`). Al grabar con un destino de Cassandra no
    aprobado no se sondea ni se conecta: queda en GRABADO con el motivo.
    """
    blocked = data.recording_destination_block()
    if blocked is not None:
        return live.LiveSnapshot(
            fetched_at=datetime.now(UTC),
            status_error=f"no se consulta Cassandra: {blocked}",
            latest_error="destino de Cassandra no aprobado para grabar",
        )
    probe = node_probe()
    if not any(n.reachable for n in probe):
        return live.LiveSnapshot(
            fetched_at=datetime.now(UTC),
            probe=probe,
            status_error=live.no_cql_text(),
            latest_error="ningún puerto CQL responde",
        )
    snap = live_client().observe(probe)
    return live.merge_last_good(snap, _last_good())


def forced_recorded() -> bool:
    if FORCE_KEY not in st.session_state:
        # `bash scripts/dashboard.sh grabado` arranca cada sesión nueva en modo grabado.
        st.session_state[FORCE_KEY] = os.environ.get("CB_DASHBOARD_RECORDED") == "1"
    return bool(st.session_state.get(FORCE_KEY, False))


REFRESH_S = 5  # cada cuánto se refresca la parte viva de una página (cabecera + paneles vivos)
OBSERVATION_KEY = "_cb_observation"


@dataclass(frozen=True)
class Observation:
    """Lo que una página afirma en un ciclo: modo, la observación que lo justifica y la hora de decisión.

    `now` es la ÚNICA hora contra la que se mide la frescura en ese ciclo (cabecera, tarjetas,
    gráfica, flujo): así un umbral no se cruza entre la cabecera y un panel de la misma página.
    """

    mode: data.Mode
    snap: live.LiveSnapshot | None  # None en modo grabado forzado: no se toca la red
    now: datetime
    runs: frozenset[str]  # corridas con estado reciente (`live.live_runs`)
    forced: bool


def observe_now() -> Observation:
    """Una observación nueva (la foto viva sale de la caché de 5 s compartida, si está vigente)."""
    if forced_recorded():
        now = datetime.now(UTC)
        return Observation(live.snapshot_mode(None, now, forced=True), None, now, frozenset(), True)
    snap = live_snapshot()
    now = datetime.now(UTC)  # después de obtener la foto: su edad se mide desde aquí
    mode = live.snapshot_mode(snap, now, forced=False)
    return Observation(mode, snap, now, frozenset(live.live_runs(snap, now)), False)


def observation(*, refresh: bool = False, store: Any = None) -> Observation:
    """La observación vigente de ESTA sesión del navegador.

    Solo el fragmento de cabecera de cada página (`shell.page_top`) pide `refresh=True`, una vez
    por ciclo; los paneles vivos se dibujan dentro de ese mismo fragmento con el mismo objeto, y
    el resto de la página (que solo se dibuja en una ejecución completa, después de la cabecera)
    lee el guardado. No depende de que la caché de 5 s devuelva lo mismo a dos llamadas.
    """
    store = st.session_state if store is None else store
    obs = store.get(OBSERVATION_KEY)
    if refresh or obs is None or obs.forced != forced_recorded():
        obs = observe_now()
        store[OBSERVATION_KEY] = obs
    return obs


def current() -> tuple[data.Mode, live.LiveSnapshot | None]:
    """Modo global y la observación que lo justifica, del ciclo vigente de la sesión."""
    obs = observation()
    return obs.mode, obs.snap
