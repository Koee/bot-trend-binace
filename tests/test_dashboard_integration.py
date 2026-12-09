from dataclasses import replace
from unittest.mock import Mock

from test_demo_uat import no_exchange_transport
from test_multi_timeframe_analysis import QUALITY, dataset
from trading_bot.analysis.multi_timeframe_analysis import analyze_multi_timeframe
from trading_bot.demo_uat import build_snapshot, collect_demo_snapshot


def test_projects_accepted_analysis_result_without_recalculating_values():
    market = dataset()
    analysis = analyze_multi_timeframe(market, quality_policy=QUALITY)
    view = build_snapshot(market, quality_policy=QUALITY, market_observed_ms=market.common_analysis_cutoff_ms + 25)
    assert view["data_state"] == "SYNTHETIC"
    assert view["source_environment"] == "DEMO_PUBLIC"
    assert view["observed_ms"] - view["cutoff_ms"] == 25
    assert view["analysis_status"] == analysis.status.value
    assert not view["strategy_ready"] and not view["execution_ready"]
    for result in analysis.timeframes:
        frame = view["frames"][result.source.interval]
        assert frame["candles"] == [
            [c.open_time_ms, c.close_time_ms, str(c.open), str(c.high), str(c.low), str(c.close), str(c.base_volume)]
            for c in result.candles
        ]
        assert frame["indicators"]["EMA 20"]["series"] == [
            None if point.value is None else str(point.value) for point in result.ema[0].points
        ]
        assert frame["indicators"]["EMA 200"]["reason"] == "INSUFFICIENT_CANDLES"
        assert frame["indicators"]["DX 14"]["value"] == str(result.dmi.dx.points[-1].value)
        assert frame["indicators"]["RVOL 20"]["value"] == str(result.rvol.points[-1].value)
        assert frame["volume_unit"] == "BTC"
        zones = (*result.zones.supports, *result.zones.resistances)
        assert frame["zones"] and frame["zones"] == [
            [z.kind.value, str(z.minimum_price), str(z.maximum_price), str(z.center_price),
             z.member_count, z.latest_confirmation_availability_ms] for z in zones
        ]
        assert frame["confirmed"] and frame["confirmed"] == [
            [event.kind.value, event.label.value, str(event.price), event.pivot_open_time_ms,
             event.confirmation_close_time_ms, event.available_at_ms] for event in result.structure.confirmed_events
        ]


def test_empty_and_undefined_are_projected_without_zero_substitution():
    data = dataset(flat=True, zero_volume=True)
    view = build_snapshot(data, quality_policy=QUALITY)
    for frame in view["frames"].values():
        assert frame["indicators"]["RVOL 20"]["value"] is None
        assert frame["indicators"]["RVOL 20"]["reason"] == "ZERO_VOLUME_BASELINE"
        assert frame["indicators"]["ATR 14"]["value"] == "0"
        assert frame["zones"] == frame["confirmed"] == []
        assert frame["zones_availability"] == frame["structure_availability"] == "EMPTY"


def test_fixture_state_and_live_expiration_metadata_are_distinct():
    market = dataset()
    observed = market.common_analysis_cutoff_ms + 1000
    fixture = build_snapshot(market, quality_policy=QUALITY, market_observed_ms=observed)
    live = build_snapshot(market, quality_policy=QUALITY, market_observed_ms=observed, source_mode="LIVE_DEMO")
    assert fixture["data_state"] == "SYNTHETIC" and fixture["fresh_until_ms"] is None
    assert live["data_state"] == "LIVE_DEMO"
    assert live["fresh_until_ms"] == observed + QUALITY.max_snapshot_age_ms


def test_blocked_analysis_stops_before_private_adapters():
    market = dataset()
    invalid = replace(market, common_analysis_cutoff_ms=market.common_analysis_cutoff_ms - 1)
    coordinator = Mock()
    coordinator.fetch_market_dataset.return_value = invalid
    private = Mock()
    view, evidence = collect_demo_snapshot(coordinator, private, Mock(candle_quality=QUALITY))
    assert view["data_state"] == "BLOCKED" and view["frames"] == {}
    assert view["diagnostics"] and evidence["credential_loads"] == 0
    assert private.mock_calls == []
    empty = build_snapshot(None, quality_policy=None)
    assert empty["data_state"] == "UNAVAILABLE" and empty["observed_ms"] is None
    assert "balances" not in empty["account"] and "rates" not in empty["commission"]
