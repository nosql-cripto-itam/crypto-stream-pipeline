"""Validación y normalización de los mensajes `ticker` y `heartbeat` de Coinbase Exchange.

Principios:
- Nunca se sintetiza un campo de origen: si falta algo obligatorio, el mensaje se rechaza con
  motivos explícitos; si falta algo opcional documentado, queda en `None`.
- Los precios y volúmenes se leen como `Decimal` desde la cadena original. Un `float` JSON se
  rechaza porque ya perdió precisión antes de llegar aquí.
- Los campos no documentados no invalidan el mensaje (Coinbase puede agregar campos en cualquier
  momento), pero se reportan; el payload crudo se conserva aparte en el diario.
"""

from __future__ import annotations

import json
import re
from collections.abc import Collection, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any

EPOCH = datetime(1970, 1, 1, tzinfo=UTC)

# Sin estos campos el evento no tiene identidad (product_id, trade_id), precio, libro mínimo ni
# tiempo, así que no sirve para ninguna etapa posterior.
REQUIRED_FIELDS: tuple[str, ...] = (
    "type",
    "sequence",
    "product_id",
    "price",
    "best_bid",
    "best_ask",
    "side",
    "time",
    "trade_id",
    "last_size",
)
# Documentados por Coinbase, pero no condicionan la identidad ni el análisis base. Si faltan,
# el valor queda en None (no se rellena con cero).
OPTIONAL_FIELDS: tuple[str, ...] = (
    "open_24h",
    "volume_24h",
    "low_24h",
    "high_24h",
    "volume_30d",
    "best_bid_size",
    "best_ask_size",
)
DOCUMENTED_FIELDS = frozenset(REQUIRED_FIELDS) | frozenset(OPTIONAL_FIELDS)

# Solo dígitos ASCII y un punto decimal: descarta "nan", "inf", exponentes, signos, espacios y
# "1_0", que `Decimal()` aceptaría. Se usa [0-9] y no \d porque \d también casa dígitos Unicode
# (p. ej. árabe-índicos) que `Decimal()` convierte sin avisar. Coinbase envía los montos como
# cadenas decimales planas.
_DECIMAL_RE = re.compile(r"[0-9]{1,30}(\.[0-9]{1,30})?")
_PRODUCT_RE = re.compile(r"[A-Z0-9]{1,15}-[A-Z0-9]{1,15}")
# Forma canónica de `time` (`2026-11-23T15:51:34.854924Z`). `fromisoformat` es demasiado permisivo
# (fechas de semana, formatos compactos, "+0100", minúsculas) y recorta en silencio los
# nanosegundos; si Coinbase cambiara el formato, preferimos un rechazo visible a una lectura dudosa.
# La zona es opcional aquí solo para que un tiempo ingenuo se reporte como `naive_time`.
_TIME_RE = re.compile(
    r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(\.[0-9]{1,6})?(Z|[+-][0-9]{2}:[0-9]{2})?"
)
_SIDE_RE = re.compile(r"[a-z]{1,10}")
# Máximo de un `bigint` de Cassandra: un id mayor no podría persistirse.
_MAX_ID = 2**63 - 1
_ONE_MICROSECOND = timedelta(microseconds=1)


class InvalidMessage(ValueError):
    """Mensaje rechazado. `reasons` son códigos estables, aptos para contar y agrupar."""

    def __init__(self, reasons: Collection[str]) -> None:
        self.reasons: tuple[str, ...] = tuple(reasons)
        super().__init__(", ".join(self.reasons))


@dataclass(frozen=True, slots=True)
class Ticker:
    product_id: str
    trade_id: int
    sequence: int
    event_time: datetime  # siempre con zona horaria UTC
    event_time_us: int  # microsegundos desde epoch; `timestamp` de Cassandra solo guarda ms
    price: Decimal
    best_bid: Decimal
    best_ask: Decimal
    last_size: Decimal
    side: str
    open_24h: Decimal | None
    volume_24h: Decimal | None
    low_24h: Decimal | None
    high_24h: Decimal | None
    volume_30d: Decimal | None
    best_bid_size: Decimal | None
    best_ask_size: Decimal | None
    # Claves del mensaje que Coinbase no documenta (se preservan en el payload crudo).
    extra_fields: tuple[str, ...]
    # Atributos reales del evento sin contar `type`, que es solo el discriminador del protocolo.
    attribute_count: int


@dataclass(frozen=True, slots=True)
class Heartbeat:
    product_id: str
    sequence: int
    last_trade_id: int
    event_time: datetime


def load_message(raw: str | bytes) -> dict[str, Any]:
    """Decodifica un frame; solo acepta un objeto JSON."""
    try:
        obj = json.loads(raw)
    # ValueError cubre JSONDecodeError, UnicodeDecodeError y el límite de dígitos de enteros
    # enormes (que lanza un ValueError a secas, no un JSONDecodeError).
    except (ValueError, RecursionError):
        raise InvalidMessage(["invalid_json"]) from None
    if not isinstance(obj, dict):
        raise InvalidMessage(["not_an_object"])
    return obj


def _decimal(msg: Mapping[str, Any], key: str, issues: list[str], *, positive: bool = False):
    value = msg.get(key)
    if not isinstance(value, str) or not _DECIMAL_RE.fullmatch(value):
        issues.append(f"invalid_decimal:{key}")
        return None
    number = Decimal(value)
    if positive and number <= 0:
        issues.append(f"non_positive:{key}")
        return None
    return number


def _integer(msg: Mapping[str, Any], key: str, issues: list[str]) -> int:
    value = msg.get(key)
    # `bool` es subclase de `int`: `true` no debe pasar por un identificador.
    if isinstance(value, bool) or not isinstance(value, int) or not 0 <= value <= _MAX_ID:
        issues.append(f"invalid_integer:{key}")
        return 0
    return value


def _timestamp(msg: Mapping[str, Any], issues: list[str]) -> datetime | None:
    value = msg.get("time")
    if not isinstance(value, str):
        issues.append("invalid_time")
        return None
    if not _TIME_RE.fullmatch(value):
        issues.append("invalid_time")
        return None
    try:
        moment = datetime.fromisoformat(value)
    except ValueError:
        issues.append("invalid_time")
        return None
    if moment.tzinfo is None:
        # Un tiempo sin zona no es interpretable como UTC sin adivinar.
        issues.append("naive_time")
        return None
    return moment.astimezone(UTC)


def _product(msg: Mapping[str, Any], issues: list[str], products: Collection[str] | None) -> str:
    value = msg.get("product_id")
    if not isinstance(value, str) or not _PRODUCT_RE.fullmatch(value):
        issues.append("invalid_product_id")
        return ""
    if products is not None and value not in products:
        issues.append(f"unexpected_product:{value}")
    return value


def parse_ticker(msg: Mapping[str, Any], *, products: Collection[str] | None = None) -> Ticker:
    """Valida un mensaje `ticker` y lo normaliza. Lanza `InvalidMessage` con todos los motivos."""
    issues: list[str] = []
    if msg.get("type") != "ticker":
        raise InvalidMessage([f"not_a_ticker:{msg.get('type')!r}"])

    missing = [key for key in REQUIRED_FIELDS if key not in msg]
    issues.extend(f"missing:{key}" for key in missing)

    product_id = _product(msg, issues, products) if "product_id" in msg else ""
    trade_id = _integer(msg, "trade_id", issues) if "trade_id" in msg else 0
    sequence = _integer(msg, "sequence", issues) if "sequence" in msg else 0
    moment = _timestamp(msg, issues) if "time" in msg else None
    side = msg.get("side")
    if "side" in msg and (not isinstance(side, str) or not _SIDE_RE.fullmatch(side)):
        issues.append("invalid_side")

    decimals: dict[str, Decimal | None] = {}
    for key in ("price", "best_bid", "best_ask"):
        decimals[key] = _decimal(msg, key, issues, positive=True) if key in msg else None
    if "last_size" in msg:
        decimals["last_size"] = _decimal(msg, "last_size", issues)
    for key in OPTIONAL_FIELDS:
        # Un opcional presente pero corrupto sí es un problema; ausente simplemente es None.
        decimals[key] = _decimal(msg, key, issues) if key in msg else None

    if issues or moment is None:
        raise InvalidMessage(issues or ["invalid_time"])

    extra = tuple(sorted(set(msg) - DOCUMENTED_FIELDS))
    return Ticker(
        product_id=product_id,
        trade_id=trade_id,
        sequence=sequence,
        event_time=moment,
        event_time_us=(moment - EPOCH) // _ONE_MICROSECOND,
        price=decimals["price"],
        best_bid=decimals["best_bid"],
        best_ask=decimals["best_ask"],
        last_size=decimals["last_size"],
        side=str(side),
        open_24h=decimals["open_24h"],
        volume_24h=decimals["volume_24h"],
        low_24h=decimals["low_24h"],
        high_24h=decimals["high_24h"],
        volume_30d=decimals["volume_30d"],
        best_bid_size=decimals["best_bid_size"],
        best_ask_size=decimals["best_ask_size"],
        extra_fields=extra,
        attribute_count=len(msg) - 1,
    )


def parse_heartbeat(
    msg: Mapping[str, Any], *, products: Collection[str] | None = None
) -> Heartbeat:
    """Valida un `heartbeat` (no cuenta para el requisito de 10 atributos del ticker)."""
    issues: list[str] = []
    if msg.get("type") != "heartbeat":
        raise InvalidMessage([f"not_a_heartbeat:{msg.get('type')!r}"])
    issues.extend(
        f"missing:{key}"
        for key in ("sequence", "last_trade_id", "product_id", "time")
        if key not in msg
    )
    product_id = _product(msg, issues, products) if "product_id" in msg else ""
    sequence = _integer(msg, "sequence", issues) if "sequence" in msg else 0
    last_trade_id = _integer(msg, "last_trade_id", issues) if "last_trade_id" in msg else 0
    moment = _timestamp(msg, issues) if "time" in msg else None
    if issues or moment is None:
        raise InvalidMessage(issues or ["invalid_time"])
    return Heartbeat(product_id, sequence, last_trade_id, moment)
