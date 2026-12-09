from dataclasses import replace
from datetime import UTC, datetime
from decimal import Context, Decimal as D, Inexact, ROUND_HALF_EVEN, localcontext

import pytest

from test_indicators import offline_only
from test_market_structure import QUALITY, bar, snapshot, validated
from trading_bot.analysis.history_requirements import (
    HistoryReason, IndicatorHistoryRequirement, ResearchWarmupPolicy,
    ema_seed_influence, evaluate_history, plan_history,
)
from trading_bot.analysis.indicators import WarmupStatus, calculate_ema
from trading_bot.analysis.market_structure import SwingPolicy, analyze_market_structure
from trading_bot.analysis.price_zones import ZonePolicy, ZoneReason, analyze_price_zones
from trading_bot.analysis.relative_volume import RelativeVolumeReason, calculate_relative_volume
from trading_bot.analysis.wilder_indicators import calculate_adx, calculate_atr, calculate_dmi, calculate_rsi, calculate_true_range
from trading_bot.market.historical_pagination import HistoricalCutoff
from trading_bot.providers import binance_public as api
from trading_bot.providers.binance_klines import INTERVAL_MS

CONTEXT = Context(prec=75, rounding=ROUND_HALF_EVEN)
REFERENCE_LENGTH = 2400
FIXTURES = {
    "constant": lambda i: 1000,
    "uptrend": lambda i: 1000 + i,
    "downtrend": lambda i: 3500 - i,
    "alternating": lambda i: 1000 + (i % 2) * 5,
    "volatile": lambda i: 1000 + (i * 983 % 317),
    "gap": lambda i: 1000 if i < 2190 else 1500 + i % 7,
    "extended_flat": lambda i: 1000 + min(i, 2200),
    "reversal": lambda i: 1000 + (i if i < 2300 else 4600 - i),
    "zero_volume": lambda i: 1100 + i % 13,
}


def suffix(data, n):
    return replace(data, candles=data.candles[-n:])


@pytest.mark.parametrize(("minimum", "compute"), [
    (1, calculate_true_range),
    (20, lambda d: calculate_ema(d, period=20)),
    (50, lambda d: calculate_ema(d, period=50)),
    (200, lambda d: calculate_ema(d, period=200)),
    (14, calculate_atr), (15, calculate_rsi),
    (2, lambda d: calculate_dmi(d).plus_dm), (2, lambda d: calculate_dmi(d).minus_dm),
    (15, lambda d: calculate_dmi(d).plus_di), (15, lambda d: calculate_dmi(d).minus_di),
    (15, lambda d: calculate_dmi(d).dx), (28, calculate_adx), (21, calculate_relative_volume),
])
def test_exact_initialization_boundary(minimum, compute):
    data = validated([(101, 99)] * minimum)
    result = compute(data)
    assert result.points[-1].value is not None
    assert result.points[-1].close_time_ms == data.candles[-1].close_time_ms
    assert all(p.value is None for p in result.points[:-1])
    if minimum > 1:
        before = compute(suffix(data, minimum - 1))
        assert before.points[-1].value is None


@pytest.mark.parametrize("interval", ["4h", "1h", "15m", "5m"])
def test_800_count_candidate_without_warmup_approval(interval):
    data = validated([(101, 99)] * 800, interval)
    evaluation = evaluate_history(data)
    assert evaluation.source is data and all(a.eligible_count == 800 for a in evaluation.assessments)
    assert all(a.candidate_count_met for a in evaluation.assessments)
    assert not evaluation.strategy_ready and not evaluation.execution_ready
    ema = calculate_ema(data, period=200)
    assert ema.warmup_status is WarmupStatus.POLICY_UNSET and not ema.ready
    for count, expected in [(199, HistoryReason.INSUFFICIENT_INITIALIZATION_HISTORY),
                            (200, HistoryReason.BELOW_RESEARCH_CANDIDATE)]:
        item = next(x for x in evaluate_history(suffix(data, count)).assessments if x.requirement.period == 200)
        assert item.reason is expected


def test_swing_and_zone_counts_do_not_guarantee_events():
    data = validated([(101, 99)] * 150)
    for count, sufficient in [(4, False), (5, True)]:
        assert analyze_market_structure(suffix(data, count)).sufficient_candles is sufficient
    for count, reason in [(99, ZoneReason.INSUFFICIENT_LOOKBACK), (100, ZoneReason.NO_CONFIRMED_SWINGS),
                          (150, ZoneReason.NO_CONFIRMED_SWINGS)]:
        source = suffix(data, count)
        zones = analyze_price_zones(source, structure_result=analyze_market_structure(source),
                                    atr_result=calculate_atr(source))
        assert zones.reason is reason


def test_zone_lookback_boundary_and_recursive_atr_are_distinct():
    data = validated([(110 if i in (2240, 2300, 2340) else 102, 99) for i in range(2400)])

    def zones(source):
        return analyze_price_zones(source, structure_result=analyze_market_structure(source),
                                   atr_result=calculate_atr(source))

    reference, candidate, bare = (zones(suffix(data, n)) for n in (2400, 150, 100))
    assert reference.atr != candidate.atr
    assert [z.center_price for z in reference.resistances] == [D(110)]
    assert [z.center_price for z in candidate.resistances] == [D(110)]
    assert [event.pivot_open_time_ms for event in candidate.resistances[0].members] == [
        event.pivot_open_time_ms for event in reference.resistances[0].members
    ]
    assert bare.reason is ZoneReason.NO_QUALIFIED_CLUSTERS and bare.resistances == ()


def test_invalid_counts_policies_and_blocked_provenance():
    for values in [("", 1, 1, 1), ("EMA", True, 1, 2), ("EMA", 1, 2, 1)]:
        with pytest.raises(ValueError, match="INVALID_HISTORY_REQUIREMENT"):
            IndicatorHistoryRequirement(*values)
    for args in ({"swing": SwingPolicy(left_bars=0)}, {"zones": ZonePolicy(atr_period=True)}):
        with pytest.raises(ValueError, match="INVALID_RESEARCH_POLICY"):
            ResearchWarmupPolicy(**args)
    data = validated([(101, 99)] * 20)
    for blocked in (None, replace(data, analysis_cutoff_ms=data.analysis_cutoff_ms - 1)):
        result = evaluate_history(blocked)
        assert result.source is None and result.issues
        assert all(x.eligible_count is None and x.reason is HistoryReason.INVALID_INPUT for x in result.assessments)
    for period, length in [(0, 5), (True, 5), (200, 199)]:
        with pytest.raises(ValueError, match="INVALID_EMA_HISTORY"):
            ema_seed_influence(period, length)


@pytest.mark.parametrize("count", [200, 400, 600, 800, 1000, 2000])
def test_independent_ema_seed_influence_and_ambient_context(count):
    with localcontext(CONTEXT):
        exponent = count - 200
        expected = D(199 ** exponent) / D(201 ** exponent)
    with localcontext() as ambient:
        ambient.prec = 2
        ambient.traps[Inexact] = True
        result = ema_seed_influence(200, count)
    with localcontext(CONTEXT):
        assert abs(result / expected - 1) < D("1e-46")


def experimental_data(name):
    price_at = FIXTURES[name]
    raw = []
    for i in range(REFERENCE_LENGTH):
        price = price_at(i)
        flat = name == "constant" or (name == "extended_flat" and i >= 2200)
        spread = 0 if flat else (i % 19 + 1 if name == "volatile" else 1)
        candle = bar(i, price + spread, price - spread)
        raw.append(replace(candle, open=D(price), close=D(price),
                           base_volume=D(0 if name == "zero_volume" and i >= REFERENCE_LENGTH - 21 else i % 4 + 1)))
    return snapshot(tuple(raw), raw[-1].close_time_ms + 1 + QUALITY.close_grace_ms)


def independent_ema(data, period):
    closes = [c.close for c in data.candles]
    with localcontext(CONTEXT):
        weight = D(2) / (period + 1)
        result = sum(closes[:period]) / period
        for close in closes[period:]:
            result = (1 - weight) * result + weight * close
        return result


def convergence(name):
    data = experimental_data(name)
    specs = [
        ("EMA20", 80, lambda d: calculate_ema(d, period=20), D("0.01")),
        ("EMA50", 200, lambda d: calculate_ema(d, period=50), D("0.01")),
        ("EMA200", 800, lambda d: calculate_ema(d, period=200), D("0.01")),
        ("ATR14", 150, calculate_atr, D("0.01")),
        ("RSI14", 150, calculate_rsi, D("0.05")),
        ("+DI14", 150, lambda d: calculate_dmi(d).plus_di, D("0.05")),
        ("-DI14", 150, lambda d: calculate_dmi(d).minus_di, D("0.05")),
        ("DX14", 150, lambda d: calculate_dmi(d).dx, D("0.05")),
        ("ADX14", 150, calculate_adx, D("0.05")),
        ("RVOL20", 21, calculate_relative_volume, D(0)),
    ]
    results = {}
    for label, count, calculate, tolerance in specs:
        short, long = calculate(suffix(data, count)), calculate(data)
        first, reference = short.points[-1], long.points[-1]
        assert first.close_time_ms == reference.close_time_ms == data.candles[-1].close_time_ms
        assert short.points[0].open_time_ms > long.points[0].open_time_ms
        with localcontext(CONTEXT):
            if label.startswith("EMA"):
                expected = independent_ema(data, int(label[3:]))
                assert abs(expected - reference.value) < D("1e-43")
            if first.value is None or reference.value is None:
                assert name == "zero_volume" and label == "RVOL20"
                assert first.reason is reference.reason is RelativeVolumeReason.ZERO_VOLUME_BASELINE
                results[label] = (None, None, "UNDEFINED_MATCH")
            else:
                absolute = abs(first.value - reference.value)
                relative = absolute / abs(reference.value) if reference.value else None
                results[label] = (absolute, relative, "PASS" if absolute <= tolerance else "FAIL")
    return results


@pytest.mark.parametrize("name", FIXTURES)
def test_reproducible_same_cutoff_convergence_experiment(name):
    evidence = convergence(name)
    assert evidence["RVOL20"][2] == ("UNDEFINED_MATCH" if name == "zero_volume" else "PASS")
    if name == "extended_flat":
        assert evidence["RSI14"][2] == "FAIL"
        assert evidence["DX14"][2] == "FAIL"
    if name == "constant":
        assert all(item[2] == "PASS" for item in evidence.values())


@pytest.mark.parametrize("environment", ["DEMO_PUBLIC", "PRODUCTION_PUBLIC"])
@pytest.mark.parametrize(("interval", "pages", "cap"), [("4h", 4, 200), ("1h", 4, 200), ("15m", 4, 200), ("5m", 1, 1000)])
def test_history_registry_plan_alignment_and_grace(environment, interval, pages, cap):
    boundary = int(datetime(2026, 12, 7, 8, tzinfo=UTC).timestamp() * 1000)
    env = api.PublicEnvironment(environment)
    cutoff = HistoricalCutoff(boundary + 5000, env, "synthetic same-source time")
    plan = plan_history(cutoff, interval)
    assert plan.cutoff is cutoff
    assert plan.page_count == pages and plan.page_size == cap and plan.expected_candles == 800
    assert plan.window.end_exclusive_ms == boundary
    assert boundary - plan.window.start_open_time_ms == 800 * INTERVAL_MS[interval]
    earlier = plan_history(replace(cutoff, server_time_ms=boundary + 4999), interval)
    assert earlier.window.end_exclusive_ms == boundary - INTERVAL_MS[interval]
    assert plan.origin == ("https://demo-api.binance.com" if environment == "DEMO_PUBLIC" else "https://data-api.binance.vision")


def test_invalid_historical_plan():
    cutoff = HistoricalCutoff(1_796_342_400_000, api.PublicEnvironment.DEMO_PUBLIC, "synthetic")
    for interval, kwargs in (("2m", {}), ("5m", {"eligible_candles": True}), ("5m", {"eligible_candles": 10**9})):
        with pytest.raises(ValueError):
            plan_history(cutoff, interval, **kwargs)
    with pytest.raises(ValueError, match="INVALID_HISTORICAL_PLAN"):
        plan_history(replace(cutoff, provenance=""), "5m")
