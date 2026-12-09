"""Deterministic, acquisition-aware quality checks for validated REST candles."""

from collections.abc import Sequence
from dataclasses import dataclass
from enum import StrEnum

from ..providers.binance_klines import INTERVAL_MS, Candle
from ..providers.binance_public import PublicEnvironment


class CandleQualityReason(StrEnum):
    """Declaration order determines the primary reason when checks fail."""

    DATA_READY = "DATA_READY"
    INVALID_DATA = "INVALID_DATA"
    SOURCE_MISMATCH = "SOURCE_MISMATCH"
    SYMBOL_MISMATCH = "SYMBOL_MISMATCH"
    INTERVAL_MISMATCH = "INTERVAL_MISMATCH"
    CLOCK_UNCERTAIN = "CLOCK_UNCERTAIN"
    SNAPSHOT_TIMING_UNCERTAIN = "SNAPSHOT_TIMING_UNCERTAIN"
    STALE_SERVER_TIME = "STALE_SERVER_TIME"
    STALE_SNAPSHOT = "STALE_SNAPSHOT"
    FUTURE_CANDLE = "FUTURE_CANDLE"
    DUPLICATE_CANDLES = "DUPLICATE_CANDLES"
    OUT_OF_ORDER = "OUT_OF_ORDER"
    EMPTY_DATA = "EMPTY_DATA"
    MISSING_CANDLES = "MISSING_CANDLES"
    STALE_CANDLES = "STALE_CANDLES"
    INSUFFICIENT_CLOSED_CANDLES = "INSUFFICIENT_CLOSED_CANDLES"


Reason = CandleQualityReason


def _integer(value: object, minimum: int = 0) -> bool:
    return type(value) is int and value >= minimum


@dataclass(frozen=True, slots=True)
class CandleQualityPolicy:
    close_grace_ms: int = 5_000
    max_server_time_age_ms: int = 30_000
    max_snapshot_age_ms: int = 30_000
    minimum_closed_candles: int = 199
    max_server_rtt_ms: int = 5_000

    def __post_init__(self) -> None:
        for name in ("max_server_time_age_ms", "max_snapshot_age_ms",
                     "minimum_closed_candles", "max_server_rtt_ms"):
            if not _integer(getattr(self, name), 1):
                raise ValueError(f"{name} must be a positive integer")
        if not _integer(self.close_grace_ms):
            raise ValueError("close_grace_ms must be a nonnegative integer")


@dataclass(frozen=True, slots=True)
class ServerTimeReference:
    environment: PublicEnvironment
    server_time_ms: int
    request_start_monotonic_ms: int
    request_end_monotonic_ms: int
    rtt_ms: int
    wall_clock_discontinuity: bool | None = None


@dataclass(frozen=True, slots=True)
class CandleSnapshotMetadata:
    environment: PublicEnvironment
    symbol: str
    interval: str
    acquisition_start_monotonic_ms: int
    acquisition_end_monotonic_ms: int
    time_reference: ServerTimeReference


@dataclass(frozen=True, slots=True)
class MissingCandleRange:
    first_open_time_ms: int
    last_open_time_ms: int
    count: int


@dataclass(frozen=True, slots=True)
class CandleQualityResult:
    reason: CandleQualityReason
    issues: tuple[CandleQualityReason, ...]
    environment: PublicEnvironment
    symbol: str
    interval: str
    raw_count: int
    eligible_closed_count: int
    forming_or_uncertain_count: int
    excluded_count: int
    selected_count: int
    missing_count: int
    missing_ranges: tuple[MissingCandleRange, ...]
    duplicate_count: int
    ordering_violation_count: int
    first_eligible_open_time_ms: int | None
    last_eligible_open_time_ms: int | None
    latest_expected_open_time_ms: int | None
    server_time_sample_age_ms: int | None
    snapshot_age_ms: int | None
    snapshot_metadata: CandleSnapshotMetadata | None
    selected_candles: tuple[Candle, ...]

    @property
    def data_ready(self) -> bool:
        return self.reason is Reason.DATA_READY


@dataclass(frozen=True, slots=True)
class _TimeBounds:
    acquisition_lower_ms: int
    acquisition_upper_ms: int
    evaluation_lower_ms: int


def _matches_provenance(
    source: Candle | CandleSnapshotMetadata,
    environment: PublicEnvironment,
    symbol: str,
    interval: str,
    issues: set[Reason],
) -> bool:
    mismatches = set()
    if source.environment != environment:
        mismatches.add(Reason.SOURCE_MISMATCH)
    if source.symbol != symbol:
        mismatches.add(Reason.SYMBOL_MISMATCH)
    if source.interval != interval:
        mismatches.add(Reason.INTERVAL_MISMATCH)
    issues.update(mismatches)
    return not mismatches


def _timing(
    reference: ServerTimeReference | None,
    snapshot: CandleSnapshotMetadata | None,
    environment: PublicEnvironment,
    evaluation_ms: int,
    policy: CandleQualityPolicy,
    issues: set[Reason],
) -> tuple[_TimeBounds | None, int | None, int | None]:
    sample_age = snapshot_age = None
    clock_valid = (
        isinstance(reference, ServerTimeReference)
        and _integer(reference.server_time_ms, 1_483_228_800_000)
        and reference.server_time_ms < 4_102_444_800_000
        and _integer(evaluation_ms)
        and _integer(reference.request_start_monotonic_ms)
        and _integer(reference.request_end_monotonic_ms)
        and _integer(reference.rtt_ms)
        and reference.request_start_monotonic_ms <= reference.request_end_monotonic_ms <= evaluation_ms
        and reference.rtt_ms == reference.request_end_monotonic_ms - reference.request_start_monotonic_ms
        and reference.rtt_ms <= policy.max_server_rtt_ms
        and (reference.wall_clock_discontinuity is False or reference.wall_clock_discontinuity is None)
    )
    if not clock_valid:
        issues.add(Reason.CLOCK_UNCERTAIN)
    else:
        sample_age = evaluation_ms - reference.request_end_monotonic_ms
        if sample_age > policy.max_server_time_age_ms:
            issues.add(Reason.STALE_SERVER_TIME)

    has_reference = isinstance(reference, ServerTimeReference)
    same_environment = has_reference and reference.environment == environment
    if has_reference and not same_environment:
        issues.add(Reason.SOURCE_MISMATCH)

    snapshot_valid = (
        isinstance(snapshot, CandleSnapshotMetadata)
        and _integer(evaluation_ms)
        and _integer(snapshot.acquisition_start_monotonic_ms)
        and _integer(snapshot.acquisition_end_monotonic_ms)
        and snapshot.acquisition_start_monotonic_ms <= snapshot.acquisition_end_monotonic_ms <= evaluation_ms
        and has_reference
        and snapshot.time_reference is reference
        and _integer(reference.request_end_monotonic_ms)
        and reference.request_end_monotonic_ms <= snapshot.acquisition_start_monotonic_ms
    )
    if not snapshot_valid:
        issues.add(Reason.SNAPSHOT_TIMING_UNCERTAIN)
    else:
        snapshot_age = evaluation_ms - snapshot.acquisition_end_monotonic_ms
        if snapshot_age > policy.max_snapshot_age_ms:
            issues.add(Reason.STALE_SNAPSHOT)
    if not (clock_valid and same_environment and snapshot_valid) or Reason.STALE_SERVER_TIME in issues:
        return None, sample_age, snapshot_age

    # The server timestamp was sampled between request start and completion.
    # For a lower bound, advance from completion. For an upper bound, use start.
    server_ms = reference.server_time_ms
    end = reference.request_end_monotonic_ms
    bounds = _TimeBounds(
        acquisition_lower_ms=server_ms + snapshot.acquisition_start_monotonic_ms - end,
        acquisition_upper_ms=server_ms + snapshot.acquisition_end_monotonic_ms
        - reference.request_start_monotonic_ms,
        evaluation_lower_ms=server_ms + evaluation_ms - end,
    )
    return bounds, sample_age, snapshot_age


def evaluate_candle_quality(
    candles: Sequence[Candle],
    expected_environment: PublicEnvironment,
    expected_symbol: str,
    expected_interval: str,
    server_time_reference: ServerTimeReference | None,
    snapshot_metadata: CandleSnapshotMetadata | None,
    policy: CandleQualityPolicy,
    evaluation_monotonic_ms: int,
) -> CandleQualityResult:
    """Select an ordered, continuous analysis series using injected monotonic times."""
    issues: set[Reason] = set()
    duration = INTERVAL_MS.get(expected_interval)
    if duration is None or expected_symbol != "BTCUSDT":
        issues.add(Reason.INVALID_DATA)
    if not candles:
        issues.add(Reason.EMPTY_DATA)

    times, sample_age, snapshot_age = _timing(
        server_time_reference, snapshot_metadata, expected_environment,
        evaluation_monotonic_ms, policy, issues,
    )
    if isinstance(snapshot_metadata, CandleSnapshotMetadata) and not _matches_provenance(
        snapshot_metadata, expected_environment, expected_symbol, expected_interval, issues
    ):
        times = None

    latest_expected = None
    if times is not None and duration is not None:
        latest_expected = (
            (times.evaluation_lower_ms - policy.close_grace_ms) // duration - 1
        ) * duration

    eligible = []
    seen = set()
    previous = None
    duplicates = ordering = uncertain = 0
    for candle in candles:
        if not isinstance(candle, Candle):
            issues.add(Reason.INVALID_DATA)
            continue
        if not _matches_provenance(
            candle, expected_environment, expected_symbol, expected_interval, issues
        ):
            continue
        opened = candle.open_time_ms
        if (
            duration is None or not _integer(opened, 1) or opened % duration
            or not _integer(candle.close_time_ms, 1)
            or candle.close_time_ms != opened + duration - 1
        ):
            issues.add(Reason.INVALID_DATA)
            continue

        duplicates += opened in seen
        ordering += previous is not None and opened < previous
        seen.add(opened)
        previous = opened

        if times is None:
            uncertain += 1
        elif opened > times.acquisition_upper_ms:
            issues.add(Reason.FUTURE_CANDLE)
        elif candle.close_time_ms + 1 + policy.close_grace_ms > times.acquisition_lower_ms:
            uncertain += 1
        else:
            eligible.append(candle)

    if duplicates:
        issues.add(Reason.DUPLICATE_CANDLES)
    if ordering:
        issues.add(Reason.OUT_OF_ORDER)

    gaps = []
    if latest_expected is not None and not ordering and not duplicates:
        for before, after in zip(eligible, eligible[1:]):
            distance = after.open_time_ms - before.open_time_ms
            if distance > duration:
                gaps.append(MissingCandleRange(
                    before.open_time_ms + duration, after.open_time_ms - duration,
                    distance // duration - 1,
                ))
        if gaps:
            issues.add(Reason.MISSING_CANDLES)
    if latest_expected is not None and latest_expected not in {
        candle.open_time_ms for candle in eligible
    }:
        issues.add(Reason.STALE_CANDLES)
    if latest_expected is not None and len(eligible) < policy.minimum_closed_candles:
        issues.add(Reason.INSUFFICIENT_CLOSED_CANDLES)

    ordered_issues = tuple(reason for reason in Reason if reason in issues)
    selected = () if ordered_issues else tuple(eligible)
    return CandleQualityResult(
        reason=ordered_issues[0] if ordered_issues else Reason.DATA_READY,
        issues=ordered_issues,
        environment=expected_environment,
        symbol=expected_symbol,
        interval=expected_interval,
        raw_count=len(candles),
        eligible_closed_count=len(eligible),
        forming_or_uncertain_count=uncertain,
        excluded_count=len(candles) - len(eligible),
        selected_count=len(selected),
        missing_count=sum(gap.count for gap in gaps),
        missing_ranges=tuple(gaps),
        duplicate_count=duplicates,
        ordering_violation_count=ordering,
        first_eligible_open_time_ms=eligible[0].open_time_ms if eligible else None,
        last_eligible_open_time_ms=eligible[-1].open_time_ms if eligible else None,
        latest_expected_open_time_ms=latest_expected,
        server_time_sample_age_ms=sample_age,
        snapshot_age_ms=snapshot_age,
        snapshot_metadata=snapshot_metadata,
        selected_candles=selected,
    )
