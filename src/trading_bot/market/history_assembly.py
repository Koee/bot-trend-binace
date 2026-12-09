"""Pure assembly of validated Binance Spot candle histories."""

from dataclasses import dataclass, field
from decimal import Decimal
from enum import StrEnum

from ..analysis.indicators import IndicatorInput, _input_issues
from ..providers import binance_public as api
from ..providers.binance_klines import Candle, INTERVAL_MS, _MIN_CANDLE_MS, _MAX_CANDLE_MS
from .candle_quality import CandleQualityPolicy, CandleQualityResult
from .historical_pagination import (
    HISTORICAL_RUNTIME_CONTRACTS, HistoricalBoundaryContract, HistoricalCutoff, HistoricalDataResult,
    HistoricalPageEvidence, HistoricalRuntimeAuthorization, HistoricalWindow,
)


class AssemblyReason(StrEnum):
    READY = "READY"
    UNCHANGED = "UNCHANGED"
    INSUFFICIENT_HISTORY = "INSUFFICIENT_HISTORY"
    INVALID_POLICY = "INVALID_POLICY"
    INVALID_CUTOFF = "INVALID_CUTOFF"
    HISTORICAL_REJECTED = "HISTORICAL_REJECTED"
    RECENT_REJECTED = "RECENT_REJECTED"
    INCOMPATIBLE_SOURCE = "INCOMPATIBLE_SOURCE"
    INVALID_PROVENANCE = "INVALID_PROVENANCE"
    INVALID_CANDLE = "INVALID_CANDLE"
    DUPLICATE_SLOT = "DUPLICATE_SLOT"
    OUT_OF_ORDER = "OUT_OF_ORDER"
    GAP = "GAP"
    CANDLE_NOT_ELIGIBLE = "CANDLE_NOT_ELIGIBLE"
    OVERLAP_CONFLICT = "OVERLAP_CONFLICT"


@dataclass(frozen=True, slots=True)
class HistoryAssemblyPolicy:
    target_candles: int = 800


@dataclass(frozen=True, slots=True)
class HistoricalSegment:
    result: HistoricalDataResult


@dataclass(frozen=True, slots=True)
class RecentSegment:
    source: IndicatorInput


@dataclass(frozen=True, slots=True)
class SegmentProvenance:
    environment: api.PublicEnvironment
    origin: str
    symbol: str
    interval: str
    contract_id: str
    historical_cutoff: HistoricalCutoff | None = None
    retrieval_pages: tuple[HistoricalPageEvidence, ...] = ()
    historical_window: HistoricalWindow | None = None
    recent_cutoff_ms: int | None = None
    recent_quality: CandleQualityResult | None = field(default=None, repr=False)
    recent_quality_policy: CandleQualityPolicy | None = None


@dataclass(frozen=True, slots=True)
class CandleMembership:
    candle: Candle
    observations: tuple[SegmentProvenance, ...]


@dataclass(frozen=True, slots=True)
class AssembledHistory:
    reason: AssemblyReason
    interval: str | None = None
    offending_open_ms: int | None = None
    target_cutoff: HistoricalCutoff | None = None
    quality_policy: CandleQualityPolicy | None = None
    policy: HistoryAssemblyPolicy | None = None
    members: tuple[CandleMembership, ...] = ()
    dropped_leading: int = 0

    @property
    def candles(self) -> tuple[Candle, ...]:
        return tuple(member.candle for member in self.members)

    @property
    def retained_count(self) -> int:
        return len(self.members)

    @property
    def valid(self) -> bool:
        return self.reason in (AssemblyReason.READY, AssemblyReason.UNCHANGED, AssemblyReason.INSUFFICIENT_HISTORY)


class _Rejected(Exception):
    def __init__(self, reason: AssemblyReason, opened: int | None = None):
        self.reason = reason
        self.opened = opened


def _valid_cutoff(cutoff) -> bool:
    return (
        type(cutoff) is HistoricalCutoff and type(cutoff.environment) is api.PublicEnvironment
        and type(cutoff.server_time_ms) is int and _MIN_CANDLE_MS <= cutoff.server_time_ms < _MAX_CANDLE_MS
        and type(cutoff.provenance) is str and bool(cutoff.provenance.strip())
    )


def _validate_candles(candles, environment, interval, cutoff_ms, grace):
    slot = INTERVAL_MS[interval]
    prior = None
    for candle in candles:
        if type(candle) is not Candle:
            raise _Rejected(AssemblyReason.INVALID_CANDLE)
        opened = candle.open_time_ms
        if type(opened) is not int:
            raise _Rejected(AssemblyReason.INVALID_CANDLE)
        if candle.environment is not environment or candle.symbol != "BTCUSDT" or candle.interval != interval:
            raise _Rejected(AssemblyReason.INCOMPATIBLE_SOURCE, opened)
        prices = (candle.open, candle.high, candle.low, candle.close)
        volumes = (candle.base_volume, candle.quote_volume, candle.taker_buy_base_volume, candle.taker_buy_quote_volume)
        if (
            not _MIN_CANDLE_MS <= opened < _MAX_CANDLE_MS or opened % slot
            or type(candle.close_time_ms) is not int or candle.close_time_ms != opened + slot - 1
            or not all(type(v) is Decimal and v.is_finite() and v > 0 for v in prices)
            or not all(type(v) is Decimal and v.is_finite() and v >= 0 for v in volumes)
            or not candle.low <= candle.open <= candle.high or not candle.low <= candle.close <= candle.high
            or candle.taker_buy_base_volume > candle.base_volume or candle.taker_buy_quote_volume > candle.quote_volume
            or type(candle.trade_count) is not int or candle.trade_count < 0
        ):
            raise _Rejected(AssemblyReason.INVALID_CANDLE, opened)
        if candle.close_time_ms + 1 + grace > cutoff_ms:
            raise _Rejected(AssemblyReason.CANDLE_NOT_ELIGIBLE, opened)
        if prior is not None:
            if opened == prior:
                raise _Rejected(AssemblyReason.DUPLICATE_SLOT, opened)
            if opened < prior:
                raise _Rejected(AssemblyReason.OUT_OF_ORDER, opened)
            if opened != prior + slot:
                raise _Rejected(AssemblyReason.GAP, prior + slot)
        prior = opened


def _historical_members(result, cutoff, contract, grace):
    if not result.ready or result.issues or result.api_error is not None or type(result.candles) is not tuple or not result.candles:
        raise _Rejected(AssemblyReason.HISTORICAL_REJECTED)
    if (
        result.environment is not cutoff.environment or result.symbol != contract.symbol or result.interval != contract.interval
        or not _valid_cutoff(result.cutoff) or result.cutoff.environment is not cutoff.environment
        or result.cutoff.server_time_ms > cutoff.server_time_ms
    ):
        raise _Rejected(AssemblyReason.INCOMPATIBLE_SOURCE)
    auth = result.runtime_authorization
    if (
        result.boundary_contract is not HistoricalBoundaryContract.EVIDENCE_BACKED
        or result.runtime_contract != contract or type(auth) is not HistoricalRuntimeAuthorization
        or (auth.environment, auth.origin, auth.symbol, auth.interval, auth.contract_id, auth.window)
        != (contract.environment, contract.origin, contract.symbol, contract.interval, contract.identifier, result.window)
        or type(result.window) is not HistoricalWindow or type(result.pages) is not tuple or not result.pages
    ):
        raise _Rejected(AssemblyReason.INVALID_PROVENANCE)
    _validate_candles(result.candles, cutoff.environment, contract.interval, result.cutoff.server_time_ms, grace)
    first, last = result.candles[0], result.candles[-1]
    count = len(result.candles)
    if (
        result.window != HistoricalWindow(first.open_time_ms, last.close_time_ms + 1)
        or not result.expected_count == result.received_count == result.validated_count == count
        or result.next_cursor_ms != result.window.end_exclusive_ms
        or result.first_validated_open_time_ms != first.open_time_ms
        or result.last_validated_open_time_ms != last.open_time_ms
        or result.duplicate_count or result.missing_ranges
        or not result.attempts == result.completed_pages == len(result.pages)
        or type(auth.max_requests) is not int or result.attempts > auth.max_requests
        or type(auth.max_total_candles) is not int or count > auth.max_total_candles
        or type(auth.max_page_size) is not int
    ):
        raise _Rejected(AssemblyReason.INVALID_PROVENANCE)
    cursor = first.open_time_ms
    slot = INTERVAL_MS[contract.interval]
    for page in result.pages:
        if type(page) is not HistoricalPageEvidence or page.issues or type(page.request_limit) is not int:
            raise _Rejected(AssemblyReason.INVALID_PROVENANCE)
        end = cursor + page.request_limit * slot
        if (
            not 1 <= page.request_limit <= min(contract.max_page_size, auth.max_page_size)
            or (page.cursor_ms, page.query_start_time_ms, page.first_open_time_ms) != (cursor, cursor, cursor)
            or (page.end_exclusive_ms, page.accepted_next_cursor_ms, page.query_end_time_ms, page.last_open_time_ms)
            != (end, end, end - 1, end - slot)
            or page.received_count != page.request_limit
        ):
            raise _Rejected(AssemblyReason.INVALID_PROVENANCE)
        cursor = end
    if cursor != result.window.end_exclusive_ms:
        raise _Rejected(AssemblyReason.INVALID_PROVENANCE)
    evidence = SegmentProvenance(
        cutoff.environment, contract.origin, contract.symbol, contract.interval, contract.identifier,
        result.cutoff, result.pages, result.window,
    )
    return tuple(CandleMembership(candle, (evidence,)) for candle in result.candles)


def _recent_members(source, cutoff, contract, quality_policy):
    if type(source) is not IndicatorInput or type(source.candles) is not tuple or not source.candles:
        raise _Rejected(AssemblyReason.RECENT_REJECTED)
    if (
        source.environment is not cutoff.environment or source.symbol != contract.symbol
        or source.interval != contract.interval or source.quality_policy != quality_policy
        or source.analysis_cutoff_ms != cutoff.server_time_ms
    ):
        raise _Rejected(AssemblyReason.INCOMPATIBLE_SOURCE)
    _validate_candles(source.candles, cutoff.environment, contract.interval,
                      cutoff.server_time_ms, quality_policy.close_grace_ms)
    if _input_issues(source, require_ohlc=True):
        raise _Rejected(AssemblyReason.RECENT_REJECTED)
    eligible = tuple(c for c in source.quality.selected_candles
                     if c.close_time_ms + 1 + quality_policy.close_grace_ms <= cutoff.server_time_ms)
    if tuple(map(id, source.candles)) != tuple(map(id, eligible)):
        raise _Rejected(AssemblyReason.INVALID_PROVENANCE)
    evidence = SegmentProvenance(
        cutoff.environment, contract.origin, contract.symbol, contract.interval, contract.identifier,
        recent_cutoff_ms=source.analysis_cutoff_ms, recent_quality=source.quality,
        recent_quality_policy=source.quality_policy,
    )
    return tuple(CandleMembership(candle, (evidence,)) for candle in source.candles)


def _prior_members(prior, cutoff, contract, quality_policy):
    if (
        not prior.valid or type(prior.members) is not tuple or not prior.members
        or any(type(member) is not CandleMembership for member in prior.members)
        or not _valid_cutoff(prior.target_cutoff)
        or prior.target_cutoff.environment is not cutoff.environment
        or prior.target_cutoff.server_time_ms > cutoff.server_time_ms or prior.quality_policy != quality_policy
        or prior.interval != contract.interval
    ):
        raise _Rejected(AssemblyReason.HISTORICAL_REJECTED)
    _validate_candles(prior.candles, cutoff.environment, contract.interval,
                      prior.target_cutoff.server_time_ms, quality_policy.close_grace_ms)
    recent_memberships = {}
    for member in prior.members:
        if type(member.observations) is not tuple or not member.observations or any(
            type(item) is not SegmentProvenance
            or (item.environment, item.origin, item.symbol, item.interval, item.contract_id)
            != (contract.environment, contract.origin, contract.symbol, contract.interval, contract.identifier)
            for item in member.observations
        ):
            raise _Rejected(AssemblyReason.INVALID_PROVENANCE, member.candle.open_time_ms)
        for observation in member.observations:
            opened = member.candle.open_time_ms
            if observation.historical_cutoff is not None:
                window = observation.historical_window
                if (
                    type(window) is not HistoricalWindow or not _valid_cutoff(observation.historical_cutoff)
                    or observation.historical_cutoff.environment is not cutoff.environment
                    or not window.start_open_time_ms <= opened < window.end_exclusive_ms
                    or not observation.retrieval_pages
                    or member.candle.close_time_ms + 1 + quality_policy.close_grace_ms
                    > observation.historical_cutoff.server_time_ms
                ):
                    raise _Rejected(AssemblyReason.INVALID_PROVENANCE, opened)
            else:
                quality = observation.recent_quality
                recent_cutoff = observation.recent_cutoff_ms
                if (
                    type(quality) is not CandleQualityResult or not quality.data_ready or quality.issues
                    or observation.recent_quality_policy != quality_policy
                    or type(recent_cutoff) is not int or recent_cutoff > prior.target_cutoff.server_time_ms
                    or member.candle.close_time_ms + 1 + quality_policy.close_grace_ms > recent_cutoff
                ):
                    raise _Rejected(AssemblyReason.INVALID_PROVENANCE, opened)
                key = id(quality)
                if key not in recent_memberships:
                    recent_memberships[key] = {c.open_time_ms: c for c in quality.selected_candles}
                if recent_memberships[key].get(opened) != member.candle:
                    raise _Rejected(AssemblyReason.INVALID_PROVENANCE, opened)
    return prior.members


def assemble_history(
    historical: HistoricalSegment | AssembledHistory, recent: RecentSegment | None,
    target_cutoff: HistoricalCutoff, *, quality_policy: CandleQualityPolicy,
    policy: HistoryAssemblyPolicy = HistoryAssemblyPolicy(),
) -> AssembledHistory:
    """Validate and publish a new value; failed results carry no publishable candles."""
    if (
        type(policy) is not HistoryAssemblyPolicy or type(policy.target_candles) is not int
        or policy.target_candles < 1 or type(quality_policy) is not CandleQualityPolicy
    ):
        return AssembledHistory(AssemblyReason.INVALID_POLICY)
    if not _valid_cutoff(target_cutoff):
        return AssembledHistory(AssemblyReason.INVALID_CUTOFF)
    prior = historical if type(historical) is AssembledHistory else None
    batch = historical.result if type(historical) is HistoricalSegment else None
    if prior is None and type(batch) is not HistoricalDataResult:
        return AssembledHistory(AssemblyReason.HISTORICAL_REJECTED)
    interval = prior.interval if prior is not None else batch.interval
    if type(interval) is not str or interval not in INTERVAL_MS:
        return AssembledHistory(AssemblyReason.INCOMPATIBLE_SOURCE)
    contract = HISTORICAL_RUNTIME_CONTRACTS[target_cutoff.environment, interval]
    grace = quality_policy.close_grace_ms
    slot = INTERVAL_MS[interval]
    try:
        old = (_prior_members(prior, target_cutoff, contract, quality_policy) if prior is not None
               else _historical_members(batch, target_cutoff, contract, grace))
        if recent is not None and type(recent) is not RecentSegment:
            raise _Rejected(AssemblyReason.RECENT_REJECTED)
        incoming = _recent_members(recent.source, target_cutoff, contract, quality_policy) if recent is not None else ()
        merged = {item.candle.open_time_ms: item for item in old}
        for item in incoming:
            opened = item.candle.open_time_ms
            previous = merged.get(opened)
            if previous is None:
                merged[opened] = item
            elif previous.candle != item.candle:
                raise _Rejected(AssemblyReason.OVERLAP_CONFLICT, opened)
            elif item.observations[0] not in previous.observations:
                merged[opened] = CandleMembership(previous.candle, previous.observations + item.observations)
        ordered = tuple(merged[opened] for opened in sorted(merged))
        candles = tuple(item.candle for item in ordered)
        _validate_candles(candles, target_cutoff.environment, interval, target_cutoff.server_time_ms, grace)
        latest_open = ((target_cutoff.server_time_ms - grace) // slot - 1) * slot
        if candles[-1].open_time_ms != latest_open:
            raise _Rejected(AssemblyReason.GAP, candles[-1].open_time_ms + slot)
    except _Rejected as error:
        return AssembledHistory(error.reason, interval, error.opened)
    retained = ordered[-policy.target_candles:]
    reason = AssemblyReason.READY
    if len(retained) < policy.target_candles:
        reason = AssemblyReason.INSUFFICIENT_HISTORY
    elif prior is not None and tuple(item.candle for item in retained) == prior.candles:
        reason = AssemblyReason.UNCHANGED
    return AssembledHistory(reason, interval, target_cutoff=target_cutoff, quality_policy=quality_policy,
                            policy=policy, members=retained, dropped_leading=len(ordered) - len(retained))
