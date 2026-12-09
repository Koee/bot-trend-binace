"""Research price-zone snapshots over confirmed, cutoff-aligned swing events."""

from collections.abc import Iterable
from dataclasses import dataclass, field, replace
from decimal import ROUND_CEILING, Decimal, DecimalException, getcontext, localcontext
from enum import StrEnum

from ..providers.binance_public import PublicEnvironment
from .indicators import (
    IndicatorInput, IndicatorPoint, IndicatorPolicy, IndicatorReason, IndicatorResult, _input_issues, _integer,
)
from .market_structure import MarketStructureResult, SwingEvent, SwingPolicy, SwingType, analyze_market_structure
from .wilder_indicators import _WILDER_CONTEXT, calculate_atr


class ZoneReason(StrEnum):
    INVALID_INPUT = "INVALID_INPUT"
    INVALID_POLICY = "INVALID_POLICY"
    INCOMPATIBLE_PROVENANCE = "INCOMPATIBLE_PROVENANCE"
    MISSING_ATR = "MISSING_ATR"
    INVALID_ATR = "INVALID_ATR"
    INVALID_SWING_EVENTS = "INVALID_SWING_EVENTS"
    INSUFFICIENT_LOOKBACK = "INSUFFICIENT_LOOKBACK"
    NO_CONFIRMED_SWINGS = "NO_CONFIRMED_SWINGS"
    NO_QUALIFIED_CLUSTERS = "NO_QUALIFIED_CLUSTERS"
    DECIMAL_CALCULATION_FAILED = "DECIMAL_CALCULATION_FAILED"
    ZONES_AVAILABLE = "ZONES_AVAILABLE"


class ZoneType(StrEnum):
    SUPPORT_CANDIDATE = "SUPPORT_CANDIDATE"
    RESISTANCE_CANDIDATE = "RESISTANCE_CANDIDATE"


@dataclass(frozen=True, slots=True)
class ZonePolicy:
    lookback_bars: int = 100
    atr_period: int = 14
    atr_tolerance_multiplier: Decimal = Decimal("0.5")
    min_confirmed_swings: int = 2
    max_zones_per_side: int = 5


@dataclass(frozen=True, slots=True)
class PriceZone:
    kind: ZoneType
    minimum_price: Decimal
    maximum_price: Decimal
    center_price: Decimal
    width: Decimal
    members: tuple[SwingEvent, ...]
    analysis_cutoff_ms: int
    atr: Decimal
    tolerance: Decimal
    policy: ZonePolicy
    environment: PublicEnvironment
    symbol: str
    interval: str

    @property
    def member_count(self) -> int:
        return len(self.members)

    @property
    def earliest_pivot_ms(self) -> int:
        return min(event.pivot_open_time_ms for event in self.members)

    @property
    def latest_pivot_ms(self) -> int:
        return max(event.pivot_open_time_ms for event in self.members)

    @property
    def latest_confirmation_availability_ms(self) -> int:
        return max(event.available_at_ms for event in self.members)


@dataclass(frozen=True, slots=True)
class PriceZoneResult:
    reason: ZoneReason
    source: IndicatorInput | None = field(default=None, repr=False)
    policy: ZonePolicy | None = None
    input_issues: tuple[IndicatorReason, ...] = ()
    atr: Decimal | None = None
    tolerance: Decimal | None = None
    supports: tuple[PriceZone, ...] = ()
    resistances: tuple[PriceZone, ...] = ()
    qualified_support_count: int = 0
    qualified_resistance_count: int = 0

    @property
    def truncated(self) -> bool:
        return self.qualified_support_count > len(self.supports) or self.qualified_resistance_count > len(self.resistances)

    @property
    def strategy_ready(self) -> bool:
        return False

    @property
    def execution_ready(self) -> bool:
        return False


def _valid_policy(policy: ZonePolicy) -> bool:
    return type(policy) is ZonePolicy and all(_integer(value, 1) for value in (
        policy.lookback_bars, policy.atr_period, policy.min_confirmed_swings, policy.max_zones_per_side,
    )) and _nonnegative_decimal(policy.atr_tolerance_multiplier)


def _nonnegative_decimal(value: object) -> bool:
    return type(value) is Decimal and value.is_finite() and value >= 0


def _cluster(
    events: Iterable[SwingEvent], kind: ZoneType, data: IndicatorInput,
    policy: ZonePolicy, atr: Decimal, tolerance: Decimal,
) -> tuple[PriceZone, ...]:
    ordered = sorted(events, key=lambda event: (event.price, event.pivot_open_time_ms, event.pivot_index))
    clusters: list[list[SwingEvent]] = []
    # Round spans upward for comparison so a width above tolerance cannot round down to it.
    with localcontext(getcontext(), rounding=ROUND_CEILING) as comparison:
        for event in ordered:
            if not clusters or comparison.subtract(event.price, clusters[-1][0].price) > tolerance:
                clusters.append([])
            clusters[-1].append(event)
    zones = []
    for cluster in clusters:
        if len(cluster) < policy.min_confirmed_swings:
            continue
        low, high = cluster[0].price, cluster[-1].price
        zones.append(PriceZone(
            kind, low, high, sum(event.price for event in cluster) / len(cluster),
            high - low, tuple(cluster), data.analysis_cutoff_ms, atr, tolerance,
            policy, data.environment, data.symbol, data.interval,
        ))
    return tuple(sorted(zones, key=lambda zone: (
        -zone.member_count, -zone.latest_confirmation_availability_ms,
        zone.minimum_price, zone.maximum_price,
    )))


def analyze_price_zones(
    validated_input: IndicatorInput, *, structure_result: MarketStructureResult,
    atr_result: IndicatorResult | None, policy: ZonePolicy = ZonePolicy(),
) -> PriceZoneResult:
    """Revalidate dependent results against the exact history used for this snapshot."""
    data = validated_input
    reason = ZoneReason
    if not _valid_policy(policy):
        return PriceZoneResult(reason.INVALID_POLICY)
    issues = _input_issues(data, require_ohlc=True)
    if issues:
        return PriceZoneResult(reason.INVALID_INPUT, policy=policy,
                               input_issues=tuple(item for item in IndicatorReason if item in issues))
    base = PriceZoneResult(reason.INCOMPATIBLE_PROVENANCE, data, policy)

    if (
        type(structure_result) is not MarketStructureResult
        or type(structure_result.policy) is not SwingPolicy
        or structure_result.quality is not data.quality
        or structure_result.quality_policy != data.quality_policy
    ):
        return base
    events = structure_result.confirmed_events
    if type(events) is not tuple or any(
        type(event) is not SwingEvent or type(event.kind) is not SwingType
        or not _integer(event.pivot_index) or not _nonnegative_decimal(event.price) or event.price == 0
        for event in events
    ):
        return replace(base, reason=reason.INVALID_SWING_EVENTS)
    if len({(event.kind, event.pivot_index) for event in events}) != len(events):
        return replace(base, reason=reason.INVALID_SWING_EVENTS)
    structure = analyze_market_structure(data, policy=structure_result.policy)
    if structure != structure_result or not structure.input_valid:
        return base

    if atr_result is None:
        return replace(base, reason=reason.MISSING_ATR)
    if type(atr_result) is not IndicatorResult or type(atr_result.points) is not tuple:
        return base
    if any(
        type(point) is not IndicatorPoint or (point.value is not None and not _nonnegative_decimal(point.value))
        for point in atr_result.points
    ):
        return replace(base, reason=reason.INVALID_ATR)
    expected_atr = calculate_atr(
        data, period=policy.atr_period, policy=IndicatorPolicy(atr_result.additional_warmup_required),
    )
    if expected_atr.reason is IndicatorReason.DECIMAL_CALCULATION_FAILED:
        return replace(base, reason=reason.INVALID_ATR)
    if atr_result != expected_atr:
        return base
    atr = expected_atr.points[-1].value
    if atr is None:
        return replace(base, reason=reason.MISSING_ATR)
    if len(data.candles) < policy.lookback_bars:
        return replace(base, reason=reason.INSUFFICIENT_LOOKBACK, atr=atr)
    start = len(data.candles) - policy.lookback_bars
    eligible = tuple(event for event in structure.events_available_at(data.analysis_cutoff_ms) if event.pivot_index >= start)
    try:
        with localcontext(_WILDER_CONTEXT):
            tolerance = atr * policy.atr_tolerance_multiplier
            supports = _cluster((e for e in eligible if e.kind is SwingType.LOW),
                                ZoneType.SUPPORT_CANDIDATE, data, policy, atr, tolerance)
            resistances = _cluster((e for e in eligible if e.kind is SwingType.HIGH),
                                   ZoneType.RESISTANCE_CANDIDATE, data, policy, atr, tolerance)
    except DecimalException:
        return replace(base, reason=reason.DECIMAL_CALCULATION_FAILED, atr=atr)
    status = reason.ZONES_AVAILABLE if supports or resistances else (
        reason.NO_QUALIFIED_CLUSTERS if eligible else reason.NO_CONFIRMED_SWINGS
    )
    limit = policy.max_zones_per_side
    return replace(base, reason=status, atr=atr, tolerance=tolerance, supports=supports[:limit],
                   resistances=resistances[:limit], qualified_support_count=len(supports),
                   qualified_resistance_count=len(resistances))
