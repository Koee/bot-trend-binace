"""Relative base volume against the preceding closed-candle window."""

from dataclasses import dataclass, field
from decimal import Decimal, DecimalException, localcontext
from enum import StrEnum

from .indicators import (
    IndicatorInput, IndicatorPoint, IndicatorPolicy, IndicatorReason, WarmupStatus, _integer, _prepare_indicator,
)
from .wilder_indicators import _WILDER_CONTEXT


class RelativeVolumeReason(StrEnum):
    INVALID_VOLUME = "INVALID_VOLUME"
    ZERO_VOLUME_BASELINE = "ZERO_VOLUME_BASELINE"


@dataclass(frozen=True, slots=True)
class RelativeVolumePoint(IndicatorPoint):
    current_volume: Decimal
    baseline_volume: Decimal | None
    reason: IndicatorReason | RelativeVolumeReason
    warmup_status: WarmupStatus

    @property
    def available(self) -> bool:
        return self.value is not None

    @property
    def initialized(self) -> bool:
        return self.baseline_volume is not None


@dataclass(frozen=True, slots=True)
class RelativeVolumeResult:
    reason: IndicatorReason | RelativeVolumeReason
    period: int | None
    policy: IndicatorPolicy | None
    source: IndicatorInput | None = field(default=None, repr=False)
    input_issues: tuple[IndicatorReason, ...] = ()
    points: tuple[RelativeVolumePoint, ...] = ()
    volume_basis: str = "base_volume"
    volume_unit: str = "BTC"

    @property
    def input_count(self) -> int:
        return len(self.source.candles) if self.source is not None else 0

    @property
    def initialized(self) -> bool:
        return bool(self.points and self.points[-1].initialized)

    @property
    def warmup_status(self) -> WarmupStatus:
        return self.points[-1].warmup_status if self.points else WarmupStatus.NOT_INITIALIZED

    @property
    def latest_available(self) -> bool:
        return bool(self.points and self.points[-1].available)

    @property
    def ready(self) -> bool:
        return self.reason is IndicatorReason.READY

    @property
    def strategy_ready(self) -> bool:
        return False

    @property
    def execution_ready(self) -> bool:
        return False


def calculate_relative_volume(
    validated_input: IndicatorInput, period: int = 20, policy: IndicatorPolicy = IndicatorPolicy(),
) -> RelativeVolumeResult:
    """Compute each ratio from the preceding period, excluding the current candle."""
    reason = IndicatorReason
    data = validated_input
    minimum = period + 1 if _integer(period, 1) else None
    prepared = _prepare_indicator(data, "RVOL", period, policy, minimum_count=minimum, require_ohlc=True)
    if prepared.issues:
        return RelativeVolumeResult(prepared.reason, prepared.period, None, input_issues=prepared.issues)

    volumes = tuple(candle.base_volume for candle in data.candles)
    if any(type(volume) is not Decimal or not volume.is_finite() or volume < 0 for volume in volumes):
        return RelativeVolumeResult(RelativeVolumeReason.INVALID_VOLUME, period, policy, data)

    points = []
    try:
        with localcontext(_WILDER_CONTEXT):
            for index, (candle, volume) in enumerate(zip(data.candles, volumes, strict=True)):
                baseline = value = None
                status = WarmupStatus.NOT_INITIALIZED
                point_reason = reason.INSUFFICIENT_CANDLES
                if index >= period:
                    baseline = sum(volumes[index - period:index]) / period
                    required = policy.additional_warmup_candles
                    if required is None:
                        status, point_reason = WarmupStatus.POLICY_UNSET, reason.WARMUP_POLICY_UNSET
                    elif index - period < required:
                        status, point_reason = WarmupStatus.INCOMPLETE, reason.WARMUP_INCOMPLETE
                    else:
                        status, point_reason = WarmupStatus.COMPLETE, reason.READY
                    if baseline == 0:
                        point_reason = RelativeVolumeReason.ZERO_VOLUME_BASELINE
                    else:
                        value = volume / baseline
                points.append(RelativeVolumePoint(
                    candle.open_time_ms, candle.close_time_ms, value, volume, baseline, point_reason, status,
                ))
    except DecimalException:
        return RelativeVolumeResult(reason.DECIMAL_CALCULATION_FAILED, period, policy, data)
    return RelativeVolumeResult(points[-1].reason, period, policy, data, points=tuple(points))
