"""Research-only market and ledger decisions. This module never submits an order."""

from collections.abc import Mapping
from dataclasses import dataclass, replace
from decimal import Decimal, localcontext
from enum import StrEnum
from hashlib import sha256

from ..analysis.indicators import _EMA_CONTEXT, _integer
from ..analysis.market_regime import (
    Regime, RegimeEvaluation, StrategyPolicy, _classify_validated, _finite,
    analysis_is_fresh, confirmed_structure, ema_value, latest_indicator, validated_frames,
)
from ..analysis.multi_timeframe_analysis import MultiTimeframeAnalysisSnapshot
from ..analysis.market_structure import SwingType
from ..analysis.price_zones import PriceZone, ZoneReason, ZoneType
from ..market.demo_orders import (
    CampaignCommitment, CampaignPolicy, CampaignState, OrderPurpose, TradeSide, campaign_ledger,
    latest_confirmed_buy,
)
from ..providers.binance_auth import DEMO_PRIVATE_ORIGIN
from ..providers.binance_demo_execution import OFFLINE_RESEARCH_CAMPAIGN_POLICY
from ..providers import binance_public as api

D = Decimal


class Decision(StrEnum):
    WAIT = "WAIT"
    BLOCKED = "BLOCKED"
    INITIAL_BUY = "INITIAL_BUY"
    DCA_BUY = "DCA_BUY"
    CAMPAIGN_INVALIDATED = "CAMPAIGN_INVALIDATED"


@dataclass(frozen=True, slots=True)
class BuyDecision:
    decision: Decision
    reason: str
    regime: RegimeEvaluation
    policy: StrategyPolicy
    campaign_id: str | None = None
    campaign_state: CampaignState | None = None
    campaign_policy_version: str | None = None
    environment: api.PublicEnvironment | None = None
    purpose: OrderPurpose | None = None
    slot: int | None = None
    allocation_ceiling: Decimal | None = None
    candidate_id: str | None = None
    entry_zone: PriceZone | None = None
    m15_atr: Decimal | None = None
    m5_close: Decimal | None = None
    m5_rsi: Decimal | None = None
    m5_ema20: Decimal | None = None
    m5_rvol: Decimal | None = None
    m5_directional_spread: Decimal | None = None
    last_buy_price: Decimal | None = None
    minimum_spacing: Decimal | None = None
    invalidation_level: Decimal | None = None

    @property
    def cutoff_ms(self) -> int | None:
        return self.regime.cutoff_ms

    @property
    def execution_ready(self) -> bool:
        return False


def _valid_ledger(report, campaign_policy):
    if not isinstance(report, Mapping) or (
        report.get("origin"), report.get("symbol"), report.get("policy")
    ) != (DEMO_PRIVATE_ORIGIN, "BTCUSDT", campaign_policy):
        return False
    campaign, state = report.get("campaign_id"), report.get("state")
    commitments, slots = report.get("commitments"), report.get("occupied_buy_slots")
    if (
        type(campaign) is not str or not campaign.strip() or type(state) is not CampaignState
        or type(commitments) is not tuple or not all(type(item) is CampaignCommitment for item in commitments)
        or not isinstance(slots, Mapping) or not all(type(value) is str for value in slots.values())
    ):
        return False
    expected = campaign_ledger(commitments, campaign_policy, paused=state is CampaignState.PAUSED)
    if any(report.get(key) != expected[key] for key in (
        "state", "quote_spent", "pending_buy_quote", "available_buy_quote", "locked_proceeds", "residual_btc",
        "reserved_sell_btc", "unresolved_orders", "inconsistent", "filled_buy_entries",
    )):
        return False
    occupying = {item.order.client_id: item.purpose for item in commitments
                 if item.order.side is TradeSide.BUY and (item.order.fills or not item.order.reconciled)}
    return (
        len(slots) == len(occupying) == report.get("buy_entry_count")
        and set(slots.values()) == set(occupying)
        and all(type(slot) is int and 1 <= slot <= len(campaign_policy.buy_allocations)
                and occupying[client_id] is (OrderPurpose.INITIAL_BUY if slot == 1 else OrderPurpose.DCA_BUY)
                for slot, client_id in slots.items())
    )


def _entry_zone(frame, events, close, atr, policy):
    result = frame.zones
    if result.source is not frame.source or result.policy is None:
        return None
    if result.reason is not ZoneReason.ZONES_AVAILABLE:
        return None
    zones = []
    for zone in result.supports:
        if (
            zone.kind is not ZoneType.SUPPORT_CANDIDATE
            or (zone.environment, zone.symbol, zone.interval, zone.analysis_cutoff_ms, zone.policy, zone.atr)
            != (frame.source.environment, frame.source.symbol, "15m", frame.source.analysis_cutoff_ms, result.policy, atr)
            or len(zone.members) < result.policy.min_confirmed_swings or len(set(zone.members)) != len(zone.members)
            or any(event.kind is not SwingType.LOW or event not in events for event in zone.members)
            or (zone.minimum_price, zone.maximum_price)
            != (min(event.price for event in zone.members), max(event.price for event in zone.members))
            or not zone.minimum_price <= frame.latest_closed_candle.close <= zone.maximum_price + atr * policy.entry_zone_atr
            or not zone.minimum_price <= close <= zone.maximum_price + atr * policy.entry_zone_atr
        ):
            continue
        zones.append(zone)
    return max(zones, key=lambda zone: (zone.maximum_price, zone.latest_confirmation_availability_ms,
                                       zone.minimum_price), default=None)


def _timing(frame):
    candle = frame.latest_closed_candle
    rsi = latest_indicator(frame, frame.rsi, "RSI", 14)
    ema = ema_value(frame, 20)
    plus = latest_indicator(frame, frame.dmi.plus_di, "+DI", 14)
    minus = latest_indicator(frame, frame.dmi.minus_di, "-DI", 14)
    volume = frame.rvol
    if (
        volume.source is not frame.source or volume.period != 20 or volume.volume_basis != "base_volume"
        or volume.volume_unit != "BTC" or not volume.points or len(volume.points) != len(frame.candles)
    ):
        return None
    point = volume.points[-1]
    if (
        (point.open_time_ms, point.close_time_ms) != (candle.open_time_ms, candle.close_time_ms)
        or not _finite(point.value) or point.value < 0
        or any(value is None for value in (rsi, ema, plus, minus))
    ):
        return None
    return ema, rsi, point.value, plus - minus


def evaluate_buy(
    snapshot: MultiTimeframeAnalysisSnapshot, ledger: Mapping[str, object], *,
    observed_ms: int, now_ms: int, risk_blocked: bool,
    policy: StrategyPolicy = StrategyPolicy(), campaign_policy: CampaignPolicy = OFFLINE_RESEARCH_CAMPAIGN_POLICY,
    analysis_window=None, monotonic_ms=None,
) -> BuyDecision:
    """Return one repeatable candidate or a safe non-action, using a read-only ledger projection."""
    if (
        type(policy) is not StrategyPolicy or type(campaign_policy) is not CampaignPolicy
        or len(campaign_policy.buy_allocations) > 6 or campaign_policy.capital > 100
        or campaign_policy.exposure_limit > 80 or campaign_policy.capital_reserve < 20
    ):
        raise ValueError("INVALID_RESEARCH_POLICY")
    frames = validated_frames(snapshot)
    result = BuyDecision(Decision.WAIT, "INVALID_MARKET_SNAPSHOT", RegimeEvaluation(Regime.UNKNOWN, "INVALID_MARKET_SNAPSHOT"), policy)
    if frames is None:
        return result
    cutoff = snapshot.common_cutoff_ms
    result = replace(result, regime=RegimeEvaluation(Regime.UNKNOWN, "STALE_OR_UNVERIFIED_MARKET", cutoff),
                     environment=snapshot.environment)
    if not analysis_is_fresh(snapshot, policy, observed_ms, now_ms, analysis_window, monotonic_ms):
        return replace(result, reason="STALE_OR_UNVERIFIED_MARKET")

    regime = _classify_validated(frames, cutoff, policy)
    result = replace(result, regime=regime)
    if not _valid_ledger(ledger, campaign_policy):
        return replace(result, decision=Decision.BLOCKED, reason="INVALID_CAMPAIGN_PROJECTION")
    result = replace(result, campaign_id=ledger["campaign_id"], campaign_state=ledger["state"],
                     campaign_policy_version=campaign_policy.version)
    if risk_blocked is not False:
        return replace(result, decision=Decision.BLOCKED, reason="RISK_RESTRICTED")

    with localcontext(_EMA_CONTEXT):
        return _evaluate_validated(result, frames, ledger, campaign_policy)


def _invalidation_level(events, atr, policy):
    support = next((event for event in reversed(events or ()) if event.kind is SwingType.LOW), None)
    return support.price - policy.invalidation_atr * atr if support is not None and atr is not None else None


def _market_invalidated(regime, m15_close, invalidation):
    return regime is Regime.BEARISH or (invalidation is not None and m15_close < invalidation)


def _evaluate_validated(result, frames, ledger, campaign_policy):
    commitments = ledger["commitments"]
    if ledger["inconsistent"] or ledger["unresolved_orders"]:
        return replace(result, decision=Decision.BLOCKED, reason="UNRESOLVED_EXECUTION")
    if any(item.order.side is TradeSide.SELL and item.order.fills for item in commitments):
        return replace(result, decision=Decision.BLOCKED, reason="CONFIRMED_EXIT_FILL")
    if any(item.purpose in (OrderPurpose.RISK_EXIT, OrderPurpose.FINAL_TP_SELL) for item in commitments):
        return replace(result, decision=Decision.BLOCKED, reason="EXIT_INTENT_LOCK")
    if ledger["state"] not in (CampaignState.PLANNED, CampaignState.ACTIVE):
        return replace(result, decision=Decision.BLOCKED, reason="CAMPAIGN_STATE_BLOCKED")

    try:
        last_buy = latest_confirmed_buy(item.order for item in commitments)
    except ValueError:
        return replace(result, decision=Decision.BLOCKED, reason="LATEST_BUY_CHRONOLOGY_UNVERIFIED")
    policy = result.policy
    m15, m5 = frames["15m"], frames["5m"]
    atr = latest_indicator(m15, m15.atr, "ATR", 14)
    events = confirmed_structure(m15)
    invalidation = _invalidation_level(events, atr, policy)
    result = replace(result, m15_atr=atr, m5_close=m5.latest_closed_candle.close,
                     invalidation_level=invalidation, last_buy_price=last_buy.average_price if last_buy else None)
    if last_buy and _market_invalidated(result.regime.regime, m15.latest_closed_candle.close, invalidation):
        return replace(result, decision=Decision.CAMPAIGN_INVALIDATED, reason="BEARISH_OR_SUPPORT_BREAK")
    if result.regime.regime is Regime.UNKNOWN:
        return replace(result, reason="MISSING_DIRECTION_EVIDENCE")
    if result.regime.regime not in (Regime.BULLISH, Regime.SIDEWAYS):
        return replace(result, decision=Decision.BLOCKED, reason="REGIME_BLOCKED")

    slots = ledger["occupied_buy_slots"]
    slot = next((candidate for candidate in range(2 if last_buy else 1, len(campaign_policy.buy_allocations) + 1)
                 if candidate not in slots), None)
    if slot is None or (not last_buy and slot != 1):
        return replace(result, decision=Decision.BLOCKED, reason="BUY_SLOT_LIMIT")
    purpose = OrderPurpose.DCA_BUY if last_buy else OrderPurpose.INITIAL_BUY
    if any(item.purpose is purpose and item.order.reconciled and not item.order.fills for item in commitments):
        return replace(result, decision=Decision.BLOCKED, reason="ZERO_FILL_REVIEW_REQUIRED")
    ceiling = campaign_policy.buy_allocations[slot - 1]
    result = replace(result, slot=slot, allocation_ceiling=ceiling)
    if ledger["available_buy_quote"] < ceiling:
        return replace(result, decision=Decision.BLOCKED, reason="INSUFFICIENT_CAMPAIGN_ALLOCATION")
    if atr is None or not atr or events is None:
        return replace(result, reason="MISSING_M15_EVIDENCE")
    if atr / m15.latest_closed_candle.close > policy.max_atr_ratio:
        return replace(result, reason="M15_VOLATILITY_CAP")

    zone = _entry_zone(m15, events, result.m5_close, atr, policy)
    if zone is None:
        return replace(result, reason="NO_ELIGIBLE_SUPPORT")
    result = replace(result, entry_zone=zone)
    if last_buy:
        multiple = policy.sideways_dca_spacing_atr if result.regime.regime is Regime.SIDEWAYS else policy.dca_spacing_atr
        spacing = multiple * atr
        result = replace(result, minimum_spacing=spacing)
        if result.last_buy_price is None or result.last_buy_price - result.m5_close < spacing:
            return replace(result, reason="DCA_SPACING_NOT_MET")

    timing = _timing(m5)
    if timing is None:
        return replace(result, reason="MISSING_M5_EVIDENCE")
    ema, rsi, rvol, spread = timing
    candle = m5.latest_closed_candle
    result = replace(result, m5_ema20=ema, m5_rsi=rsi, m5_rvol=rvol, m5_directional_spread=spread)
    if (
        candle.close <= candle.open or candle.close < ema or spread < 0 or rvol < policy.timing_rvol_min
        or not policy.timing_rsi_min <= rsi <= policy.timing_rsi_max
    ):
        return replace(result, reason="M5_TIMING_NOT_MET")

    identity = sha256(f"DEMO_PUBLIC:BTCUSDT:{result.campaign_id}:{slot}".encode()).hexdigest()[:32]
    return replace(result, decision=Decision(purpose.value), reason="RESEARCH_CANDIDATE",
                   candidate_id="research_" + identity, purpose=purpose)
