import builtins
import io
import json
import os
import socket
from dataclasses import replace
from decimal import Decimal, Inexact, ROUND_UP, localcontext
from pathlib import Path
from unittest.mock import Mock
from urllib.parse import parse_qs, urlsplit

import pytest

from trading_bot.analysis.indicators import (
    IndicatorInput,
    IndicatorInputError,
    IndicatorPolicy,
    IndicatorReason as Reason,
    WarmupStatus,
    calculate_ema,
    input_from_multitimeframe,
)
from trading_bot.market.candle_quality import (
    CandleQualityPolicy,
    CandleQualityReason,
    CandleSnapshotMetadata,
    ServerTimeReference,
    evaluate_candle_quality,
)
from trading_bot.market.historical_pagination import HistoricalPaginationService
from trading_bot.market import market_data_service as market
from trading_bot.market.multi_timeframe import MultiTimeframeCoordinator, MultiTimeframeReason
from trading_bot.providers.binance_klines import INTERVAL_MS, Candle
from trading_bot.providers import binance_public as api

D = Decimal
BASE = 1_796_342_400_000
STEP = INTERVAL_MS["5m"]
QUALITY = CandleQualityPolicy(minimum_closed_candles=1)
RESEARCH = IndicatorPolicy(additional_warmup_candles=0)


@pytest.fixture(autouse=True)
def offline_only(monkeypatch):
    def forbidden(*args, **kwargs):
        pytest.fail("unexpected network, private runtime or credential access")

    for name in ("socket", "getaddrinfo", "create_connection"):
        monkeypatch.setattr(socket, name, forbidden)
    monkeypatch.setattr(HistoricalPaginationService, "fetch_history", forbidden)
    original_getitem = type(os.environ).__getitem__

    def guarded_env(env, key):
        if key.startswith(("BINANCE_", "TELEGRAM_")):
            forbidden()
        return original_getitem(env, key)

    monkeypatch.setattr(type(os.environ), "__getitem__", guarded_env)
    for module in (io, builtins):
        original_open = module.open

        def guarded_open(path, *args, _open=original_open, **kwargs):
            if isinstance(path, (str, os.PathLike)) and Path(path).name.lower().startswith(".env"):
                forbidden()
            return _open(path, *args, **kwargs)

        monkeypatch.setattr(module, "open", guarded_open)


def candle(slot, price, interval="5m"):
    duration = INTERVAL_MS[interval]
    opened = BASE + slot * duration
    return Candle(
        environment=api.PublicEnvironment.DEMO_PUBLIC, symbol="BTCUSDT", interval=interval,
        open_time_ms=opened, close_time_ms=opened + duration - 1,
        open=price, high=price, low=price, close=price,
        base_volume=D("1"), quote_volume=price, trade_count=1,
        taker_buy_base_volume=D("0"), taker_buy_quote_volume=D("0"),
    )


def validated(prices, *, interval="5m"):
    candles = tuple(candle(slot, D(price), interval) for slot, price in enumerate(prices))
    cutoff = candles[-1].close_time_ms + 1 + QUALITY.close_grace_ms
    return validated_snapshot(candles, cutoff, interval)


def validated_snapshot(candles, server_time, interval="5m"):
    environment = api.PublicEnvironment.DEMO_PUBLIC
    reference = ServerTimeReference(environment, server_time, 100, 200, 100, False)
    snapshot = CandleSnapshotMetadata(environment, "BTCUSDT", interval, 200, 210, reference)
    quality = evaluate_candle_quality(candles, environment, "BTCUSDT", interval, reference, snapshot, QUALITY, 210)
    assert quality.data_ready, quality.issues
    return IndicatorInput(environment, "BTCUSDT", interval, quality.selected_candles, server_time, quality, QUALITY)


def values(result):
    return tuple(point.value for point in result.points)


def test_sma_seed_and_manual_recurrence_are_aligned():
    data = validated([2, 4, 6, 8, 12])
    original = data.candles
    result = calculate_ema(data, period=3, policy=RESEARCH)
    assert values(result) == (None, None, D(4), D(6), D(9))
    assert result.ready and result.initialized and result.warmup_status is WarmupStatus.COMPLETE
    assert result.name == "EMA" and result.period == result.minimum_required_count == 3
    assert (result.environment, result.symbol, result.interval) == (api.PublicEnvironment.DEMO_PUBLIC, "BTCUSDT", "5m")
    assert result.analysis_cutoff_ms == data.analysis_cutoff_ms and result.close_grace_ms == QUALITY.close_grace_ms
    assert result.input_count == 5 and result.valid_output_count == 3 and result.additional_warmup_count == 2
    assert result.first_valid_output_timestamp_ms == original[2].close_time_ms
    assert result.latest_valid_output_timestamp_ms == original[-1].close_time_ms
    assert tuple((p.open_time_ms, p.close_time_ms) for p in result.points) == tuple(
        (c.open_time_ms, c.close_time_ms) for c in original
    )
    assert data.candles is original and tuple(c.close for c in original) == (2, 4, 6, 8, 12)


@pytest.mark.parametrize(("prices", "expected"), [
    ([5, 5, 5, 5, 5], [5, 5, 5]),
    ([2, 4, 6, 8, 10], [4, 6, 8]),
    ([10, 8, 6, 4, 2], [8, 6, 4]),
    ([8, 2, 8, 2, 8], [6, 4, 6]),
])
def test_price_patterns(prices, expected):
    result = calculate_ema(validated(prices), period=3, policy=RESEARCH)
    assert values(result) == (None, None, *map(D, expected))


def test_period_one_uses_each_close_exactly():
    data = validated(["0.0001234", "98765.41234", "0.0002832"])
    assert values(calculate_ema(data, period=1)) == tuple(c.close for c in data.candles)


@pytest.mark.parametrize(("count", "period", "valid_outputs"), [
    (199, 20, 180), (199, 50, 150), (199, 200, 0), (200, 200, 1), (240, 200, 41),
])
def test_research_periods_at_dataset_boundaries(count, period, valid_outputs):
    result = calculate_ema(validated([3] * count), period=period)
    assert result.valid_output_count == valid_outputs
    assert values(result) == (None,) * (count - valid_outputs) + (D(3),) * valid_outputs
    assert result.reason is (Reason.WARMUP_POLICY_UNSET if valid_outputs else Reason.INSUFFICIENT_CANDLES)
    assert result.initialized is bool(valid_outputs)
    assert not result.ready


def test_initialization_and_warmup_status_are_distinct():
    data = validated([3, 7, 11, 15, 19])
    unconfigured = calculate_ema(data, period=3)
    incomplete = calculate_ema(data, period=3, policy=IndicatorPolicy(3))
    complete = calculate_ema(data, period=3, policy=IndicatorPolicy(2))
    assert unconfigured.warmup_status is WarmupStatus.POLICY_UNSET
    assert incomplete.warmup_status is WarmupStatus.INCOMPLETE and incomplete.reason is Reason.WARMUP_INCOMPLETE
    assert complete.warmup_status is WarmupStatus.COMPLETE and complete.ready
    assert incomplete.initialized and not incomplete.ready
    assert values(unconfigured) == values(incomplete) == values(complete)
    assert complete.additional_warmup_count == complete.additional_warmup_required == 2


def test_deterministic_decimal_context():
    data = validated(["1.234567890123456789012345678901", "3.141592653589793238462643", "2.718281828459045235360287"])
    baseline = calculate_ema(data, period=2)
    with localcontext() as ambient:
        ambient.prec, ambient.rounding, ambient.traps[Inexact] = 3, ROUND_UP, True
        assert calculate_ema(data, period=2) == baseline
    assert baseline.points[1].value == D("2.1880802718566250137374943394505")
    reference = D("2.5415479762582384948193561131501666666666666666667")
    assert abs(baseline.points[2].value - reference) <= D("1e-49")
    assert len(baseline.points[2].value.as_tuple().digits) == 50


def test_future_suffix_does_not_change_prefix():
    first = validated([2, 6, 4, 14])
    longer = validated([2, 6, 4, 14, 3, 9])
    revised_future = validated([2, 6, 4, 14, 30000, "0.01"])
    prefix = calculate_ema(first, period=2).points
    assert prefix == calculate_ema(longer, period=2).points[:len(prefix)]
    assert prefix == calculate_ema(revised_future, period=2).points[:len(prefix)]


@pytest.mark.parametrize("period", [0, -1, True, 1.0, None, "20"])
def test_invalid_period(period):
    result = calculate_ema(validated([1]), period=period)
    assert result.reason is Reason.INVALID_PERIOD and not result.points


@pytest.mark.parametrize("warmup", [True, -1, 1.0])
def test_invalid_policy(warmup):
    result = calculate_ema(validated([1]), period=1, policy=IndicatorPolicy(warmup))
    assert result.reason is Reason.INVALID_POLICY and not result.points


@pytest.mark.parametrize(("field", "value", "reason"), [
    ("symbol", "ETHUSDT", Reason.UNSUPPORTED_SYMBOL),
    ("interval", "1d", Reason.UNSUPPORTED_INTERVAL),
    ("candles", (), Reason.EMPTY_INPUT),
    ("environment", "DEMO_PUBLIC", Reason.INVALID_PROVENANCE),
    ("analysis_cutoff_ms", True, Reason.INVALID_PROVENANCE),
])
def test_bad_input_shape(field, value, reason):
    failure = calculate_ema(replace(validated([5]), **{field: value}), period=1)
    assert failure.reason is reason and not failure.points


@pytest.mark.parametrize(("field", "value", "reason"), [
    ("close", D(0), Reason.INVALID_CLOSE), ("close", D("-1"), Reason.INVALID_CLOSE),
    ("close", D("NaN"), Reason.INVALID_CLOSE), ("close", D("Infinity"), Reason.INVALID_CLOSE),
    ("close", 2, Reason.INVALID_CLOSE), ("close", 1.0, Reason.INVALID_CLOSE),
    ("environment", api.PublicEnvironment.PRODUCTION_PUBLIC, Reason.MIXED_ENVIRONMENT),
    ("symbol", "ETHUSDT", Reason.MIXED_SYMBOL), ("interval", "15m", Reason.MIXED_INTERVAL),
    ("close_time_ms", True, Reason.INVALID_TIMESTAMP),
])
def test_bad_candle_or_mixed_provenance(field, value, reason):
    data = validated([1, 2, 3])
    changed = replace(data.candles[1], **{field: value})
    failure = calculate_ema(replace(data, candles=(data.candles[0], changed, data.candles[2])), period=1)
    assert reason in failure.issues and not failure.points and not failure.ready


@pytest.mark.parametrize(("order", "reason"), [
    ((0, 1, 1, 2), Reason.DUPLICATE_TIMESTAMP),
    ((1, 0, 2), Reason.OUT_OF_ORDER),
    ((0, 2), Reason.MISSING_CANDLES),
    ((0, 1), Reason.MISSING_CANDLES),
])
def test_sequence_is_never_repaired(order, reason):
    data = validated([1, 2, 3])
    failure = calculate_ema(replace(data, candles=tuple(data.candles[i] for i in order)), period=1)
    assert reason in failure.issues and not failure.points


def test_approved_cutoff_is_inclusive_only_after_close_plus_grace():
    data = validated([1, 2, 3])
    assert calculate_ema(data, period=1, policy=RESEARCH).ready
    before = calculate_ema(replace(data, analysis_cutoff_ms=data.analysis_cutoff_ms - 1), period=1)
    assert before.reason is Reason.AFTER_CUTOFF and not before.points
    future = calculate_ema(replace(data, candles=data.candles + (candle(3, D("4")),)), period=1)
    assert Reason.AFTER_CUTOFF in future.issues and not future.points


def test_forming_candle_cannot_be_restored_at_later_cutoff():
    raw = tuple(candle(i, D(i + 1)) for i in range(3))
    server_time = raw[-1].close_time_ms + 1 - 1000
    data = validated_snapshot(raw, server_time)
    assert data.quality.forming_or_uncertain_count == 1
    assert data.candles == raw[:-1]
    later = replace(data, candles=raw, analysis_cutoff_ms=server_time + 6000, cutoff_evaluation_monotonic_ms=6200)
    failure = calculate_ema(later, period=1)
    assert Reason.NOT_SNAPSHOT_ELIGIBLE in failure.issues and not failure.points


def test_identical_recreated_candle_and_blocked_quality_rejected():
    data = validated([1, 2])
    copy = replace(data.candles[0])
    copied = calculate_ema(replace(data, candles=(copy, data.candles[1])), period=1)
    assert copied.reason is Reason.NOT_SNAPSHOT_ELIGIBLE
    blocked = replace(data.quality, reason=CandleQualityReason.INVALID_DATA)
    assert calculate_ema(replace(data, quality=blocked), period=1).reason is Reason.INVALID_PROVENANCE


@pytest.fixture
def coordinated():
    # Actual services with deterministic timestamps and an anonymous mock HTTP transport.
    wall_start = BASE + 17 * 60_000
    tick = 100
    policy = CandleQualityPolicy()

    def monotonic():
        return tick

    def wall():
        return wall_start + tick - 100

    def send(**request):
        nonlocal tick
        tick += 10
        target = urlsplit(request["url"])
        if target.path == "/api/v3/time":
            payload = {"serverTime": wall()}
        else:
            query = parse_qs(target.query)
            duration = INTERVAL_MS[query["interval"][0]]
            current = wall() // duration * duration
            payload = [
                [t, "3", "3", "3", "3", "1", t + duration - 1, "3", 1, "0", "0", "0"]
                for t in range(current - 199 * duration, current + duration, duration)
            ]
        return api.HTTPResponse(200, {}, json.dumps(payload).encode())

    transport = Mock(side_effect=send)
    environment = api.PublicEnvironment.DEMO_PUBLIC
    service = market.MarketDataService(
        api.BinancePublicClient(environment, transport=transport), policy, monotonic_ms=monotonic, wall_ms=wall,
    )
    coordinator = MultiTimeframeCoordinator(service, environment=environment, monotonic_ms=monotonic)
    result = coordinator.fetch_market_dataset()
    assert result.ready
    return result, policy, transport


@pytest.mark.parametrize("interval", ["4h", "1h", "15m", "5m"])
def test_ready_coordinator_uses_exact_selected_objects_without_acquisition(coordinated, interval, monkeypatch):
    result, policy, transport = coordinated

    def forbidden(*args, **kwargs):
        pytest.fail("indicator attempted acquisition")

    monkeypatch.setattr(market.MarketDataService, "fetch_validated_candles", forbidden)
    monkeypatch.setattr(MultiTimeframeCoordinator, "fetch_market_dataset", forbidden)
    data = input_from_multitimeframe(result, interval, quality_policy=policy)
    assert data.candles is result.dataset[interval]
    assert len(data.candles) == 199 and data.analysis_cutoff_ms == result.common_analysis_cutoff_ms
    assert calculate_ema(data, period=20).valid_output_count == 180
    assert calculate_ema(data, period=200).reason is Reason.INSUFFICIENT_CANDLES
    assert transport.call_count == 8


def test_blocked_incomplete_or_mixed_coordinator_rejected(coordinated):
    result, policy, _ = coordinated
    cases = (
        (replace(result, reason=MultiTimeframeReason.TIMEFRAME_NOT_READY), Reason.DATASET_BLOCKED),
        (replace(result, dataset={}), Reason.DATASET_INCOMPLETE),
        (replace(result, dataset=dict(result.dataset) | {
            "4h": (replace(result.dataset["4h"][0], environment=api.PublicEnvironment.PRODUCTION_PUBLIC),
                   *result.dataset["4h"][1:]),
        }), Reason.MIXED_ENVIRONMENT),
    )
    for dataset, reason in cases:
        with pytest.raises(IndicatorInputError) as error:
            input_from_multitimeframe(dataset, "5m", quality_policy=policy)
        assert error.value.reason is reason
