"""Deterministic H4/H1 market classification for offline research."""

from dataclasses import dataclass
from decimal import Decimal, localcontext
from enum import StrEnum

from ..market.candle_quality import CandleQualityPolicy
from ..market.multi_timeframe import REQUIRED_INTERVALS
from ..market.market_data_service import _wall_discontinuity
from ..providers import binance_public as api
from ..providers.binance_klines import INTERVAL_MS
from .indicators import IndicatorResult, _EMA_CONTEXT, _input_issues, _integer
from .market_structure import StructureLabel, SwingType, analyze_market_structure
from .multi_timeframe_analysis import AnalysisStatus, MultiTimeframeAnalysisSnapshot, TimeframeAnalysisResult

D = Decimal


@dataclass(frozen=True, slots=True)
class CandleAnalysisWindow:
    """Monotonic lifetime of one verified Demo candle set."""

    snapshot: MultiTimeframeAnalysisSnapshot
    anchor_ms: int
    wall_ms: int
    lower_ms: int
    upper_ms: int
    publication_ms: int

    @classmethod
    def from_dataset(cls, snapshot, data, wall_ms, monotonic_ms):
        if not snapshot.dataset_valid or not data.ready or tuple(data.alignment) != REQUIRED_INTERVALS:
            return None
        end = data.coordination_end_monotonic_ms
        elapsed = monotonic_ms - end
        if elapsed < 0 or elapsed > snapshot.quality_policy.max_server_time_age_ms:
            return None
        lower = max(frame.server_time_lower_ms for frame in data.alignment.values()) + elapsed
        upper = min(frame.server_time_upper_ms for frame in data.alignment.values()) + elapsed
        grace = snapshot.quality_policy.close_grace_ms
        publications = []
        for interval, frame in data.alignment.items():
            duration = INTERVAL_MS[interval]
            expected = ((lower - grace) // duration - 1) * duration
            if frame.latest_selected_open_time_ms != expected:
                return None
            publications.append(expected + 2 * duration + grace)
        return cls(snapshot, monotonic_ms, wall_ms, lower, upper, min(publications))

    @property
    def refresh_ms(self):
        return self.anchor_ms + self.publication_ms - self.lower_ms

    @property
    def expires_ms(self):
        return self.anchor_ms + self.publication_ms - self.upper_ms

    def consistent_with(self, previous):
        elapsed = self.anchor_ms - previous.anchor_ms
        return (
            elapsed >= 0 and not _wall_discontinuity(previous.wall_ms, self.wall_ms, elapsed)
            and self.lower_ms <= previous.upper_ms + elapsed + 100
            and self.upper_ms >= previous.lower_ms + elapsed - 100
        )

    def valid_at(self, snapshot, wall_ms, monotonic_ms):
        return (
            snapshot is self.snapshot and type(monotonic_ms) is int
            and self.anchor_ms <= monotonic_ms < self.expires_ms
            and not _wall_discontinuity(self.wall_ms, wall_ms, monotonic_ms - self.anchor_ms)
        )


def analysis_is_fresh(snapshot, policy, observed_ms, now_ms, analysis_window=None, monotonic_ms=None):
    if (
        type(snapshot) is not MultiTimeframeAnalysisSnapshot or not snapshot.dataset_valid
        or not _integer(snapshot.common_cutoff_ms, 1) or not _integer(observed_ms, 1)
        or not _integer(now_ms, 1) or observed_ms > now_ms
    ):
        return False
    if analysis_window is not None:
        return type(analysis_window) is CandleAnalysisWindow and analysis_window.valid_at(snapshot, now_ms, monotonic_ms)
    return snapshot.common_cutoff_ms <= observed_ms and now_ms - snapshot.common_cutoff_ms < min(
        policy.max_data_age_ms, snapshot.quality_policy.max_snapshot_age_ms,
    )


class Regime(StrEnum):
    BULLISH = "BULLISH"
    BEARISH = "BEARISH"
    SIDEWAYS = "SIDEWAYS"
    TRANSITION = "TRANSITION"
    UNKNOWN = "UNKNOWN"


@dataclass(frozen=True, slots=True)
class StrategyPolicy:
    version: str = "conservative-research-v1"
    trend_ema_gap_ratio: Decimal = D("0.0005")
    trend_adx: Decimal = D(20)
    trend_di_gap: Decimal = D(3)
    trend_rsi_offset: Decimal = D(2)
    sideways_ema_gap_ratio: Decimal = D("0.0015")
    sideways_adx_max: Decimal = D(18)
    sideways_di_gap_max: Decimal = D(8)
    sideways_rsi_offset: Decimal = D(10)
    max_atr_ratio: Decimal = D("0.03")
    entry_zone_atr: Decimal = D("0.75")
    dca_spacing_atr: Decimal = D(1)
    sideways_dca_spacing_atr: Decimal = D("1.5")
    timing_rsi_min: Decimal = D(45)
    timing_rsi_max: Decimal = D(70)
    timing_rvol_min: Decimal = D("0.8")
    invalidation_atr: Decimal = D("0.5")
    max_data_age_ms: int = 30_000

    def __post_init__(self):
        fields = (
            self.trend_ema_gap_ratio, self.trend_adx, self.trend_di_gap, self.trend_rsi_offset,
            self.sideways_ema_gap_ratio, self.sideways_adx_max, self.sideways_di_gap_max,
            self.sideways_rsi_offset, self.max_atr_ratio, self.entry_zone_atr, self.dca_spacing_atr,
            self.sideways_dca_spacing_atr, self.timing_rsi_min, self.timing_rsi_max,
            self.timing_rvol_min, self.invalidation_atr,
        )
        if (
            type(self.version) is not str or not self.version.strip()
            or not _integer(self.max_data_age_ms, 1) or self.max_data_age_ms > 30_000
            or not all(_finite(value) and value >= 0 for value in fields)
            or not 0 < self.trend_ema_gap_ratio <= 1 or not 0 < self.max_atr_ratio <= 1
            or not 0 <= self.sideways_adx_max < self.trend_adx <= 100
            or not 0 < self.trend_di_gap <= 100 or self.sideways_di_gap_max > 100
            or self.trend_rsi_offset > 50 or self.sideways_rsi_offset > 50
            or not 0 < self.dca_spacing_atr <= self.sideways_dca_spacing_atr
            or not self.timing_rsi_min <= self.timing_rsi_max <= 100
        ):
            raise ValueError("INVALID_STRATEGY_POLICY")


def _finite(value):
    return type(value) is Decimal and value.is_finite()


@dataclass(frozen=True, slots=True)
class RegimeFrameEvidence:
    interval: str
    classification: Regime
    close: Decimal
    ema20: Decimal
    ema50: Decimal
    atr: Decimal
    adx: Decimal
    plus_di: Decimal
    minus_di: Decimal
    rsi: Decimal
    high_label: StructureLabel | None
    low_label: StructureLabel | None
    conditions: dict[str, dict[str, str]] | None = None


@dataclass(frozen=True, slots=True)
class RegimeEvaluation:
    regime: Regime
    reason: str
    cutoff_ms: int | None = None
    evidence: tuple[RegimeFrameEvidence, ...] = ()


def validated_frames(snapshot):
    """Check source consistency before using immutable integrated analysis."""
    if (
        type(snapshot) is not MultiTimeframeAnalysisSnapshot or not snapshot.dataset_valid
        or snapshot.status not in (AnalysisStatus.RESEARCH_AVAILABLE, AnalysisStatus.PARTIAL_RESEARCH)
        or snapshot.environment is not api.PublicEnvironment.DEMO_PUBLIC or snapshot.symbol != "BTCUSDT"
        or not _integer(snapshot.common_cutoff_ms, 1) or type(snapshot.quality_policy) is not CandleQualityPolicy
        or snapshot.required_intervals != REQUIRED_INTERVALS or type(snapshot.timeframes) is not tuple
        or len(snapshot.timeframes) != len(REQUIRED_INTERVALS)
    ):
        return None
    frames = {}
    for interval, frame in zip(REQUIRED_INTERVALS, snapshot.timeframes, strict=True):
        if type(frame) is not TimeframeAnalysisResult or _input_issues(frame.source, require_ohlc=True):
            return None
        data = frame.source
        if (
            data.environment is not snapshot.environment or data.symbol != snapshot.symbol or data.interval != interval
            or data.analysis_cutoff_ms != snapshot.common_cutoff_ms or data.quality_policy != snapshot.quality_policy
        ):
            return None
        frames[interval] = frame
    return frames


def latest_indicator(frame, result, name, period):
    """Numerical availability is separate from approved warm-up."""
    source = frame.source
    if (
        type(result) is not IndicatorResult or (result.name, result.period) != (name, period)
        or (result.environment, result.symbol, result.interval, result.analysis_cutoff_ms,
            result.close_grace_ms, result.input_count)
        != (source.environment, source.symbol, source.interval, source.analysis_cutoff_ms,
            source.close_grace_ms, len(source.candles))
        or not result.points or len(result.points) != len(source.candles)
    ):
        return None
    point = result.points[-1]
    candle = frame.latest_closed_candle
    if (
        (point.open_time_ms, point.close_time_ms) != (candle.open_time_ms, candle.close_time_ms)
        or not _finite(point.value) or point.value < 0
        or ((name in ("EMA",) and not point.value))
        or (name in ("RSI", "ADX", "+DI", "-DI") and point.value > 100)
    ):
        return None
    return point.value


def ema_value(frame, period):
    return latest_indicator(frame, next((item for item in frame.ema if item.period == period), None), "EMA", period)


def confirmed_structure(frame):
    source, result = frame.source, frame.structure
    if result.policy is None or not result.sufficient_candles:
        return None
    expected = analyze_market_structure(source, policy=result.policy)
    if result.quality is not source.quality or result != expected:
        return None
    return result.events_available_at(source.analysis_cutoff_ms)


def _frame_regime(frame, policy, *, diagnostics=False):
    adx = latest_indicator(frame, frame.adx, "ADX", 14)
    plus = latest_indicator(frame, frame.dmi.plus_di, "+DI", 14)
    minus = latest_indicator(frame, frame.dmi.minus_di, "-DI", 14)
    rsi = latest_indicator(frame, frame.rsi, "RSI", 14)
    atr = latest_indicator(frame, frame.atr, "ATR", 14)
    ema20, ema50 = ema_value(frame, 20), ema_value(frame, 50)
    events = confirmed_structure(frame)
    if any(value is None for value in (adx, plus, minus, rsi, atr, ema20, ema50, events)):
        return None
    labels = {event.kind: event.label for event in events}
    high, low = labels.get(SwingType.HIGH), labels.get(SwingType.LOW)
    close = frame.latest_closed_candle.close
    with localcontext(_EMA_CONTEXT):
        gap = (ema20 - ema50) / close
        direction = plus - minus
        up = (high, low) == (StructureLabel.HH, StructureLabel.HL)
        down = (high, low) == (StructureLabel.LH, StructureLabel.LL)
        checks = {
            Regime.BULLISH: (up, gap >= policy.trend_ema_gap_ratio, adx >= policy.trend_adx,
                             direction >= policy.trend_di_gap, rsi >= 50 + policy.trend_rsi_offset),
            Regime.BEARISH: (down, gap <= -policy.trend_ema_gap_ratio, adx >= policy.trend_adx,
                             direction <= -policy.trend_di_gap, rsi <= 50 - policy.trend_rsi_offset),
            Regime.SIDEWAYS: (not (up or down), abs(gap) <= policy.sideways_ema_gap_ratio,
                              adx <= policy.sideways_adx_max, abs(direction) <= policy.sideways_di_gap_max,
                              abs(rsi - 50) <= policy.sideways_rsi_offset),
        }
        volatility_ok = atr / close <= policy.max_atr_ratio
        regime = Regime.TRANSITION
        if volatility_ok:
            regime = next((candidate for candidate, values in checks.items() if all(values)), regime)
        conditions = None
        if diagnostics:
            names = ("structure", "ema", "adx", "directional_indicator", "rsi")
            conditions = {
                candidate.value: {
                    **dict.fromkeys(names, "NOT_EVALUATED"),
                    **({name: "PASS" if value else "FAIL" for name, value in zip(names, values, strict=True)}
                       if volatility_ok else {}),
                    "volatility": "PASS" if volatility_ok else "FAIL",
                }
                for candidate, values in checks.items()
            }
    return RegimeFrameEvidence(frame.source.interval, regime, close, ema20, ema50, atr, adx, plus, minus, rsi, high, low,
                               conditions)


def _classify_validated(frames, cutoff_ms, policy, *, diagnostics=False):
    evidence = tuple(item for key in ("4h", "1h")
                     if (item := _frame_regime(frames[key], policy, diagnostics=diagnostics)) is not None)
    if len(evidence) != 2:
        return RegimeEvaluation(Regime.UNKNOWN, "MISSING_DIRECTION_EVIDENCE", cutoff_ms, evidence)
    h4, h1 = evidence
    if h4.classification is h1.classification:
        return RegimeEvaluation(h4.classification, "ALIGNED_TIMEFRAMES", cutoff_ms, evidence)
    return RegimeEvaluation(Regime.TRANSITION, "CONFLICTING_TIMEFRAMES", cutoff_ms, evidence)


def classify_market_regime(snapshot, *, policy=StrategyPolicy(), diagnostics=False):
    """Classify the as-of snapshot; the strategy applies the separate freshness gate."""
    if type(policy) is not StrategyPolicy:
        raise ValueError("INVALID_STRATEGY_POLICY")
    frames = validated_frames(snapshot)
    if frames is None:
        return RegimeEvaluation(Regime.UNKNOWN, "INVALID_MARKET_SNAPSHOT")
    return _classify_validated(frames, snapshot.common_cutoff_ms, policy, diagnostics=diagnostics)
