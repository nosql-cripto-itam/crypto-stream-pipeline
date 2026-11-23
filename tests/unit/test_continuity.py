from __future__ import annotations

from datetime import UTC, datetime

from hypothesis import given
from hypothesis import strategies as st

from coinbase_pipeline.continuity import ContinuityTracker, Observation
from coinbase_pipeline.ticker import Heartbeat, Ticker

NOW = datetime(2026, 11, 23, tzinfo=UTC)


def ticker(trade_id: int, product: str = "BTC-USD") -> Ticker:
    from decimal import Decimal

    one = Decimal(1)
    return Ticker(product, trade_id, 0, NOW, 0, one, one, one, one, "buy",
                  None, None, None, None, None, None, None, (), 16)  # fmt: skip


def beat(last_trade_id: int, product: str = "BTC-USD") -> Heartbeat:
    return Heartbeat(product, 0, last_trade_id, NOW)


def observe(
    ids: list[int], product: str = "BTC-USD"
) -> tuple[ContinuityTracker, list[Observation]]:
    tracker = ContinuityTracker()
    return tracker, [tracker.observe_ticker(ticker(i, product)) for i in ids]


def test_contiguous_ids_have_no_gaps():
    tracker, seen = observe([10, 11, 12, 13])
    assert seen == [Observation.FIRST, *[Observation.IN_ORDER] * 3]
    assert tracker.summary()["BTC-USD"]["gaps"] == 0


def test_gap_counts_missing_ids():
    tracker, seen = observe([10, 11, 15, 16])
    assert seen[2] is Observation.GAP
    summary = tracker.summary()["BTC-USD"]
    assert (summary["gaps"], summary["missing_ids_gross"], summary["last_trade_id"]) == (1, 3, 16)


def test_late_arrival_fills_a_gap_and_a_repeat_of_it_is_a_duplicate():
    tracker, seen = observe([10, 11, 14, 11, 12, 12])
    assert seen[3] is Observation.DUPLICATE  # 11 ya se vio
    assert seen[4] is Observation.LATE  # 12 estaba en el hueco y llega tarde
    assert seen[5] is Observation.DUPLICATE  # 12 otra vez: ya no es un hueco, es un duplicado
    summary = tracker.summary()["BTC-USD"]
    assert (summary["duplicates"], summary["late_arrivals"]) == (2, 1)
    # Hueco bruto: 12 y 13. Llegó 12; sigue sin llegar 13.
    assert (summary["missing_ids_gross"], summary["missing_ids_net"]) == (2, 1)


def test_ids_older_than_anything_tracked_do_not_cancel_real_missing_ids():
    # Regresión de revisión: antes [10,12,5,6] daba neto 0 aunque el id 11 nunca llegó.
    tracker, seen = observe([10, 12, 5, 6])
    assert seen[2:] == [Observation.OUT_OF_ORDER, Observation.OUT_OF_ORDER]
    summary = tracker.summary()["BTC-USD"]
    assert summary["missing_ids_net"] == 1  # el 11
    assert summary["out_of_order_unmatched"] == 2


def test_classification_does_not_depend_on_where_the_recent_window_ends(monkeypatch):
    from coinbase_pipeline import continuity

    monkeypatch.setattr(continuity, "_RECENT_WINDOW", 5)
    tracker, seen = observe([*range(100, 130), 129, 100])
    assert seen[-2] is Observation.DUPLICATE  # dentro de la ventana
    assert (
        seen[-1] is Observation.OUT_OF_ORDER
    )  # fuera de la ventana: no clasificable, nunca «hueco»
    assert tracker.summary()["BTC-USD"]["missing_ids_net"] == 0


def test_huge_gap_is_counted_but_not_enumerated():
    tracker, _ = observe([1, 1_000_000])
    summary = tracker.summary()["BTC-USD"]
    assert summary["missing_ids_gross"] == summary["missing_ids_net"] == 999_998
    assert len(tracker._products["BTC-USD"].missing) == 0  # memoria acotada


def test_products_are_tracked_independently():
    tracker = ContinuityTracker()
    tracker.observe_ticker(ticker(5, "BTC-USD"))
    tracker.observe_ticker(ticker(1, "ETH-USD"))
    assert tracker.observe_ticker(ticker(6, "BTC-USD")) is Observation.IN_ORDER
    assert tracker.observe_ticker(ticker(2, "ETH-USD")) is Observation.IN_ORDER


def test_single_heartbeat_ahead_is_normal_but_two_in_a_row_is_a_gap():
    tracker, _ = observe([100])
    tracker.observe_heartbeat(beat(101))  # el ticker 101 aún viaja
    tracker.observe_ticker(ticker(101))
    tracker.observe_heartbeat(beat(101))
    assert tracker.summary()["BTC-USD"]["heartbeat_ahead_events"] == 0

    tracker.observe_heartbeat(beat(105))
    tracker.observe_heartbeat(beat(105))  # un segundo después sigue sin llegar
    tracker.observe_heartbeat(beat(105))  # el mismo episodio no se cuenta dos veces
    assert tracker.summary()["BTC-USD"]["heartbeat_ahead_events"] == 1


def test_heartbeats_that_are_always_slightly_ahead_but_resolve_are_not_gaps():
    # Regresión de revisión: ticker 100, beat 101, ticker 101 y 102, beat 103 → nada se perdió.
    tracker, _ = observe([100])
    tracker.observe_heartbeat(beat(101))
    tracker.observe_ticker(ticker(101))
    tracker.observe_ticker(ticker(102))
    tracker.observe_heartbeat(beat(103))
    tracker.observe_ticker(ticker(103))
    tracker.observe_heartbeat(beat(103))
    assert tracker.summary()["BTC-USD"]["heartbeat_ahead_events"] == 0


def test_heartbeat_before_any_ticker_is_not_a_gap_but_the_product_is_listed():
    # Un producto que solo emite heartbeat (sin operaciones) se lista; no es un hueco.
    tracker = ContinuityTracker()
    tracker.observe_heartbeat(beat(50))
    tracker.observe_heartbeat(beat(51))
    summary = tracker.summary()["BTC-USD"]
    assert summary["tickers_received"] == 0
    assert summary["heartbeat_ahead_events"] == 0


@given(st.lists(st.integers(min_value=0, max_value=300), min_size=1, max_size=400))
def test_every_ticker_gets_exactly_one_classification(ids):
    from coinbase_pipeline import continuity

    original = continuity._RECENT_WINDOW
    continuity._RECENT_WINDOW = 20  # ventana chica para ejercitar el borde con pocos datos
    try:
        tracker, seen = observe(ids)
    finally:
        continuity._RECENT_WINDOW = original
    summary = tracker.summary()["BTC-USD"]
    advances = sum(o in (Observation.FIRST, Observation.IN_ORDER, Observation.GAP) for o in seen)
    assert advances + summary["late_arrivals"] + summary["duplicates"] + summary[
        "out_of_order_unmatched"
    ] == len(ids)
    assert summary["tickers_received"] == len(ids)
    assert summary["last_trade_id"] == max(ids[: ids.index(max(ids)) + 1])
    # Lo que sigue faltando nunca puede ser negativo ni mayor que lo que se declaró faltante.
    assert 0 <= summary["missing_ids_net"] <= summary["missing_ids_gross"]
    assert summary["missing_ids_net"] == summary["missing_ids_gross"] - summary["late_arrivals"]


@given(st.lists(st.integers(min_value=1, max_value=5), min_size=1, max_size=100))
def test_increasing_ids_account_for_every_skipped_id(steps):
    ids = [1000]
    for step in steps:
        ids.append(ids[-1] + step)
    tracker, _ = observe(ids)
    summary = tracker.summary()["BTC-USD"]
    assert summary["missing_ids_gross"] == (ids[-1] - ids[0] + 1) - len(ids)
