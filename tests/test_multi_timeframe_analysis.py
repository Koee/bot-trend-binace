from dataclasses import FrozenInstanceError, replace
from decimal import Decimal as D, Inexact, localcontext
import time

import pytest

from test_indicators import offline_only
from test_multi_timeframe import BASE, fixture_service
from trading_bot.analysis import multi_timeframe_analysis as engine
from trading_bot.analysis.indicators import IndicatorReason, WarmupStatus
from trading_bot.analysis.price_zones import ZoneReason
from trading_bot.analysis.relative_volume import RelativeVolumeReason
from trading_bot.market.candle_quality import evaluate_candle_quality
from trading_bot.market import market_data_service
from trading_bot.market.multi_timeframe import REQUIRED_INTERVALS, MultiTimeframePolicy
from trading_bot.providers import binance_public as api
from trading_bot.providers.binance_demo_private import BinanceDemoPrivateClient
from trading_bot.providers.binance_klines import INTERVAL_MS

QUALITY = MultiTimeframePolicy().candle_quality


def dataset(count=199, *, flat=False, zero_volume=False, future=0, shift_ms=0, anchors=None,
            environment_name="DEMO_PUBLIC"):
    """Rebuild validated synthetic histories using genuine coordinator timing evidence."""
    coordinator, _, _, _, env = fixture_service(base=BASE + shift_ms, environment_name=environment_name)
    original = coordinator.fetch_market_dataset()
    assert original.ready
    frames, acquisitions, alignments = {}, {}, {}
    for interval in REQUIRED_INTERVALS:
        step = INTERVAL_MS[interval]
        acquisition = original.per_timeframe[interval]
        last = acquisition.selected_candles[-1]
        start = anchors[interval] if anchors else last.open_time_ms - (count - 1) * step
        raw = []
        for index, opened in enumerate(range(start, last.open_time_ms + (future + 1) * step, step)):
            close = D(100 if flat else (99, 99, 100, 101, 101, 100)[index % 6])
            raw.append(replace(
                last, open_time_ms=opened, close_time_ms=opened + step - 1,
                open=close, close=close,
                high=close if flat else D(106 if index % 8 == 2 else 104),
                low=close if flat else D(94 if index % 8 == 6 else 96),
                base_volume=D(0 if zero_volume else 2),
            ))
        metadata = acquisition.snapshot_metadata
        evaluation = metadata.acquisition_end_monotonic_ms + acquisition.quality.snapshot_age_ms
        quality = evaluate_candle_quality(raw, env, "BTCUSDT", interval, acquisition.time_reference,
                                          metadata, QUALITY, evaluation)
        assert quality.data_ready
        aligned = tuple(c for c in quality.selected_candles
                        if c.close_time_ms + 1 + QUALITY.close_grace_ms <= original.common_analysis_cutoff_ms)
        acquisitions[interval] = replace(acquisition, quality=quality)
        frames[interval] = aligned
        alignments[interval] = replace(original.alignment[interval], aligned_count=len(aligned))
    return replace(original, dataset=frames, per_timeframe=acquisitions, alignment=alignments)


def analyze(data, **kwargs):
    return engine.analyze_multi_timeframe(data, **({"quality_policy": QUALITY} | kwargs))


def test_coordinator_dataset_with_199_candles():
    data = dataset()
    result = analyze(data)
    assert result.dataset_valid and result.status is engine.AnalysisStatus.PARTIAL_RESEARCH
    assert (result.environment, result.symbol, result.common_cutoff_ms) == (
        api.PublicEnvironment.DEMO_PUBLIC, "BTCUSDT", data.common_analysis_cutoff_ms,
    )
    assert result.quality_policy is QUALITY
    assert result.required_intervals == tuple(frame.source.interval for frame in result.timeframes)
    assert not result.strategy_ready and not result.execution_ready
    for interval, frame in zip(REQUIRED_INTERVALS, result.timeframes, strict=True):
        assert frame.source.candles is data.dataset[interval]
        assert frame.source.quality is data.per_timeframe[interval].quality
        assert frame.source.analysis_cutoff_ms == result.common_cutoff_ms
        assert len(frame.candles) == 199 and frame.latest_closed_candle is frame.candles[-1]
        assert tuple(item.period for item in frame.ema) == (20, 50, 200)
        assert frame.ema[-1].reason is IndicatorReason.INSUFFICIENT_CANDLES
        assert all(point.value is None for point in frame.ema[-1].points)
        aligned = (
            *frame.ema[:2], frame.atr, frame.rsi, frame.dmi.plus_dm, frame.dmi.minus_dm,
            frame.dmi.plus_di, frame.dmi.minus_di, frame.dmi.dx, frame.adx, frame.rvol,
        )
        for item in aligned:
            assert item.points[-1].value is not None and item.warmup_status is WarmupStatus.POLICY_UNSET
            assert [(p.open_time_ms, p.close_time_ms) for p in item.points] == [
                (c.open_time_ms, c.close_time_ms) for c in frame.candles
            ]
        assert frame.rvol.points[-1].value == 1
        assert frame.zones.source is frame.source and frame.zones.atr == frame.atr.points[-1].value
        assert frame.structure.quality is frame.source.quality
    assert sum(d.reason is IndicatorReason.INSUFFICIENT_CANDLES for d in result.diagnostics) == 4


def test_direct_validated_coordinator_output_needs_no_runtime_services(monkeypatch):
    worker, _, _, calls, _ = fixture_service()
    data = worker.fetch_market_dataset()

    def forbidden(*args, **kwargs):
        pytest.fail("analysis attempted acquisition, private access, or a clock read")

    with monkeypatch.context() as guard:
        guard.setattr(type(worker), "fetch_market_dataset", forbidden)
        guard.setattr(market_data_service.MarketDataService, "fetch_validated_candles", forbidden)
        guard.setattr(BinanceDemoPrivateClient, "get_account", forbidden)
        guard.setattr(BinanceDemoPrivateClient, "get_commission", forbidden)
        for name in ("time", "time_ns", "monotonic", "monotonic_ns"):
            guard.setattr(time, name, forbidden)
        result = analyze(data)
    assert result.dataset_valid and len(result.timeframes) == 4 and len(calls) == 8


def test_structured_component_failure_marks_snapshot_failed(monkeypatch):
    data = dataset()
    original = engine.calculate_rsi

    def calculation_failure(*args, **kwargs):
        result = original(*args, **kwargs)
        reason = IndicatorReason.DECIMAL_CALCULATION_FAILED
        return replace(result, reason=reason, issues=(reason,), points=())

    monkeypatch.setattr(engine, "calculate_rsi", calculation_failure)
    result = analyze(data)
    assert result.dataset_valid and result.status is engine.AnalysisStatus.COMPONENT_FAILED
    assert len(result.timeframes) == 4
    assert sum(item.component == "RSI" and item.reason is IndicatorReason.DECIMAL_CALCULATION_FAILED
               for item in result.diagnostics) == 4


@pytest.mark.parametrize("count", [200, 240])
def test_ema_200_initializes_with_longer_synthetic_history(count):
    result = analyze(dataset(count))
    assert result.dataset_valid
    for frame in result.timeframes:
        ema = frame.ema[-1]
        assert ema.first_valid_output_timestamp_ms == frame.candles[199].close_time_ms
        assert ema.valid_output_count == count - 199
        assert ema.reason is IndicatorReason.WARMUP_POLICY_UNSET and not ema.ready


def test_empty_and_zero_outputs_are_distinct():
    result = analyze(dataset(flat=True, zero_volume=True))
    assert result.dataset_valid and result.status is engine.AnalysisStatus.PARTIAL_RESEARCH
    for frame in result.timeframes:
        assert frame.atr.points[-1].value == frame.adx.points[-1].value == 0
        assert frame.rsi.points[-1].value == 50
        assert frame.rvol.reason is RelativeVolumeReason.ZERO_VOLUME_BASELINE
        assert frame.rvol.points[-1].value is None and frame.rvol.points[-1].baseline_volume == 0
        assert not frame.structure.confirmed_events and not frame.zones.supports and not frame.zones.resistances
        statuses = {item.component: item.availability for item in frame.components}
        assert statuses["ATR"] is engine.Availability.AVAILABLE
        assert statuses["RVOL"] is engine.Availability.UNAVAILABLE
        assert statuses["MARKET_STRUCTURE"] is statuses["PRICE_ZONES"] is engine.Availability.EMPTY


def test_qualified_zones_and_event_availability_in_default_policy():
    result = analyze(dataset(200))
    assert result.status is engine.AnalysisStatus.RESEARCH_AVAILABLE
    for frame in result.timeframes:
        assert frame.zones.reason is ZoneReason.ZONES_AVAILABLE
        assert frame.zones.supports[0].center_price == 94
        assert frame.zones.resistances[0].center_price == 106
        for event in frame.structure.confirmed_events:
            assert event.available_at_ms == event.confirmation_close_time_ms + 1 + QUALITY.close_grace_ms
            assert event.available_at_ms <= result.common_cutoff_ms
        assert set(frame.zones.supports[0].members) <= set(frame.structure.confirmed_events)


def test_reproducibility_under_new_future_candles_and_decimal_context():
    data = dataset()
    before = analyze(data)
    anchors = {interval: candles[0].open_time_ms for interval, candles in data.dataset.items()}
    with_forming = dataset(future=1)
    with localcontext() as ctx:
        ctx.prec = 2
        ctx.traps[Inexact] = True
        as_of = analyze(with_forming)
        again = analyze(data)
    later = analyze(dataset(shift_ms=INTERVAL_MS["4h"], anchors=anchors))
    assert before == again
    for old, rebuilt, new in zip(before.timeframes, as_of.timeframes, later.timeframes, strict=True):
        assert rebuilt.candles == old.candles
        assert old.zones.supports and old.zones.resistances
        assert rebuilt.zones.supports == old.zones.supports and rebuilt.zones.resistances == old.zones.resistances
        assert rebuilt.zones.reason is old.zones.reason and rebuilt.zones.tolerance == old.zones.tolerance
        assert new.ema[0].points[:199] == old.ema[0].points
        assert new.atr.points[:199] == old.atr.points
        assert new.rvol.points[:199] == old.rvol.points
        assert new.structure.events_available_at(before.common_cutoff_ms) == old.structure.confirmed_events
    with pytest.raises(FrozenInstanceError):
        before.common_cutoff_ms = 0


@pytest.mark.parametrize("case", [
    "blocked", "wrong_symbol", "wrong_source", "wrong_interval", "missing", "duplicate",
    "bad_cutoff", "dishonest_cutoff", "mixed_history", "forming", "bad_policy_metadata", "bad_ohlc", "bad_volume",
])
def test_dataset_rejection(case):
    data = dataset()
    frames = dict(data.dataset)
    alignment = dict(data.alignment)
    interval = "5m"
    history = frames[interval]
    if case == "blocked":
        data = replace(data, reason=type(data.reason).MISSING_TIMEFRAME)
    elif case == "wrong_symbol":
        data = replace(data, symbol="ETHUSDT")
    elif case == "wrong_source":
        frames[interval] = dataset(environment_name="PRODUCTION_PUBLIC").dataset[interval]
    elif case == "wrong_interval":
        frames[interval] = frames["15m"]
    elif case == "missing":
        frames.pop(interval)
    elif case == "duplicate":
        data = replace(data, completed_intervals=("4h", "1h", "15m", "15m"))
    elif case == "bad_cutoff":
        data = replace(data, common_analysis_cutoff_ms=True)
    elif case == "dishonest_cutoff":
        data = replace(data, common_analysis_cutoff_ms=data.common_analysis_cutoff_ms - 1)
        alignment = {k: replace(v, server_time_lower_ms=v.server_time_lower_ms - 1) for k, v in alignment.items()}
    elif case == "mixed_history":
        frames[interval] = tuple(replace(c) for c in history)
    elif case == "forming":
        last = history[-1]
        step = INTERVAL_MS[interval]
        forming = replace(last, open_time_ms=last.open_time_ms + step, close_time_ms=last.close_time_ms + step)
        frames[interval] += (forming,)
        alignment[interval] = replace(alignment[interval], aligned_count=len(history) + 1,
                                      latest_selected_open_time_ms=forming.open_time_ms,
                                      latest_expected_open_time_ms=forming.open_time_ms)
    elif case == "bad_policy_metadata":
        result = analyze(data, quality_policy=replace(QUALITY, minimum_closed_candles=200))
        assert result.status is engine.AnalysisStatus.INVALID_DATASET
        return
    else:
        fields = {"high": D(1)} if case == "bad_ohlc" else {"base_volume": D("NaN")}
        frames[interval] = history[:-1] + (replace(history[-1], **fields),)
        acquisitions = dict(data.per_timeframe)
        acquired = acquisitions[interval]
        acquisitions[interval] = replace(acquired, quality=replace(acquired.quality, selected_candles=frames[interval]))
        data = replace(data, per_timeframe=acquisitions)
    result = analyze(replace(data, dataset=frames, alignment=alignment))
    assert result.status is engine.AnalysisStatus.INVALID_DATASET and not result.dataset_valid
    assert result.diagnostics and not result.timeframes


def test_policy_validation_and_safe_component_exception(monkeypatch):
    data = dataset()
    for policy in (engine.AnalysisPolicy(ema_periods=(20, 20)), engine.AnalysisPolicy(atr_period=3),
                   engine.AnalysisPolicy(rvol_period=True)):
        assert analyze(data, policy=policy).status is engine.AnalysisStatus.INVALID_POLICY

    def broken(*args, **kwargs):
        raise RuntimeError("raw internal error must not be displayed")

    monkeypatch.setattr(engine, "calculate_atr", broken)
    failure = analyze(data)
    assert failure.status is engine.AnalysisStatus.COMPONENT_FAILED and failure.dataset_valid
    assert not failure.timeframes
    assert failure.diagnostics == (engine.AnalysisDiagnostic(engine.AnalysisStatus.COMPONENT_FAILED, "4h", "ATR"),)
