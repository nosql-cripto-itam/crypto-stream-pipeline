"""Lecturas en vivo del clúster propio: una observación acotada en tiempo y su interpretación.

Contrato de una observación (`LiveClient.observe`):

- **Presupuesto total.** Todo lo que bloquea la página (esperar la sesión, disparar y recoger las
  consultas) cabe en `budget_s`. Las sesiones se abren en un hilo aparte: si la apertura tarda más
  (p. ej. un nodo acepta TCP y nunca completa el saludo CQL), la observación devuelve
  «conectando» y la siguiente recoge la sesión ya abierta.
- **Solo lectura y sin `cb_admin`.** `cb_monitor` lee `collector_status` y metadatos del clúster;
  `cb_analytics`, lecturas puntuales por clave de partición. Nunca un escaneo completo.
- **Al grabar, solo el clúster del proyecto.** Con `CB_DASHBOARD_RECORDING=1` y un destino no
  aprobado (`data.recording_destination_block`), ni el sondeo TCP ni la apertura de sesiones tocan
  la red: el tablero queda en modo grabado y dice por qué.
- **Qué se afirma.** Cada parte (estado, precios, chequeo por nodo, lectura LOCAL_QUORUM) registra
  si tuvo éxito *en esta observación*. Reutilizar la última lectura válida es una decisión aparte
  (`merge_last_good`) y queda marcada; nunca se presenta como una observación exitosa.

Diagnóstico que motivó este diseño (2026-12-11, `LESSONS.md` L14): con el clúster recién
reiniciado, un coordinador distinto cada pocos minutos dejaba de recibir respuestas de sus
réplicas. Las sesiones nuevas fallaban en la autenticación (lectura LOCAL_QUORUM de
`system_auth`) y las ya abiertas agotaban el tiempo en las lecturas que ese nodo coordinaba.
Por eso: round-robin con ejecución especulativa (rodea al coordinador lento) y un presupuesto
total en lugar de plazos por petición que se suman.
"""

from __future__ import annotations

import contextlib
import logging
import socket
import threading
import time
from concurrent.futures import CancelledError, Future, ThreadPoolExecutor, wait
from concurrent.futures import TimeoutError as FutureTimeout
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime, timedelta
from typing import Any

import pandas as pd

from coinbase_pipeline import config
from coinbase_pipeline.store import bucket_start
from dashboard.data import (
    NODES,
    PRODUCTS,
    ROOT,
    TICK_MAX_AGE_S,
    Freshness,
    Mode,
    ModeKind,
    SourceMissing,
    as_utc,
    classify_freshness,
    describe_error,
    human_age,
    overall_mode,
    recording_destination_block,
)

log = logging.getLogger(__name__)

# Presupuestos (s). Justificación y medición en docs/DASHBOARD.md («Presupuestos de latencia»).
OBSERVE_BUDGET_S = 2.0  # todo lo que una observación puede bloquear la página
CONNECT_WAIT_S = 1.0  # cuánto de ese presupuesto se espera a que una sesión nueva abra
CONNECT_TIMEOUT_S = 2.0  # plazo del driver por intento de conexión (en el hilo de fondo)
NODE_CHECK_S = 1.0  # SELECT de system.local coordinado por cada nodo
SPECULATIVE_DELAY_S = 0.3  # tras 300 ms sin respuesta, la misma lectura va a otro coordinador
RETRY_COOLDOWN_S = 5.0  # tras una apertura fallida, no se reintenta antes de esto
GRACE_S = 30.0  # edad máxima de una lectura válida que se puede reutilizar (marcada)
PROBE_TIMEOUT_S = 0.5
RECENT_BUDGET_S = 2.0  # ticks recientes de la gráfica: abrir, consultar y armar la tabla, en total
POINT_READ_S = 2.0  # lectura puntual del explorador de trazas (una fila, clave completa)
# Un `Cluster.shutdown()` normal tarda menos de un segundo (unos pocos con nodos mudos). Pasado
# esto, el cierre se informa como BLOQUEADO y no como algo que se resuelve en el próximo ciclo.
DISPOSE_STALL_S = 15.0
# Ctrl+C NO alcanza: Streamlit solo detiene su servidor y el intérprete espera al hilo retenido
# (no daemon). Cerrar la terminal (SIGHUP) sí lo termina. Medido en
# evidence/review_closure_20261212/streamlit_stall/.
RESTART_TEXT = (
    "reinicia el tablero: cierra la terminal donde corre (Ctrl+C no basta mientras el driver "
    "retiene el hilo; o `kill -9` al proceso de `streamlit run dashboard/app.py`) y vuelve a lanzar "
    "`bash scripts/dashboard.sh vivo`"
)


class Connecting(SourceMissing):
    """La sesión se está abriendo en segundo plano; todavía no hay lectura."""


# ---------------------------------------------------------------------------------------------
# Lo que se observó
# ---------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class NodeProbe:
    name: str
    host: str
    port: int
    reachable: bool
    latency_ms: float | None


@dataclass(frozen=True)
class NodeCheck:
    """Lo que ESTE cliente vio de un nodo. No es su estado en el anillo (eso lo dice nodetool)."""

    name: str
    port: int
    tcp: bool | None = None  # None: no se sondeó
    tcp_ms: float | None = None
    pool: int | None = None  # conexiones CQL autenticadas del driver; None: sin sesión
    query_ms: float | None = None  # SELECT de system.local coordinado por ese nodo
    query_error: str | None = None

    @property
    def verdict(self) -> str:
        """`cql` | `tcp-only` | `tcp` | `no-tcp` | `unknown`. Ver `NODE_TEXT`.

        `tcp`: el puerto acepta conexiones pero el tablero no tiene sesión CQL autenticada, así que
        no se intentó ninguna lectura (no es lo mismo que `tcp-only`, donde la lectura falló).
        """
        if self.query_ms is not None:
            return "cql"
        if self.tcp is False:
            return "no-tcp"
        if self.tcp and self.pool is not None:
            return "tcp-only"
        if self.tcp:
            return "tcp"
        return "unknown"


NODE_TEXT = {
    "cql": "lectura CQL confirmada",
    "tcp-only": "TCP sí · lectura CQL falló",
    "tcp": "TCP disponible · CQL sin verificar",
    "no-tcp": "sin respuesta TCP",
    "unknown": "sin verificar",
}


@dataclass(frozen=True)
class QuorumRead:
    """Resultado de una lectura real a LOCAL_QUORUM en esta observación.

    `ok=True`: el coordinador reunió 2 de 3 réplicas. `ok=False`: el coordinador respondió
    `Unavailable` (él mismo ve menos de 2 réplicas vivas). `ok=None`: no hay prueba en ningún
    sentido (timeout, sin sesión): no se infiere nada de las conexiones del cliente.
    """

    ok: bool | None
    detail: str
    coordinator: str | None = None
    at: datetime | None = None  # cuándo respondió (solo si hubo respuesta)


@dataclass
class LiveSnapshot:
    fetched_at: datetime
    probe: list[NodeProbe] = field(default_factory=list)
    status: dict[str, Any] | None = None
    status_at: datetime | None = (
        None  # cuándo se leyó con éxito (anterior a fetched_at si se reutilizó)
    )
    status_error: str | None = None  # la lectura de estado de ESTA observación falló
    latest: dict[str, dict[str, Any] | None] | None = None
    latest_at: datetime | None = None
    latest_error: str | None = None
    connecting: bool = False
    # Metadatos auxiliares (system.local, peers): su fallo no anula la lectura de estado ni el quórum.
    meta_error: str | None = None
    nodes: list[NodeCheck] = field(default_factory=list)
    quorum: QuorumRead | None = None
    elapsed_ms: float = 0.0

    @property
    def reachable(self) -> bool:
        return any(n.reachable for n in self.probe)

    @property
    def observation_ok(self) -> bool:
        """¿Las dos lecturas de ESTA observación tuvieron éxito?"""
        return self.status_error is None and self.latest_error is None and not self.connecting

    @property
    def reused(self) -> bool:
        return any(
            at is not None and at < self.fetched_at for at in (self.status_at, self.latest_at)
        )

    def failure(self) -> str:
        parts = []
        if self.status_error:
            parts.append(f"estado: {self.status_error}")
        if self.latest_error:
            parts.append(f"precios: {self.latest_error}")
        return "; ".join(parts)


def merge_last_good(
    snap: LiveSnapshot, store: dict[str, Any], grace_s: float = GRACE_S
) -> LiveSnapshot:
    """Guarda lo que esta observación leyó bien y rellena lo que falló con lo último válido.

    Lo reutilizado conserva su marca de lectura (`status_at`/`latest_at`) y el error de la
    observación actual sigue puesto: la interfaz lo rotula como «último conocido», nunca en vivo.
    """
    out = replace(snap)
    for part in ("status", "latest"):
        value, error = getattr(snap, part), getattr(snap, f"{part}_error")
        if value is not None and error is None:
            store[part] = (value, getattr(snap, f"{part}_at"))
            continue
        cached = store.get(part)
        if cached and (snap.fetched_at - cached[1]).total_seconds() <= grace_s:
            setattr(out, part, cached[0])
            setattr(out, f"{part}_at", cached[1])
    return out


# ---------------------------------------------------------------------------------------------
# Interpretación: modo global
# ---------------------------------------------------------------------------------------------


def collector_freshness(snap: LiveSnapshot, now: datetime):
    """Frescura del colector más reciente en `collector_status` (puede haber varios)."""
    rows = (snap.status or {}).get("collectors") or []
    dated = [r for r in rows if r.get("updated_at") is not None]
    if not dated:
        return Freshness.NONE, None, (rows[0] if rows else None)
    row = max(dated, key=lambda r: as_utc(r["updated_at"]))
    state, age = classify_freshness(row["updated_at"], now)
    return state, age, row


def live_runs(snap: LiveSnapshot, now: datetime) -> set[str]:
    """Corridas con estado reciente (≤15 s) en `collector_status`: las únicas que valen como «vivas»."""
    return {
        r["run_id"]
        for r in (snap.status or {}).get("collectors") or []
        if r.get("run_id") and classify_freshness(r.get("updated_at"), now)[0] is Freshness.LIVE
    }


def from_live_run(row: dict[str, Any] | None, runs: set[str]) -> bool:
    """¿El evento declara una corrida y es una de las vivas? Sin `ingest_run_id` no hay prueba."""
    run = (row or {}).get("ingest_run_id")
    return bool(run) and run in runs


def newest_tick(snap: LiveSnapshot, now: datetime, runs: set[str] | None = None):
    """(frescura, edad, fila) del tick más reciente; con `runs`, solo entre los de esas corridas."""
    rows = [r for r in (snap.latest or {}).values() if r and r.get("event_time")]
    if runs is not None:
        rows = [r for r in rows if from_live_run(r, runs)]
    if not rows:
        return Freshness.NONE, None, None
    row = max(rows, key=lambda r: as_utc(r["event_time"]))
    state, age = classify_freshness(row["event_time"], now, TICK_MAX_AGE_S)
    return state, age, row


def tick_status(row: dict[str, Any] | None, runs: set[str], now: datetime) -> tuple[bool, str]:
    """(¿puede rotularse EN VIVO?, motivo si no) para UN evento: reciente Y de una corrida viva.

    Es la misma regla que usa el modo global para el tick más reciente; la vista la aplica a cada
    tarjeta y a cada punto de la gráfica (y además exige que el modo global sea EN VIVO).
    """
    if not row or row.get("event_time") is None:
        return False, "sin dato"
    state, age = classify_freshness(row["event_time"], now, TICK_MAX_AGE_S)
    run = row.get("ingest_run_id")
    if not run:
        return False, "sin corrida registrada"
    if run not in runs:
        return False, f"corrida sin estado reciente ({run})"  # otra corrida o la que paró
    if state is not Freshness.LIVE:
        return False, human_age(age)
    return True, ""


def snapshot_mode(snap: LiveSnapshot | None, now: datetime, *, forced: bool) -> Mode:
    """Modo global a partir de una observación. Toda la regla vive en `data.overall_mode`."""
    if forced or snap is None:
        return overall_mode(
            forced_recorded=True,
            cassandra_ok=False,
            collector=Freshness.NONE,
            newest_tick=Freshness.NONE,
        )
    collector, c_age, _ = collector_freshness(snap, now)
    # EN VIVO necesita un tick reciente QUE DECLARE una corrida con estado reciente. Uno reciente
    # de otra corrida (o sin `ingest_run_id`) se nombra como tal; uno viejo, por su edad.
    own, own_age, _ = newest_tick(snap, now, live_runs(snap, now))
    any_tick, any_age, _ = newest_tick(snap, now)
    if own is Freshness.LIVE:
        tick, t_age, provenance_ok = own, own_age, True
    else:
        tick, t_age, provenance_ok = any_tick, any_age, any_tick is not Freshness.LIVE
    if snap.status is None:
        reason = (
            "abriendo sesión con Cassandra en segundo plano"
            if snap.connecting
            else snap.status_error or no_cql_text()
        )
    else:
        reason = ""
    reused_at = [at for at in (snap.status_at, snap.latest_at) if at and at < snap.fetched_at]
    return overall_mode(
        forced_recorded=False,
        cassandra_ok=snap.status is not None,
        collector=collector,
        newest_tick=tick,
        prices_failed=snap.latest is None and snap.latest_error is not None,
        observation_failed=None if snap.observation_ok else snap.failure() or "conectando",
        reused_age_s=(now - min(reused_at)).total_seconds() if reused_at else None,
        provenance_ok=provenance_ok,
        collector_age_s=c_age,
        tick_age_s=t_age,
        unavailable_reason=reason,
        connecting=snap.connecting and snap.status is None,
    )


# ---------------------------------------------------------------------------------------------
# Sondeo TCP (sin credenciales)
# ---------------------------------------------------------------------------------------------


def hosts_text() -> str:
    """Los puntos de contacto configurados, para mensajes: «127.0.0.1:19041–19043»."""
    hosts = config.hosts()
    names = {h for h, _ in hosts}
    ports = sorted(p for _, p in hosts)
    if len(names) == 1 and len(ports) > 1 and ports == list(range(ports[0], ports[-1] + 1)):
        return f"{next(iter(names))}:{ports[0]}–{ports[-1]}"
    return ", ".join(f"{h}:{p}" for h, p in hosts)


def no_cql_text() -> str:
    return f"ningún puerto CQL responde en {hosts_text()}"


def probe_nodes(timeout: float = PROBE_TIMEOUT_S) -> list[NodeProbe]:
    """¿Acepta conexiones el puerto CQL de cada nodo? En paralelo: ≤ `timeout` en total.

    Es la señal más barata disponible: un puerto abierto no prueba que el nodo atienda CQL ni
    que esté `UN` en el anillo (L14), y así se rotula en la interfaz. Al grabar con un destino no
    aprobado no se abre ningún socket: todos quedan como inalcanzables.
    """
    if recording_destination_block() is not None:
        return [NodeProbe(name, "?", 0, False, None) for name in NODES]
    try:
        targets = config.hosts()
    except ValueError:  # CB_CASSANDRA_HOSTS mal formado: se trata como inalcanzable
        return [NodeProbe(name, "?", 0, False, None) for name in NODES]

    def one(name: str, host: str, port: int) -> NodeProbe:
        started = time.perf_counter()
        try:
            with socket.create_connection((host, port), timeout=timeout):
                return NodeProbe(name, host, port, True, (time.perf_counter() - started) * 1000)
        except OSError:
            return NodeProbe(name, host, port, False, None)

    pairs = list(zip(NODES, targets, strict=False))
    with ThreadPoolExecutor(max_workers=max(1, len(pairs))) as pool:
        return list(pool.map(lambda nt: one(nt[0], *nt[1]), pairs))


# ---------------------------------------------------------------------------------------------
# Cliente
# ---------------------------------------------------------------------------------------------

_STATUS_CQL = (
    "SELECT collector_id, run_id, updated_at, received, valid, rejected, written, pending, "
    f"queue_depth, reconnects FROM {config.KEYSPACE}.collector_status"
)
_LATEST_CQL = (
    "SELECT product_id, event_time, trade_id, price, best_bid, best_ask, received_at, "
    f"ingest_run_id FROM {config.KEYSPACE}.ticks_by_product_bucket "
    "WHERE product_id = %s AND bucket_start = %s LIMIT 1"
)


class LiveClient:
    """Sesiones de solo lectura reutilizables (una por rol). Nunca usa `cb_admin`.

    Ciclo de vida (todo el estado se cambia bajo `_lock`):

    - **Apertura** en un hilo de fondo; quien la pide espera como mucho lo que le quede de
      presupuesto. Una apertura fallida no deja hilos ni sockets y bloquea reintentos durante
      `cooldown_s`, para que el refresco de 5 s no martille al clúster.
    - **Retiro** de una sesión rota: sale de servicio de inmediato (ninguna lectura la vuelve a
      recibir) y su `Cluster.shutdown()`, que puede tardar, corre en ese mismo ejecutor de fondo.
      Como mucho UNA tarea de fondo por rol (abrir o cerrar): mientras la sesión retirada se
      cierra, ese rol no abre otra. Así los fallos repetidos no acumulan cierres pendientes y el
      refresco nunca espera a un cierre.
    - **Cierre bloqueado**: Python no puede interrumpir un `shutdown()` del driver que ya empezó.
      Si tarda más de `dispose_stall_s`, el rol queda DESHABILITADO (lo dice el error, con la
      instrucción de reinicio) en vez de anunciar que se reabre en el próximo ciclo. No se abre otra
      sesión encima: el trabajo de fondo sigue acotado (como mucho un hilo retenido por rol). Si el
      cierre termina al fin, el rol se recupera solo. El modo grabado no depende de nada de esto.
    - **Gráfica** (`recent_ticks`): en su propio hilo, una sola a la vez; la página espera como
      mucho el presupuesto y un resultado tardío se descarta.
    - **Cierre del cliente** (`close`): marca el cliente como cerrado, retira todo y no acepta más
      aperturas. Una apertura encolada que empieza después ni siquiera conecta; una que termina
      después no se publica: se cierra ahí mismo.
    """

    ROLES = ("monitor", "analytics")
    # Errores que invalidan la sesión: se retira y se vuelve a abrir (con enfriamiento).
    _RESET_ON = frozenset({"NoHostAvailable", "AuthenticationFailed", "ConnectionShutdown"})

    def __init__(
        self,
        *,
        connect_timeout: float = CONNECT_TIMEOUT_S,
        cooldown_s: float = RETRY_COOLDOWN_S,
        dispose_stall_s: float = DISPOSE_STALL_S,
    ) -> None:
        self.connect_timeout = connect_timeout
        self.cooldown_s = cooldown_s
        self.dispose_stall_s = dispose_stall_s
        self._lock = threading.Lock()
        # Un trabajador por rol: alcanza porque cada rol tiene como mucho una tarea de fondo.
        self._executor = ThreadPoolExecutor(
            max_workers=len(self.ROLES), thread_name_prefix="cb-open"
        )
        # La gráfica va aparte (no rompe «una tarea por rol» de arriba) y de a una.
        self._chart_pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="cb-chart")
        self._chart_job: Future | None = None
        self._chart_deadline = 0.0  # plazo de la gráfica en curso (de la sesión que la pidió)
        self._clusters: dict[str, Any] = {}
        self._sessions: dict[str, Any] = {}
        self._opening: dict[str, Future] = {}
        self._opening_at: dict[str, float] = {}  # rol → inicio monotónico de la apertura
        self._disposing: dict[str, tuple[Future, float]] = {}  # rol → (cierre, inicio monotónico)
        self._failed: dict[str, tuple[float, str]] = {}
        self._closed = False
        config.load_dotenv(ROOT / ".env")

    # --- ciclo de vida de las sesiones ----------------------------------------------------------

    def _start(self, role: str) -> Future | None:
        """Devuelve la apertura en curso (o la inicia). None si ya hay sesión. Nunca bloquea."""
        if role not in self.ROLES:
            raise ValueError(f"rol no permitido en el dashboard: {role}")
        with self._lock:
            if self._closed:
                raise SourceMissing("cliente en vivo cerrado")
            if role in self._sessions:
                return None
            if role in self._opening:
                elapsed = time.monotonic() - self._opening_at[role]
                if elapsed > self._open_stall_s():
                    raise SourceMissing(self._stalled_text(role, "la apertura", elapsed))
                return self._opening[role]
            if role in self._disposing:
                raise SourceMissing(self._disposing_text(role))
            failed = self._failed.get(role)
            if failed and time.monotonic() - failed[0] < self.cooldown_s:
                raise SourceMissing(failed[1])
            try:
                user, password = config.credentials(role)
            except SystemExit as exc:  # config.credentials avisa con SystemExit
                raise SourceMissing(str(exc)) from None
            future = self._executor.submit(self._open, role, user, password)
            self._opening[role] = future
            self._opening_at[role] = time.monotonic()
            return future

    def _open_stall_s(self) -> float:
        """Una apertura sana termina (bien o mal) en unos pocos plazos de conexión del driver; la
        misma tarea puede además cerrar un Cluster a medio abrir, que es lo que puede colgarse."""
        return 3 * self.connect_timeout + self.dispose_stall_s

    def _end_opening(self, role: str) -> None:
        """Saca el rol de `_opening` (se llama con `_lock`)."""
        self._opening.pop(role, None)
        self._opening_at.pop(role, None)

    @staticmethod
    def _stalled_text(role: str, what: str, elapsed: float) -> str:
        return (
            f"{what} de la sesión de cb_{role} lleva {elapsed:.0f} s sin que el driver devuelva el "
            "control: la lectura en vivo de este rol queda deshabilitada (el modo grabado no "
            f"cambia). Se recupera sola si el driver termina; si no, {RESTART_TEXT}"
        )

    def _disposing_text(self, role: str) -> str:
        """Por qué el rol no abre mientras su sesión anterior se cierra (se llama con `_lock`)."""
        elapsed = time.monotonic() - self._disposing[role][1]
        if elapsed < self.dispose_stall_s:
            return (
                f"cerrando la sesión anterior de cb_{role} (hace {elapsed:.0f} s); se reabre "
                "cuando el driver termine de cerrarla"
            )
        return self._stalled_text(role, "el cierre anterior", elapsed)

    def _open(self, role: str, user: str, password: str) -> None:
        with self._lock:
            if self._closed:  # encolada antes de close() y empezada después: ni se intenta
                self._end_opening(role)
                raise SourceMissing("cliente en vivo cerrado")
        try:
            cluster, session = self._connect(user, password)
        except Exception as exc:
            message = describe_error(exc)
            log.warning("no se pudo abrir la sesión de cb_%s: %r", role, exc)
            with self._lock:
                self._failed[role] = (time.monotonic(), message)
                self._end_opening(role)
            raise SourceMissing(message) from None
        with self._lock:
            late = self._closed  # se cerró el cliente mientras se abría: no se publica
            if not late:
                self._clusters[role], self._sessions[role] = cluster, session
                self._failed.pop(role, None)
                self._end_opening(role)
        if late:
            # En este mismo hilo de fondo (no es una tarea más). El rol sigue en `_opening` hasta
            # que el driver termina de cerrar: `close()` no informa «todo cerrado» antes de tiempo.
            try:
                _shutdown_quietly(cluster)
            finally:
                with self._lock:
                    self._end_opening(role)
            raise SourceMissing("cliente en vivo cerrado")

    def session(self, role: str, wait: float = CONNECT_WAIT_S):
        """Sesión del rol, esperando como mucho `wait` s. `Connecting` si aún se está abriendo."""
        future = self._start(role)
        if future is not None:
            try:
                future.result(timeout=max(0.0, wait))
            except FutureTimeout:
                raise Connecting("abriendo sesión con Cassandra (en segundo plano)") from None
            except SourceMissing:
                pass  # el motivo queda en _failed y se informa abajo
        with self._lock:
            if role in self._sessions:
                return self._sessions[role]
            failed = self._failed.get(role)
        raise SourceMissing(failed[1] if failed else "sin sesión")

    def _connect(self, user: str, password: str):
        """Como `store.connect`, pero para lecturas de un tablero, no para ingesta.

        Sin token-aware y con ejecución especulativa: si un coordinador no responde en 300 ms, la
        misma lectura idempotente va al siguiente nodo. La consistencia no cambia. Sin metadatos de
        esquema ni de tokens: el tablero no los usa y descargarlos alarga cada conexión. Al grabar
        con un destino no aprobado se rechaza antes de crear el `Cluster` (ni un socket).
        """
        blocked = recording_destination_block()
        if blocked is not None:
            raise SourceMissing(blocked)
        from cassandra import ConsistencyLevel
        from cassandra.auth import PlainTextAuthProvider
        from cassandra.cluster import EXEC_PROFILE_DEFAULT, Cluster, ExecutionProfile
        from cassandra.connection import DefaultEndPoint
        from cassandra.policies import (
            ConstantSpeculativeExecutionPolicy,
            DCAwareRoundRobinPolicy,
            ExponentialReconnectionPolicy,
        )

        profile = ExecutionProfile(
            load_balancing_policy=DCAwareRoundRobinPolicy(local_dc="dc1"),
            speculative_execution_policy=ConstantSpeculativeExecutionPolicy(SPECULATIVE_DELAY_S, 2),
            consistency_level=ConsistencyLevel.LOCAL_QUORUM,
            request_timeout=OBSERVE_BUDGET_S,
        )
        cluster = Cluster(
            contact_points=[DefaultEndPoint(h, p) for h, p in config.hosts()],
            auth_provider=PlainTextAuthProvider(user, password),
            execution_profiles={EXEC_PROFILE_DEFAULT: profile},
            connect_timeout=self.connect_timeout,
            control_connection_timeout=self.connect_timeout,
            # Un nodo que vuelve se reincorpora en segundos, no en los 10 min del valor por omisión.
            reconnection_policy=ExponentialReconnectionPolicy(1.0, 10.0),
            schema_metadata_enabled=False,
            token_metadata_enabled=False,
            protocol_version=5,
        )
        try:
            return cluster, cluster.connect()
        except BaseException:
            # El driver 3.30.1 ya cierra el Cluster si falla la conexión de control (medido: 6
            # intentos fallidos, 0 hilos y 0 descriptores de más). Esto cubre un fallo posterior.
            with contextlib.suppress(Exception):
                cluster.shutdown()
            raise

    def _retire(self, role: str, session: Any = None) -> None:
        """Saca la sesión de servicio YA y la cierra en segundo plano. Nunca bloquea.

        Con `session`, solo si sigue siendo la publicada: un fallo tardío de una sesión ya retirada
        no tumba a la que la reemplazó.
        """
        with self._lock:
            if session is not None and self._sessions.get(role) is not session:
                return
            cluster = self._clusters.pop(role, None)
            self._sessions.pop(role, None)
            if cluster is None or role in self._disposing:
                return
            try:
                future = self._executor.submit(self._dispose, role, cluster)
                self._disposing[role] = (future, time.monotonic())
            except RuntimeError:  # ejecutor ya apagado: no debería pasar (close retira antes)
                threading.Thread(target=_shutdown_quietly, args=(cluster,), daemon=True).start()

    def _dispose(self, role: str, cluster: Any) -> None:
        try:
            _shutdown_quietly(cluster)
        finally:
            with self._lock:
                self._disposing.pop(role, None)

    def reset(self, role: str | None = None) -> None:
        """Retira la sesión de un rol (o todas). El cierre del driver va en segundo plano."""
        for name in [role] if role else list(self.ROLES):
            self._retire(name)

    def close(self, wait_s: float = 0.0) -> bool:
        """Cierre definitivo, idempotente. Espera como mucho `wait_s` a los cierres pendientes.

        Devuelve si quedó todo cerrado. No cancela tareas encoladas: una apertura en curso termina
        y se cierra sola (ve `_closed`), y un cierre pendiente no se pierde.
        """
        with self._lock:
            self._closed = True
        self.reset()
        with self._lock:
            pending = list(self._opening.values()) + [f for f, _ in self._disposing.values()]
            if self._chart_job is not None:
                pending.append(self._chart_job)
        self._executor.shutdown(wait=False, cancel_futures=False)
        self._chart_pool.shutdown(wait=False, cancel_futures=True)
        if wait_s > 0 and pending:
            wait(pending, timeout=wait_s)
        with self._lock:
            chart_busy = self._chart_job is not None and not self._chart_job.done()
            return not (self._opening or self._disposing or self._clusters or chart_busy)

    def _note_failure(self, role: str, exc: BaseException, session: Any = None) -> str:
        log.warning("lectura en vivo como cb_%s falló: %r", role, exc)
        exc = _unwrap_unavailable(exc)  # quórum insuficiente: la sesión sirve, no se retira
        if type(exc).__name__ in self._RESET_ON:
            self._retire(role, session)
        return describe_error(exc)

    # --- la observación ---------------------------------------------------------------------------

    def observe(
        self,
        probe: list[NodeProbe] | None = None,
        *,
        budget_s: float = OBSERVE_BUDGET_S,
        connect_wait_s: float = CONNECT_WAIT_S,
    ) -> LiveSnapshot:
        """Una observación completa del estado vivo en ≤ `budget_s` (más unos ms de holgura)."""
        from cassandra.query import SimpleStatement

        started = time.monotonic()
        deadline = started + budget_s
        snap = LiveSnapshot(fetched_at=datetime.now(UTC), probe=list(probe or []))

        def remaining() -> float:
            return max(0.05, deadline - time.monotonic())

        # 1. Sesiones: se piden las dos antes de esperar a cualquiera, así abren en paralelo.
        sessions: dict[str, Any] = {}
        errors: dict[str, str] = {}
        waiting = False  # ¿esta observación inició alguna apertura?
        for role in self.ROLES:
            try:
                with self._lock:
                    # Tras un fallo, los reintentos van en segundo plano sin bloquear la página.
                    eligible = role not in self._opening and role not in self._failed
                waiting |= self._start(role) is not None and eligible
            except SourceMissing as exc:
                errors[role] = str(exc)
        # Una sola ventana de espera compartida por los dos roles, y solo si la apertura empezó
        # ahora sin fallos previos (primera carga): si venía en curso o ya falló, no se espera.
        wait_until = min(started + connect_wait_s, deadline) if waiting else started
        for role in self.ROLES:
            if role in errors:
                continue
            try:
                sessions[role] = self.session(role, wait=wait_until - time.monotonic())
            except Connecting as exc:
                snap.connecting = True
                errors[role] = str(exc)
            except SourceMissing as exc:
                errors[role] = str(exc)
        snap.status_error = errors.get("monitor")
        snap.latest_error = errors.get("analytics")

        def statement(cql: str) -> SimpleStatement:
            # SimpleStatement idempotente: habilita la ejecución especulativa y evita el
            # `prepare`, que no la admite y podía colgarse en un coordinador lento.
            return SimpleStatement(cql, is_idempotent=True)

        # 2. Disparar todo lo independiente a la vez.
        mon, ana = sessions.get("monitor"), sessions.get("analytics")
        pending: dict[str, Any] = {}
        node_futures: dict[Any, Any] = {}
        if mon is not None:
            pending["status"] = mon.execute_async(statement(_STATUS_CQL), timeout=remaining())
            pending["local"] = mon.execute_async(
                statement("SELECT release_version, data_center, cluster_name FROM system.local"),
                timeout=remaining(),
            )
            pending["peers"] = mon.execute_async(
                statement("SELECT peer FROM system.peers_v2"), timeout=remaining()
            )
            for host in mon.cluster.metadata.all_hosts():
                # Coordinado por ESE nodo: prueba que atiende CQL a este cliente ahora mismo.
                node_futures[host] = (
                    time.monotonic(),
                    mon.execute_async(
                        statement("SELECT release_version FROM system.local"),
                        host=host,
                        timeout=min(NODE_CHECK_S, remaining()),
                    ),
                )
        current = bucket_start(snap.fetched_at)
        latest_futures = {}
        if ana is not None:
            for product in PRODUCTS:
                latest_futures[product] = ana.execute_async(
                    statement(_LATEST_CQL), (product, current), timeout=remaining()
                )

        # 3. Recoger. Cada futuro trae su propio plazo, así que esto no excede el presupuesto.
        if mon is not None:
            snap.status, snap.status_error, snap.quorum, snap.meta_error = self._collect_status(
                pending, mon
            )
            if snap.status is not None:
                snap.status_at = snap.fetched_at
            snap.nodes = self._collect_nodes(node_futures, mon, snap.probe)
        else:
            snap.nodes = [NodeCheck(p.name, p.port, p.reachable, p.latency_ms) for p in snap.probe]
        if ana is not None:
            snap.latest, snap.latest_error, quorum = self._collect_latest(
                latest_futures, ana, current, remaining, statement
            )
            if snap.latest is not None:
                snap.latest_at = snap.fetched_at
            if snap.quorum is None or snap.quorum.ok is None:
                snap.quorum = quorum or snap.quorum
        if snap.quorum is None:
            snap.quorum = QuorumRead(None, "sin lectura LOCAL_QUORUM en esta observación")
        snap.elapsed_ms = (time.monotonic() - started) * 1000
        return snap

    def _collect_status(self, pending, session):
        """(estado, error, quórum, error de metadatos).

        La lectura replicada (`collector_status` a LOCAL_QUORUM) decide el estado y el veredicto
        de quórum. `system.local` y `peers` son auxiliares (tablas locales del coordinador): si
        fallan después, el estado y el quórum ya observados se conservan y el fallo se informa
        aparte; nunca se convierten en «quórum sin verificar» ni en «Unavailable».
        """
        try:
            rows = [r._asdict() for r in pending["status"].result()]
        except Exception as exc:
            quorum = (
                QuorumRead(False, "el coordinador respondió Unavailable: menos de 2 réplicas vivas")
                if type(_unwrap_unavailable(exc)).__name__ == "Unavailable"
                else QuorumRead(None, f"sin verificar: {describe_error(exc)}")
            )
            return None, self._note_failure("monitor", exc, session), quorum, None
        quorum = QuorumRead(
            True,
            "lectura de collector_status a LOCAL_QUORUM",
            _host_label(pending["status"]),
            at=datetime.now(UTC),
        )
        status: dict[str, Any] = {
            "collectors": rows,
            "release_version": None,  # None = no se supo en esta observación (no «vacío»)
            "data_center": None,
            "cluster_name": None,
            "peers": None,
        }
        meta_errors = []
        try:
            local = pending["local"].result().one()
            status.update(
                release_version=local.release_version,
                data_center=local.data_center,
                cluster_name=local.cluster_name,
            )
        except Exception as exc:
            meta_errors.append(f"system.local: {self._note_failure('monitor', exc, session)}")
        try:
            status["peers"] = len(list(pending["peers"].result()))
        except Exception as exc:
            meta_errors.append(f"system.peers_v2: {self._note_failure('monitor', exc, session)}")
        pools = session.get_pool_state()
        status["driver_hosts"] = [
            (str(h.endpoint), bool(h.is_up), int((pools.get(h) or {}).get("open_count", 0)))
            for h in session.cluster.metadata.all_hosts()
        ]
        return status, None, quorum, "; ".join(meta_errors) or None

    def _collect_nodes(self, node_futures, session, probe: list[NodeProbe]) -> list[NodeCheck]:
        pools = session.get_pool_state()
        by_port: dict[int, dict[str, Any]] = {}
        for host, (sent, future) in node_futures.items():
            entry: dict[str, Any] = {"pool": int((pools.get(host) or {}).get("open_count", 0))}
            try:
                future.result()
                entry["query_ms"] = (time.monotonic() - sent) * 1000
            except Exception as exc:
                entry["query_error"] = describe_error(exc)
            by_port[host.endpoint.port] = entry
        out = []
        for p in probe:
            seen = by_port.get(p.port, {"pool": 0})
            out.append(NodeCheck(p.name, p.port, p.reachable, p.latency_ms, **seen))
        return out

    def _collect_latest(self, futures, session, current, remaining, statement):
        out: dict[str, dict[str, Any] | None] = {}
        quorum = None
        retry = {}
        try:
            for product, future in futures.items():
                row = future.result().one()
                if quorum is None:
                    quorum = QuorumRead(
                        True,
                        "lectura de ticks a LOCAL_QUORUM",
                        _host_label(future),
                        at=datetime.now(UTC),
                    )
                if row is not None:
                    out[product] = dict(row._asdict(), bucket_start=current)
                else:
                    # Recién empezada la cubeta puede estar vacía: se mira la anterior.
                    previous = current - timedelta(minutes=15)
                    retry[product] = (
                        previous,
                        session.execute_async(
                            statement(_LATEST_CQL), (product, previous), timeout=remaining()
                        ),
                    )
            for product, (previous, future) in retry.items():
                row = future.result().one()
                out[product] = dict(row._asdict(), bucket_start=previous) if row else None
        except Exception as exc:
            if type(_unwrap_unavailable(exc)).__name__ == "Unavailable":
                quorum = QuorumRead(
                    False, "el coordinador respondió Unavailable: menos de 2 réplicas vivas"
                )
            return None, self._note_failure("analytics", exc, session), quorum
        return out, None, quorum

    # --- lecturas bajo demanda (solo en modo EN VIVO / explorador) ------------------------------

    def recent_ticks(
        self,
        product: str,
        minutes: int = 15,
        limit: int = 30000,
        *,
        budget_s: float = RECENT_BUDGET_S,
    ) -> tuple[pd.DataFrame, bool]:
        """Ticks de UN producto en los últimos `minutes`, con su `ingest_run_id`, en ≤ `budget_s`.

        Rango por `event_time` en ≤2 particiones (cubeta actual y anterior), las dos a la vez.
        `limit` es solo un tope de seguridad (~30 min de BTC a 15 ev/s); devuelve si se alcanzó.

        Plazo de punta a punta para TODO (esperar la sesión, consultar, armar la tabla, convertir
        las horas y ordenar): el trabajo corre en el hilo de la gráfica y la página espera como
        mucho `budget_s`. Si se agota se lanza `SourceMissing` y la vista degrada solo la gráfica;
        el trabajo tardío se abandona en el siguiente control de plazo y su resultado se descarta.
        Una sola gráfica a la vez (dos sesiones del navegador pueden pedir productos distintos al
        mismo tiempo): si hay otra dentro de su plazo, esta la espera dentro del suyo y luego corre;
        si la otra ya pasó su plazo y sigue (trabajo abandonado), esta falla en el acto sin encolar.
        Un pedido cuyo plazo venció mientras esperaba no envía trabajo nuevo (C03): se mira el plazo
        al volver de la espera, después de mirar la gráfica anterior y justo antes de encolar, y al
        empezar el trabajo, antes de cualquier CQL (o de pedir la sesión).
        """
        deadline = time.monotonic() + budget_s
        over = f"la lectura de ticks recientes superó su presupuesto de {budget_s:.0f} s"
        while True:
            with self._lock:
                if self._closed:
                    raise SourceMissing("cliente en vivo cerrado")
                if time.monotonic() >= deadline:  # justo antes de encolar: plazo vencido, nada
                    raise SourceMissing(over + "; no se envió ninguna consulta")
                current = self._chart_job
                if current is None or current.done():
                    # `done()` toma el candado interno del Future y puede tardar: otra vez el
                    # plazo, ya sin nada entre esta lectura y el envío (C03 residual).
                    if time.monotonic() >= deadline:
                        raise SourceMissing(over + "; no se envió ninguna consulta")
                    job = self._chart_pool.submit(
                        self._recent_ticks, product, minutes, limit, deadline
                    )
                    self._chart_job, self._chart_deadline = job, deadline
                    break
                if time.monotonic() > self._chart_deadline:
                    raise SourceMissing(
                        "la gráfica anterior pasó su plazo y sigue terminando en segundo plano; "
                        "esta no se encola (se reintenta en el próximo ciclo)"
                    )
            left = deadline - time.monotonic()
            if left <= 0:
                raise SourceMissing(over + " esperando la gráfica de otra sesión")
            wait([current], timeout=left)
            if time.monotonic() >= deadline:  # la otra terminó (o no) cuando este ya venció
                raise SourceMissing(over + " esperando la gráfica de otra sesión")
        try:
            return job.result(timeout=max(0.0, deadline - time.monotonic()))
        except (FutureTimeout, _OverBudget):
            raise SourceMissing(over) from None
        except CancelledError:  # close() la canceló antes de que empezara
            raise SourceMissing("cliente en vivo cerrado") from None

    def _recent_ticks(
        self, product: str, minutes: int, limit: int, deadline: float
    ) -> tuple[pd.DataFrame, bool]:
        from cassandra.query import SimpleStatement

        def remaining() -> float:
            return max(0.05, deadline - time.monotonic())

        def check() -> None:
            if time.monotonic() >= deadline:
                raise _OverBudget

        check()  # encolado a tiempo pero empezado tarde: ni sesión ni CQL
        now = datetime.now(UTC)
        since = now - timedelta(minutes=minutes)
        current = bucket_start(now)
        session = self.session("analytics", wait=min(CONNECT_WAIT_S, remaining()))
        check()  # esperar la sesión puede consumir el plazo (remaining() nunca baja de 0.05 s)
        cql = SimpleStatement(
            "SELECT event_time, trade_id, price, best_bid, best_ask, ingest_run_id "
            f"FROM {config.KEYSPACE}.ticks_by_product_bucket "
            "WHERE product_id = %s AND bucket_start = %s AND event_time >= %s LIMIT %s",
            is_idempotent=True,
            fetch_size=None,
        )
        rows, capped = [], False
        try:
            futures = [
                session.execute_async(cql, (product, b, since, limit), timeout=remaining())
                for b in (current, current - timedelta(minutes=15))
            ]
            for future in futures:
                part = []
                for i, r in enumerate(future.result()):
                    # Cada 100 filas: el costo de mirar el reloj es despreciable y, aun con una
                    # materialización patológicamente lenta, el exceso queda en décimas de segundo.
                    if i % 100 == 0:
                        check()
                    part.append(r._asdict())
                capped |= len(part) >= limit
                rows += part
            check()
            frame = pd.DataFrame(rows)
            check()
            if not frame.empty:
                frame["event_time"] = pd.to_datetime(frame["event_time"]).dt.tz_localize("UTC")
                check()
                frame = frame.sort_values("event_time")
            check()  # una tabla lista pero tardía tampoco se entrega
        except _OverBudget:
            raise
        except Exception as exc:
            raise SourceMissing(self._note_failure("analytics", exc, session)) from None
        return frame, capped

    def tick(self, product: str, trade_id: int, event_time_iso: str) -> dict[str, Any] | None:
        """Lectura puntual con la clave primaria completa (requiere conocer `event_time`)."""
        from cassandra.query import SimpleStatement

        event_time = datetime.fromisoformat(event_time_iso.replace("Z", "+00:00"))
        session = self.session("analytics")
        cql = SimpleStatement(
            "SELECT product_id, bucket_start, event_time, trade_id, event_time_us, price, "
            "received_at, connection, ingest_run_id, raw_json "
            f"FROM {config.KEYSPACE}.ticks_by_product_bucket "
            "WHERE product_id = %s AND bucket_start = %s AND event_time = %s AND trade_id = %s",
            is_idempotent=True,
        )
        try:
            row = session.execute(
                cql, (product, bucket_start(event_time), event_time, trade_id), timeout=POINT_READ_S
            ).one()
        except Exception as exc:
            raise SourceMissing(self._note_failure("analytics", exc, session)) from None
        return row._asdict() if row else None


class _OverBudget(Exception):
    """Se agotó el plazo de punta a punta de una lectura bajo demanda."""


def _unwrap_unavailable(exc: BaseException) -> BaseException:
    """El `Unavailable` que el driver envuelve en `NoHostAvailable`, si es lo único que hay.

    Con la política de reintento por omisión, un `Unavailable` se reintenta en el siguiente host;
    si no queda ninguno, el driver lanza `NoHostAvailable({host: Unavailable})`. Es la misma
    respuesta negativa de quórum, no una sesión rota: se trata como `Unavailable`.
    """
    errors = getattr(exc, "errors", None)
    if type(exc).__name__ == "NoHostAvailable" and isinstance(errors, dict) and errors:
        inner = list(errors.values())
        if all(type(e).__name__ == "Unavailable" for e in inner):
            return inner[0]
    return exc


def _shutdown_quietly(cluster: Any) -> None:
    with contextlib.suppress(Exception):  # cerrar una sesión rota no debe fallar
        cluster.shutdown()


def _host_label(future) -> str | None:
    host = getattr(future, "coordinator_host", None)
    if host is None:
        return None
    port = getattr(getattr(host, "endpoint", None), "port", None) or str(host).rsplit(":", 1)[-1]
    return f"puerto {port}"


def node_name(port: int) -> str:
    for name, (_, p) in zip(NODES, config.hosts(), strict=False):
        if p == port:
            return name
    return f"puerto {port}"


__all__ = [
    "GRACE_S",
    "NODE_TEXT",
    "Connecting",
    "LiveClient",
    "LiveSnapshot",
    "ModeKind",
    "NodeCheck",
    "NodeProbe",
    "QuorumRead",
    "collector_freshness",
    "from_live_run",
    "human_age",
    "live_runs",
    "merge_last_good",
    "newest_tick",
    "probe_nodes",
    "snapshot_mode",
    "tick_status",
]
