import builtins
import io
import os
import socket
import time
from dataclasses import fields, replace
from decimal import Decimal, Inexact, ROUND_UP, localcontext
from fractions import Fraction
from pathlib import Path

import pytest

from trading_bot.analysis.indicators import (
    IndicatorInput, IndicatorPolicy, IndicatorReason as Reason, WarmupStatus, calculate_ema,
)
from trading_bot.analysis.wilder_indicators import (
    calculate_adx, calculate_atr, calculate_dmi, calculate_rsi, calculate_true_range,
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
START = 1_796_342_400_000
QUALITY = CandleQualityPolicy(minimum_closed_candles=1)
RESEARCH = IndicatorPolicy(0)
RANGES = ((12, 8, 10), (14, 9, 12), (13, 7, 8), (15, 8, 14), (14, 5, 7))


@pytest.fixture(autouse=True)
def offline_guards(monkeypatch):
    def forbidden(*args, **kwargs):
        pytest.fail("unexpected runtime, clock, network or credential access")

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
    yield forbidden


def bar(slot, prices, interval="5m"):
    high, low, close = map(D, prices)
    duration = INTERVAL_MS[interval]
    opened = START + slot * duration
    return Candle(
        environment=api.PublicEnvironment.DEMO_PUBLIC, symbol="BTCUSDT", interval=interval,
        open_time_ms=opened, close_time_ms=opened + duration - 1, open=close, high=high, low=low, close=close,
        base_volume=D(1), quote_volume=close, trade_count=1,
        taker_buy_base_volume=D(0), taker_buy_quote_volume=D(0),
    )


def validated(prices, interval="5m"):
    raw = tuple(bar(slot, values, interval) for slot, values in enumerate(prices))
    return snapshot(raw, raw[-1].close_time_ms + 1 + QUALITY.close_grace_ms, interval)


def snapshot(raw, cutoff, interval="5m"):
    environment = api.PublicEnvironment.DEMO_PUBLIC
    reference = ServerTimeReference(environment, cutoff, 100, 200, 100, False)
    metadata = CandleSnapshotMetadata(environment, "BTCUSDT", interval, 200, 210, reference)
    quality = evaluate_candle_quality(raw, environment, "BTCUSDT", interval, reference, metadata, QUALITY, 210)
    assert quality.data_ready
    return IndicatorInput(environment, "BTCUSDT", interval, quality.selected_candles, cutoff, quality, QUALITY)


def closes(values):
    return [(value, value, value) for value in values]


def points(result):
    return tuple(point.value for point in result.points)


def verify_fraction(value, numerator, denominator):
    assert abs(Fraction(value) - Fraction(numerator, denominator)) <= Fraction(1, 10**46)


def test_atr_true_range_gap_seed_recurrence_and_alignment():
    data = validated(((12, 8, 10), (16, 14, 15), (10, 8, 9), (11, 8, 10)))
    tr = calculate_true_range(data)
    atr = calculate_atr(data, period=2, policy=RESEARCH)
    assert points(tr) == (D(4), D(6), D(7), D(3))
    assert points(atr) == (None, D(5), D(6), D("4.5"))
    assert points(calculate_atr(data, period=1)) == points(tr)
    assert atr.first_valid_output_timestamp_ms == data.candles[1].close_time_ms
    assert atr.latest_valid_output_timestamp_ms == data.candles[-1].close_time_ms
    assert [(p.open_time_ms, p.close_time_ms) for p in atr.points] == [
        (c.open_time_ms, c.close_time_ms) for c in data.candles
    ]


@pytest.mark.parametrize(("bar_prices", "expected"), [((12, 8, 10), D(4)), ((10, 10, 10), D(0))])
def test_atr_constant_range_and_exact_14_seed(bar_prices, expected):
    result = calculate_atr(validated([bar_prices] * 14), policy=RESEARCH)
    assert result.minimum_required_count == 14 and result.valid_output_count == 1 and result.ready
    assert points(result) == (None,) * 13 + (expected,)
    short = calculate_atr(validated([bar_prices] * 13))
    assert short.reason is Reason.INSUFFICIENT_CANDLES and points(short) == (None,) * 13


def test_rsi_independent_gain_loss_seed_and_recursion():
    result = calculate_rsi(validated(closes([10, 12, 11, 14, 12])), period=2, policy=RESEARCH)
    vals = points(result)
    assert vals[:2] == (None, None)
    # Gain/loss averages: (1, 1/2), (2, 1/4), (1, 9/8).
    for value, expected in zip(vals[2:], ((200, 3), (800, 9), (800, 17)), strict=True):
        verify_fraction(value, *expected)
    assert result.ready


@pytest.mark.parametrize(("prices", "expected"), [
    (list(range(1, 16)), D(100)),
    (list(range(15, 0, -1)), D(0)),
    ([4] * 15, D(50)),
    ([4, 5] * 7 + [4], D(50)),
])
def test_rsi_14_threshold_and_zero_boundaries(prices, expected):
    insufficient = calculate_rsi(validated(closes(prices[:14])))
    result = calculate_rsi(validated(closes(prices)))
    assert insufficient.reason is Reason.INSUFFICIENT_CANDLES
    assert result.minimum_required_count == 15 and result.valid_output_count == 1
    assert points(result) == (None,) * 14 + (expected,)
    assert result.reason is Reason.WARMUP_POLICY_UNSET


def test_rsi_period_one_transitions():
    assert points(calculate_rsi(validated(closes([5, 6, 6, 5])), period=1)) == (
        None, D(100), D(50), D(0),
    )


def test_dmi_directional_movement_ties_inside_and_outside_bars():
    data = validated(((12, 8, 10), (14, 9, 12), (13, 10, 11), (16, 9, 12), (17, 5, 7), (19, 3, 8)))
    result = calculate_dmi(data, period=2)
    assert points(result.plus_dm) == (None, D(2), D(0), D(3), D(0), D(0))
    assert points(result.minus_dm) == (None, D(0), D(0), D(0), D(4), D(0))
    assert all(not (up.value and down.value) for up, down in zip(
        result.plus_dm.points, result.minus_dm.points, strict=True,
    ))


def test_dmi_adx_independent_transition_seed_and_recursive_reference():
    data = validated(RANGES)
    dmi = calculate_dmi(data, period=2, policy=RESEARCH)
    adx = calculate_adx(data, period=2, policy=RESEARCH)
    # Summed (TR, +DM, -DM) starts at (11, 2, 2), then (12.5, 3, 1), then (15.25, 1.5, 3.5).
    assert points(dmi.plus_di)[:2] == points(dmi.minus_di)[:2] == (None, None)
    verify_fraction(points(dmi.plus_di)[2], 200, 11)
    verify_fraction(points(dmi.minus_di)[2], 200, 11)
    assert points(dmi.plus_di)[3] == D(24) and points(dmi.minus_di)[3] == D(8)
    verify_fraction(points(dmi.plus_di)[4], 600, 61)
    verify_fraction(points(dmi.minus_di)[4], 1400, 61)
    assert points(dmi.dx)[2:4] == (D(0), D(50))
    verify_fraction(points(dmi.dx)[4], 40, 1)
    assert points(adx)[:4] == (None, None, None, D(25))
    verify_fraction(points(adx)[4], 65, 2)
    assert adx.ready and adx.first_valid_output_timestamp_ms == data.candles[3].close_time_ms


@pytest.mark.parametrize("bar_prices", [(10, 10, 10), (11, 9, 10)])
def test_dmi_adx_zero_denominators_and_period_14_alignment(bar_prices):
    data = validated([bar_prices] * 28)
    dmi = calculate_dmi(data, policy=RESEARCH)
    adx = calculate_adx(data, policy=RESEARCH)
    for series in (dmi.plus_di, dmi.minus_di, dmi.dx):
        assert series.minimum_required_count == 15 and series.valid_output_count == 14
        assert series.first_valid_output_timestamp_ms == data.candles[14].close_time_ms
        assert points(series) == (None,) * 14 + (D(0),) * 14
    assert adx.minimum_required_count == 28 and adx.valid_output_count == 1
    assert adx.first_valid_output_timestamp_ms == data.candles[27].close_time_ms
    assert points(adx) == (None,) * 27 + (D(0),)
    assert calculate_adx(validated([bar_prices] * 27)).reason is Reason.INSUFFICIENT_CANDLES
    assert calculate_dmi(validated([bar_prices] * 14)).plus_di.reason is Reason.INSUFFICIENT_CANDLES


def test_dmi_adx_period_one_still_requires_a_transition():
    data = validated(RANGES[:3])
    assert points(calculate_dmi(data, period=1).dx) == (None, D(100), D(100))
    assert points(calculate_adx(data, period=1)) == (None, D(100), D(100))


def wilder_series(data, period=2, policy=RESEARCH):
    dmi = calculate_dmi(data, period=period, policy=policy)
    return (
        calculate_true_range(data), calculate_atr(data, period=period, policy=policy),
        calculate_rsi(data, period=period, policy=policy),
        *(getattr(dmi, item.name) for item in fields(dmi)),
        calculate_adx(data, period=period, policy=policy),
    )


def test_cross_indicator_prefix_invariance_and_context(offline_guards, monkeypatch):
    prefix = validated(RANGES)
    longer = validated(RANGES + ((20, 4, 19), (19, 3, 4)))
    revised = validated(RANGES + ((50, 2, 24), (29, 1, 13)))
    monkeypatch.setattr(time, "time", offline_guards)
    monkeypatch.setattr(time, "monotonic", offline_guards)
    original = wilder_series(prefix)
    for dataset in (longer, revised):
        for earlier, complete in zip(original, wilder_series(dataset), strict=True):
            assert earlier.points == complete.points[:len(earlier.points)]
    with localcontext() as ambient:
        ambient.prec, ambient.rounding, ambient.traps[Inexact] = 3, ROUND_UP, True
        assert wilder_series(prefix) == original


@pytest.mark.parametrize("interval", ["4h", "1h", "15m", "5m"])
def test_cross_indicator_same_validated_snapshot_199(interval):
    data = validated((RANGES * 40)[:199], interval)
    candles = data.candles
    before = tuple((c.open, c.high, c.low, c.close) for c in candles)
    series = (calculate_ema(data), *wilder_series(data, period=14))
    assert data.candles is candles and tuple((c.open, c.high, c.low, c.close) for c in candles) == before
    for result in series:
        assert (result.environment, result.symbol, result.interval) == (data.environment, data.symbol, interval)
        assert result.analysis_cutoff_ms == data.analysis_cutoff_ms and result.input_count == 199
        assert tuple((p.open_time_ms, p.close_time_ms) for p in result.points) == tuple(
            (c.open_time_ms, c.close_time_ms) for c in candles
        )
        if result.name in ("RSI", "ADX", "+DI", "-DI", "DX"):
            assert all(D(0) <= p.value <= D(100) for p in result.points if p.value is not None)


@pytest.mark.parametrize(("changes", "expected"), [
    ({"high": D("NaN")}, Reason.INVALID_OHLC),
    ({"low": D("Infinity")}, Reason.INVALID_OHLC),
    ({"open": 10.0}, Reason.INVALID_OHLC),
    ({"high": D(7)}, Reason.INVALID_OHLC),
    ({"open": D(13)}, Reason.INVALID_OHLC),
    ({"close": D(7)}, Reason.INVALID_OHLC),
    ({"close": D("-1")}, Reason.INVALID_CLOSE),
    ({"environment": "PRODUCTION_PUBLIC"}, Reason.MIXED_ENVIRONMENT),
    ({"close_time_ms": 7}, Reason.INVALID_TIMESTAMP),
])
def test_cross_indicator_rejects_invalid_candle(changes, expected):
    data = validated(RANGES)
    changed = replace(data.candles[0], **changes)
    data = replace(data, candles=(changed,) + data.candles[1:])
    for result in wilder_series(data):
        assert expected in result.issues and not result.ready and not result.points


def test_cross_indicator_rejects_blocked_duplicate_gap_out_of_order_and_forming():
    data = validated(RANGES)
    candles = data.candles
    blocked = replace(data.quality, reason=CandleQualityReason.INVALID_DATA)
    raw = candles + (bar(5, RANGES[0]),)
    partial = snapshot(raw, data.analysis_cutoff_ms)
    assert partial.quality.forming_or_uncertain_count == 1
    for invalid, reason in (
        (replace(data, quality=blocked), Reason.INVALID_PROVENANCE),
        (replace(data, candles=(candles[0],) + candles), Reason.DUPLICATE_TIMESTAMP),
        (replace(data, candles=candles[:1] + candles[2:]), Reason.MISSING_CANDLES),
        (replace(data, candles=(candles[1], candles[0]) + candles[2:]), Reason.OUT_OF_ORDER),
        (replace(partial, candles=raw), Reason.AFTER_CUTOFF),
        (replace(partial, candles=raw, analysis_cutoff_ms=raw[-1].close_time_ms + 1 + QUALITY.close_grace_ms),
         Reason.INVALID_PROVENANCE),
    ):
        for result in wilder_series(invalid):
            assert reason in result.issues and not result.ready and not result.points


@pytest.mark.parametrize("period", [False, 0, -1, 1.0])
def test_cross_indicator_invalid_period(period):
    for result in wilder_series(validated(RANGES), period=period)[1:]:
        assert result.reason is Reason.INVALID_PERIOD and not result.points


def test_cross_indicator_warmup_and_insufficiency_are_separate():
    data = validated(RANGES)
    for calculate in (calculate_atr, calculate_rsi, calculate_adx):
        unset = calculate(data, period=2)
        short = calculate(data, period=2, policy=IndicatorPolicy(10))
        assert unset.warmup_status is WarmupStatus.POLICY_UNSET
        assert short.reason is Reason.WARMUP_INCOMPLETE and short.initialized and not short.ready
        assert points(unset) == points(short)
