from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from hypothesis import given
from hypothesis import strategies as st

from coinbase_pipeline.ticker import (
    DOCUMENTED_FIELDS,
    OPTIONAL_FIELDS,
    REQUIRED_FIELDS,
    InvalidMessage,
    load_message,
    parse_heartbeat,
    parse_ticker,
)
from helpers import real_tickers

# Ejemplo de la documentación de Coinbase: NO es un evento capturado.
DOC_EXAMPLE = {
    "type": "ticker", "sequence": 37475248783, "product_id": "ETH-USD",
    "price": "1285.22", "open_24h": "1310.79", "volume_24h": "245532.79269678",
    "low_24h": "1280.52", "high_24h": "1313.8", "volume_30d": "9788783.60117027",
    "best_bid": "1285.04", "best_bid_size": "0.46688654", "best_ask": "1285.27",
    "best_ask_size": "1.56637040", "side": "buy", "time": "2022-10-19T23:28:22.061769Z",
    "trade_id": 370843401, "last_size": "11.4396987",
}  # fmt: skip


def reasons(message: dict, **kwargs) -> tuple[str, ...]:
    with pytest.raises(InvalidMessage) as info:
        parse_ticker(message, **kwargs)
    return info.value.reasons


def test_documented_schema_is_17_fields_split_into_required_and_optional():
    assert len(DOCUMENTED_FIELDS) == 17
    assert set(DOC_EXAMPLE) == DOCUMENTED_FIELDS
    assert not set(REQUIRED_FIELDS) & set(OPTIONAL_FIELDS)


def test_parses_documented_example_exactly():
    ticker = parse_ticker(DOC_EXAMPLE, products={"ETH-USD"})
    assert ticker.price == Decimal("1285.22")
    assert ticker.last_size == Decimal("11.4396987")
    assert ticker.event_time == datetime(2022, 10, 19, 23, 28, 22, 61769, tzinfo=UTC)
    assert ticker.event_time_us == 1666222102061769
    assert ticker.attribute_count == 16  # 17 claves sin contar `type`
    assert ticker.extra_fields == ()


def test_every_real_captured_ticker_parses():
    for message in real_tickers():
        assert parse_ticker(message).attribute_count == 16


@pytest.mark.parametrize("bad", ["nan", "inf", "-1", "1e5", " 1", "1 ", "1_0", "", "0x10", "1,5"])
def test_rejects_non_plain_decimal_strings(bad):
    assert reasons({**DOC_EXAMPLE, "price": bad}) == ("invalid_decimal:price",)


@pytest.mark.parametrize("bad", [1285.22, 1285, True, None, ["1"]])
def test_rejects_non_string_decimals(bad):
    # Un float JSON ya perdió precisión; un int/bool no es la representación que envía Coinbase.
    assert reasons({**DOC_EXAMPLE, "price": bad}) == ("invalid_decimal:price",)


def test_zero_price_or_quote_is_rejected_but_zero_size_is_not():
    assert reasons({**DOC_EXAMPLE, "price": "0"}) == ("non_positive:price",)
    assert reasons({**DOC_EXAMPLE, "best_ask": "0.00"}) == ("non_positive:best_ask",)
    assert parse_ticker({**DOC_EXAMPLE, "last_size": "0"}).last_size == 0


@pytest.mark.parametrize("field", REQUIRED_FIELDS)
def test_missing_required_field_is_rejected_not_synthesized(field):
    message = {k: v for k, v in DOC_EXAMPLE.items() if k != field}
    if field == "type":
        assert reasons(message)[0].startswith("not_a_ticker")
    else:
        assert reasons(message) == (f"missing:{field}",)


@pytest.mark.parametrize("field", OPTIONAL_FIELDS)
def test_missing_optional_field_stays_none(field):
    message = {k: v for k, v in DOC_EXAMPLE.items() if k != field}
    ticker = parse_ticker(message)
    assert getattr(ticker, field) is None
    assert ticker.attribute_count == 15


def test_present_but_corrupt_optional_field_is_rejected():
    assert reasons({**DOC_EXAMPLE, "volume_24h": "abc"}) == ("invalid_decimal:volume_24h",)


def test_all_problems_are_reported_together():
    got = reasons({**DOC_EXAMPLE, "price": "nan", "time": "no", "trade_id": -1})
    assert set(got) == {"invalid_decimal:price", "invalid_time", "invalid_integer:trade_id"}


@pytest.mark.parametrize("bad", ["not-a-date", "", 1666222102, None])
def test_invalid_time(bad):
    assert reasons({**DOC_EXAMPLE, "time": bad}) == ("invalid_time",)


def test_naive_time_is_rejected_instead_of_assumed_utc():
    assert reasons({**DOC_EXAMPLE, "time": "2022-10-19T23:28:22.061769"}) == ("naive_time",)


def test_offset_time_is_normalized_to_utc():
    ticker = parse_ticker({**DOC_EXAMPLE, "time": "2022-10-19T17:28:22.061769-06:00"})
    assert ticker.event_time == datetime(2022, 10, 19, 23, 28, 22, 61769, tzinfo=UTC)
    assert ticker.event_time.utcoffset() == timedelta(0)


@pytest.mark.parametrize("bad", [True, False, -5, "370843401", 1.5, None])
def test_trade_id_must_be_a_non_negative_integer(bad):
    assert reasons({**DOC_EXAMPLE, "trade_id": bad}) == ("invalid_integer:trade_id",)


def test_product_must_be_well_formed_and_subscribed():
    assert reasons({**DOC_EXAMPLE, "product_id": "eth usd"}) == ("invalid_product_id",)
    assert reasons(DOC_EXAMPLE, products={"BTC-USD"}) == ("unexpected_product:ETH-USD",)


@pytest.mark.parametrize("kind", ["subscriptions", "heartbeat", "snapshot", None, 5])
def test_other_message_types_are_not_tickers(kind):
    assert reasons({**DOC_EXAMPLE, "type": kind})[0].startswith("not_a_ticker")


def test_undocumented_fields_are_reported_but_do_not_invalidate():
    ticker = parse_ticker({**DOC_EXAMPLE, "new_field": "x", "another": 1})
    assert ticker.extra_fields == ("another", "new_field")
    assert ticker.attribute_count == 18


@pytest.mark.parametrize(
    ("raw", "reason"),
    [
        ("{not json", "invalid_json"),
        ("[1,2]", "not_an_object"),
        ("42", "not_an_object"),
        (b"\xff", "invalid_json"),
    ],
)
def test_load_message_rejects_non_objects(raw, reason):
    with pytest.raises(InvalidMessage) as info:
        load_message(raw)
    assert info.value.reasons == (reason,)


def test_heartbeat_parses_and_rejects():
    good = {"type": "heartbeat", "last_trade_id": 7, "product_id": "BTC-USD", "sequence": 9,
            "time": "2026-11-23T15:51:35.000000Z"}  # fmt: skip
    beat = parse_heartbeat(good)
    assert (beat.product_id, beat.last_trade_id, beat.sequence) == ("BTC-USD", 7, 9)
    with pytest.raises(InvalidMessage) as info:
        parse_heartbeat({k: v for k, v in good.items() if k != "last_trade_id"})
    assert info.value.reasons == ("missing:last_trade_id",)


# --- Propiedades -------------------------------------------------------------------------------

json_scalars = st.none() | st.booleans() | st.integers() | st.floats() | st.text(max_size=20)


@given(st.dictionaries(st.sampled_from(sorted(DOCUMENTED_FIELDS | {"x"})), json_scalars))
def test_arbitrary_dicts_only_ever_raise_invalid_message(message):
    # El analizador es la frontera con datos externos: nunca debe escapar otra excepción.
    message["type"] = "ticker"
    try:
        parse_ticker(message)
    except InvalidMessage as exc:
        assert exc.reasons


@given(st.datetimes(min_value=datetime(2000, 1, 1), max_value=datetime(2100, 1, 1)))
def test_event_time_us_is_exact_for_any_microsecond(naive):
    moment = naive.replace(tzinfo=UTC)
    ticker = parse_ticker({**DOC_EXAMPLE, "time": moment.isoformat().replace("+00:00", "Z")})
    assert ticker.event_time == moment
    assert ticker.event_time_us == int(moment.timestamp()) * 1_000_000 + moment.microsecond


@given(st.from_regex(r"[1-9][0-9]{0,12}(\.[0-9]{1,12})?", fullmatch=True))
def test_valid_decimal_strings_round_trip_without_loss(text):
    assert str(parse_ticker({**DOC_EXAMPLE, "price": text}).price) == str(Decimal(text))


# --- Regresiones de la revisión independiente ----------------------------------------------------


@pytest.mark.parametrize(
    "digits",
    [
        "\u0661\u0662\u0663.\u0664\u0665",  # árabe-índicos
        "\uff11\uff12\uff13",  # de ancho completo
        "\U0001d7cf\U0001d7d0\U0001d7d1",  # matemáticos en negrita
        "1\u06623",  # mezcla con ASCII
    ],
)
def test_non_ascii_digits_are_rejected(digits):
    # `\d` los aceptaba y `Decimal()` los convertía sin avisar (٣ → 3).
    assert reasons({**DOC_EXAMPLE, "price": digits}) == ("invalid_decimal:price",)


def test_enormous_json_integers_are_an_invalid_message_not_a_crash():
    # json.loads lanza un ValueError a secas por encima de 4300 dígitos; antes escapaba.
    with pytest.raises(InvalidMessage) as info:
        load_message('{"trade_id":' + "9" * 5000 + "}")
    assert info.value.reasons == ("invalid_json",)


@pytest.mark.parametrize("bad", [2**63, 2**80, 10**30])
def test_ids_beyond_a_cassandra_bigint_are_rejected(bad):
    assert reasons({**DOC_EXAMPLE, "trade_id": bad}) == ("invalid_integer:trade_id",)
    assert reasons({**DOC_EXAMPLE, "sequence": bad}) == ("invalid_integer:sequence",)
    assert parse_ticker({**DOC_EXAMPLE, "trade_id": 2**63 - 1}).trade_id == 2**63 - 1


@pytest.mark.parametrize(
    "lenient",
    [
        "2026-11-23t15:51:34Z",  # minúscula
        "2026-W47-1T15:51:34Z",  # fecha de semana ISO
        "20261123T155134Z",  # formato compacto
        "2026-11-23T15:51Z",  # sin segundos
        "2026-11-23 15:51:34Z",  # espacio en lugar de T
        "2026-11-23T15:51:34+0100",  # offset sin dos puntos
        "2026-11-23T15:51:34.123456789Z",  # nanosegundos: se recortarían en silencio
        "2026-11-23T15:51:34Z\n",
    ],
)
def test_only_the_canonical_time_shape_is_accepted(lenient):
    assert reasons({**DOC_EXAMPLE, "time": lenient}) == ("invalid_time",)


def test_time_without_fractional_seconds_is_still_valid():
    # Coinbase puede omitir la fracción cuando es exactamente cero.
    assert parse_ticker({**DOC_EXAMPLE, "time": "2026-11-23T15:51:34Z"}).event_time_us % 10**6 == 0


@pytest.mark.parametrize("bad", ["BUY", "buy ", "b" * 11, "1", "buy\n"])
def test_side_must_be_a_short_lowercase_word(bad):
    assert reasons({**DOC_EXAMPLE, "side": bad}) == ("invalid_side",)
