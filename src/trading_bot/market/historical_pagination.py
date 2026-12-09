"""Bounded BTCUSDT history assembly with explicit contract and request scopes."""

from dataclasses import dataclass, replace
from enum import StrEnum
from types import MappingProxyType
from typing import Protocol

from ..providers import binance_public as api
from ..providers.binance_klines import INTERVAL_MS, _MAX_CANDLE_MS, _MIN_CANDLE_MS, Candle
from .candle_quality import CandleQualityPolicy, MissingCandleRange
from .market_data_service import MarketDataAPIError


class HistoricalBoundaryContract(StrEnum):
    UNVERIFIED = "UNVERIFIED"
    SYNTHETIC_CANDIDATE = "SYNTHETIC_CANDIDATE"
    EVIDENCE_BACKED = "EVIDENCE_BACKED"

    def query_bounds(self, start_ms: int, end_exclusive_ms: int) -> tuple[int, int]:
        """Map project window boundaries using the offline candidate only."""
        if self is not HistoricalBoundaryContract.SYNTHETIC_CANDIDATE:
            raise ValueError("use an approved scope to obtain runtime query bounds")
        return HistoricalBoundaryMapping.OPEN_TIME_INCLUSIVE.query_bounds(start_ms, end_exclusive_ms)


class HistoricalBoundaryMapping(StrEnum):
    OPEN_TIME_INCLUSIVE = "OPEN_TIME_INCLUSIVE"

    def query_bounds(self, start_ms: int, end_exclusive_ms: int) -> tuple[int, int]:
        return start_ms, end_exclusive_ms - 1


class HistoricalDataReason(StrEnum):
    """Declaration order is primary-reason precedence."""

    HISTORY_READY = "HISTORY_READY"
    INVALID_POLICY = "INVALID_POLICY"
    INVALID_WINDOW = "INVALID_WINDOW"
    INVALID_CUTOFF = "INVALID_CUTOFF"
    SOURCE_MISMATCH = "SOURCE_MISMATCH"
    SYMBOL_MISMATCH = "SYMBOL_MISMATCH"
    INTERVAL_MISMATCH = "INTERVAL_MISMATCH"
    CUTOFF_VIOLATION = "CUTOFF_VIOLATION"
    CONTRACT_SCOPE_MISMATCH = "CONTRACT_SCOPE_MISMATCH"
    RUNTIME_AUTHORIZATION_REQUIRED = "RUNTIME_AUTHORIZATION_REQUIRED"
    AUTHORIZATION_SCOPE_MISMATCH = "AUTHORIZATION_SCOPE_MISMATCH"
    PAGE_SIZE_NOT_SUPPORTED = "PAGE_SIZE_NOT_SUPPORTED"
    REQUEST_BUDGET_EXCEEDED = "REQUEST_BUDGET_EXCEEDED"
    CANDLE_BUDGET_EXCEEDED = "CANDLE_BUDGET_EXCEEDED"
    CONTRACT_UNVERIFIED = "CONTRACT_UNVERIFIED"
    API_ERROR = "API_ERROR"
    INVALID_DATA = "INVALID_DATA"
    EMPTY_PAGE = "EMPTY_PAGE"
    OVERSIZED_PAGE = "OVERSIZED_PAGE"
    DUPLICATE_CANDLES = "DUPLICATE_CANDLES"
    OUT_OF_ORDER = "OUT_OF_ORDER"
    CURSOR_REGRESSION = "CURSOR_REGRESSION"
    CURSOR_NOT_ADVANCING = "CURSOR_NOT_ADVANCING"
    OUTSIDE_REQUESTED_WINDOW = "OUTSIDE_REQUESTED_WINDOW"
    PAGE_BOUNDARY_MISMATCH = "PAGE_BOUNDARY_MISMATCH"
    INCOMPLETE_PAGE = "INCOMPLETE_PAGE"
    MISSING_CANDLES = "MISSING_CANDLES"


Reason = HistoricalDataReason


def _positive_int(value: object) -> bool:
    return type(value) is int and value > 0


@dataclass(frozen=True, slots=True)
class HistoricalPaginationPolicy:
    page_size: int = 200
    max_requests: int = 100
    max_total_candles: int = 20_000
    close_grace_ms: int = CandleQualityPolicy().close_grace_ms

    def __post_init__(self) -> None:
        if not _positive_int(self.page_size) or self.page_size > 1000:
            raise ValueError("page_size must be an integer from 1 to 1000")
        for name in ("max_requests", "max_total_candles"):
            if not _positive_int(getattr(self, name)):
                raise ValueError(f"{name} must be a positive integer")
        if type(self.close_grace_ms) is not int or self.close_grace_ms < 0:
            raise ValueError("close_grace_ms must be a nonnegative integer")


@dataclass(frozen=True, slots=True)
class HistoricalWindow:
    start_open_time_ms: int
    end_exclusive_ms: int


@dataclass(frozen=True, slots=True)
class HistoricalRuntimeContract:
    identifier: str
    environment: api.PublicEnvironment
    origin: str
    symbol: str
    interval: str
    boundary_mapping: HistoricalBoundaryMapping
    evidence_references: tuple[str, ...]
    observation_scope: tuple[str, ...]
    max_page_size: int
    evidence_classification: str


def _runtime_contract(
    environment: api.PublicEnvironment, origin: str, interval: str,
) -> HistoricalRuntimeContract:
    refs = ("02.05B", "02.05D.3C")
    scope = ("BTCUSDT 200-row sample on 2026-12-04",)
    if interval == "5m":
        refs = ("02.05B", "02.05D.3B", "02.05D.3C")
        scope += (
            "5m boundary probes anchored at 2026-12-03 12:00 UTC",
            "1000 contiguous 5m candles from 2026-11-29 00:00 UTC to 2026-12-02 11:20 UTC exclusive",
        )
    else:
        scope += (f"{interval} boundary probes anchored at 2026-12-03 00:00 UTC",)
    return HistoricalRuntimeContract(
        identifier=f"binance-{environment.value.lower()}-btcusdt-{interval}-v1",
        environment=environment, origin=origin, symbol="BTCUSDT", interval=interval,
        boundary_mapping=HistoricalBoundaryMapping.OPEN_TIME_INCLUSIVE,
        evidence_references=refs, observation_scope=scope,
        max_page_size=1000 if interval == "5m" else 200,
        evidence_classification="EMPIRICALLY_VERIFIED",
    )


HISTORICAL_RUNTIME_CONTRACTS = MappingProxyType({
    (environment, interval): _runtime_contract(environment, origin, interval)
    for environment, origin in (
        (api.PublicEnvironment.PRODUCTION_PUBLIC, "https://data-api.binance.vision"),
        (api.PublicEnvironment.DEMO_PUBLIC, "https://demo-api.binance.com"),
    )
    for interval in ("4h", "1h", "15m", "5m")
})


@dataclass(frozen=True, slots=True)
class HistoricalRuntimeAuthorization:
    """An invocation's explicit application scope, without security credentials."""

    contract_id: str
    environment: api.PublicEnvironment
    origin: str
    symbol: str
    interval: str
    window: HistoricalWindow
    max_page_size: int
    max_requests: int
    max_total_candles: int


@dataclass(frozen=True, slots=True)
class HistoricalCutoff:
    server_time_ms: int
    environment: api.PublicEnvironment
    provenance: str


@dataclass(frozen=True, slots=True)
class HistoricalPageEvidence:
    cursor_ms: int
    end_exclusive_ms: int
    query_start_time_ms: int
    query_end_time_ms: int
    request_limit: int
    received_count: int | None = None
    first_open_time_ms: int | None = None
    last_open_time_ms: int | None = None
    candidate_next_cursor_ms: int | None = None
    accepted_next_cursor_ms: int | None = None
    issues: tuple[HistoricalDataReason, ...] = ()


@dataclass(frozen=True, slots=True)
class HistoricalDataResult:
    environment: api.PublicEnvironment
    symbol: str
    interval: str
    window: HistoricalWindow
    cutoff: HistoricalCutoff
    boundary_contract: HistoricalBoundaryContract
    reason: HistoricalDataReason
    issues: tuple[HistoricalDataReason, ...]
    expected_count: int | None = None
    received_count: int = 0
    validated_count: int = 0
    attempts: int = 0
    completed_pages: int = 0
    pages: tuple[HistoricalPageEvidence, ...] = ()
    first_validated_open_time_ms: int | None = None
    last_validated_open_time_ms: int | None = None
    missing_ranges: tuple[MissingCandleRange, ...] = ()
    duplicate_count: int = 0
    next_cursor_ms: int | None = None
    confirmed_http_requests: int | None = None
    api_error: MarketDataAPIError | None = None
    candles: tuple[Candle, ...] = ()
    runtime_contract: HistoricalRuntimeContract | None = None
    runtime_authorization: HistoricalRuntimeAuthorization | None = None
    requested_page_size: int | None = None
    effective_page_cap: int | None = None
    effective_request_budget: int | None = None
    effective_candle_budget: int | None = None

    @property
    def ready(self) -> bool:
        return self.reason is Reason.HISTORY_READY


class _KlineClient(Protocol):
    @property
    def environment(self) -> api.PublicEnvironment: ...

    def get_klines(
        self, *, symbol: str, interval: str, limit: int,
        start_time_ms: int, end_time_ms: int,
    ) -> tuple[Candle, ...]: ...


def _ordered(issues: set[Reason]) -> tuple[Reason, ...]:
    return tuple(reason for reason in Reason if reason in issues)


def _missing_ranges(
    cursor: int, end: int, duration: int, observed: set[int]
) -> tuple[MissingCandleRange, ...]:
    ranges = []
    next_expected = cursor
    for opened in sorted(observed):
        if opened > next_expected:
            ranges.append(MissingCandleRange(next_expected, opened - duration, (opened - next_expected) // duration))
        next_expected = opened + duration
    if next_expected < end:
        ranges.append(MissingCandleRange(next_expected, end - duration, (end - next_expected) // duration))
    return tuple(ranges)


def _validate_page(
    candles: tuple[Candle, ...], evidence: HistoricalPageEvidence,
    result: HistoricalDataResult, duration: int, policy: HistoricalPaginationPolicy,
) -> tuple[HistoricalPageEvidence, tuple[MissingCandleRange, ...], int]:
    issues = set()
    if not isinstance(candles, (list, tuple)):
        return replace(evidence, issues=(Reason.INVALID_DATA,)), (), 0

    count = len(candles)
    if result.received_count + count > result.effective_candle_budget:
        issues.add(Reason.CANDLE_BUDGET_EXCEEDED)
    if count > evidence.request_limit:
        issues.add(Reason.OVERSIZED_PAGE)
        return replace(evidence, received_count=count, issues=_ordered(issues)), (), 0

    if count < evidence.request_limit:
        issues.add(Reason.INCOMPLETE_PAGE)
    if count == 0:
        issues.add(Reason.EMPTY_PAGE)

    window = result.window
    cursor, end = evidence.cursor_ms, evidence.end_exclusive_ms
    seen, observed = set(), set()
    duplicates = 0
    previous = None
    for candle in candles:
        if (
            not isinstance(candle, Candle) or not _positive_int(candle.open_time_ms)
            or not _positive_int(candle.close_time_ms)
        ):
            issues.add(Reason.INVALID_DATA)
            continue
        opened = candle.open_time_ms
        matching_source = candle.environment == result.environment
        matching_symbol = candle.symbol == result.symbol
        matching_interval = candle.interval == result.interval
        if not matching_source:
            issues.add(Reason.SOURCE_MISMATCH)
        if not matching_symbol:
            issues.add(Reason.SYMBOL_MISMATCH)
        if not matching_interval:
            issues.add(Reason.INTERVAL_MISMATCH)

        aligned = opened % duration == 0
        if not aligned or candle.close_time_ms != opened + duration - 1:
            issues.add(Reason.INVALID_DATA)
        if candle.close_time_ms + 1 + policy.close_grace_ms > result.cutoff.server_time_ms:
            issues.add(Reason.CUTOFF_VIOLATION)
        if not window.start_open_time_ms <= opened < window.end_exclusive_ms:
            issues.add(Reason.OUTSIDE_REQUESTED_WINDOW)
        identity_matches = matching_source and matching_symbol and matching_interval
        if opened in seen or (identity_matches and aligned and window.start_open_time_ms <= opened < cursor):
            duplicates += 1
        if previous is not None and opened < previous:
            issues.add(Reason.OUT_OF_ORDER)
        seen.add(opened)
        previous = opened
        if cursor <= opened < end and aligned and identity_matches:
            observed.add(opened)

    first = candles[0].open_time_ms if count and isinstance(candles[0], Candle) else None
    last = candles[-1].open_time_ms if count and isinstance(candles[-1], Candle) else None
    next_cursor = last + duration if _positive_int(last) else None
    if next_cursor is not None and next_cursor <= cursor:
        issues.add(Reason.CURSOR_NOT_ADVANCING)
        if next_cursor < cursor:
            issues.add(Reason.CURSOR_REGRESSION)
    if duplicates:
        issues.add(Reason.DUPLICATE_CANDLES)
    if count and (first != cursor or last != end - duration or len(observed) != count):
        issues.add(Reason.PAGE_BOUNDARY_MISMATCH)
    gaps = _missing_ranges(cursor, end, duration, observed)
    if gaps:
        issues.add(Reason.MISSING_CANDLES)
    return replace(
        evidence, received_count=count, first_open_time_ms=first, last_open_time_ms=last,
        candidate_next_cursor_ms=next_cursor,
        accepted_next_cursor_ms=next_cursor if not issues else None,
        issues=_ordered(issues),
    ), gaps, duplicates


class HistoricalPaginationService:
    """Assemble an exact window after passing the contract and authorization gates."""

    def __init__(
        self, client: _KlineClient, policy: HistoricalPaginationPolicy = HistoricalPaginationPolicy(),
        *, environment: api.PublicEnvironment,
        boundary_contract: HistoricalBoundaryContract = HistoricalBoundaryContract.UNVERIFIED,
    ) -> None:
        self._client = client
        self._environment = environment
        self._policy = policy
        self._boundary_contract = boundary_contract

    def _plan(
        self, symbol: str, interval: str, window: HistoricalWindow, cutoff: HistoricalCutoff,
        authorization: HistoricalRuntimeAuthorization | None,
    ) -> HistoricalDataResult:
        policy = self._policy
        duration = INTERVAL_MS.get(interval) if type(interval) is str else None
        issues = set()
        expected = None
        if not isinstance(policy, HistoricalPaginationPolicy):
            issues.add(Reason.INVALID_POLICY)
        if not isinstance(self._environment, api.PublicEnvironment) or self._client.environment != self._environment:
            issues.add(Reason.SOURCE_MISMATCH)
        if type(symbol) is not str or symbol != "BTCUSDT":
            issues.add(Reason.SYMBOL_MISMATCH)
        if duration is None:
            issues.add(Reason.INTERVAL_MISMATCH)
        if (
            not isinstance(cutoff, HistoricalCutoff) or not _positive_int(cutoff.server_time_ms)
            or not _MIN_CANDLE_MS <= cutoff.server_time_ms < _MAX_CANDLE_MS
            or type(cutoff.provenance) is not str or not cutoff.provenance.strip()
        ):
            issues.add(Reason.INVALID_CUTOFF)
        elif cutoff.environment != self._environment:
            issues.add(Reason.SOURCE_MISMATCH)
        if (
            not isinstance(window, HistoricalWindow)
            or not _positive_int(window.start_open_time_ms)
            or not _positive_int(window.end_exclusive_ms)
            or not _MIN_CANDLE_MS <= window.start_open_time_ms < window.end_exclusive_ms <= _MAX_CANDLE_MS
            or (duration is not None and (window.start_open_time_ms % duration or window.end_exclusive_ms % duration))
        ):
            issues.add(Reason.INVALID_WINDOW)
        elif duration is not None:
            expected = (window.end_exclusive_ms - window.start_open_time_ms) // duration
            if (
                isinstance(policy, HistoricalPaginationPolicy)
                and Reason.INVALID_CUTOFF not in issues
                and window.end_exclusive_ms + policy.close_grace_ms > cutoff.server_time_ms
            ):
                issues.add(Reason.CUTOFF_VIOLATION)

        result = HistoricalDataResult(
            self._environment, symbol, interval, window, cutoff, self._boundary_contract,
            Reason.HISTORY_READY, (), expected_count=expected,
            runtime_authorization=authorization if isinstance(authorization, HistoricalRuntimeAuthorization) else None,
        )
        if isinstance(policy, HistoricalPaginationPolicy):
            result = replace(
                result, requested_page_size=policy.page_size, effective_page_cap=1000,
                effective_request_budget=policy.max_requests,
                effective_candle_budget=policy.max_total_candles,
            )

        if self._boundary_contract is HistoricalBoundaryContract.EVIDENCE_BACKED:
            result = self._apply_runtime_scope(result, authorization, issues)
        elif (
            self._boundary_contract is not HistoricalBoundaryContract.SYNTHETIC_CANDIDATE
            or isinstance(self._client, api.BinancePublicClient)
        ):
            issues.add(Reason.CONTRACT_UNVERIFIED)
        elif authorization is not None:
            issues.add(Reason.AUTHORIZATION_SCOPE_MISMATCH)
        if expected is not None and isinstance(policy, HistoricalPaginationPolicy):
            required = (expected + policy.page_size - 1) // policy.page_size
            if required > result.effective_request_budget:
                issues.add(Reason.REQUEST_BUDGET_EXCEEDED)
            if expected > result.effective_candle_budget:
                issues.add(Reason.CANDLE_BUDGET_EXCEEDED)
        ordered = _ordered(issues)
        return replace(result, reason=ordered[0] if ordered else Reason.HISTORY_READY, issues=ordered)

    def _apply_runtime_scope(
        self, result: HistoricalDataResult, authorization: HistoricalRuntimeAuthorization | None,
        issues: set[Reason],
    ) -> HistoricalDataResult:
        contract = (
            HISTORICAL_RUNTIME_CONTRACTS.get((result.environment, result.interval))
            if isinstance(result.environment, api.PublicEnvironment) and type(result.interval) is str
            else None
        )
        if contract is None or result.symbol != contract.symbol:
            issues.add(Reason.CONTRACT_SCOPE_MISMATCH)
        else:
            result = replace(result, runtime_contract=contract, effective_page_cap=contract.max_page_size)
            if type(self._client) is not api.BinancePublicClient or not self._matches_origin(contract):
                issues.add(Reason.CONTRACT_SCOPE_MISMATCH)

        if authorization is None:
            issues.add(Reason.RUNTIME_AUTHORIZATION_REQUIRED)
        elif not (
            isinstance(authorization, HistoricalRuntimeAuthorization)
            and contract is not None
            and type(authorization.contract_id) is str and authorization.contract_id == contract.identifier
            and isinstance(authorization.environment, api.PublicEnvironment)
            and authorization.environment == contract.environment
            and type(authorization.origin) is str and authorization.origin == contract.origin
            and type(authorization.symbol) is str and authorization.symbol == contract.symbol
            and type(authorization.interval) is str and authorization.interval == contract.interval
            and isinstance(authorization.window, HistoricalWindow) and authorization.window == result.window
            and _positive_int(authorization.max_page_size) and authorization.max_page_size <= 1000
            and _positive_int(authorization.max_requests)
            and _positive_int(authorization.max_total_candles)
        ):
            issues.add(Reason.AUTHORIZATION_SCOPE_MISMATCH)
        elif isinstance(self._policy, HistoricalPaginationPolicy):
            result = replace(
                result,
                effective_page_cap=min(contract.max_page_size, authorization.max_page_size),
                effective_request_budget=min(self._policy.max_requests, authorization.max_requests),
                effective_candle_budget=min(self._policy.max_total_candles, authorization.max_total_candles),
            )

        if result.requested_page_size is not None and result.effective_page_cap is not None:
            if result.requested_page_size > result.effective_page_cap:
                issues.add(Reason.PAGE_SIZE_NOT_SUPPORTED)
        return result

    def _matches_origin(self, contract: HistoricalRuntimeContract) -> bool:
        # The existing public client derives the URL from this fixed origin table.
        return api._ORIGINS.get(contract.environment) == contract.origin

    def fetch_history(
        self, *, symbol: str = "BTCUSDT", interval: str,
        window: HistoricalWindow, trusted_cutoff: HistoricalCutoff,
        runtime_authorization: HistoricalRuntimeAuthorization | None = None,
    ) -> HistoricalDataResult:
        result = self._plan(symbol, interval, window, trusted_cutoff, runtime_authorization)
        if result.issues:
            return result

        policy = self._policy
        duration = INTERVAL_MS[interval]
        cursor = window.start_open_time_ms
        accepted = []
        pages = []
        mapping = result.runtime_contract.boundary_mapping if result.runtime_contract else self._boundary_contract
        while cursor < window.end_exclusive_ms:
            if self._client.environment != self._environment:
                result = replace(result, issues=(Reason.SOURCE_MISMATCH,))
                break
            if result.runtime_contract is not None and not self._matches_origin(result.runtime_contract):
                result = replace(result, issues=(Reason.CONTRACT_SCOPE_MISMATCH,))
                break
            if len(pages) >= result.effective_request_budget:
                result = replace(result, issues=(Reason.REQUEST_BUDGET_EXCEEDED,))
                break
            remaining = (window.end_exclusive_ms - cursor) // duration
            limit = min(policy.page_size, remaining)
            if result.received_count + limit > result.effective_candle_budget:
                result = replace(result, issues=(Reason.CANDLE_BUDGET_EXCEEDED,))
                break

            page_end = cursor + limit * duration
            query_start, query_end = mapping.query_bounds(cursor, page_end)
            page = HistoricalPageEvidence(cursor, page_end, query_start, query_end, limit)
            try:
                candles = self._client.get_klines(
                    symbol=symbol, interval=interval, limit=limit,
                    start_time_ms=query_start, end_time_ms=query_end,
                )
            except api.PublicAPIError as error:
                page = replace(page, issues=(Reason.API_ERROR,))
                pages.append(page)
                result = replace(
                    result, issues=page.issues,
                    api_error=MarketDataAPIError(
                        error.reason, error.environment if error.environment is not None else self._environment,
                        error.endpoint if error.endpoint is not None else "/api/v3/klines",
                        error.status, error.binance_code, error.retry_after,
                        tuple(sorted(error.weight_headers.items())),
                    ),
                )
                break

            page, missing, duplicates = _validate_page(candles, page, result, duration, policy)
            scope_issues = set(page.issues)
            if self._client.environment != self._environment:
                scope_issues.add(Reason.SOURCE_MISMATCH)
            if result.runtime_contract is not None and not self._matches_origin(result.runtime_contract):
                scope_issues.add(Reason.CONTRACT_SCOPE_MISMATCH)
            if scope_issues:
                page = replace(page, issues=_ordered(scope_issues), accepted_next_cursor_ms=None)
            pages.append(page)
            result = replace(
                result, received_count=result.received_count + (page.received_count or 0),
                issues=page.issues, missing_ranges=missing, duplicate_count=duplicates,
            )
            if page.issues:
                break

            accepted.extend(candles)
            cursor = page.accepted_next_cursor_ms

        if not result.issues and (cursor != window.end_exclusive_ms or len(accepted) != result.expected_count):
            raise RuntimeError("historical pagination completion invariant violated")
        return replace(
            result, reason=result.issues[0] if result.issues else Reason.HISTORY_READY,
            validated_count=len(accepted), attempts=len(pages),
            completed_pages=sum(page.accepted_next_cursor_ms is not None for page in pages),
            pages=tuple(pages), next_cursor_ms=cursor,
            first_validated_open_time_ms=accepted[0].open_time_ms if accepted else None,
            last_validated_open_time_ms=accepted[-1].open_time_ms if accepted else None,
            candles=() if result.issues else tuple(accepted),
        )
