from dataclasses import replace
from decimal import Decimal as D, localcontext

import pytest

from test_market_structure import QUALITY, bar, offline_guards, snapshot
from trading_bot.analysis.indicators import IndicatorPolicy, IndicatorReason, WarmupStatus
from trading_bot.analysis.relative_volume import RelativeVolumeReason as R, calculate_relative_volume


def series(volumes, interval="5m"):
    raw = tuple(replace(bar(i, 100, 90, interval), base_volume=D(v), quote_volume=D(999))
                for i, v in enumerate(volumes))
    return snapshot(raw, raw[-1].close_time_ms + 1 + QUALITY.close_grace_ms, interval)


@pytest.mark.parametrize("interval", ["4h", "1h", "15m", "5m"])
def test_manual_preceding_window_base_units_and_alignment(interval):
    data = series([2, 6, 12, 9], interval)
    original = tuple(replace(candle) for candle in data.candles)
    result = calculate_relative_volume(data, 2)
    assert result.source is data and result.input_count == 4
    assert (result.volume_basis, result.volume_unit) == ("base_volume", "BTC")
    assert [p.baseline_volume for p in result.points] == [None, None, D(4), D(9)]
    assert [p.current_volume for p in result.points] == [D(2), D(6), D(12), D(9)]
    assert [p.value for p in result.points] == [None, None, D(3), D(1)]
    assert [(p.open_time_ms, p.close_time_ms) for p in result.points] == [
        (c.open_time_ms, c.close_time_ms) for c in data.candles
    ]
    assert data.candles == original
    assert result.latest_available and result.initialized and not result.ready
    assert result.warmup_status is WarmupStatus.POLICY_UNSET
    assert not result.strategy_ready and not result.execution_ready


@pytest.mark.parametrize("count", [20, 21])
def test_default_period_first_value_on_twenty_first_candle(count):
    result = calculate_relative_volume(series([5] * count))
    assert result.period == 20 and len(result.points) == count
    assert all(not p.initialized and not p.available for p in result.points[:20])
    assert result.initialized == result.latest_available == (count == 21)
    if count == 21:
        assert result.points[20].value == D(1)
    else:
        assert result.reason is IndicatorReason.INSUFFICIENT_CANDLES


def test_period_one_zero_baseline_current_zero_and_recovery():
    result = calculate_relative_volume(series([0, 0, 4, 0, 8, 16]), 1, IndicatorPolicy(1))
    assert [p.value for p in result.points] == [None, None, None, D(0), None, D(2)]
    assert [result.points[i].reason for i in (1, 2, 4)] == [R.ZERO_VOLUME_BASELINE] * 3
    assert result.points[1].initialized and not result.points[1].available
    assert result.points[1].warmup_status is WarmupStatus.INCOMPLETE
    assert result.ready and result.warmup_status is WarmupStatus.COMPLETE
    latest_undefined = calculate_relative_volume(series([0, 3]), 1, IndicatorPolicy(0))
    assert latest_undefined.initialized and not latest_undefined.latest_available
    assert latest_undefined.reason is R.ZERO_VOLUME_BASELINE and not latest_undefined.ready


@pytest.mark.parametrize("volume", [True, 5, 1.0, "1", None, D(-1), D("NaN"), D("sNaN"), D("Infinity")])
def test_invalid_volume_even_when_quote_volume_is_present(volume):
    data = series([1, 2, 3])
    candles = data.candles[:-1] + (replace(data.candles[-1], base_volume=volume),)
    data = replace(data, candles=candles, quality=replace(data.quality, selected_candles=candles))
    result = calculate_relative_volume(data, 1)
    assert result.reason is R.INVALID_VOLUME and not result.points


@pytest.mark.parametrize("period", [True, 0, -1, D(2)])
def test_invalid_period(period):
    assert calculate_relative_volume(series([1, 2]), period).reason is IndicatorReason.INVALID_PERIOD


def test_prefix_and_future_volume_revision_under_local_decimal_context():
    prefix = calculate_relative_volume(series([1, 3, 4]), 2)
    with localcontext() as caller:
        caller.prec = 1
        longer = calculate_relative_volume(series([1, 3, 4, 99, 2]), 2)
        revised = calculate_relative_volume(series([1, 3, 4, 0, 0]), 2)
    assert prefix.points == longer.points[:3] == revised.points[:3]
    assert prefix.points[-1].value == D(2)


def test_invalid_snapshot_membership_and_future_candle():
    data = series([1, 2, 3])
    copied = replace(data, candles=tuple(replace(candle) for candle in data.candles))
    assert IndicatorReason.NOT_SNAPSHOT_ELIGIBLE in calculate_relative_volume(copied, 1).input_issues
    forming = replace(data, analysis_cutoff_ms=data.analysis_cutoff_ms - 1)
    result = calculate_relative_volume(forming, 1)
    assert IndicatorReason.AFTER_CUTOFF in result.input_issues and not result.points
