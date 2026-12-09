"""Causal strict-window swings over quality-approved closed candles."""

from dataclasses import dataclass, field
from decimal import Decimal
from enum import StrEnum

from ..market.candle_quality import CandleQualityPolicy, CandleQualityResult
from ..providers.binance_public import PublicEnvironment
from .indicators import IndicatorInput, IndicatorReason, _input_issues, _integer


class SwingType(StrEnum):
    HIGH = "HIGH"
    LOW = "LOW"


class StructureLabel(StrEnum):
    INITIAL = "INITIAL"
    HH = "HH"
    HL = "HL"
    LH = "LH"
    LL = "LL"
    EH = "EH"
    EL = "EL"


class StructureReason(StrEnum):
    INVALID_STRUCTURE_INPUT = "INVALID_STRUCTURE_INPUT"
    INVALID_SWING_POLICY = "INVALID_SWING_POLICY"
    INSUFFICIENT_CANDLES = "INSUFFICIENT_CANDLES"
    NO_CONFIRMED_SWINGS = "NO_CONFIRMED_SWINGS"
    INSUFFICIENT_STRUCTURE_HISTORY = "INSUFFICIENT_STRUCTURE_HISTORY"
    STRUCTURE_AVAILABLE = "STRUCTURE_AVAILABLE"


@dataclass(frozen=True, slots=True)
class SwingPolicy:
    left_bars: int = 2
    right_bars: int = 2


@dataclass(frozen=True, slots=True)
class SwingPivot:
    kind: SwingType
    price: Decimal
    pivot_index: int
    pivot_open_time_ms: int
    pivot_close_time_ms: int


@dataclass(frozen=True, slots=True)
class SwingCandidate(SwingPivot):
    required_confirmation_index: int
    observed_right_bars: int


@dataclass(frozen=True, slots=True)
class SwingEvent(SwingPivot):
    confirmation_index: int
    confirmation_open_time_ms: int
    confirmation_close_time_ms: int
    available_at_ms: int
    label: StructureLabel
    intrabar_order_unknown: bool


@dataclass(frozen=True, slots=True)
class MarketStructureResult:
    reason: StructureReason
    environment: PublicEnvironment | None = None
    symbol: str | None = None
    interval: str | None = None
    analysis_cutoff_ms: int | None = None
    close_grace_ms: int | None = None
    quality: CandleQualityResult | None = field(default=None, repr=False)
    quality_policy: CandleQualityPolicy | None = field(default=None, repr=False)
    policy: SwingPolicy | None = None
    input_count: int = 0
    minimum_required_count: int | None = None
    input_issues: tuple[IndicatorReason, ...] = ()
    confirmed_events: tuple[SwingEvent, ...] = ()
    unconfirmed_candidates: tuple[SwingCandidate, ...] = ()

    @property
    def input_valid(self) -> bool:
        return not self.input_issues

    @property
    def sufficient_candles(self) -> bool:
        return self.input_valid and self.minimum_required_count is not None and (
            self.input_count >= self.minimum_required_count
        )

    @property
    def structure_available(self) -> bool:
        return self.reason is StructureReason.STRUCTURE_AVAILABLE

    @property
    def strategy_ready(self) -> bool:
        return False

    @property
    def confirmed_high_count(self) -> int:
        return sum(event.kind is SwingType.HIGH for event in self.confirmed_events)

    @property
    def confirmed_low_count(self) -> int:
        return sum(event.kind is SwingType.LOW for event in self.confirmed_events)

    @property
    def latest_confirmed_high(self) -> SwingEvent | None:
        return next((event for event in reversed(self.confirmed_events) if event.kind is SwingType.HIGH), None)

    @property
    def latest_confirmed_low(self) -> SwingEvent | None:
        return next((event for event in reversed(self.confirmed_events) if event.kind is SwingType.LOW), None)

    @property
    def latest_classified_events(self) -> tuple[SwingEvent, ...]:
        """Latest event per side that has a same-side comparison, in result order."""
        latest = (self.latest_confirmed_high, self.latest_confirmed_low)
        return tuple(event for event in self.confirmed_events
                     if event in latest and event.label is not StructureLabel.INITIAL)

    def events_available_at(self, cutoff_ms: int) -> tuple[SwingEvent, ...]:
        """Filter by modeled availability within the validated result's cutoff."""
        if (
            not self.input_valid or self.policy is None or self.analysis_cutoff_ms is None
            or not _integer(cutoff_ms) or cutoff_ms > self.analysis_cutoff_ms
        ):
            raise ValueError("INVALID_STRUCTURE_CUTOFF")
        return tuple(event for event in self.confirmed_events if event.available_at_ms <= cutoff_ms)


def _label(kind: SwingType, price: Decimal, previous: Decimal | None) -> StructureLabel:
    if previous is None:
        return StructureLabel.INITIAL
    if kind is SwingType.HIGH:
        if price == previous:
            return StructureLabel.EH
        return StructureLabel.HH if price > previous else StructureLabel.LH
    if price == previous:
        return StructureLabel.EL
    return StructureLabel.HL if price > previous else StructureLabel.LL


def analyze_market_structure(
    validated_input: IndicatorInput, *, policy: SwingPolicy = SwingPolicy(),
) -> MarketStructureResult:
    """Analyze strict swings without backdating their modeled availability."""
    data = validated_input
    reasons = StructureReason
    issues = _input_issues(data, require_ohlc=True)
    ordered_issues = tuple(reason for reason in IndicatorReason if reason in issues)
    valid_policy = type(policy) is SwingPolicy and _integer(policy.left_bars, 1) and _integer(policy.right_bars, 1)
    policy_fields = dict(
        policy=policy if valid_policy else None, input_issues=ordered_issues,
        minimum_required_count=policy.left_bars + policy.right_bars + 1 if valid_policy else None,
    )
    metadata = {}
    if type(data) is IndicatorInput:
        metadata = dict(
            environment=data.environment, symbol=data.symbol, interval=data.interval,
            analysis_cutoff_ms=data.analysis_cutoff_ms,
            input_count=len(data.candles) if type(data.candles) is tuple else 0,
        )
    if issues or not valid_policy:
        reason = reasons.INVALID_STRUCTURE_INPUT if issues else reasons.INVALID_SWING_POLICY
        return MarketStructureResult(reason, **policy_fields, **metadata)

    candles = data.candles
    events, candidates = [], []
    previous_prices: dict[SwingType, Decimal] = {}
    for index in range(policy.left_bars, len(candles)):
        pivot = candles[index]
        confirmation_index = index + policy.right_bars
        right = candles[index + 1:confirmation_index + 1]
        neighbors = candles[index - policy.left_bars:index] + right
        swings = []
        if all(pivot.high > candle.high for candle in neighbors):
            swings.append((SwingType.HIGH, pivot.high))
        if all(pivot.low < candle.low for candle in neighbors):
            swings.append((SwingType.LOW, pivot.low))
        for kind, price in swings:
            pivot_args = (kind, price, index, pivot.open_time_ms, pivot.close_time_ms)
            if len(right) < policy.right_bars:
                candidates.append(SwingCandidate(*pivot_args, confirmation_index, len(right)))
                continue
            confirmation = candles[confirmation_index]
            available_at = confirmation.close_time_ms + 1 + data.close_grace_ms
            events.append(SwingEvent(
                *pivot_args, confirmation_index, confirmation.open_time_ms, confirmation.close_time_ms,
                available_at, _label(kind, price, previous_prices.get(kind)), len(swings) == 2,
            ))
            previous_prices[kind] = price

    if len(candles) < policy_fields["minimum_required_count"]:
        reason = reasons.INSUFFICIENT_CANDLES
    elif not events:
        reason = reasons.NO_CONFIRMED_SWINGS
    elif all(event.label is StructureLabel.INITIAL for event in events):
        reason = reasons.INSUFFICIENT_STRUCTURE_HISTORY
    else:
        reason = reasons.STRUCTURE_AVAILABLE
    return MarketStructureResult(
        reason, **policy_fields, **metadata, close_grace_ms=data.close_grace_ms,
        quality=data.quality, quality_policy=data.quality_policy,
        confirmed_events=tuple(events), unconfirmed_candidates=tuple(candidates),
    )
