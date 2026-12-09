from dataclasses import replace
from decimal import Decimal as D

import pytest

from test_market_structure import QUALITY, SHORT, bar, offline_guards, snapshot, validated
from trading_bot.analysis.market_structure import analyze_market_structure
from trading_bot.analysis.price_zones import ZonePolicy, ZoneReason as R, ZoneType, analyze_price_zones
from trading_bot.analysis.wilder_indicators import calculate_atr

RANGES = [(98, 95), (100, 90), (98, 95), (104, 92), (98, 95), (108, 94), (105, 95)]
POLICY = ZonePolicy(7, 1)


def run(data, policy=POLICY, **overrides):
    args = dict(structure_result=analyze_market_structure(data, policy=SHORT),
                atr_result=calculate_atr(data, period=policy.atr_period), policy=policy)
    return analyze_price_zones(data, **(args | overrides))


@pytest.mark.parametrize("interval", ["4h", "1h", "15m", "5m"])
def test_clusters_width_boundary_and_anti_chaining(interval):
    data = validated(RANGES, interval)
    result = run(data)
    assert result.reason is R.ZONES_AVAILABLE
    assert result.source is data
    support, = result.supports
    resistance, = result.resistances
    assert support.kind is ZoneType.SUPPORT_CANDIDATE
    assert resistance.kind is ZoneType.RESISTANCE_CANDIDATE
    assert result.atr == D(11)  # Prior close 94, final high 105.
    assert result.tolerance == D("5.5")
    assert (support.minimum_price, support.maximum_price, support.center_price, support.width) == (
        D(90), D(94), D(92), D(4),
    )
    assert (resistance.minimum_price, resistance.maximum_price, resistance.center_price, resistance.width) == (
        D(100), D(104), D(102), D(4),
    )
    assert [e.pivot_index for e in resistance.members] == [1, 3]
    assert resistance.earliest_pivot_ms == data.candles[1].open_time_ms
    assert resistance.latest_pivot_ms == data.candles[3].open_time_ms
    assert resistance.latest_confirmation_availability_ms == data.candles[4].close_time_ms + 1 + QUALITY.close_grace_ms
    assert resistance.analysis_cutoff_ms == data.analysis_cutoff_ms
    assert not result.strategy_ready and not result.execution_ready


def test_exact_tolerance_and_singleton_outside():
    data = validated(RANGES[:-1] + [(104, 95)])
    result = run(data, replace(POLICY, atr_tolerance_multiplier=D("0.4")))
    assert result.tolerance == D(4)
    assert [e.price for e in result.resistances[0].members] == [D(100), D(104)]
    assert run(data, replace(POLICY, atr_tolerance_multiplier=D("0.39"))).resistances == ()


def test_zero_atr_exact_prices_and_deterministic_order():
    data = validated([(98, 95), (100, 95), (98, 95), (100, 95), (98, 95),
                      (101, 95), (98, 95), (95, 95)])
    result = run(data, replace(POLICY, lookback_bars=8))
    assert result.atr == result.tolerance == 0
    zone, = result.resistances
    assert zone.minimum_price == zone.maximum_price == zone.center_price == 100
    assert zone.width == 0
    assert [e.pivot_index for e in zone.members] == [1, 3]


def test_support_and_resistance_do_not_merge_at_overlapping_prices():
    data = validated([(100, 95), (104, 98), (108, 104), (100, 96),
                      (109, 105), (115, 110), (116, 105), (115, 110)])
    result = run(data, ZonePolicy(8, 1, D(100), 1))
    assert len(result.supports) == len(result.resistances) == 1
    assert {e.kind.value for e in result.supports[0].members} == {"LOW"}
    assert {e.kind.value for e in result.resistances[0].members} == {"HIGH"}


def test_ranking_by_count_then_availability_and_truncation():
    raw = [(98, 95)]
    for high in (110, 110, 110, 100, 100, 120, 120):
        raw.extend([(high, 95), (98, 95)])
    data = validated(raw)
    policy = ZonePolicy(len(raw), 1, D(0), 2)
    result = run(data, policy)
    assert [z.center_price for z in result.resistances] == [110, 120, 100]
    limited = run(data, replace(policy, max_zones_per_side=1))
    assert limited.resistances == (replace(result.resistances[0], policy=limited.policy),)
    assert limited.qualified_resistance_count == 3 and limited.truncated
    assert not result.truncated


def test_pivot_lookback_boundary_and_short_history():
    data = validated(RANGES)
    policy = ZonePolicy(4, 1, D(100), 1)
    assert [e.pivot_index for e in run(data, policy).resistances[0].members] == [3, 5]
    assert [e.pivot_index for e in run(data, replace(policy, lookback_bars=3)).resistances[0].members] == [5]
    assert run(data, replace(policy, lookback_bars=8)).reason is R.INSUFFICIENT_LOOKBACK


def test_as_of_prefix_candidates_and_later_change():
    raw = tuple(bar(i, hi, lo) for i, (hi, lo) in enumerate(RANGES + [(112, 91), (104, 95)]))
    cutoff = raw[7].close_time_ms + 1 + QUALITY.close_grace_ms
    original, longer = snapshot(raw[:8], cutoff), snapshot(raw, cutoff)
    policy = ZonePolicy(8, 1, D(100), 1)
    before, reconstructed = run(original, policy), run(longer, policy)
    assert (before.supports, before.resistances, before.atr) == (
        reconstructed.supports, reconstructed.resistances, reconstructed.atr,
    )
    assert 7 not in {e.pivot_index for z in before.resistances for e in z.members}
    assert analyze_market_structure(longer, policy=SHORT).unconfirmed_candidates
    later = snapshot(raw, raw[-1].close_time_ms + 1 + QUALITY.close_grace_ms)
    assert 7 in {e.pivot_index for z in run(later, policy).resistances for e in z.members}
    assert run(original, policy, atr_result=calculate_atr(later, period=1)).reason is R.INCOMPATIBLE_PROVENANCE
    assert run(original, policy, structure_result=analyze_market_structure(later, policy=SHORT)).reason is R.INCOMPATIBLE_PROVENANCE


@pytest.mark.parametrize("overrides", [
    {"lookback_bars": True}, {"atr_period": 0}, {"min_confirmed_swings": -1},
    {"max_zones_per_side": 0}, {"atr_tolerance_multiplier": 1},
    {"atr_tolerance_multiplier": D("-1")}, {"atr_tolerance_multiplier": D("NaN")},
    {"atr_tolerance_multiplier": D("Infinity")},
])
def test_bad_policy(overrides):
    data = validated(RANGES)
    assert run(data, policy=replace(POLICY, **overrides)).reason is R.INVALID_POLICY


@pytest.mark.parametrize("value", [D("-1"), D("Infinity"), D("sNaN"), 1])
def test_invalid_atr(value):
    data = validated(RANGES)
    atr = calculate_atr(data, period=1)
    atr = replace(atr, points=atr.points[:-1] + (replace(atr.points[-1], value=value),))
    assert run(data, atr_result=atr).reason is R.INVALID_ATR


def test_missing_atr_and_empty_reasons():
    data = validated([(98, 95)] * 7)
    assert run(data, atr_result=None).reason is R.MISSING_ATR
    assert run(data, replace(POLICY, atr_period=8)).reason is R.MISSING_ATR
    result = run(data)
    assert result.reason is R.NO_CONFIRMED_SWINGS
    assert result.supports == result.resistances == ()
    single = run(validated([(98, 95), (100, 95), (98, 95)]), ZonePolicy(3, 1))
    assert single.reason is R.NO_QUALIFIED_CLUSTERS
    assert single.supports == single.resistances == ()


def test_duplicate_and_malformed_events_fail_closed():
    data = validated(RANGES)
    structure = analyze_market_structure(data, policy=SHORT)
    bad = replace(structure, confirmed_events=structure.confirmed_events + structure.confirmed_events[:1])
    assert run(data, structure_result=bad).reason is R.INVALID_SWING_EVENTS
    bad = replace(structure, confirmed_events=(replace(structure.confirmed_events[0], price=D("sNaN")),))
    assert run(data, structure_result=bad).reason is R.INVALID_SWING_EVENTS


def test_mixed_source_and_same_timestamp_different_history():
    data = validated(RANGES)
    other = validated([(98, 90)] + RANGES[1:])
    assert run(data, atr_result=calculate_atr(other, period=1)).reason is R.INCOMPATIBLE_PROVENANCE
    assert run(data, structure_result=analyze_market_structure(other, policy=SHORT)).reason is R.INCOMPATIBLE_PROVENANCE
    other_interval = validated(RANGES, "1h")
    assert run(data, atr_result=calculate_atr(other_interval, period=1)).reason is R.INCOMPATIBLE_PROVENANCE
    copied = replace(data, candles=tuple(replace(candle) for candle in data.candles))
    assert run(copied).reason is R.INVALID_INPUT
