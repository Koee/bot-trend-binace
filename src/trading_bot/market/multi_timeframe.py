"""Assemble one fail-closed BTCUSDT analysis dataset from four snapshots."""

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from enum import StrEnum
from types import MappingProxyType

from ..providers import binance_public as api
from ..providers.binance_klines import INTERVAL_MS, Candle
from .candle_quality import (
    CandleQualityPolicy,
    CandleQualityReason,
    CandleQualityResult,
    CandleSnapshotMetadata,
    ServerTimeReference,
    _TimeBounds,
    _timing,
)
from . import market_data_service as market


REQUIRED_INTERVALS = ("4h", "1h", "15m", "5m")


class MultiTimeframeReason(StrEnum):
    """Declaration order establishes primary blocking-reason precedence."""

    MULTI_TIMEFRAME_READY = "MULTI_TIMEFRAME_READY"
    INVALID_POLICY = "INVALID_POLICY"
    INVALID_SYMBOL = "INVALID_SYMBOL"
    SOURCE_MISMATCH = "SOURCE_MISMATCH"
    SYMBOL_MISMATCH = "SYMBOL_MISMATCH"
    DUPLICATE_TIMEFRAME = "DUPLICATE_TIMEFRAME"
    INTERVAL_MISMATCH = "INTERVAL_MISMATCH"
    REQUEST_BUDGET_EXCEEDED = "REQUEST_BUDGET_EXCEEDED"
    CANDLE_BUDGET_EXCEEDED = "CANDLE_BUDGET_EXCEEDED"
    REQUEST_ACCOUNTING_INVALID = "REQUEST_ACCOUNTING_INVALID"
    UNEXPECTED_SERVICE_ERROR = "UNEXPECTED_SERVICE_ERROR"
    ACQUISITION_FAILED = "ACQUISITION_FAILED"
    TIMEFRAME_NOT_READY = "TIMEFRAME_NOT_READY"
    TIME_REFERENCE_MISMATCH = "TIME_REFERENCE_MISMATCH"
    CLOCK_UNCERTAIN = "CLOCK_UNCERTAIN"
    COORDINATION_TIMEOUT = "COORDINATION_TIMEOUT"
    STALE_SERVER_TIME = "STALE_SERVER_TIME"
    STALE_SNAPSHOT = "STALE_SNAPSHOT"
    CUTOFF_ALIGNMENT_FAILED = "CUTOFF_ALIGNMENT_FAILED"
    STALE_TIMEFRAME = "STALE_TIMEFRAME"
    MISSING_CANDLES = "MISSING_CANDLES"
    INSUFFICIENT_ALIGNED_CANDLES = "INSUFFICIENT_ALIGNED_CANDLES"
    MISSING_TIMEFRAME = "MISSING_TIMEFRAME"


Reason = MultiTimeframeReason


@dataclass(frozen=True, slots=True)
class MultiTimeframePolicy:
    candle_quality: CandleQualityPolicy = CandleQualityPolicy()
    required_intervals: tuple[str, ...] = REQUIRED_INTERVALS
    candle_limit: int = 200
    max_service_invocations: int = 4
    max_api_operation_attempts: int = 8
    max_requested_candles: int = 800
    max_coordination_duration_ms: int = 30_000


@dataclass(frozen=True, slots=True)
class TimeframeAlignment:
    server_time_lower_ms: int
    server_time_upper_ms: int
    server_time_sample_age_ms: int
    snapshot_age_ms: int
    aligned_count: int
    latest_expected_open_time_ms: int
    latest_selected_open_time_ms: int | None


@dataclass(frozen=True, slots=True)
class MultiTimeframeResult:
    reason: MultiTimeframeReason
    issues: tuple[MultiTimeframeReason, ...]
    environment: api.PublicEnvironment
    symbol: str
    required_intervals: tuple[str, ...]
    completed_intervals: tuple[str, ...]
    skipped_intervals: Mapping[str, MultiTimeframeReason]
    per_timeframe: Mapping[str, market.MarketDataResult]
    common_analysis_cutoff_ms: int | None
    coordination_start_monotonic_ms: int | None
    coordination_end_monotonic_ms: int | None
    coordination_duration_ms: int | None
    service_invocations: int
    api_operation_attempts: int | None
    requested_candles: int
    alignment: Mapping[str, TimeframeAlignment]
    dataset: Mapping[str, tuple[Candle, ...]]
    unexpected_error_type: str | None = None

    @property
    def ready(self) -> bool:
        return self.reason is Reason.MULTI_TIMEFRAME_READY

    @property
    def selected_count_by_interval(self) -> Mapping[str, int]:
        return MappingProxyType({interval: len(candles) for interval, candles in self.dataset.items()})


def _integer(value: object, minimum: int = 0) -> bool:
    return type(value) is int and value >= minimum


def _provenance(
    data: market.MarketDataResult | CandleQualityResult | CandleSnapshotMetadata | Candle,
    environment: api.PublicEnvironment,
    interval: str,
    issues: set[Reason],
) -> None:
    if data.environment != environment:
        issues.add(Reason.SOURCE_MISMATCH)
    if data.symbol != "BTCUSDT":
        issues.add(Reason.SYMBOL_MISMATCH)
    if data.interval != interval:
        issues.add(Reason.INTERVAL_MISMATCH)


def _timing_at(
    data: market.MarketDataResult, environment: api.PublicEnvironment, interval: str,
    earliest: int, evaluation: int, policy: CandleQualityPolicy, issues: set[Reason],
) -> tuple[_TimeBounds | None, int | None, int | None]:
    reference, snapshot = data.time_reference, data.snapshot_metadata
    if (
        not isinstance(reference, ServerTimeReference)
        or not isinstance(snapshot, CandleSnapshotMetadata)
        or snapshot.time_reference is not reference
        or data.quality is None or data.quality.snapshot_metadata is not snapshot
    ):
        issues.add(Reason.TIME_REFERENCE_MISMATCH)
        return None, None, None
    _provenance(snapshot, environment, interval, issues)
    timing_issues: set[CandleQualityReason] = set()
    bounds, sample_age, snapshot_age = _timing(reference, snapshot, environment, evaluation, policy, timing_issues)
    mapping = {
        CandleQualityReason.CLOCK_UNCERTAIN: Reason.CLOCK_UNCERTAIN,
        CandleQualityReason.SNAPSHOT_TIMING_UNCERTAIN: Reason.CLOCK_UNCERTAIN,
        CandleQualityReason.STALE_SERVER_TIME: Reason.STALE_SERVER_TIME,
        CandleQualityReason.STALE_SNAPSHOT: Reason.STALE_SNAPSHOT,
        CandleQualityReason.SOURCE_MISMATCH: Reason.SOURCE_MISMATCH,
    }
    issues.update(mapping[issue] for issue in timing_issues)
    if not _integer(reference.request_start_monotonic_ms, earliest):
        issues.add(Reason.CLOCK_UNCERTAIN)
        return None, sample_age, snapshot_age
    return bounds, sample_age, snapshot_age


def _check_acquisition(
    data: market.MarketDataResult, environment: api.PublicEnvironment, interval: str,
    policy: MultiTimeframePolicy, earlier_intervals: set[str], issues: set[Reason],
) -> None:
    _provenance(data, environment, interval, issues)
    if isinstance(data.interval, str) and data.interval in earlier_intervals:
        issues.add(Reason.DUPLICATE_TIMEFRAME)
    if not _integer(data.requested_limit, 1) or data.requested_limit != policy.candle_limit:
        issues.add(Reason.CANDLE_BUDGET_EXCEEDED)
    if data.api_error is not None or data.status is market.MarketDataStatus.API_FAILURE:
        issues.add(Reason.ACQUISITION_FAILED)
        return

    quality = data.quality
    if not isinstance(quality, CandleQualityResult) or not data.ready or data.reason is not CandleQualityReason.DATA_READY:
        issues.add(Reason.TIMEFRAME_NOT_READY)
        return
    _provenance(quality, environment, interval, issues)
    if (
        quality.issues or len(data.selected_candles) != quality.selected_count
        or quality.selected_count != quality.eligible_closed_count
        or not _integer(quality.raw_count)
        or quality.raw_count < quality.selected_count
        or quality.selected_count < policy.candle_quality.minimum_closed_candles
    ):
        issues.add(Reason.TIMEFRAME_NOT_READY)
    if _integer(quality.raw_count) and quality.raw_count > policy.candle_limit:
        issues.add(Reason.CANDLE_BUDGET_EXCEEDED)
    for candle in data.selected_candles:
        if not isinstance(candle, Candle):
            issues.add(Reason.TIMEFRAME_NOT_READY)
        else:
            _provenance(candle, environment, interval, issues)


def _latest_open(reference_ms: int, grace_ms: int, duration_ms: int) -> int:
    return ((reference_ms - grace_ms) // duration_ms - 1) * duration_ms


def _align(
    acquired: Mapping[str, market.MarketDataResult], environment: api.PublicEnvironment, starts: Mapping[str, int],
    decision_ms: int, policy: CandleQualityPolicy, issues: set[Reason],
) -> tuple[int | None, dict[str, TimeframeAlignment], dict[str, tuple[Candle, ...]]]:
    timing = {
        interval: _timing_at(data, environment, interval, starts[interval], decision_ms, policy, issues)
        for interval, data in acquired.items()
    }
    if issues:
        return None, {}, {}

    lowers = {interval: entry[0].evaluation_lower_ms for interval, entry in timing.items()}
    uppers = {
        interval: data.time_reference.server_time_ms + decision_ms
        - data.time_reference.request_start_monotonic_ms
        for interval, data in acquired.items()
    }
    strongest_lower = max(lowers.values())
    if strongest_lower > min(uppers.values()):
        issues.add(Reason.TIME_REFERENCE_MISMATCH)
        return None, {}, {}

    cutoff = min(lowers.values())
    alignment, selected = {}, {}
    grace = policy.close_grace_ms
    for interval, data in acquired.items():
        bounds, sample_age, snapshot_age = timing[interval]
        duration = INTERVAL_MS[interval]
        expected = _latest_open(cutoff, grace, duration)
        candles = data.selected_candles
        if any(
            not _integer(c.open_time_ms, 1) or not _integer(c.close_time_ms, 1)
            or c.open_time_ms % duration or c.close_time_ms != c.open_time_ms + duration - 1
            or c.close_time_ms + 1 + grace > bounds.acquisition_lower_ms
            for c in candles
        ):
            issues.add(Reason.CUTOFF_ALIGNMENT_FAILED)
            continue
        aligned = tuple(c for c in candles if c.close_time_ms + 1 + grace <= cutoff)
        latest = aligned[-1].open_time_ms if aligned else None
        if len(aligned) < policy.minimum_closed_candles:
            issues.add(Reason.INSUFFICIENT_ALIGNED_CANDLES)
        if any(b.open_time_ms - a.open_time_ms != duration for a, b in zip(aligned, aligned[1:])):
            issues.add(Reason.MISSING_CANDLES)
        # A later reliable lower bound can make a new candle due even when
        # the shared, more conservative cutoff excludes it.
        latest_due = _latest_open(strongest_lower, grace, duration)
        if latest != expected or latest != latest_due:
            issues.add(Reason.STALE_TIMEFRAME)
        alignment[interval] = TimeframeAlignment(
            lowers[interval], uppers[interval], sample_age, snapshot_age, len(aligned), expected, latest,
        )
        selected[interval] = aligned
    return cutoff, alignment, selected


class MultiTimeframeCoordinator:
    """Acquire once per timeframe in fixed order using one public environment."""

    def __init__(
        self, market_data_service: market.MarketDataService, policy: MultiTimeframePolicy = MultiTimeframePolicy(),
        *, environment: api.PublicEnvironment, monotonic_ms: Callable[[], int] | None = None,
    ) -> None:
        self._service = market_data_service
        self._policy = policy
        self._environment = environment
        self._clock = market._monotonic_ms if monotonic_ms is None else monotonic_ms

    def _preflight(self, symbol: str) -> set[Reason]:
        policy = self._policy
        issues = set()
        if type(symbol) is not str or symbol != "BTCUSDT":
            issues.add(Reason.INVALID_SYMBOL)
        if not isinstance(self._environment, api.PublicEnvironment):
            issues.add(Reason.SOURCE_MISMATCH)
        if (
            not isinstance(policy, MultiTimeframePolicy)
            or policy.required_intervals != REQUIRED_INTERVALS
            or not isinstance(policy.candle_quality, CandleQualityPolicy)
            or not all(_integer(n, 1) for n in (
                policy.candle_limit, policy.max_coordination_duration_ms,
                policy.max_service_invocations, policy.max_api_operation_attempts, policy.max_requested_candles,
            ))
        ):
            issues.add(Reason.INVALID_POLICY)
        else:
            if policy.max_service_invocations != 4 or policy.max_api_operation_attempts != 8:
                issues.add(Reason.REQUEST_BUDGET_EXCEEDED)
            if policy.max_requested_candles > 800 or 4 * policy.candle_limit > policy.max_requested_candles:
                issues.add(Reason.CANDLE_BUDGET_EXCEEDED)
        if not callable(self._clock) or not callable(getattr(self._service, "fetch_validated_candles", None)):
            issues.add(Reason.INVALID_POLICY)
        if isinstance(self._service, market.MarketDataService):
            # MarketDataService has no public accessors for these fixed dependencies.
            if self._service._environment != self._environment or self._service._client.environment != self._environment:
                issues.add(Reason.SOURCE_MISMATCH)
            if not isinstance(policy, MultiTimeframePolicy) or self._service._policy != policy.candle_quality:
                issues.add(Reason.INVALID_POLICY)
            if self._service._monotonic_ms is not self._clock:
                issues.add(Reason.CLOCK_UNCERTAIN)
        return issues

    def fetch_market_dataset(self, symbol: str = "BTCUSDT") -> MultiTimeframeResult:
        issues = self._preflight(symbol)
        acquired, diagnostics, starts = {}, {}, {}
        invoked, reported_intervals = [], set()
        start = end = duration = None
        attempts = 0
        cutoff, alignment, selected = None, {}, {}
        unexpected = None
        if not issues:
            start = end = self._clock()
            if not _integer(start):
                start = end = None
                issues.add(Reason.CLOCK_UNCERTAIN)
        for interval in REQUIRED_INTERVALS:
            if issues:
                break
            starts[interval] = end
            invoked.append(interval)
            try:
                data = self._service.fetch_validated_candles(
                    symbol=symbol, interval=interval, limit=self._policy.candle_limit,
                )
            except Exception as error:
                # The request count is unknown when the service did not return.
                unexpected = type(error).__name__
                attempts = None
                issues.add(Reason.UNEXPECTED_SERVICE_ERROR)
                failed_at = self._clock()
                if _integer(failed_at, end):
                    end, duration = failed_at, failed_at - start
                else:
                    end = duration = None
                    issues.add(Reason.CLOCK_UNCERTAIN)
                break
            previous_end, end = end, self._clock()
            if not _integer(end, previous_end):
                issues.add(Reason.CLOCK_UNCERTAIN)
                end = duration = None
            else:
                duration = end - start
                if duration > self._policy.max_coordination_duration_ms:
                    issues.add(Reason.COORDINATION_TIMEOUT)
            if not isinstance(data, market.MarketDataResult):
                issues.add(Reason.REQUEST_ACCOUNTING_INVALID)
                attempts = None
                break
            diagnostics[interval] = data
            if (
                not _integer(data.attempts) or data.attempts > 2
                or (data.status is market.MarketDataStatus.DATA_READY and data.attempts != 2)
            ):
                issues.add(Reason.REQUEST_ACCOUNTING_INVALID)
                attempts = None
            else:
                attempts += data.attempts
                if attempts > self._policy.max_api_operation_attempts:
                    issues.add(Reason.REQUEST_BUDGET_EXCEEDED)
            _check_acquisition(data, self._environment, interval, self._policy, reported_intervals, issues)
            if issues:
                break
            _timing_at(data, self._environment, interval, previous_end, end,
                       self._policy.candle_quality, issues)
            if issues:
                break
            reported_intervals.add(data.interval)
            acquired[interval] = data

        if len(acquired) != len(REQUIRED_INTERVALS):
            issues.add(Reason.MISSING_TIMEFRAME)
        if not issues:
            cutoff, alignment, selected = _align(
                acquired, self._environment, starts, end, self._policy.candle_quality, issues
            )
        ordered = tuple(reason for reason in Reason if reason in issues)
        primary = ordered[0] if ordered else Reason.MULTI_TIMEFRAME_READY
        return MultiTimeframeResult(
            reason=primary, issues=ordered, environment=self._environment, symbol=symbol,
            required_intervals=REQUIRED_INTERVALS, completed_intervals=tuple(acquired),
            skipped_intervals=MappingProxyType({i: primary for i in REQUIRED_INTERVALS if i not in invoked}),
            per_timeframe=MappingProxyType(diagnostics), common_analysis_cutoff_ms=cutoff,
            coordination_start_monotonic_ms=start, coordination_end_monotonic_ms=end,
            coordination_duration_ms=duration, service_invocations=len(invoked),
            api_operation_attempts=attempts,
            requested_candles=len(invoked) * self._policy.candle_limit if invoked else 0,
            alignment=MappingProxyType(alignment), dataset=MappingProxyType({} if issues else selected),
            unexpected_error_type=unexpected,
        )
