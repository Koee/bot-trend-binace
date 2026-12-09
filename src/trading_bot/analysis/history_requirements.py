"""Offline research history requirements and evidence-backed page estimates."""

from dataclasses import dataclass
from decimal import Decimal, localcontext
from enum import StrEnum

from ..market.candle_quality import CandleQualityPolicy
from ..market.historical_pagination import HISTORICAL_RUNTIME_CONTRACTS, HistoricalCutoff, HistoricalWindow
from ..providers import binance_public as api
from ..providers.binance_klines import INTERVAL_MS, _MAX_CANDLE_MS, _MIN_CANDLE_MS
from .indicators import IndicatorInput, IndicatorReason, _EMA_CONTEXT, _input_issues, _integer
from .market_structure import SwingPolicy
from .price_zones import ZonePolicy, _valid_policy as _valid_zone_policy


class HistoryReason(StrEnum):
    INVALID_INPUT = "INVALID_INPUT"
    INSUFFICIENT_INITIALIZATION_HISTORY = "INSUFFICIENT_INITIALIZATION_HISTORY"
    BELOW_RESEARCH_CANDIDATE = "BELOW_RESEARCH_CANDIDATE"
    RESEARCH_COUNT_MET = "RESEARCH_COUNT_MET"


@dataclass(frozen=True, slots=True)
class IndicatorHistoryRequirement:
    name: str
    period: int | None
    minimum_candles: int
    candidate_candles: int
    recursive: bool = False

    def __post_init__(self):
        if (
            type(self.name) is not str or not self.name.strip()
            or (self.period is not None and not _integer(self.period, 1))
            or not _integer(self.minimum_candles, 1)
            or not _integer(self.candidate_candles, self.minimum_candles)
            or type(self.recursive) is not bool
        ):
            raise ValueError("INVALID_HISTORY_REQUIREMENT")

    @property
    def candidate_recursive_updates(self) -> int | None:
        return self.candidate_candles - self.minimum_candles if self.recursive else None


@dataclass(frozen=True, slots=True)
class ResearchWarmupPolicy:
    swing: SwingPolicy = SwingPolicy()
    zones: ZonePolicy = ZonePolicy()

    def __post_init__(self):
        if (
            type(self.swing) is not SwingPolicy
            or not _integer(self.swing.left_bars, 1) or not _integer(self.swing.right_bars, 1)
            or not _valid_zone_policy(self.zones)
        ):
            raise ValueError("INVALID_RESEARCH_POLICY")

    @property
    def requirements(self) -> tuple[IndicatorHistoryRequirement, ...]:
        req = IndicatorHistoryRequirement
        swing_minimum = self.swing.left_bars + self.swing.right_bars + 1
        zone_minimum = max(self.zones.lookback_bars, self.zones.atr_period, swing_minimum)
        zone_candidate = max(zone_minimum, self.zones.lookback_bars + self.swing.left_bars, 150)
        return (
            req("EMA", 20, 20, 80, True), req("EMA", 50, 50, 200, True), req("EMA", 200, 200, 800, True),
            req("TR", 1, 1, 1), req("ATR", 14, 14, 150, True), req("RSI", 14, 15, 150, True),
            req("DM", 14, 2, 2), req("DMI/DX", 14, 15, 150, True), req("ADX", 14, 28, 150, True),
            req("RVOL", 20, 21, 21), req("SWING", None, swing_minimum, swing_minimum),
            req("PRICE_ZONES", self.zones.atr_period, zone_minimum, zone_candidate),
        )


@dataclass(frozen=True, slots=True)
class HistoryAssessment:
    requirement: IndicatorHistoryRequirement
    eligible_count: int | None
    reason: HistoryReason

    @property
    def initialization_count_met(self) -> bool:
        return self.reason in (HistoryReason.BELOW_RESEARCH_CANDIDATE, HistoryReason.RESEARCH_COUNT_MET)

    @property
    def candidate_count_met(self) -> bool:
        return self.reason is HistoryReason.RESEARCH_COUNT_MET


@dataclass(frozen=True, slots=True)
class WarmupEvaluation:
    source: IndicatorInput | None
    assessments: tuple[HistoryAssessment, ...]
    issues: tuple[IndicatorReason, ...]
    evidence: str = "RESEARCH_COUNT_ONLY"

    @property
    def strategy_ready(self) -> bool:
        return False

    @property
    def execution_ready(self) -> bool:
        return False


def evaluate_history(data: IndicatorInput, policy: ResearchWarmupPolicy = ResearchWarmupPolicy()) -> WarmupEvaluation:
    """Evaluate counts without asserting numerical initialization or approved warm-up."""
    if type(policy) is not ResearchWarmupPolicy:
        raise ValueError("INVALID_RESEARCH_POLICY")
    issues = _input_issues(data, require_ohlc=True)
    count = len(data.candles) if not issues else None
    assessments = []
    for requirement in policy.requirements:
        if count is None:
            reason = HistoryReason.INVALID_INPUT
        elif count < requirement.minimum_candles:
            reason = HistoryReason.INSUFFICIENT_INITIALIZATION_HISTORY
        elif count < requirement.candidate_candles:
            reason = HistoryReason.BELOW_RESEARCH_CANDIDATE
        else:
            reason = HistoryReason.RESEARCH_COUNT_MET
        assessments.append(HistoryAssessment(requirement, count, reason))
    return WarmupEvaluation(data if not issues else None, tuple(assessments),
                            tuple(reason for reason in IndicatorReason if reason in issues))


def ema_seed_influence(period: int, total_candles: int) -> Decimal:
    """Model the weight remaining on the SMA seed after the recursive updates."""
    if not _integer(period, 1) or not _integer(total_candles, period):
        raise ValueError("INVALID_EMA_HISTORY")
    with localcontext(_EMA_CONTEXT):
        if total_candles == period:
            return Decimal(1)
        return (Decimal(period - 1) / (period + 1)) ** (total_candles - period)


@dataclass(frozen=True, slots=True)
class HistoricalResearchPlan:
    cutoff: HistoricalCutoff
    interval: str
    window: HistoricalWindow
    origin: str
    contract_id: str
    symbol: str
    expected_candles: int
    page_size: int
    page_count: int
    close_grace_ms: int


def plan_history(cutoff: HistoricalCutoff, interval: str, *, eligible_candles: int = 800,
                 quality_policy: CandleQualityPolicy = CandleQualityPolicy()) -> HistoricalResearchPlan:
    """Estimate kline pages from supplied same-source cutoff evidence without granting authority."""
    if (
        type(cutoff) is not HistoricalCutoff or type(cutoff.environment) is not api.PublicEnvironment
        or not _integer(cutoff.server_time_ms, _MIN_CANDLE_MS) or cutoff.server_time_ms >= _MAX_CANDLE_MS
        or type(cutoff.provenance) is not str or not cutoff.provenance.strip()
        or type(interval) is not str or interval not in INTERVAL_MS
        or not _integer(eligible_candles, 1) or type(quality_policy) is not CandleQualityPolicy
    ):
        raise ValueError("INVALID_HISTORICAL_PLAN")
    contract = HISTORICAL_RUNTIME_CONTRACTS[cutoff.environment, interval]
    slot = INTERVAL_MS[interval]
    grace = quality_policy.close_grace_ms
    end = (cutoff.server_time_ms - grace) // slot * slot
    start = end - eligible_candles * slot
    if start < _MIN_CANDLE_MS:
        raise ValueError("HISTORICAL_WINDOW_OUT_OF_RANGE")
    cap = contract.max_page_size
    return HistoricalResearchPlan(cutoff, interval, HistoricalWindow(start, end), contract.origin,
                                  contract.identifier, contract.symbol, eligible_candles, cap,
                                  (eligible_candles + cap - 1) // cap, grace)
