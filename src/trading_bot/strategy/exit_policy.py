"""Pure Spot Demo exit planning from a reconciled campaign and closed candles."""

from collections.abc import Mapping
from dataclasses import dataclass, replace
from decimal import Decimal, ROUND_DOWN, localcontext
from enum import StrEnum
from hashlib import sha256

from ..analysis.indicators import _integer
from ..analysis.market_regime import (
    RegimeEvaluation, StrategyPolicy, _classify_validated, _finite, confirmed_structure,
    analysis_is_fresh, latest_indicator, validated_frames,
)
from ..analysis.multi_timeframe_analysis import MultiTimeframeAnalysisSnapshot
from ..analysis.price_zones import ZoneReason, analyze_price_zones
from ..market.demo_orders import (
    CampaignPolicy, CampaignState, OrderPurpose, TradeSide, _notional, _quantity_limits, campaign_ledger, decimal,
)
from ..providers import binance_public as api
from ..providers.binance_symbols import SymbolInfo
from .adaptive_dca import _invalidation_level, _market_invalidated, _valid_ledger

D = Decimal
_PROFILES = {1: (100,), 2: (50, 50), 3: (30, 30, 40), 4: (25,) * 4, 5: (20,) * 5}


@dataclass(frozen=True, slots=True)
class ExitPolicy:
    version: str = "conservative-exit-research-v1"
    min_net_profit_ratio: Decimal = D(".005")
    target_atr_spacing: Decimal = D(1)
    levels: int = 3
    campaign_loss_quote: Decimal = D(2)
    max_campaign_age_ms: int = 48 * 60 * 60 * 1000
    volatility_atr_ratio: Decimal | None = None
    market_policy: StrategyPolicy = StrategyPolicy()

    def __post_init__(self):
        if (
            type(self.version) is not str or not self.version.strip()
            or type(self.levels) is not int or not 2 <= self.levels <= 5
            or not _integer(self.max_campaign_age_ms, 1) or type(self.market_policy) is not StrategyPolicy
            or any(not _finite(x) or x <= 0 for x in (
                self.min_net_profit_ratio, self.target_atr_spacing, self.campaign_loss_quote,
            ))
            or (self.volatility_atr_ratio is not None and (
                not _finite(self.volatility_atr_ratio) or not 0 < self.volatility_atr_ratio <= 1
            ))
        ):
            raise ValueError("INVALID_EXIT_POLICY")


@dataclass(frozen=True, slots=True)
class SellFeeEstimate:
    quote_rate: Decimal
    btc_rate: Decimal

    def __post_init__(self):
        for rate in (self.quote_rate, self.btc_rate):
            if type(rate) is not Decimal or decimal(rate) >= 1:
                raise ValueError("INVALID_FEE_ESTIMATE")


@dataclass(frozen=True, slots=True)
class SessionState:
    campaign_started_ms: int
    expires_ms: int
    emergency: bool = False
    exit_requested: bool = False


class ExitAction(StrEnum):
    WAIT = "WAIT"
    BLOCKED = "BLOCKED"
    RECONCILIATION_REQUIRED = "RECONCILIATION_REQUIRED"
    SESSION_EXIT_REQUIRED = "SESSION_EXIT_REQUIRED"
    PARTIAL_TP_SELL = "PARTIAL_TP_SELL"
    FINAL_TP_SELL = "FINAL_TP_SELL"
    RISK_EXIT = "RISK_EXIT"


@dataclass(frozen=True, slots=True)
class TpLevel:
    number: int
    target: Decimal
    quantity: Decimal
    intent_id: str
    purpose: OrderPurpose
    resistance_interval: str | None


@dataclass(frozen=True, slots=True)
class ExitPlan:
    plan_id: str
    campaign_id: str
    policy: ExitPolicy
    fees: SellFeeEstimate
    buy_trade_ids: tuple[int, ...]
    cutoff_ms: int
    original_btc: Decimal
    cost_per_btc: Decimal
    levels: tuple[TpLevel, ...]
    residual_btc: Decimal


@dataclass(frozen=True, slots=True)
class ExitDecision:
    action: ExitAction
    reason: str
    policy_version: str
    campaign_id: str | None = None
    cutoff_ms: int | None = None
    plan: ExitPlan | None = None
    level: TpLevel | None = None
    completed_levels: tuple[int, ...] = ()
    available_btc: Decimal | None = None
    owned_btc: Decimal | None = None
    reserved_btc: Decimal | None = None
    remaining_cost_basis: Decimal | None = None
    acquisition_cost: Decimal | None = None
    realized_pnl: Decimal | None = None
    actual_fees: tuple[tuple[str, Decimal], ...] = ()
    fee_estimate: SellFeeEstimate | None = None
    unvalued_fees: bool = False
    locked_proceeds: Decimal | None = None
    break_even: Decimal | None = None
    estimated_campaign_pnl: Decimal | None = None
    expected_net_proceeds: Decimal | None = None
    estimated_trade_pnl: Decimal | None = None
    residual_btc: Decimal | None = None
    price: Decimal | None = None
    atr: Decimal | None = None
    regime: RegimeEvaluation | None = None
    invalidation_level: Decimal | None = None
    risk_triggers: tuple[str, ...] = ()
    session_exit_required: bool = False
    purpose: OrderPurpose | None = None
    intent_id: str | None = None
    quantity: Decimal | None = None

    @property
    def execution_ready(self) -> bool:
        return False

    @property
    def blocks_new_buys(self) -> bool:
        return (
            self.action is not ExitAction.WAIT or self.session_exit_required or bool(self.risk_triggers)
            or bool(self.completed_levels) or self.locked_proceeds not in (None, D(0))
        )


def _key(*parts):
    return sha256(repr(parts).encode("utf-8")).hexdigest()[:28]


def _symbol_valid(info):
    return (
        type(info) is SymbolInfo and info.environment is api.PublicEnvironment.DEMO_PUBLIC
        and (info.symbol, info.base_asset, info.quote_asset) == ("BTCUSDT", "BTC", "USDT")
        and info.symbol_eligible and "MARKET" in info.order_types and info.baseline_filters_present
        and not info.unsupported_filters and type(info.base_asset_precision) is int
        and 0 <= info.base_asset_precision <= 18
    )


def _quantity(info, inventory, price, fees):
    minimum, maximum, step = _quantity_limits(info)
    quantity = min(inventory / (1 + fees.btc_rate), maximum) // step * step
    if not quantity or quantity < minimum:
        raise ValueError("INSUFFICIENT_CAMPAIGN_INVENTORY")
    _notional(info, quantity * price, quantity * price)
    return quantity


def _resistances(frames):
    levels = set()
    for interval in ("15m", "1h"):
        frame = frames[interval]
        zones = frame.zones
        if (
            zones.reason is ZoneReason.ZONES_AVAILABLE and zones.source is frame.source
            and confirmed_structure(frame) is not None
                and zones == analyze_price_zones(frame.source, structure_result=frame.structure,
                                                 atr_result=frame.atr, policy=zones.policy)
        ):
            levels.update((zone.minimum_price, interval) for zone in zones.resistances)
    return sorted(levels)


def _make_plan(result, policy, fees, info, buy_ids, frames, cost, level_limit):
    levels = _resistances(frames)
    spacing = policy.target_atr_spacing * result.atr
    profit_floor = result.break_even * (1 + policy.min_net_profit_ratio)
    for count in range(min(policy.levels, level_limit), 0, -1):
        selected = []
        target = profit_floor
        remaining = result.available_btc
        for index, percent in enumerate(_PROFILES[count], start=1):
            target, interval = next(((p, tf) for p, tf in levels if p >= target + spacing),
                                    (target + spacing, None))
            allocation = remaining if index == count else result.available_btc * percent / 100
            try:
                quantity = _quantity(info, allocation, target, fees)
            except ValueError:
                break
            remaining -= quantity * (1 + fees.btc_rate)
            selected.append((target, quantity, interval))
        if len(selected) == count:
            plan_id = "plan_" + _key(result.campaign_id, policy, fees, buy_ids, result.cutoff_ms, selected)
            orders = tuple(TpLevel(i, price, qty, "tp_" + _key(plan_id, i),
                                  OrderPurpose.FINAL_TP_SELL if i == count else OrderPurpose.PARTIAL_TP_SELL, tf)
                           for i, (price, qty, tf) in enumerate(selected, start=1))
            return ExitPlan(plan_id, result.campaign_id, policy, fees, buy_ids, result.cutoff_ms,
                            result.available_btc, cost, orders, remaining)
    return None


def _plan_matches(plan, result, policy, fees, buy_ids, cost, original_btc):
    if (
        type(plan) is not ExitPlan or plan.campaign_id != result.campaign_id or plan.policy != policy
        or plan.buy_trade_ids != buy_ids or plan.fees != fees or plan.cost_per_btc != cost
        or not _integer(plan.cutoff_ms, 1) or plan.cutoff_ms > result.cutoff_ms
        or plan.original_btc != original_btc or not _finite(plan.residual_btc) or plan.residual_btc < 0
        or not 1 <= len(plan.levels) <= policy.levels
    ):
        return False
    levels = []
    last_target = result.break_even * (1 + policy.min_net_profit_ratio)
    for index, level in enumerate(plan.levels, start=1):
        purpose = OrderPurpose.FINAL_TP_SELL if index == len(plan.levels) else OrderPurpose.PARTIAL_TP_SELL
        if (
            type(level) is not TpLevel or level.number != index or level.purpose is not purpose
            or level.intent_id != "tp_" + _key(plan.plan_id, index)
            or not _finite(level.target) or level.target <= last_target
            or not _finite(level.quantity) or level.quantity <= 0
        ):
            return False
        levels.append((level.target, level.quantity, level.resistance_interval))
        last_target = level.target
    debit = sum(level.quantity * (1 + fees.btc_rate) for level in plan.levels)
    return (
        debit + plan.residual_btc == original_btc and plan.plan_id ==
        "plan_" + _key(plan.campaign_id, policy, fees, buy_ids, plan.cutoff_ms, levels)
    )


def _sale(result, action, reason, purpose, intent_id, quantity, fees, cost):
    proceeds = quantity * result.price * (1 - fees.quote_rate)
    debit = quantity * (1 + fees.btc_rate)
    return replace(result, action=action, reason=reason, purpose=purpose, intent_id=intent_id, quantity=quantity,
                   expected_net_proceeds=proceeds, residual_btc=result.available_btc - debit,
                   estimated_trade_pnl=None if cost is None else proceeds - debit * cost)


def evaluate_exit(
    snapshot: MultiTimeframeAnalysisSnapshot, campaign_projection: Mapping[str, object], *,
    symbol: SymbolInfo, fees: SellFeeEstimate, observed_ms: int, now_ms: int, session: SessionState,
    policy: ExitPolicy = ExitPolicy(), plan: ExitPlan | None = None,
    analysis_window=None, monotonic_ms=None,
) -> ExitDecision:
    """Evaluate a single research SELL candidate without mutating the ledger or the retained plan."""
    if type(policy) is not ExitPolicy or type(fees) is not SellFeeEstimate:
        raise ValueError("INVALID_EXIT_CONFIGURATION")
    result = ExitDecision(ExitAction.BLOCKED, "INVALID_CAMPAIGN_PROJECTION", policy.version, fee_estimate=fees)
    report = campaign_projection
    campaign_policy = report.get("policy") if isinstance(report, Mapping) else None
    if type(campaign_policy) is not CampaignPolicy or not _valid_ledger(report, campaign_policy):
        return result
    commitments = report["commitments"]
    expected = campaign_ledger(commitments, campaign_policy, paused=report["state"] is CampaignState.PAUSED)
    if any(report.get(key) != expected[key] for key in (
        "available_campaign_btc", "remaining_cost_basis", "average_buy_cost", "realized_pnl",
        "fees", "unvalued_fees", "tp_order_count",
    )):
        return result
    result = replace(
        result, campaign_id=report["campaign_id"], available_btc=expected["available_campaign_btc"],
        owned_btc=expected["residual_btc"], reserved_btc=expected["reserved_sell_btc"],
        remaining_cost_basis=expected["remaining_cost_basis"], acquisition_cost=expected["quote_spent"],
        locked_proceeds=expected["locked_proceeds"], realized_pnl=expected["realized_pnl"],
        actual_fees=tuple(sorted(expected["fees"].items())), unvalued_fees=expected["unvalued_fees"],
    )
    if expected["unresolved_orders"] or expected["state"] is CampaignState.RECONCILIATION_REQUIRED:
        return replace(result, action=ExitAction.RECONCILIATION_REQUIRED, reason="UNRESOLVED_EXECUTION")
    if (
        type(session) is not SessionState or not _integer(now_ms, 1)
        or not _integer(session.campaign_started_ms, 1) or not _integer(session.expires_ms, 1)
        or not session.campaign_started_ms <= min(now_ms, session.expires_ms)
        or type(session.emergency) is not bool or type(session.exit_requested) is not bool
    ):
        return replace(result, reason="INVALID_SESSION_EVIDENCE")
    session_exit = now_ms >= session.expires_ms or session.exit_requested
    result = replace(result, session_exit_required=session_exit)
    if not result.owned_btc:
        return replace(result, action=ExitAction.WAIT, reason="NO_OPEN_POSITION")
    triggers = []
    if session.emergency:
        triggers.append("EMERGENCY")
    if now_ms - session.campaign_started_ms >= policy.max_campaign_age_ms:
        triggers.append("CAMPAIGN_AGE_LIMIT")
    result = replace(result, risk_triggers=tuple(triggers))
    frames = validated_frames(snapshot)
    if frames is None or not analysis_is_fresh(
        snapshot, policy.market_policy, observed_ms, now_ms, analysis_window, monotonic_ms,
    ):
        return replace(result, action=ExitAction.SESSION_EXIT_REQUIRED if session_exit else ExitAction.BLOCKED,
                       reason="STALE_OR_UNVERIFIED_MARKET")

    with localcontext() as ctx:
        ctx.prec, ctx.rounding = 100, ROUND_DOWN
        return _evaluate_market(result, frames, snapshot.common_cutoff_ms, expected, commitments,
                                campaign_policy, symbol, fees, policy, plan)


def _evaluate_market(result, frames, cutoff, report, commitments, campaign_policy, symbol, fees, policy, plan):
    m15, m5 = frames["15m"], frames["5m"]
    price = m5.latest_closed_candle.close
    atr = latest_indicator(m15, m15.atr, "ATR", 14)
    cost = report["average_buy_cost"]
    break_even = None if cost is None else cost * (1 + fees.btc_rate) / (1 - fees.quote_rate)
    estimate = None if cost is None else (
        report["quote_received"] + result.owned_btc / (1 + fees.btc_rate) * price * (1 - fees.quote_rate)
        - result.acquisition_cost
    )
    regime = _classify_validated(frames, cutoff, policy.market_policy)
    invalidation = _invalidation_level(confirmed_structure(m15), atr, policy.market_policy)
    triggers = list(result.risk_triggers)
    if estimate is not None and estimate <= -policy.campaign_loss_quote:
        triggers.append("CAPITAL_LOSS_LIMIT")
    if _market_invalidated(regime.regime, m15.latest_closed_candle.close, invalidation):
        triggers.append("MARKET_INVALIDATED")
    if (policy.volatility_atr_ratio is not None and atr is not None
            and atr / m15.latest_closed_candle.close >= policy.volatility_atr_ratio):
        triggers.append("VOLATILITY_LIMIT")
    result = replace(result, cutoff_ms=cutoff, price=price, atr=atr, break_even=break_even,
                     estimated_campaign_pnl=estimate, regime=regime, invalidation_level=invalidation,
                     risk_triggers=tuple(triggers))
    sells = tuple(item for item in commitments if item.order.side is TradeSide.SELL)
    if result.session_exit_required:
        return replace(result, action=ExitAction.SESSION_EXIT_REQUIRED,
                       reason="RISK_EXIT_NEEDS_SESSION_AUTHORIZATION" if triggers else "SESSION_EXIT_NEEDS_AUTHORIZATION")
    if report["state"] is CampaignState.PAUSED or not _symbol_valid(symbol):
        return replace(result, reason="PAUSED_OR_INVALID_SYMBOL_FILTERS")
    sell_limit = campaign_policy.max_sell_orders - len(sells)
    if sell_limit <= 0:
        return replace(result, reason="SELL_ORDER_LIMIT")
    if triggers:
        intent_id = "risk_" + _key(result.campaign_id, "RISK_EXIT")
        if any(item.purpose is OrderPurpose.RISK_EXIT for item in sells):
            return replace(result, reason="RISK_EXIT_REVIEW_REQUIRED")
        try:
            quantity = _quantity(symbol, result.available_btc, price, fees)
        except ValueError as exc:
            return replace(result, reason=str(exc), residual_btc=result.available_btc)
        return _sale(result, ExitAction.RISK_EXIT, triggers[0], OrderPurpose.RISK_EXIT, intent_id, quantity, fees, cost)
    if cost is None:
        return replace(result, reason="UNVALUED_CAMPAIGN_COST")
    return _evaluate_tp(result, frames, commitments, sells, sell_limit, report, campaign_policy, symbol, fees, policy, plan, cost)


def _evaluate_tp(result, frames, commitments, sells, sell_limit, report, campaign_policy, info, fees, policy, plan, cost):
    if any(item.purpose in (OrderPurpose.FINAL_TP_SELL, OrderPurpose.RISK_EXIT) for item in sells):
        return replace(result, reason="EXIT_RESIDUAL_REVIEW_REQUIRED", residual_btc=result.available_btc)
    buy_ids = tuple(sorted(fill.trade_id for item in commitments if item.purpose.side is TradeSide.BUY
                           for fill in item.order.fills))
    compatible = _plan_matches(plan, result, policy, fees, buy_ids, cost, report["net_btc_bought"])
    if sells and not compatible:
        return replace(result, reason="ORIGINAL_EXIT_PLAN_REQUIRED")
    level_limit = min(sell_limit, campaign_policy.max_tp_orders - report["tp_order_count"])
    if level_limit <= 0:
        return replace(result, reason="TP_ORDER_LIMIT", residual_btc=result.available_btc)
    if not compatible:
        if result.atr is None or result.atr <= 0:
            return replace(result, reason="MISSING_TARGET_ATR")
        plan = _make_plan(result, policy, fees, info, buy_ids, frames, cost, level_limit)
    if plan is None:
        return replace(result, reason="NO_FEASIBLE_EXIT_QUANTITY", residual_btc=result.available_btc)
    result = replace(result, plan=plan)
    if len(sells) >= len(plan.levels):
        return replace(result, reason="EXIT_RESIDUAL_REVIEW_REQUIRED", residual_btc=result.available_btc)
    completed = []
    for level, order in zip(plan.levels, sells):
        if (order.intent_id, order.purpose, order.order.amount) != (level.intent_id, level.purpose, level.quantity):
            return replace(result, reason="EXIT_PLAN_ORDER_MISMATCH")
        if order.order.executed != level.quantity:
            return replace(result, reason="TP_ZERO_OR_PARTIAL_FILL_REVIEW", completed_levels=tuple(completed),
                           residual_btc=result.available_btc)
        completed.append(level.number)
    level = plan.levels[len(completed)]
    result = replace(result, level=level, completed_levels=tuple(completed))
    if result.price < level.target:
        return replace(result, action=ExitAction.WAIT, reason="TARGET_NOT_REACHED")
    try:
        debit = level.quantity * (1 + fees.btc_rate)
        if debit > result.available_btc or _quantity(info, debit, result.price, fees) != level.quantity:
            raise ValueError("PLAN_QUANTITY_UNAVAILABLE")
    except ValueError as exc:
        return replace(result, reason=str(exc), residual_btc=result.available_btc)
    if result.price < result.break_even * (1 + policy.min_net_profit_ratio):
        return replace(result, reason="NET_PROFIT_THRESHOLD")
    return _sale(result, ExitAction(level.purpose.value), "TARGET_REACHED", level.purpose, level.intent_id,
                 level.quantity, fees, cost)
