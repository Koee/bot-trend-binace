import builtins
import io
import os
import socket
import time
from dataclasses import FrozenInstanceError, replace
from decimal import Decimal
from pathlib import Path

import pytest

from trading_bot.analysis.indicators import IndicatorInput, IndicatorReason, calculate_ema
from trading_bot.analysis.market_structure import (
    StructureLabel as Label,
    StructureReason as Reason,
    SwingPolicy,
    SwingType as Kind,
    analyze_market_structure,
)
from trading_bot.market import market_data_service as market
from trading_bot.market.candle_quality import (
    CandleQualityPolicy, CandleQualityReason, CandleSnapshotMetadata, ServerTimeReference, evaluate_candle_quality,
)
from trading_bot.market.historical_pagination import HistoricalPaginationService
from trading_bot.market.multi_timeframe import MultiTimeframeCoordinator
from trading_bot.providers import binance_public as api
from trading_bot.providers.binance_demo_private import BinanceDemoPrivateClient
from trading_bot.providers.binance_klines import INTERVAL_MS, Candle

D = Decimal
BASE = 1_796_342_400_000
QUALITY = CandleQualityPolicy(minimum_closed_candles=1)
SHORT = SwingPolicy(1, 1)


@pytest.fixture(autouse=True)
def offline_guards(monkeypatch):
    def forbidden(*args, **kwargs):
        pytest.fail("unexpected acquisition, network, clock or credential access")

    for name in ("socket", "getaddrinfo", "create_connection"):
        monkeypatch.setattr(socket, name, forbidden)
    for cls, name in (
        (market.MarketDataService, "fetch_validated_candles"),
        (MultiTimeframeCoordinator, "fetch_market_dataset"),
        (HistoricalPaginationService, "fetch_history"),
        (BinanceDemoPrivateClient, "get_account"),
        (BinanceDemoPrivateClient, "get_commission"),
    ):
        monkeypatch.setattr(cls, name, forbidden)
    original_env = type(os.environ).__getitem__

    def guarded_env(env, key):
        if key.startswith(("BINANCE_", "TELEGRAM_")):
            forbidden()
        return original_env(env, key)

    monkeypatch.setattr(type(os.environ), "__getitem__", guarded_env)
    for module in (io, builtins):
        original_open = module.open

        def guarded_open(path, *args, _open=original_open, **kwargs):
            if isinstance(path, (str, os.PathLike)) and Path(path).name.lower().startswith(".env"):
                forbidden()
            return _open(path, *args, **kwargs)

        monkeypatch.setattr(module, "open", guarded_open)
    return forbidden


def bar(index, high, low, interval="5m"):
    duration = INTERVAL_MS[interval]
    opened = BASE + index * duration
    return Candle(
        environment=api.PublicEnvironment.DEMO_PUBLIC, symbol="BTCUSDT", interval=interval,
        open_time_ms=opened, close_time_ms=opened + duration - 1,
        open=D(low), high=D(high), low=D(low), close=D(low),
        base_volume=D(1), quote_volume=D(low), trade_count=1,
        taker_buy_base_volume=D(0), taker_buy_quote_volume=D(0),
    )


def snapshot(raw, cutoff, interval="5m"):
    env = api.PublicEnvironment.DEMO_PUBLIC
    reference = ServerTimeReference(env, cutoff, 100, 200, 100, False)
    metadata = CandleSnapshotMetadata(env, "BTCUSDT", interval, 200, 200, reference)
    quality = evaluate_candle_quality(raw, env, "BTCUSDT", interval, reference, metadata, QUALITY, 200)
    assert quality.data_ready
    return IndicatorInput(env, "BTCUSDT", interval, quality.selected_candles, cutoff, quality, QUALITY)


def validated(ranges, interval="5m"):
    raw = tuple(bar(index, high, low, interval) for index, (high, low) in enumerate(ranges))
    return snapshot(raw, raw[-1].close_time_ms + 1 + QUALITY.close_grace_ms, interval)


def observed(result):
    return tuple((event.kind, event.pivot_index, event.price, event.label) for event in result.confirmed_events)


def test_independent_expected_labels_and_initial_events():
    data = validated([(10, 7), (12, 8), (10, 5), (14, 8), (10, 6),
                      (13, 8), (10, 4), (13, 8), (10, 4), (11, 7)])
    result = analyze_market_structure(data, policy=SHORT)
    assert observed(result) == (
        (Kind.HIGH, 1, D(12), Label.INITIAL), (Kind.LOW, 2, D(5), Label.INITIAL),
        (Kind.HIGH, 3, D(14), Label.HH), (Kind.LOW, 4, D(6), Label.HL),
        (Kind.HIGH, 5, D(13), Label.LH), (Kind.LOW, 6, D(4), Label.LL),
        (Kind.HIGH, 7, D(13), Label.EH), (Kind.LOW, 8, D(4), Label.EL),
    )
    assert result.confirmed_high_count == result.confirmed_low_count == 4
    assert result.latest_confirmed_high.label is Label.EH
    assert result.latest_confirmed_low.label is Label.EL
    assert tuple(event.label for event in result.latest_classified_events) == (Label.EH, Label.EL)
    assert result.structure_available and not result.strategy_ready


@pytest.mark.parametrize(("ranges", "kind", "labels"), [
    ([(10, 1), (13, 2), (11, 3), (15, 4), (12, 5)], Kind.HIGH, (Label.INITIAL, Label.HH)),
    ([(20, 8), (19, 4), (18, 7), (17, 3), (16, 6)], Kind.LOW, (Label.INITIAL, Label.LL)),
])
def test_consecutive_same_side_events_survive(ranges, kind, labels):
    result = analyze_market_structure(validated(ranges), policy=SHORT)
    assert tuple(event.kind for event in result.confirmed_events) == (kind, kind)
    assert tuple(event.label for event in result.confirmed_events) == labels


def test_simultaneous_swings_preserve_identities_with_unknown_order():
    result = analyze_market_structure(validated([(10, 7), (12, 5), (10, 7)]), policy=SHORT)
    high, low = result.confirmed_events
    assert (high.kind, low.kind) == (Kind.HIGH, Kind.LOW)
    assert high.pivot_index == low.pivot_index == 1
    assert high.available_at_ms == low.available_at_ms
    assert high.intrabar_order_unknown and low.intrabar_order_unknown
    assert result.reason is Reason.INSUFFICIENT_STRUCTURE_HISTORY
    assert result.latest_classified_events == ()


@pytest.mark.parametrize("ranges", [
    [(8, 6), (9, 7), (10, 8), (11, 9), (12, 10)],
    [(12, 10), (11, 9), (10, 8), (9, 7), (8, 6)],
    [(10, 8)] * 5,
    [(10, 8), (12, 8), (12, 8), (10, 8), (10, 8)],
    [(12, 8), (12, 5), (12, 5), (12, 8), (12, 8)],
])
def test_monotonic_flat_and_equal_plateaus_have_valid_empty_event_history(ranges):
    result = analyze_market_structure(validated(ranges))
    assert result.input_valid and result.sufficient_candles
    assert result.reason is Reason.NO_CONFIRMED_SWINGS
    assert not result.confirmed_events and not result.structure_available
    assert result.events_available_at(result.analysis_cutoff_ms) == ()


def test_asymmetric_window_and_exact_confirmation_eligibility():
    raw = tuple(bar(index, *prices) for index, prices in enumerate([(10, 8), (14, 8), (12, 8), (11, 8)]))
    boundary = raw[-1].close_time_ms + 1 + QUALITY.close_grace_ms
    policy = SwingPolicy(1, 2)
    before_data = snapshot(raw, boundary - 1)
    assert len(before_data.candles) == 3
    before = analyze_market_structure(before_data, policy=policy)
    assert before.reason is Reason.INSUFFICIENT_CANDLES
    assert before.minimum_required_count == 4 and not before.confirmed_events
    candidate, = before.unconfirmed_candidates
    assert candidate.kind is Kind.HIGH and candidate.pivot_index == 1
    assert candidate.required_confirmation_index == 3 and candidate.observed_right_bars == 1
    at = analyze_market_structure(snapshot(raw, boundary), policy=policy)
    event, = at.confirmed_events
    assert at.sufficient_candles and not at.unconfirmed_candidates
    assert (event.pivot_open_time_ms, event.pivot_close_time_ms) == (raw[1].open_time_ms, raw[1].close_time_ms)
    assert (event.confirmation_index, event.confirmation_open_time_ms, event.confirmation_close_time_ms) == (
        3, raw[3].open_time_ms, raw[3].close_time_ms,
    )
    assert event.available_at_ms == boundary
    assert at.events_available_at(event.pivot_close_time_ms) == ()
    assert at.events_available_at(boundary - 1) == ()
    assert at.events_available_at(boundary) == (event,)
    with pytest.raises(ValueError, match="INVALID_STRUCTURE_CUTOFF"):
        at.events_available_at(boundary + 1)
    with pytest.raises(FrozenInstanceError):
        event.available_at_ms = 0


def test_observed_right_bar_immediately_invalidates_candidate():
    policy = SwingPolicy(1, 3)
    prefix = analyze_market_structure(validated([(10, 8), (14, 8), (12, 8)]), policy=policy)
    observed_later = analyze_market_structure(validated([(10, 8), (14, 8), (12, 8), (14, 8)]), policy=policy)
    assert [point.pivot_index for point in prefix.unconfirmed_candidates] == [1]
    assert [point.pivot_index for point in observed_later.unconfirmed_candidates] == [3]
    assert not observed_later.confirmed_events


def test_prefix_invariance_at_availability_and_no_future_derived_labels():
    ranges = [(10, 7), (12, 8), (10, 5), (14, 8), (10, 6), (13, 8), (10, 4)]
    prefix = analyze_market_structure(validated(ranges), policy=SHORT)
    normal = analyze_market_structure(validated(ranges + [(13, 8), (10, 4), (11, 7)]), policy=SHORT)
    changed = analyze_market_structure(validated(ranges + [(18, 3), (10, 2), (11, 7)]), policy=SHORT)
    assert prefix.confirmed_events
    assert normal.confirmed_events != changed.confirmed_events
    assert normal.events_available_at(prefix.analysis_cutoff_ms) == prefix.confirmed_events
    assert changed.events_available_at(prefix.analysis_cutoff_ms) == prefix.confirmed_events
    assert normal.confirmed_events[:len(prefix.confirmed_events)] == prefix.confirmed_events
    assert all(event.available_at_ms <= normal.analysis_cutoff_ms for event in normal.confirmed_events)
    assert normal.latest_classified_events == tuple(
        event for event in normal.confirmed_events
        if event in (normal.latest_confirmed_high, normal.latest_confirmed_low)
    )


@pytest.mark.parametrize("policy", [SwingPolicy(True, 1), SwingPolicy(1, False), SwingPolicy(0, 1),
                                    SwingPolicy(1, -1), SwingPolicy(1.0, 1), None])
def test_invalid_policy(policy):
    result = analyze_market_structure(validated([(10, 8)]), policy=policy)
    assert result.reason is Reason.INVALID_SWING_POLICY and result.input_valid
    assert not result.sufficient_candles and not result.confirmed_events


@pytest.mark.parametrize(("field", "value", "issue"), [
    ("environment", "PRODUCTION_PUBLIC", IndicatorReason.MIXED_ENVIRONMENT),
    ("symbol", "ETHUSDT", IndicatorReason.MIXED_SYMBOL),
    ("interval", "4h", IndicatorReason.MIXED_INTERVAL),
    ("close_time_ms", True, IndicatorReason.INVALID_TIMESTAMP),
    ("high", D("Infinity"), IndicatorReason.INVALID_OHLC),
    ("low", D("sNaN"), IndicatorReason.INVALID_OHLC),
    ("high", D(1), IndicatorReason.INVALID_OHLC),
    ("open", D(100), IndicatorReason.INVALID_OHLC),
    ("close", 9.0, IndicatorReason.INVALID_CLOSE),
])
def test_invalid_bar_rejected(field, value, issue):
    data = validated([(10, 8), (14, 8), (12, 8)])
    altered = (replace(data.candles[0], **{field: value}),) + data.candles[1:]
    result = analyze_market_structure(replace(data, candles=altered), policy=SHORT)
    assert result.reason is Reason.INVALID_STRUCTURE_INPUT and issue in result.input_issues
    assert not result.confirmed_events and not result.unconfirmed_candidates


def test_invalid_empty_blocked_gap_duplicate_order_and_previously_excluded_candles():
    data = validated([(10, 8), (14, 8), (12, 8)])
    a, b, c = data.candles
    extra = bar(3, 9, 7)
    cutoff = extra.close_time_ms + 1 + QUALITY.close_grace_ms
    captured_early = snapshot((a, b, c, extra), cutoff - 1)
    assert captured_early.quality.forming_or_uncertain_count == 1
    for altered, issue in (
        (replace(data, candles=()), IndicatorReason.EMPTY_INPUT),
        (replace(data, candles=(a, a, b, c)), IndicatorReason.DUPLICATE_TIMESTAMP),
        (replace(data, candles=(a, c)), IndicatorReason.MISSING_CANDLES),
        (replace(data, candles=(b, a, c)), IndicatorReason.OUT_OF_ORDER),
        (replace(data, quality=replace(data.quality, reason=CandleQualityReason.INVALID_DATA)),
         IndicatorReason.INVALID_PROVENANCE),
        (replace(data, candles=(a, b, c, extra)), IndicatorReason.AFTER_CUTOFF),
        (replace(captured_early, candles=(a, b, c, extra), analysis_cutoff_ms=cutoff,
                 cutoff_evaluation_monotonic_ms=211), IndicatorReason.NOT_SNAPSHOT_ELIGIBLE),
    ):
        failed = analyze_market_structure(altered, policy=SHORT)
        assert failed.reason is Reason.INVALID_STRUCTURE_INPUT and issue in failed.input_issues
        assert not failed.confirmed_events and not failed.unconfirmed_candidates


@pytest.mark.parametrize("interval", ["4h", "1h", "15m", "5m"])
def test_all_timeframes_reuse_indicator_input_without_mutation(interval, offline_guards, monkeypatch):
    data = validated([(10, 7), (14, 8), (12, 5), (15, 9), (11, 6)], interval)
    original = data.candles
    ema = calculate_ema(data, period=2)
    monkeypatch.setattr(time, "time", offline_guards)
    monkeypatch.setattr(time, "monotonic", offline_guards)
    result = analyze_market_structure(data, policy=SHORT)
    assert result == analyze_market_structure(data, policy=SHORT)
    assert result.environment is data.environment and result.symbol == ema.symbol and result.interval == interval
    assert result.analysis_cutoff_ms == ema.analysis_cutoff_ms
    assert result.quality is data.quality and result.quality_policy is data.quality_policy
    assert data.candles is original
    for event in result.confirmed_events:
        assert event.pivot_open_time_ms == original[event.pivot_index].open_time_ms
        assert event.available_at_ms == original[event.confirmation_index].close_time_ms + 1 + data.close_grace_ms
