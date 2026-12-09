"""Causal indicators over explicitly supplied, quality-approved closed candles."""

from dataclasses import dataclass, replace
from decimal import Context, Decimal, DecimalException, ROUND_HALF_EVEN, localcontext
from enum import StrEnum

from ..market.candle_quality import CandleQualityPolicy, CandleQualityResult, CandleSnapshotMetadata, _timing
from ..market import market_data_service as market
from ..market.multi_timeframe import REQUIRED_INTERVALS, MultiTimeframeResult, TimeframeAlignment
from ..providers.binance_klines import INTERVAL_MS, Candle
from ..providers import binance_public as api

RESEARCH_EMA_PERIODS = (20, 50, 200)
_EMA_CONTEXT = Context(prec=50, rounding=ROUND_HALF_EVEN, Emin=-999999, Emax=999999, clamp=0, traps=[])


class IndicatorReason(StrEnum):
    INVALID_PERIOD = "INVALID_PERIOD"
    INVALID_POLICY = "INVALID_POLICY"
    INVALID_INPUT = "INVALID_INPUT"
    UNSUPPORTED_SYMBOL = "UNSUPPORTED_SYMBOL"
    UNSUPPORTED_INTERVAL = "UNSUPPORTED_INTERVAL"
    EMPTY_INPUT = "EMPTY_INPUT"
    MIXED_ENVIRONMENT = "MIXED_ENVIRONMENT"
    MIXED_SYMBOL = "MIXED_SYMBOL"
    MIXED_INTERVAL = "MIXED_INTERVAL"
    INVALID_TIMESTAMP = "INVALID_TIMESTAMP"
    DUPLICATE_TIMESTAMP = "DUPLICATE_TIMESTAMP"
    OUT_OF_ORDER = "OUT_OF_ORDER"
    MISSING_CANDLES = "MISSING_CANDLES"
    INVALID_CLOSE = "INVALID_CLOSE"
    INVALID_OHLC = "INVALID_OHLC"
    AFTER_CUTOFF = "AFTER_CUTOFF"
    NOT_SNAPSHOT_ELIGIBLE = "NOT_SNAPSHOT_ELIGIBLE"
    INVALID_PROVENANCE = "INVALID_PROVENANCE"
    DATASET_BLOCKED = "DATASET_BLOCKED"
    DATASET_INCOMPLETE = "DATASET_INCOMPLETE"
    INSUFFICIENT_CANDLES = "INSUFFICIENT_CANDLES"
    DECIMAL_CALCULATION_FAILED = "DECIMAL_CALCULATION_FAILED"
    WARMUP_POLICY_UNSET = "WARMUP_POLICY_UNSET"
    WARMUP_INCOMPLETE = "WARMUP_INCOMPLETE"
    READY = "READY"


class WarmupStatus(StrEnum):
    NOT_INITIALIZED = "NOT_INITIALIZED"
    POLICY_UNSET = "POLICY_UNSET"
    INCOMPLETE = "INCOMPLETE"
    COMPLETE = "COMPLETE"


class IndicatorInputError(ValueError):
    def __init__(self, reason: IndicatorReason) -> None:
        self.reason = reason
        super().__init__(reason.value)


@dataclass(frozen=True, slots=True)
class IndicatorPolicy:
    additional_warmup_candles: int | None = None


@dataclass(frozen=True, slots=True)
class IndicatorInput:
    """One interval drawn from an original quality result and its original policy."""

    environment: api.PublicEnvironment
    symbol: str
    interval: str
    candles: tuple[Candle, ...]
    analysis_cutoff_ms: int
    quality: CandleQualityResult
    quality_policy: CandleQualityPolicy
    cutoff_evaluation_monotonic_ms: int | None = None

    @property
    def close_grace_ms(self) -> int:
        return self.quality_policy.close_grace_ms


@dataclass(frozen=True, slots=True)
class IndicatorPoint:
    open_time_ms: int
    close_time_ms: int
    value: Decimal | None


@dataclass(frozen=True, slots=True)
class IndicatorResult:
    name: str
    period: int | None
    environment: api.PublicEnvironment | None
    symbol: str | None
    interval: str | None
    input_count: int
    minimum_required_count: int | None
    analysis_cutoff_ms: int | None
    close_grace_ms: int | None
    additional_warmup_required: int | None
    reason: IndicatorReason
    issues: tuple[IndicatorReason, ...]
    points: tuple[IndicatorPoint, ...] = ()
    warmup_status: WarmupStatus = WarmupStatus.NOT_INITIALIZED

    @property
    def ready(self) -> bool:
        return self.reason is IndicatorReason.READY

    @property
    def valid_output_count(self) -> int:
        minimum = self.minimum_required_count
        return max(0, len(self.points) - minimum + 1) if minimum is not None else 0

    @property
    def initialized(self) -> bool:
        return self.valid_output_count > 0

    @property
    def additional_warmup_count(self) -> int:
        return max(0, self.valid_output_count - 1)

    @property
    def first_valid_output_timestamp_ms(self) -> int | None:
        return self.points[self.minimum_required_count - 1].close_time_ms if self.initialized else None

    @property
    def latest_valid_output_timestamp_ms(self) -> int | None:
        return self.points[-1].close_time_ms if self.initialized else None


def _integer(value: object, minimum: int = 0) -> bool:
    return type(value) is int and value >= minimum


def _snapshot_lower(data: IndicatorInput, duration: int) -> int | None:
    quality, policy = data.quality, data.quality_policy
    if type(quality) is not CandleQualityResult or type(policy) is not CandleQualityPolicy:
        return None
    snapshot = quality.snapshot_metadata
    provenance = (data.environment, data.symbol, data.interval)
    if (
        not quality.data_ready or quality.issues or type(quality.selected_candles) is not tuple
        or any(type(c) is not Candle or not _integer(c.close_time_ms, 1) for c in quality.selected_candles)
        or (quality.environment, quality.symbol, quality.interval) != provenance
        or quality.selected_count != len(quality.selected_candles)
        or quality.eligible_closed_count != quality.selected_count
        or quality.selected_count < policy.minimum_closed_candles
        or not isinstance(snapshot, CandleSnapshotMetadata)
        or (snapshot.environment, snapshot.symbol, snapshot.interval) != provenance
        or not _integer(snapshot.acquisition_end_monotonic_ms) or not _integer(quality.snapshot_age_ms)
    ):
        return None
    original_evaluation = snapshot.acquisition_end_monotonic_ms + quality.snapshot_age_ms
    issues = set()
    bounds, sample_age, _ = _timing(
        snapshot.time_reference, snapshot, data.environment, original_evaluation, policy, issues,
    )
    if issues or bounds is None or sample_age != quality.server_time_sample_age_ms:
        return None
    expected_open = ((bounds.evaluation_lower_ms - policy.close_grace_ms) // duration - 1) * duration
    if expected_open != quality.latest_expected_open_time_ms:
        return None
    evaluation = data.cutoff_evaluation_monotonic_ms
    if evaluation is not None:
        if not _integer(evaluation, original_evaluation):
            return None
        bounds, _, _ = _timing(snapshot.time_reference, snapshot, data.environment, evaluation, policy, issues)
        if issues or bounds is None:
            return None
    if data.analysis_cutoff_ms > bounds.evaluation_lower_ms:
        return None
    return bounds.acquisition_lower_ms


def _input_issues(data: IndicatorInput, *, require_ohlc: bool = False) -> set[IndicatorReason]:
    reason = IndicatorReason
    if type(data) is not IndicatorInput or type(data.candles) is not tuple:
        return {reason.INVALID_INPUT}
    if type(data.symbol) is not str or data.symbol != "BTCUSDT":
        return {reason.UNSUPPORTED_SYMBOL}
    if type(data.interval) is not str or data.interval not in INTERVAL_MS:
        return {reason.UNSUPPORTED_INTERVAL}
    if not data.candles:
        return {reason.EMPTY_INPUT}
    if type(data.environment) is not api.PublicEnvironment or not _integer(data.analysis_cutoff_ms, 1):
        return {reason.INVALID_PROVENANCE}
    duration = INTERVAL_MS[data.interval]
    lower = _snapshot_lower(data, duration)
    issues = set()
    if lower is None:
        issues.add(reason.INVALID_PROVENANCE)
    selected_ids = {id(c) for c in data.quality.selected_candles} if lower is not None else set()
    seen = set()
    previous = None
    for candle in data.candles:
        if type(candle) is not Candle:
            issues.add(reason.INVALID_INPUT)
            continue
        if candle.environment is not data.environment:
            issues.add(reason.MIXED_ENVIRONMENT)
        if candle.symbol != data.symbol:
            issues.add(reason.MIXED_SYMBOL)
        if candle.interval != data.interval:
            issues.add(reason.MIXED_INTERVAL)
        if type(candle.close) is not Decimal or not candle.close.is_finite() or candle.close <= 0:
            issues.add(reason.INVALID_CLOSE)
        if require_ohlc:
            prices = (candle.open, candle.high, candle.low, candle.close)
            if (
                not all(type(price) is Decimal and price.is_finite() and price > 0 for price in prices)
                or not candle.low <= candle.open <= candle.high
                or not candle.low <= candle.close <= candle.high
            ):
                issues.add(reason.INVALID_OHLC)
        opened = candle.open_time_ms
        if (
            not _integer(opened, 1) or opened % duration or not _integer(candle.close_time_ms, 1)
            or candle.close_time_ms != opened + duration - 1
        ):
            issues.add(reason.INVALID_TIMESTAMP)
            continue
        if opened in seen:
            issues.add(reason.DUPLICATE_TIMESTAMP)
        if previous is not None and opened < previous:
            issues.add(reason.OUT_OF_ORDER)
        if previous is not None and opened - previous > duration:
            issues.add(reason.MISSING_CANDLES)
        previous = opened
        seen.add(opened)
        if lower is not None:
            eligible_at = candle.close_time_ms + 1 + data.close_grace_ms
            if eligible_at > data.analysis_cutoff_ms:
                issues.add(reason.AFTER_CUTOFF)
            if eligible_at > lower or id(candle) not in selected_ids:
                issues.add(reason.NOT_SNAPSHOT_ELIGIBLE)
    if lower is not None:
        latest_required = ((data.analysis_cutoff_ms - data.close_grace_ms) // duration - 1) * duration
        if latest_required not in seen:
            issues.add(reason.MISSING_CANDLES)
    return issues


def input_from_multitimeframe(
    result: MultiTimeframeResult, interval: str, *, quality_policy: CandleQualityPolicy,
) -> IndicatorInput:
    """Adapt the coordinator's original selected objects without acquiring more data."""
    reason = IndicatorReason
    if type(result) is not MultiTimeframeResult or not result.ready or result.issues:
        raise IndicatorInputError(reason.DATASET_BLOCKED)
    if type(interval) is not str or interval not in REQUIRED_INTERVALS:
        raise IndicatorInputError(reason.UNSUPPORTED_INTERVAL)
    if (
        result.required_intervals != REQUIRED_INTERVALS or result.completed_intervals != REQUIRED_INTERVALS
        or result.skipped_intervals or set(result.dataset) != set(REQUIRED_INTERVALS)
        or set(result.per_timeframe) != set(REQUIRED_INTERVALS) or set(result.alignment) != set(REQUIRED_INTERVALS)
        or not _integer(result.common_analysis_cutoff_ms, 1)
        or not _integer(result.coordination_end_monotonic_ms)
    ):
        raise IndicatorInputError(reason.DATASET_INCOMPLETE)
    data_by_interval = {}
    for key in REQUIRED_INTERVALS:
        acquisition, alignment, candles = result.per_timeframe[key], result.alignment[key], result.dataset[key]
        if (
            type(acquisition) is not market.MarketDataResult or not acquisition.ready or acquisition.api_error is not None
            or (acquisition.environment, acquisition.symbol, acquisition.interval) != (result.environment, result.symbol, key)
            or type(alignment) is not TimeframeAlignment or type(candles) is not tuple or not candles
            or type(candles[-1]) is not Candle or alignment.aligned_count != len(candles)
            or not _integer(alignment.server_time_lower_ms, result.common_analysis_cutoff_ms)
            or alignment.latest_expected_open_time_ms != candles[-1].open_time_ms
            or alignment.latest_selected_open_time_ms != candles[-1].open_time_ms
            or acquisition.snapshot_metadata is not acquisition.quality.snapshot_metadata
        ):
            raise IndicatorInputError(reason.INVALID_PROVENANCE)
        data = IndicatorInput(
            result.environment, result.symbol, key, candles, result.common_analysis_cutoff_ms,
            acquisition.quality, quality_policy, result.coordination_end_monotonic_ms,
        )
        issues = _input_issues(data)
        if issues:
            raise IndicatorInputError(next(item for item in IndicatorReason if item in issues))
        original = tuple(
            id(c) for c in acquisition.selected_candles
            if c.close_time_ms + 1 + data.close_grace_ms <= data.analysis_cutoff_ms
        )
        if tuple(map(id, candles)) != original:
            raise IndicatorInputError(reason.INVALID_PROVENANCE)
        data_by_interval[key] = data
    if min(item.server_time_lower_ms for item in result.alignment.values()) != result.common_analysis_cutoff_ms:
        raise IndicatorInputError(reason.INVALID_PROVENANCE)
    return data_by_interval[interval]


def _prepare_indicator(
    data: IndicatorInput, name: str, period: int, policy: IndicatorPolicy, *,
    minimum_count: int | None = None, require_ohlc: bool = False,
) -> IndicatorResult:
    reason = IndicatorReason
    issues = _input_issues(data, require_ohlc=require_ohlc)
    period_valid = _integer(period, 1)
    if not period_valid:
        issues.add(reason.INVALID_PERIOD)
    warmup = policy.additional_warmup_candles if type(policy) is IndicatorPolicy else None
    if type(policy) is not IndicatorPolicy or (warmup is not None and not _integer(warmup)):
        issues.add(reason.INVALID_POLICY)

    environment = symbol = interval = cutoff = grace = None
    candles = ()
    if type(data) is IndicatorInput:
        environment, symbol, interval, cutoff = data.environment, data.symbol, data.interval, data.analysis_cutoff_ms
        candles = data.candles if type(data.candles) is tuple else ()
        grace = data.close_grace_ms if type(data.quality_policy) is CandleQualityPolicy else None
    ordered = tuple(item for item in IndicatorReason if item in issues)
    minimum = (period if minimum_count is None else minimum_count) if period_valid else None
    return IndicatorResult(
        name=name, period=period if period_valid else None, environment=environment, symbol=symbol,
        interval=interval, input_count=len(candles), minimum_required_count=minimum,
        analysis_cutoff_ms=cutoff, close_grace_ms=grace,
        additional_warmup_required=warmup if _integer(warmup) else None,
        reason=ordered[0] if ordered else reason.READY, issues=ordered,
    )


def _finish_indicator(
    result: IndicatorResult, candles: tuple[Candle, ...], values: tuple[Decimal, ...],
) -> IndicatorResult:
    """Align the calculated suffix and apply initialization and warm-up rules."""
    reason = IndicatorReason
    expected = max(0, len(candles) - result.minimum_required_count + 1)
    if len(values) != expected or any(not value.is_finite() or value < 0 for value in values):
        return replace(result, reason=reason.DECIMAL_CALCULATION_FAILED, issues=(reason.DECIMAL_CALCULATION_FAILED,))
    aligned = (None,) * (len(candles) - len(values)) + values
    points = tuple(
        IndicatorPoint(candle.open_time_ms, candle.close_time_ms, value)
        for candle, value in zip(candles, aligned, strict=True)
    )
    warmup = result.additional_warmup_required
    if not values:
        status, primary = WarmupStatus.NOT_INITIALIZED, reason.INSUFFICIENT_CANDLES
    elif warmup is None:
        status, primary = WarmupStatus.POLICY_UNSET, reason.WARMUP_POLICY_UNSET
    elif len(values) - 1 < warmup:
        status, primary = WarmupStatus.INCOMPLETE, reason.WARMUP_INCOMPLETE
    else:
        status, primary = WarmupStatus.COMPLETE, reason.READY
    return replace(result, reason=primary, issues=() if primary is reason.READY else (primary,),
                   points=points, warmup_status=status)


def calculate_ema(
    validated_input: IndicatorInput, *, period: int = 20, policy: IndicatorPolicy = IndicatorPolicy(),
) -> IndicatorResult:
    """Calculate an aligned SMA-seeded EMA and report initialization and warm-up separately."""
    result = _prepare_indicator(validated_input, "EMA", period, policy)
    if result.issues:
        return result
    candles = validated_input.candles
    if len(candles) < period:
        return _finish_indicator(result, candles, ())
    with localcontext(_EMA_CONTEXT):
        try:
            alpha = Decimal(2) / (period + 1)
            seed_total = sum((c.close for c in candles[:period]), Decimal(0))
            previous = seed_total / period if period != 1 else candles[0].close
            values = [previous]
            for candle in candles[period:]:
                previous = candle.close if period == 1 else previous + alpha * (candle.close - previous)
                values.append(previous)
        except DecimalException:
            values = []
    if any(value.is_zero() for value in values):
        values = []
    return _finish_indicator(result, candles, tuple(values))
