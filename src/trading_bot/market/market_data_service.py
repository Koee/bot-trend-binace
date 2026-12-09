"""Acquire one BTCUSDT snapshot and expose only quality-approved analysis data."""

from collections.abc import Callable
from dataclasses import dataclass, replace
from enum import StrEnum
from time import monotonic_ns, time_ns

from ..providers.binance_klines import INTERVAL_MS, Candle
from ..providers import binance_public as api
from .candle_quality import (
    CandleQualityPolicy,
    CandleQualityReason,
    CandleQualityResult,
    CandleSnapshotMetadata,
    ServerTimeReference,
    _timing,
    evaluate_candle_quality,
)


class MarketDataStatus(StrEnum):
    INVALID_REQUEST = "INVALID_REQUEST"
    API_FAILURE = "API_FAILURE"
    INVALID_TIME_REFERENCE = "INVALID_TIME_REFERENCE"
    QUALITY_FAILURE = "QUALITY_FAILURE"
    DATA_READY = "DATA_READY"


@dataclass(frozen=True, slots=True)
class MarketDataAPIError:
    reason: api.ErrorReason
    environment: api.PublicEnvironment
    endpoint: str
    status: int | None
    binance_code: int | None
    retry_after: str | None
    weight_headers: tuple[tuple[str, str], ...]


@dataclass(frozen=True, slots=True)
class MarketDataResult:
    environment: api.PublicEnvironment
    symbol: str
    interval: str
    requested_limit: int
    status: MarketDataStatus
    reason: MarketDataStatus | api.ErrorReason | CandleQualityReason
    attempts: int = 0
    time_reference: ServerTimeReference | None = None
    snapshot_metadata: CandleSnapshotMetadata | None = None
    quality: CandleQualityResult | None = None
    api_error: MarketDataAPIError | None = None

    @property
    def acquisition_succeeded(self) -> bool:
        return self.snapshot_metadata is not None

    @property
    def ready(self) -> bool:
        return self.status is MarketDataStatus.DATA_READY and self.quality is not None and self.quality.data_ready

    @property
    def selected_candles(self) -> tuple[Candle, ...]:
        if self.ready and self.quality is not None:
            return self.quality.selected_candles
        return ()


def _monotonic_ms() -> int:
    return monotonic_ns() // 1_000_000


def _wall_ms() -> int:
    return time_ns() // 1_000_000


def _wall_discontinuity(before: int, after: int, rtt_ms: int) -> bool:
    if type(before) is not int or type(after) is not int:
        return True
    elapsed = after - before
    return elapsed < 0 or abs(elapsed - rtt_ms) > 100


def _api_failure(
    result: MarketDataResult, error: api.PublicAPIError, endpoint: str
) -> MarketDataResult:
    return replace(
        result,
        status=MarketDataStatus.API_FAILURE,
        reason=error.reason,
        api_error=MarketDataAPIError(
            reason=error.reason,
            environment=error.environment if error.environment is not None else result.environment,
            endpoint=error.endpoint if error.endpoint is not None else endpoint,
            status=error.status,
            binance_code=error.binance_code,
            retry_after=error.retry_after,
            weight_headers=tuple(sorted(error.weight_headers.items())),
        ),
    )


class MarketDataService:
    """Fetch server time and BTCUSDT candles from a single bound public client."""

    def __init__(
        self,
        client: api.BinancePublicClient,
        policy: CandleQualityPolicy = CandleQualityPolicy(),
        *,
        monotonic_ms: Callable[[], int] = _monotonic_ms,
        wall_ms: Callable[[], int] = _wall_ms,
    ) -> None:
        self._client = client
        self._environment = client.environment
        self._policy = policy
        self._monotonic_ms = monotonic_ms
        self._wall_ms = wall_ms

    def fetch_validated_candles(
        self, symbol: str = "BTCUSDT", interval: str = "4h", limit: int = 200
    ) -> MarketDataResult:
        result = MarketDataResult(
            self._environment, symbol, interval, limit,
            MarketDataStatus.INVALID_REQUEST, MarketDataStatus.INVALID_REQUEST,
        )
        if self._environment not in tuple(api.PublicEnvironment) or self._client.environment != self._environment:
            return replace(result, reason=api.ErrorReason.INVALID_ENVIRONMENT)
        if type(symbol) is not str or symbol != "BTCUSDT":
            return replace(result, reason=api.ErrorReason.INVALID_SYMBOL)
        if type(interval) is not str or interval not in INTERVAL_MS:
            return replace(result, reason=api.ErrorReason.INVALID_INTERVAL)
        if type(limit) is not int or not 1 <= limit <= 1000:
            return replace(result, reason=api.ErrorReason.INVALID_PARAMETER)
        if not isinstance(self._policy, CandleQualityPolicy):
            return replace(result, reason=api.ErrorReason.INVALID_PARAMETER)

        wall_start = self._wall_ms()
        time_start = self._monotonic_ms()
        if type(time_start) is not int or time_start < 0:
            return replace(result, status=MarketDataStatus.INVALID_TIME_REFERENCE,
                           reason=CandleQualityReason.CLOCK_UNCERTAIN)
        result = replace(result, attempts=1)
        try:
            server_time = self._client.get_server_time()
        except api.PublicAPIError as error:
            return _api_failure(result, error, "/api/v3/time")

        time_end = self._monotonic_ms()
        wall_end = self._wall_ms()
        if type(time_end) is not int:
            return replace(result, status=MarketDataStatus.INVALID_TIME_REFERENCE,
                           reason=CandleQualityReason.CLOCK_UNCERTAIN)
        rtt = time_end - time_start
        reference = ServerTimeReference(
            self._environment, server_time, time_start, time_end, rtt,
            _wall_discontinuity(wall_start, wall_end, rtt),
        )
        result = replace(result, time_reference=reference)

        snapshot_wall_start = self._wall_ms()
        snapshot_start = self._monotonic_ms()
        timing_issues: set[CandleQualityReason] = set()
        # Check the time sample with the engine's rules before a snapshot exists.
        _timing(reference, None, self._environment, snapshot_start, self._policy, timing_issues)
        timing_issues.discard(CandleQualityReason.SNAPSHOT_TIMING_UNCERTAIN)
        if self._client.environment != self._environment:
            timing_issues.add(CandleQualityReason.SOURCE_MISMATCH)
        if timing_issues:
            reason = next(reason for reason in CandleQualityReason if reason in timing_issues)
            return replace(result, status=MarketDataStatus.INVALID_TIME_REFERENCE, reason=reason)

        result = replace(result, attempts=2)
        try:
            candles = self._client.get_klines(symbol=symbol, interval=interval, limit=limit)
        except api.PublicAPIError as error:
            return _api_failure(result, error, "/api/v3/klines")

        snapshot_end = self._monotonic_ms()
        snapshot_wall_end = self._wall_ms()
        snapshot = CandleSnapshotMetadata(
            self._environment, symbol, interval, snapshot_start, snapshot_end, reference,
        )
        result = replace(result, snapshot_metadata=snapshot)
        evaluation_ms = self._monotonic_ms()
        if self._client.environment != self._environment:
            return replace(result, status=MarketDataStatus.QUALITY_FAILURE,
                           reason=CandleQualityReason.SOURCE_MISMATCH)
        if type(snapshot_end) is int and _wall_discontinuity(
            snapshot_wall_start, snapshot_wall_end, snapshot_end - snapshot_start
        ):
            return replace(result, status=MarketDataStatus.QUALITY_FAILURE,
                           reason=CandleQualityReason.SNAPSHOT_TIMING_UNCERTAIN)
        quality = evaluate_candle_quality(
            candles, self._environment, symbol, interval, reference, snapshot,
            self._policy, evaluation_ms,
        )
        return replace(
            result, quality=quality, reason=quality.reason,
            status=MarketDataStatus.DATA_READY if quality.data_ready else MarketDataStatus.QUALITY_FAILURE,
        )
