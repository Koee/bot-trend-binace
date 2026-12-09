"""Synthetic, deterministic tests for candle eligibility and data quality."""

import os
import socket
import time
from dataclasses import FrozenInstanceError, replace
from decimal import Decimal

import pytest

from trading_bot.market.candle_quality import (
    CandleQualityPolicy,
    CandleQualityReason as Reason,
    CandleSnapshotMetadata,
    MissingCandleRange,
    ServerTimeReference,
    evaluate_candle_quality,
)
from trading_bot.providers.binance_klines import INTERVAL_MS, Candle
from trading_bot.providers.binance_public import PublicEnvironment


DEMO = PublicEnvironment.DEMO_PUBLIC
PRODUCTION = PublicEnvironment.PRODUCTION_PUBLIC
BOUNDARY = 1_796_342_400_000
GRACE = 5_000
DURATION = INTERVAL_MS["5m"]
DEFAULT_POLICY = CandleQualityPolicy(minimum_closed_candles=1)
USE_DEFAULT = object()


@pytest.fixture(autouse=True)
def block_network(monkeypatch):
    def forbidden(*args, **kwargs):
        pytest.fail("Candle quality validation attempted network access")

    monkeypatch.setattr(socket, "getaddrinfo", forbidden)
    monkeypatch.setattr(socket.socket, "connect", forbidden)
    monkeypatch.setattr(socket.socket, "connect_ex", forbidden)


def candle(slot, interval="5m", *, environment=DEMO, symbol="BTCUSDT"):
    duration = INTERVAL_MS[interval]
    opened = BOUNDARY + slot * duration
    return Candle(
        environment=environment, symbol=symbol, interval=interval,
        open_time_ms=opened, close_time_ms=opened + duration - 1,
        open=Decimal("101.10"), high=Decimal("102.10"),
        low=Decimal("100.10"), close=Decimal("101.20"),
        base_volume=Decimal("1.23"), quote_volume=Decimal("123.456"), trade_count=5,
        taker_buy_base_volume=Decimal("0.5"), taker_buy_quote_volume=Decimal("50.789"),
    )


def reference(server_ms=BOUNDARY + GRACE, *, environment=DEMO):
    return ServerTimeReference(environment, server_ms, 100, 200, 100)


def snapshot(ref, interval="5m", *, start=200, end=220):
    return CandleSnapshotMetadata(DEMO, "BTCUSDT", interval, start, end, ref)


def check(candles, *, interval="5m", ref=USE_DEFAULT, meta=USE_DEFAULT,
          policy=DEFAULT_POLICY, evaluation=220):
    if ref is USE_DEFAULT:
        ref = reference()
    if meta is USE_DEFAULT:
        meta = snapshot(ref, interval) if ref is not None else None
    return evaluate_candle_quality(
        candles, DEMO, "BTCUSDT", interval, ref, meta, policy, evaluation
    )


@pytest.mark.parametrize("interval", ["4h", "1h", "15m", "5m"])
def test_interval_boundaries_and_forming_candle(interval):
    closed, forming = candle(-1, interval), candle(0, interval)
    result = check([closed, forming], interval=interval)
    expected = BOUNDARY - INTERVAL_MS[interval]
    assert result.data_ready and result.reason is Reason.DATA_READY
    assert result.issues == ()
    assert result.selected_candles == (closed,)
    assert result.selected_candles[0] is closed
    assert result.latest_expected_open_time_ms == expected
    assert result.first_eligible_open_time_ms == result.last_eligible_open_time_ms == expected
    assert result.raw_count == 2
    assert result.eligible_closed_count == result.selected_count == 1
    assert result.forming_or_uncertain_count == result.excluded_count == 1


@pytest.mark.parametrize(("delta", "selected_slot"), [(-1, -2), (0, -1), (1, -1)])
def test_grace_threshold_at_acquisition(delta, selected_slot):
    ref = reference(BOUNDARY + GRACE + delta)
    meta = snapshot(ref, end=200)
    result = check([candle(-2), candle(-1)], ref=ref, meta=meta, evaluation=200)
    assert result.data_ready
    assert result.selected_candles[-1] == candle(selected_slot)
    assert result.forming_or_uncertain_count == (1 if delta < 0 else 0)


def test_forming_snapshot_does_not_become_closed_at_evaluation():
    ref = reference(BOUNDARY - 10)
    result = check([candle(-2), candle(-1)], ref=ref, evaluation=6_000)
    assert result.forming_or_uncertain_count == 1
    assert result.last_eligible_open_time_ms == BOUNDARY - 2 * DURATION
    assert result.latest_expected_open_time_ms == BOUNDARY - DURATION
    assert result.issues == (Reason.STALE_CANDLES,)
    assert result.selected_candles == ()


def test_rtt_uncertainty_is_not_resolved_by_midpoint_or_snapshot_end():
    ref = reference(BOUNDARY + GRACE - 1)
    result = check([candle(-2), candle(-1)], ref=ref, evaluation=220)
    assert result.forming_or_uncertain_count == 1
    assert result.last_eligible_open_time_ms == BOUNDARY - 2 * DURATION
    assert not result.data_ready


def test_future_open_is_blocking():
    result = check([candle(-1), candle(1)])
    assert result.issues == (Reason.FUTURE_CANDLE,)
    assert result.forming_or_uncertain_count == 0


def test_open_between_lower_and_upper_is_uncertain_not_future():
    ref = reference(BOUNDARY - 10)
    result = check([candle(-2), candle(0)], ref=ref)
    assert result.forming_or_uncertain_count == 1
    assert result.data_ready


def test_valid_reference_snapshot_and_freshness_metadata():
    ref = reference()
    meta = snapshot(ref)
    result = check([candle(-1)], ref=ref, meta=meta)
    assert result.data_ready and result.snapshot_metadata is meta
    assert (result.server_time_sample_age_ms, result.snapshot_age_ms) == (20, 0)
    assert (result.environment, result.symbol, result.interval) == (DEMO, "BTCUSDT", "5m")


def test_missing_reference_and_snapshot_are_reported():
    result = check([candle(-1)], ref=None)
    assert result.issues == (Reason.CLOCK_UNCERTAIN, Reason.SNAPSHOT_TIMING_UNCERTAIN)
    assert result.latest_expected_open_time_ms is None
    assert result.forming_or_uncertain_count == 1


def test_wrong_time_reference_environment_blocks():
    result = check([candle(-1)], ref=reference(environment=PRODUCTION))
    assert result.issues == (Reason.SOURCE_MISMATCH,)
    assert result.selected_count == 0


@pytest.mark.parametrize(("changes", "evaluation"), [
    ({"rtt_ms": -1}, 220),
    ({"rtt_ms": 99}, 220),
    ({"rtt_ms": True}, 220),
    ({"request_start_monotonic_ms": 300}, 220),
    ({"request_end_monotonic_ms": 230, "rtt_ms": 130}, 220),
    ({"wall_clock_discontinuity": True}, 220),
    ({"wall_clock_discontinuity": 0}, 220),
    ({"server_time_ms": True}, 220),
    ({"server_time_ms": BOUNDARY // 1000}, 220),
    ({"server_time_ms": BOUNDARY * 1000}, 220),
    ({}, -1),
    ({}, 199),
])
def test_invalid_time_reference_is_uncertain(changes, evaluation):
    result = check([candle(-1)], ref=replace(reference(), **changes), evaluation=evaluation)
    assert Reason.CLOCK_UNCERTAIN in result.issues
    assert result.selected_candles == ()


def test_excessive_rtt_is_unreliable():
    result = check([candle(-1)], policy=replace(DEFAULT_POLICY, max_server_rtt_ms=99))
    assert result.reason is Reason.CLOCK_UNCERTAIN


@pytest.mark.parametrize("age", [30_000, 30_001])
def test_max_server_time_age_inclusive(age):
    result = check([candle(-1)], evaluation=200 + age)
    assert result.server_time_sample_age_ms == age
    assert result.data_ready == (age == 30_000)
    if age > 30_000:
        assert result.issues == (Reason.STALE_SERVER_TIME,)


@pytest.mark.parametrize(("start", "end", "evaluation"), [
    (199, 220, 220), (230, 220, 240), (200, 230, 220), (-1, 220, 220),
    (True, 220, 220), (200, 220.0, 220),
])
def test_invalid_snapshot_window(start, end, evaluation):
    ref = reference()
    meta = snapshot(ref, start=start, end=end)
    result = check([candle(-1)], ref=ref, meta=meta, evaluation=evaluation)
    assert result.issues == (Reason.SNAPSHOT_TIMING_UNCERTAIN,)
    assert result.selected_candles == ()


def test_missing_or_different_snapshot_reference_blocks():
    ref = reference()
    for meta in (None, snapshot(replace(ref))):
        result = check([candle(-1)], ref=ref, meta=meta)
        assert result.issues == (Reason.SNAPSHOT_TIMING_UNCERTAIN,)


@pytest.mark.parametrize(("field", "value", "reason"), [
    ("environment", PRODUCTION, Reason.SOURCE_MISMATCH),
    ("symbol", "ETHUSDT", Reason.SYMBOL_MISMATCH),
    ("interval", "4h", Reason.INTERVAL_MISMATCH),
])
def test_snapshot_provenance_required(field, value, reason):
    ref = reference()
    meta = replace(snapshot(ref), **{field: value})
    result = check([candle(-1)], ref=ref, meta=meta)
    assert result.issues == (reason,)
    assert result.selected_count == 0


def test_snapshot_age_limit_is_independent():
    policy = replace(DEFAULT_POLICY, max_snapshot_age_ms=50)
    assert check([candle(-1)], evaluation=270, policy=policy).data_ready
    result = check([candle(-1)], evaluation=271, policy=policy)
    assert result.snapshot_age_ms == 51
    assert result.issues == (Reason.STALE_SNAPSHOT,)
    assert result.selected_candles == ()


def test_absent_forming_candle_is_normal():
    assert check([candle(-2), candle(-1)]).data_ready


@pytest.mark.parametrize("slots", [[-3, -2], [-20, -19, -18]])
def test_old_continuous_collection_is_stale_without_historical_gap(slots):
    result = check([candle(slot) for slot in slots])
    assert result.issues == (Reason.STALE_CANDLES,)
    assert result.missing_count == 0
    assert result.latest_expected_open_time_ms == BOUNDARY - DURATION
    assert result.last_eligible_open_time_ms == BOUNDARY + slots[-1] * DURATION


@pytest.mark.parametrize(("slots", "ranges"), [
    ([-3, -1], [(-2, -2, 1)]),
    ([-5, -1], [(-4, -2, 3)]),
    ([-7, -4, -1], [(-6, -5, 2), (-3, -2, 2)]),
])
def test_report_historical_gaps_without_filling(slots, ranges):
    original = [candle(slot) for slot in slots]
    result = check(original)
    assert result.missing_ranges == tuple(
        MissingCandleRange(BOUNDARY + first * DURATION, BOUNDARY + last * DURATION, count)
        for first, last, count in ranges
    )
    assert result.missing_count == sum(item[2] for item in ranges)
    assert result.issues == (Reason.MISSING_CANDLES,)
    assert result.selected_candles == ()
    assert [bar.open_time_ms for bar in original] == [BOUNDARY + slot * DURATION for slot in slots]


def test_duplicate_and_order_counts_are_reported_in_precedence_order():
    result = check([candle(-1), candle(-3), candle(-1), candle(-2)])
    assert result.duplicate_count == 1
    assert result.ordering_violation_count == 2
    assert result.issues == (Reason.DUPLICATE_CANDLES, Reason.OUT_OF_ORDER)
    assert result.reason is Reason.DUPLICATE_CANDLES
    assert result.selected_candles == ()


@pytest.mark.parametrize("changes", [
    {"open_time_ms": BOUNDARY - DURATION + 1},
    {"close_time_ms": BOUNDARY},
    {"close_time_ms": True},
])
def test_invalid_timestamp_alignment(changes):
    result = check([replace(candle(-1), **changes)])
    assert result.reason is Reason.INVALID_DATA
    assert not result.data_ready


def test_empty_and_insufficient_collections():
    empty = check([])
    assert empty.reason is Reason.EMPTY_DATA
    assert Reason.INSUFFICIENT_CLOSED_CANDLES in empty.issues
    insufficient = check([candle(-1), candle(0)], policy=replace(DEFAULT_POLICY, minimum_closed_candles=2))
    assert insufficient.issues == (Reason.INSUFFICIENT_CLOSED_CANDLES,)
    assert insufficient.raw_count == 2 and insufficient.eligible_closed_count == 1
    assert insufficient.excluded_count == 1 and insufficient.selected_count == 0


@pytest.mark.parametrize(("count", "minimum", "ready"), [(2, 3, False), (3, 3, True), (4, 3, True)])
def test_configurable_minimum_and_input_immutability(count, minimum, ready):
    bars = [candle(slot) for slot in range(-count, 0)]
    before = tuple(bars)
    result = check(bars, policy=replace(DEFAULT_POLICY, minimum_closed_candles=minimum))
    assert result.data_ready == ready
    assert result.selected_candles == (before if ready else ())
    assert tuple(bars) == before
    with pytest.raises(FrozenInstanceError):
        result.raw_count = 0


@pytest.mark.parametrize(("key", "value"), [
    ("minimum_closed_candles", 0), ("minimum_closed_candles", False),
    ("close_grace_ms", -1), ("close_grace_ms", 1.5), ("max_server_rtt_ms", 0),
    ("max_snapshot_age_ms", -1), ("max_server_time_age_ms", "30000"),
])
def test_invalid_policy(key, value):
    with pytest.raises(ValueError, match=key):
        CandleQualityPolicy(**{key: value})


def test_provenance_issues_accumulate_without_cross_environment_fallback():
    bars = [candle(-1, environment=PRODUCTION), candle(-1, symbol="ETHUSDT"), candle(-1, "4h")]
    result = check(bars)
    assert result.issues == (
        Reason.SOURCE_MISMATCH, Reason.SYMBOL_MISMATCH, Reason.INTERVAL_MISMATCH,
        Reason.STALE_CANDLES, Reason.INSUFFICIENT_CLOSED_CANDLES,
    )
    assert result.eligible_closed_count == result.selected_count == 0


def test_quality_does_not_read_system_clock_credentials_or_files(monkeypatch):
    def forbidden(*args, **kwargs):
        pytest.fail("Quality logic accessed external state")

    with monkeypatch.context() as patch:
        patch.setattr(time, "time", forbidden)
        patch.setattr(time, "monotonic", forbidden)
        patch.setattr(os.environ.__class__, "__getitem__", forbidden)
        patch.setattr("builtins.open", forbidden)
        result = check([candle(-1)])
    assert result.data_ready
