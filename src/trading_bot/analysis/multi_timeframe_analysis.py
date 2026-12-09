"""Integrated research analysis over one validated, cutoff-aligned dataset."""

from __future__ import annotations

from dataclasses import dataclass, replace
from collections.abc import Mapping
from decimal import Decimal
from enum import StrEnum
from functools import partial

from ..market.candle_quality import CandleQualityPolicy, _timing, evaluate_candle_quality
from ..market.history_assembly import (
    AssembledHistory, AssemblyReason, HistoricalSegment, HistoryAssemblyPolicy, RecentSegment, assemble_history,
)
from ..market.historical_pagination import HistoricalCutoff
from ..market.multi_timeframe import REQUIRED_INTERVALS, MultiTimeframeResult, _latest_open
from ..providers import binance_public as api
from ..providers.binance_klines import INTERVAL_MS, Candle
from .indicators import (
    RESEARCH_EMA_PERIODS, IndicatorInput, IndicatorInputError, IndicatorReason, IndicatorResult,
    WarmupStatus, _input_issues, _integer, calculate_ema, input_from_multitimeframe,
)
from .market_structure import MarketStructureResult, StructureReason, SwingPolicy, analyze_market_structure
from .price_zones import PriceZoneResult, ZonePolicy, ZoneReason, _valid_policy as _valid_zone_policy, analyze_price_zones
from .relative_volume import RelativeVolumeReason, RelativeVolumeResult, calculate_relative_volume
from .wilder_indicators import DmiResult, calculate_adx, calculate_atr, calculate_dmi, calculate_rsi


class AnalysisStatus(StrEnum):
    INVALID_POLICY = "INVALID_POLICY"
    INVALID_DATASET = "INVALID_DATASET"
    COMPONENT_FAILED = "COMPONENT_FAILED"
    PARTIAL_RESEARCH = "PARTIAL_RESEARCH"
    RESEARCH_AVAILABLE = "RESEARCH_AVAILABLE"


class Availability(StrEnum):
    AVAILABLE = "AVAILABLE"
    UNAVAILABLE = "UNAVAILABLE"
    EMPTY = "EMPTY"
    FAILED = "FAILED"


@dataclass(frozen=True, slots=True)
class AnalysisPolicy:
    ema_periods: tuple[int, ...] = RESEARCH_EMA_PERIODS
    atr_period: int = 14
    rsi_period: int = 14
    dmi_adx_period: int = 14
    swing: SwingPolicy = SwingPolicy()
    zones: ZonePolicy = ZonePolicy()
    rvol_period: int = 20


@dataclass(frozen=True, slots=True)
class ComponentAvailability:
    component: str
    availability: Availability
    reason: StrEnum
    warmup: WarmupStatus | None = None


@dataclass(frozen=True, slots=True)
class AnalysisDiagnostic:
    reason: StrEnum
    interval: str | None = None
    component: str | None = None


@dataclass(frozen=True, slots=True)
class TimeframeAnalysisResult:
    source: IndicatorInput
    ema: tuple[IndicatorResult, ...]
    atr: IndicatorResult
    rsi: IndicatorResult
    dmi: DmiResult
    adx: IndicatorResult
    structure: MarketStructureResult
    zones: PriceZoneResult
    rvol: RelativeVolumeResult

    @property
    def candles(self) -> tuple[Candle, ...]:
        return self.source.candles

    @property
    def latest_closed_candle(self) -> Candle:
        return self.candles[-1]

    @property
    def components(self) -> tuple[ComponentAvailability, ...]:
        series = (
            *((f"EMA_{item.period}", item) for item in self.ema),
            ("ATR", self.atr), ("RSI", self.rsi),
            ("PLUS_DM", self.dmi.plus_dm), ("MINUS_DM", self.dmi.minus_dm),
            ("PLUS_DI", self.dmi.plus_di), ("MINUS_DI", self.dmi.minus_di),
            ("DX", self.dmi.dx), ("ADX", self.adx), ("RVOL", self.rvol),
        )
        structure_available = Availability.AVAILABLE if self.structure.confirmed_events else Availability.EMPTY
        if not self.structure.input_valid:
            structure_available = Availability.FAILED
        elif self.structure.reason is StructureReason.INSUFFICIENT_CANDLES:
            structure_available = Availability.UNAVAILABLE
        zone_available = {
            ZoneReason.ZONES_AVAILABLE: Availability.AVAILABLE,
            ZoneReason.NO_CONFIRMED_SWINGS: Availability.EMPTY,
            ZoneReason.NO_QUALIFIED_CLUSTERS: Availability.EMPTY,
            ZoneReason.MISSING_ATR: Availability.UNAVAILABLE,
            ZoneReason.INSUFFICIENT_LOOKBACK: Availability.UNAVAILABLE,
        }.get(self.zones.reason, Availability.FAILED)
        return (
            *(_series_availability(name, item) for name, item in series),
            ComponentAvailability("MARKET_STRUCTURE", structure_available, self.structure.reason),
            ComponentAvailability("PRICE_ZONES", zone_available, self.zones.reason),
        )


@dataclass(frozen=True, slots=True)
class MultiTimeframeAnalysisSnapshot:
    status: AnalysisStatus
    dataset_valid: bool = False
    environment: api.PublicEnvironment | None = None
    symbol: str | None = None
    common_cutoff_ms: int | None = None
    policy: AnalysisPolicy | None = None
    quality_policy: CandleQualityPolicy | None = None
    required_intervals: tuple[str, ...] = REQUIRED_INTERVALS
    timeframes: tuple[TimeframeAnalysisResult, ...] = ()
    diagnostics: tuple[AnalysisDiagnostic, ...] = ()
    assembled_histories: tuple[AssembledHistory, ...] = ()

    @property
    def strategy_ready(self) -> bool:
        return False

    @property
    def execution_ready(self) -> bool:
        return False


def _series_availability(name: str, result: IndicatorResult | RelativeVolumeResult) -> ComponentAvailability:
    if result.points and result.points[-1].value is not None:
        status = Availability.AVAILABLE
    elif result.reason in (IndicatorReason.INSUFFICIENT_CANDLES, RelativeVolumeReason.ZERO_VOLUME_BASELINE):
        status = Availability.UNAVAILABLE
    else:
        status = Availability.FAILED
    return ComponentAvailability(name, status, result.reason, result.warmup_status)


def _valid_policy(policy: AnalysisPolicy) -> bool:
    if type(policy) is not AnalysisPolicy or type(policy.ema_periods) is not tuple or not policy.ema_periods:
        return False
    if type(policy.swing) is not SwingPolicy or not _valid_zone_policy(policy.zones):
        return False
    periods = (*policy.ema_periods, policy.atr_period, policy.rsi_period, policy.dmi_adx_period,
               policy.rvol_period, policy.swing.left_bars, policy.swing.right_bars)
    return (
        all(_integer(value, 1) for value in periods)
        and len(set(policy.ema_periods)) == len(policy.ema_periods)
        and policy.atr_period == policy.zones.atr_period
    )


def _validate_input(data: IndicatorInput, dataset: MultiTimeframeResult) -> None:
    issues = _input_issues(data, require_ohlc=True)
    if issues:
        raise IndicatorInputError(next(reason for reason in IndicatorReason if reason in issues))
    if any(
        type(value) is not Decimal or not value.is_finite() or value < 0
        for candle in data.candles for value in (candle.base_volume, candle.quote_volume)
    ):
        raise IndicatorInputError(IndicatorReason.INVALID_INPUT)

    metadata = dataset.per_timeframe[data.interval]
    snapshot = data.quality.snapshot_metadata
    reference = snapshot.time_reference
    evaluation = data.cutoff_evaluation_monotonic_ms
    alignment = dataset.alignment[data.interval]
    timing_issues = set()
    bounds, sample_age, snapshot_age = _timing(
        reference, snapshot, data.environment, evaluation, data.quality_policy, timing_issues,
    )
    if (
        bounds is None or timing_issues or metadata.time_reference is not reference
        or alignment.server_time_lower_ms != bounds.evaluation_lower_ms
        or alignment.server_time_upper_ms != reference.server_time_ms + evaluation - reference.request_start_monotonic_ms
        or alignment.server_time_sample_age_ms != sample_age or alignment.snapshot_age_ms != snapshot_age
    ):
        raise IndicatorInputError(IndicatorReason.INVALID_PROVENANCE)


class _ComponentFailure(Exception):
    def __init__(self, component: str) -> None:
        self.component = component
        super().__init__(component)


def _calculate[T](component: str, calculation: partial[T]) -> T:
    try:
        return calculation()
    except Exception:
        raise _ComponentFailure(component) from None


def _analyze_frame(data: IndicatorInput, policy: AnalysisPolicy) -> TimeframeAnalysisResult:
    ema = tuple(
        _calculate(f"EMA_{period}", partial(calculate_ema, data, period=period)) for period in policy.ema_periods
    )
    atr = _calculate("ATR", partial(calculate_atr, data, period=policy.atr_period))
    rsi = _calculate("RSI", partial(calculate_rsi, data, period=policy.rsi_period))
    dmi = _calculate("DMI", partial(calculate_dmi, data, period=policy.dmi_adx_period))
    adx = _calculate("ADX", partial(calculate_adx, data, period=policy.dmi_adx_period))
    structure = _calculate("MARKET_STRUCTURE", partial(analyze_market_structure, data, policy=policy.swing))
    zones = _calculate("PRICE_ZONES", partial(
        analyze_price_zones, data, structure_result=structure, atr_result=atr, policy=policy.zones,
    ))
    rvol = _calculate("RVOL", partial(calculate_relative_volume, data, period=policy.rvol_period))
    return TimeframeAnalysisResult(data, ema, atr, rsi, dmi, adx, structure, zones, rvol)


def _coordinated_inputs(dataset, quality_policy):
    inputs = []
    for interval in REQUIRED_INTERVALS:
        data = input_from_multitimeframe(dataset, interval, quality_policy=quality_policy)
        _validate_input(data, dataset)
        inputs.append(data)

    strongest_lower = max(entry.server_time_lower_ms for entry in dataset.alignment.values())
    if strongest_lower > min(entry.server_time_upper_ms for entry in dataset.alignment.values()) or any(
        data.candles[-1].open_time_ms != _latest_open(strongest_lower, data.close_grace_ms, INTERVAL_MS[data.interval])
        for data in inputs
    ):
        raise IndicatorInputError(IndicatorReason.INVALID_PROVENANCE)
    return tuple(inputs)


def analyze_multi_timeframe(
    validated_dataset: MultiTimeframeResult, *, quality_policy: CandleQualityPolicy,
    policy: AnalysisPolicy = AnalysisPolicy(),
) -> MultiTimeframeAnalysisSnapshot:
    """Compute all dependent results internally from the original closed candle objects."""
    if not _valid_policy(policy) or type(quality_policy) is not CandleQualityPolicy:
        return MultiTimeframeAnalysisSnapshot(AnalysisStatus.INVALID_POLICY)
    try:
        inputs = _coordinated_inputs(validated_dataset, quality_policy)
    except IndicatorInputError as error:
        return MultiTimeframeAnalysisSnapshot(
            AnalysisStatus.INVALID_DATASET, diagnostics=(AnalysisDiagnostic(error.reason),),
        )
    return _analyze_inputs(inputs, policy)


def analyze_assembled_history(
    historical_by_interval: Mapping[str, HistoricalSegment | AssembledHistory],
    recent_dataset: MultiTimeframeResult, *, quality_policy: CandleQualityPolicy,
    assembly_policy: HistoryAssemblyPolicy = HistoryAssemblyPolicy(),
    policy: AnalysisPolicy = AnalysisPolicy(),
) -> MultiTimeframeAnalysisSnapshot:
    """Review assembled candles using genuine recent timing and preserve both source records."""
    if not _valid_policy(policy) or type(quality_policy) is not CandleQualityPolicy:
        return MultiTimeframeAnalysisSnapshot(AnalysisStatus.INVALID_POLICY)
    if not isinstance(historical_by_interval, Mapping) or set(historical_by_interval) != set(REQUIRED_INTERVALS):
        return MultiTimeframeAnalysisSnapshot(
            AnalysisStatus.INVALID_DATASET, diagnostics=(AnalysisDiagnostic(IndicatorReason.DATASET_INCOMPLETE),),
        )
    try:
        recent_inputs = _coordinated_inputs(recent_dataset, quality_policy)
    except IndicatorInputError as error:
        return MultiTimeframeAnalysisSnapshot(
            AnalysisStatus.INVALID_DATASET, diagnostics=(AnalysisDiagnostic(error.reason),),
        )
    cutoff = HistoricalCutoff(recent_dataset.common_analysis_cutoff_ms, recent_dataset.environment,
                              "coordinator common conservative cutoff")
    inputs, histories = [], []
    for data in recent_inputs:
        result = assemble_history(historical_by_interval[data.interval], RecentSegment(data), cutoff,
                                  quality_policy=quality_policy, policy=assembly_policy)
        if not result.valid or result.interval != data.interval:
            reason = result.reason if not result.valid else AssemblyReason.INCOMPATIBLE_SOURCE
            return MultiTimeframeAnalysisSnapshot(
                AnalysisStatus.INVALID_DATASET, diagnostics=(AnalysisDiagnostic(reason, data.interval, "HISTORY"),),
            )
        candles = result.candles
        metadata = data.quality.snapshot_metadata
        evaluation = metadata.acquisition_end_monotonic_ms + data.quality.snapshot_age_ms
        quality = evaluate_candle_quality(candles, data.environment, data.symbol, data.interval,
                                         metadata.time_reference, metadata, quality_policy, evaluation)
        extended = replace(data, candles=candles, quality=quality)
        if _input_issues(extended, require_ohlc=True):
            return MultiTimeframeAnalysisSnapshot(
                AnalysisStatus.INVALID_DATASET,
                diagnostics=(AnalysisDiagnostic(IndicatorReason.INVALID_PROVENANCE, data.interval, "HISTORY"),),
            )
        inputs.append(extended)
        histories.append(result)
    return _analyze_inputs(tuple(inputs), policy, tuple(histories))


def _analyze_inputs(inputs, policy, histories=()):
    first = inputs[0]
    shared = dict(
        dataset_valid=True, environment=first.environment, symbol=first.symbol,
        common_cutoff_ms=first.analysis_cutoff_ms, policy=policy, quality_policy=first.quality_policy,
        assembled_histories=histories,
    )
    frames = []
    for data in inputs:
        try:
            frames.append(_analyze_frame(data, policy))
        except _ComponentFailure as error:
            return MultiTimeframeAnalysisSnapshot(
                AnalysisStatus.COMPONENT_FAILED, **shared,
                diagnostics=(AnalysisDiagnostic(AnalysisStatus.COMPONENT_FAILED, data.interval, error.component),),
            )

    diagnostics = [
        AnalysisDiagnostic(history.reason, history.interval, "HISTORY")
        for history in histories if history.reason is AssemblyReason.INSUFFICIENT_HISTORY
    ]
    failed = False
    for frame in frames:
        for component in frame.components:
            if component.availability is not Availability.AVAILABLE:
                diagnostics.append(AnalysisDiagnostic(component.reason, frame.source.interval, component.component))
            failed |= component.availability is Availability.FAILED
    status = AnalysisStatus.COMPONENT_FAILED if failed else (
        AnalysisStatus.PARTIAL_RESEARCH if diagnostics else AnalysisStatus.RESEARCH_AVAILABLE
    )
    return MultiTimeframeAnalysisSnapshot(status, **shared, timeframes=tuple(frames), diagnostics=tuple(diagnostics))
