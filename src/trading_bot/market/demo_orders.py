"""Validation and fill accounting for a bounded BTCUSDT Demo campaign."""

from dataclasses import dataclass
from decimal import Decimal, ROUND_DOWN, ROUND_HALF_EVEN, localcontext
from enum import StrEnum
from math import lcm
import re

from ..providers import binance_public as api
from ..providers.binance_account import AccountSnapshot
from ..providers.binance_symbols import SymbolInfo
from ..providers.binance_commission import CommissionProvenance
from .commission_engine import (
    ExecutedTrade, FillCommission, TradeSide, account_fill_commission,
)


def decimal(value, *, positive=False):
    if type(value) is str and re.fullmatch(r"[0-9]{1,24}(?:\.[0-9]{1,18})?", value):
        value = Decimal(value)
    if (type(value) is not Decimal or not value.is_finite() or value < 0
            or (positive and not value) or value.adjusted() > 23 or value.as_tuple().exponent < -18):
        raise ValueError("INVALID_DECIMAL")
    return value


@dataclass(frozen=True, slots=True)
class MarketEvidence:
    symbol: SymbolInfo
    account: AccountSnapshot
    observed_ms: int
    reference_price: Decimal
    execution_low: Decimal
    execution_high: Decimal
    buy_quote_fee_rate_cap: Decimal
    sell_base_fee_rate_cap: Decimal
    quote_order_qty_allowed: bool = False
    symbol_open_orders: int | None = None
    notional_price: Decimal | None = None


def _quantity_limits(info):
    filters = {item.filter_type: item.values for item in info.symbol_filters}
    lots = [filters[name] for name in ("LOT_SIZE", "MARKET_LOT_SIZE")]
    steps = [decimal(rule["stepSize"]) for rule in lots if rule["stepSize"]]
    places = max([info.base_asset_precision, *(-step.as_tuple().exponent for step in steps)])
    unit = Decimal(1).scaleb(-places)
    ticks = [10 ** (places - info.base_asset_precision), *(int(step / unit) for step in steps)]
    return (max(decimal(rule["minQty"]) for rule in lots),
            min(decimal(rule["maxQty"], positive=True) for rule in lots), unit * lcm(*ticks))


def _notional(info, low, high):
    for rule in info.symbol_filters:
        v = rule.values
        if rule.filter_type == "MIN_NOTIONAL" and v["applyToMarket"] and low < v["minNotional"]:
            raise ValueError("MIN_NOTIONAL")
        if rule.filter_type == "NOTIONAL":
            if v["applyMinToMarket"] and low < v["minNotional"]:
                raise ValueError("MIN_NOTIONAL")
            if v["applyMaxToMarket"] and high > v["maxNotional"]:
                raise ValueError("MAX_NOTIONAL")


def validate_market_order(side, amount, evidence, *, now_ms, budget, owned_btc):
    """Return quote amount for BUY or a rounded campaign-owned BTC quantity for SELL."""
    if type(evidence) is not MarketEvidence or type(side) is not TradeSide:
        raise ValueError("INVALID_ORDER")
    with localcontext() as ctx:
        ctx.prec, ctx.rounding = 100, ROUND_DOWN
        return _validate(side, amount, evidence, now_ms, budget, owned_btc)


def _validate(side, amount, evidence, now_ms, budget, owned_btc):
    info, account = evidence.symbol, evidence.account
    if type(evidence.observed_ms) is not int or not 0 <= now_ms - evidence.observed_ms <= 5000:
        raise ValueError("STALE_PREFLIGHT")
    if (type(info) is not SymbolInfo or info.environment is not api.PublicEnvironment.DEMO_PUBLIC
            or (info.symbol, info.base_asset, info.quote_asset) != ("BTCUSDT", "BTC", "USDT")
            or not info.symbol_eligible or "MARKET" not in info.order_types or not info.baseline_filters_present
            or info.unsupported_filters or type(account) is not AccountSnapshot or account.account_type != "SPOT"
            or account.can_trade is not True or not all(type(p) is int and 0 <= p <= 18
                for p in (info.base_asset_precision, info.quote_asset_precision))):
        raise ValueError("SYMBOL_OR_ACCOUNT_BLOCKED")

    qty_min, qty_max, step = _quantity_limits(info)
    ref = decimal(evidence.reference_price, positive=True)
    low = decimal(evidence.execution_low, positive=True)
    high = decimal(evidence.execution_high, positive=True)
    buy_fee = decimal(evidence.buy_quote_fee_rate_cap)
    sell_fee = decimal(evidence.sell_base_fee_rate_cap)
    if not low <= ref <= high or max(buy_fee, sell_fee) > 1:
        raise ValueError("INVALID_MARKET_EVIDENCE")
    notional_price = ref if evidence.notional_price is None else decimal(evidence.notional_price, positive=True)
    for item in info.symbol_filters:
        if item.filter_type == "MAX_NUM_ORDERS" and (
            type(evidence.symbol_open_orders) is not int
            or not 0 <= evidence.symbol_open_orders < item.values["maxNumOrders"]
        ):
            raise ValueError("OPEN_ORDER_CAPACITY_UNVERIFIED")
    amount = decimal(amount, positive=True)
    asset = "USDT" if side is TradeSide.BUY else "BTC"
    entry = account.balance(asset)
    free = decimal(entry.free) if entry is not None else Decimal(0)
    if side is TradeSide.BUY:
        if evidence.quote_order_qty_allowed is not True:
            raise ValueError("QUOTE_ORDER_QTY_UNVERIFIED")
        quote_step = Decimal(1).scaleb(-info.quote_asset_precision)
        if amount % quote_step:
            raise ValueError("QUOTE_PRECISION")
        if amount * (1 + buy_fee) > budget:
            raise ValueError("CAMPAIGN_BUDGET")
        if amount * (1 + buy_fee) > free:
            raise ValueError("INSUFFICIENT_BALANCE")
        if qty_min * high > amount or qty_max * low < amount:
            raise ValueError("INVALID_QUANTITY")
        # Subtract one lot step from the conservative lower base estimate for exchange rounding.
        _notional(info, max(Decimal(0), amount / high - step) * notional_price, amount / low * notional_price)
        return amount

    spendable = min(free, decimal(owned_btc))
    capped = min(amount, spendable / (1 + sell_fee), qty_max)
    quantity = capped // step * step
    if not quantity or quantity < qty_min:
        raise ValueError("INSUFFICIENT_CAMPAIGN_INVENTORY")
    _notional(info, quantity * notional_price, quantity * notional_price)
    return quantity


ACTIVE = frozenset({"UNKNOWN", "NEW", "PENDING_NEW", "PARTIALLY_FILLED", "PENDING_CANCEL"})
TERMINAL = frozenset({"FILLED", "REJECTED", "CANCELED", "EXPIRED", "EXPIRED_IN_MATCH"})


@dataclass(frozen=True, slots=True)
class Fill:
    trade_id: int
    order_id: int
    side: TradeSide
    price: Decimal
    base: Decimal
    quote: Decimal
    fee: Decimal
    fee_asset: str
    maker: bool
    time_ms: int | None = None


@dataclass(frozen=True, slots=True)
class Order:
    client_id: str
    side: TradeSide
    amount: Decimal
    status: str = "UNKNOWN"
    order_id: int | None = None
    executed: Decimal = Decimal(0)
    quote: Decimal = Decimal(0)
    fills: tuple[Fill, ...] = ()
    reconciled: bool = False

    @property
    def average_price(self) -> Decimal | None:
        if not self.executed:
            return None
        with localcontext() as ctx:
            ctx.prec = 50
            return self.quote / self.executed


def _identifier(value):
    if type(value) is not int or not 0 <= value < 2**63:
        raise ValueError("INVALID_EXCHANGE_ID")
    return value


def parse_order(payload, intent):
    if type(payload) is not dict or (
        payload.get("symbol"), payload.get("side"), payload.get("type"), payload.get("clientOrderId")
    ) != ("BTCUSDT", intent.side.value, "MARKET", intent.client_id):
        raise ValueError("ORDER_IDENTITY_MISMATCH")
    order_id = _identifier(payload.get("orderId"))
    status = payload.get("status")
    if (type(status) is not str or status not in (ACTIVE | TERMINAL) - {"UNKNOWN"}
            or (intent.order_id is not None and order_id != intent.order_id)):
        raise ValueError("ORDER_IDENTITY_MISMATCH")
    executed = decimal(payload.get("executedQty"))
    quote = decimal(payload.get("cummulativeQuoteQty"))
    if (bool(executed) != bool(quote) or executed < intent.executed or quote < intent.quote
            or (status in {"FILLED", "PARTIALLY_FILLED"} and not executed)
            or (status in {"REJECTED", "NEW", "PENDING_NEW"} and executed)
            or (intent.side is TradeSide.BUY and (quote > intent.amount
                or ("origQuoteOrderQty" in payload and decimal(payload["origQuoteOrderQty"]) != intent.amount)))
            or (intent.side is TradeSide.SELL and (executed > intent.amount
                or decimal(payload.get("origQty")) != intent.amount
                or (status == "FILLED" and executed != intent.amount)))):
        raise ValueError("ORDER_TOTAL_MISMATCH")
    if intent.status in TERMINAL and (status, executed, quote) != (intent.status, intent.executed, intent.quote):
        raise ValueError("TERMINAL_ORDER_CHANGED")
    return Order(intent.client_id, intent.side, intent.amount, status, order_id, executed, quote,
                 reconciled=status in TERMINAL and not executed)


def reconcile_fills(order, rows, *, require_time=False):
    if type(rows) is not list or len(rows) > 1000:
        raise ValueError("INVALID_TRADE_LIST")
    fills = []
    seen = {}
    with localcontext() as ctx:
        ctx.prec = 100
        for row in rows:
            if (type(row) is not dict or row.get("symbol") != "BTCUSDT"
                    or _identifier(row.get("orderId")) != order.order_id
                    or row.get("isBuyer") is not (order.side is TradeSide.BUY)
                    or type(row.get("isMaker")) is not bool):
                raise ValueError("FILL_IDENTITY_MISMATCH")
            trade_id = _identifier(row.get("id"))
            asset = row.get("commissionAsset")
            if type(asset) is not str or not re.fullmatch(r"[A-Z0-9]{1,20}", asset):
                raise ValueError("INVALID_FILL")
            timestamp = row.get("time")
            if (require_time or "time" in row) and (
                type(timestamp) is not int or not 1_483_228_800_000 <= timestamp < 4_102_444_800_000
            ):
                raise ValueError("INVALID_FILL_TIME")
            fill = Fill(trade_id, order.order_id, order.side, decimal(row.get("price"), positive=True),
                        decimal(row.get("qty"), positive=True), decimal(row.get("quoteQty"), positive=True),
                        decimal(row.get("commission")), asset, row["isMaker"], timestamp)
            if trade_id in seen:
                if fill != seen[trade_id]:
                    raise ValueError("CONFLICTING_TRADE_ID")
                continue
            seen[trade_id] = fill
            _account(fill)
            fills.append(fill)
        if (sum(f.base for f in fills), sum(f.quote for f in fills)) != (order.executed, order.quote):
            raise ValueError("FILL_TOTAL_MISMATCH")
    return Order(order.client_id, order.side, order.amount, order.status, order.order_id, order.executed,
                 order.quote, tuple(sorted(fills, key=lambda f: f.trade_id)), order.status in TERMINAL)


def latest_confirmed_buy(orders):
    """Use confirmed fill times, or the original journal sequence for legacy synthetic fills."""
    buys = tuple(order for order in orders if order.side is TradeSide.BUY and order.fills)
    if not buys:
        return None
    timestamps = tuple(fill.time_ms for order in buys for fill in order.fills)
    if all(time is None for time in timestamps):
        return buys[-1]
    if any(time is None for time in timestamps):
        raise ValueError("LATEST_BUY_CHRONOLOGY_UNVERIFIED")
    latest = max(timestamps)
    matching = [order for order in buys if any(fill.time_ms == latest for fill in order.fills)]
    if len(matching) != 1:
        raise ValueError("LATEST_BUY_CHRONOLOGY_UNVERIFIED")
    return matching[0]


def _account(fill):
    trade = ExecutedTrade("BTCUSDT", "BTC", "USDT", fill.side, fill.base, fill.quote)
    return account_fill_commission(FillCommission(trade, fill.fee, fill.fee_asset, CommissionProvenance.SYNTHETIC))


def campaign_report(orders, budget):
    with localcontext() as ctx:
        ctx.prec, ctx.rounding = 70, ROUND_HALF_EVEN
        base = bought = spent = received = Decimal(0)
        gross_bought = gross_received = Decimal(0)
        fees = {}
        for order in orders:
            for fill in order.fills:
                amount = _account(fill)
                fees[fill.fee_asset] = fees.get(fill.fee_asset, Decimal(0)) + fill.fee
                if order.side is TradeSide.BUY:
                    gross_bought += fill.base
                    bought += amount.net_base
                    base += amount.net_base
                    spent += amount.net_quote
                else:
                    gross_received += fill.quote
                    base -= amount.net_base
                    received += amount.net_quote
        unresolved = any(not order.reconciled for order in orders)
        third_asset = any(value and asset not in ("BTC", "USDT") for asset, value in fees.items())
        inconsistent = base < 0 or spent > budget
        confirmed_cost = realized = None
        has_sell = any(order.side is TradeSide.SELL and order.fills for order in orders)
        if has_sell and bought > 0 and not (unresolved or third_asset or inconsistent):
            confirmed_cost = spent * ((bought - base) / bought)
            realized = received - confirmed_cost
        return {
            "initial_budget": budget, "net_btc_bought": bought, "residual_btc": base,
            "gross_btc_bought": gross_bought, "gross_sell_proceeds": gross_received,
            "allocated_sell_cost_basis": confirmed_cost,
            "quote_spent": spent, "quote_received": received, "fees": fees, "realized_pnl": realized,
            "remaining_capital": None if unresolved or inconsistent else budget - spent + received,
            "unresolved_orders": unresolved, "unvalued_fees": third_asset, "inconsistent": inconsistent,
            "closed": bool(has_sell and base == 0 and not (unresolved or third_asset or inconsistent)),
            "orders": tuple(orders),
        }


class OrderPurpose(StrEnum):
    INITIAL_BUY = "INITIAL_BUY"
    DCA_BUY = "DCA_BUY"
    PARTIAL_TP_SELL = "PARTIAL_TP_SELL"
    FINAL_TP_SELL = "FINAL_TP_SELL"
    RISK_EXIT = "RISK_EXIT"

    @property
    def side(self) -> TradeSide:
        return TradeSide.BUY if self in (self.INITIAL_BUY, self.DCA_BUY) else TradeSide.SELL


class CampaignState(StrEnum):
    PLANNED = "PLANNED"
    ENTRY_PENDING = "ENTRY_PENDING"
    ACTIVE = "ACTIVE"
    PARTIAL_EXIT = "PARTIAL_EXIT"
    EXIT_PENDING = "EXIT_PENDING"
    CLOSED = "CLOSED"
    PAUSED = "PAUSED"
    RECONCILIATION_REQUIRED = "RECONCILIATION_REQUIRED"


@dataclass(frozen=True, slots=True)
class CampaignPolicy:
    version: str
    capital: Decimal
    exposure_limit: Decimal
    capital_reserve: Decimal
    buy_allocations: tuple[Decimal, ...]
    max_sell_orders: int
    max_tp_orders: int

    def __post_init__(self):
        if (
            type(self.version) is not str or not self.version.strip()
            or type(self.buy_allocations) is not tuple or not self.buy_allocations
            or type(self.max_sell_orders) is not int or type(self.max_tp_orders) is not int
            or not 1 <= self.max_tp_orders <= self.max_sell_orders
        ):
            raise ValueError("INVALID_CAMPAIGN_POLICY")
        capital = decimal(self.capital, positive=True)
        exposure = decimal(self.exposure_limit, positive=True)
        reserve = decimal(self.capital_reserve)
        with localcontext() as ctx:
            ctx.prec = 100
            if exposure + reserve > capital or any(
                decimal(value, positive=True) > exposure for value in self.buy_allocations
            ):
                raise ValueError("INVALID_CAMPAIGN_POLICY")
        if any(type(value) is not Decimal for value in (self.capital, self.exposure_limit, self.capital_reserve,
                                                        *self.buy_allocations)):
            raise ValueError("INVALID_CAMPAIGN_POLICY")


@dataclass(frozen=True, slots=True)
class CampaignCommitment:
    order: Order
    intent_id: str
    purpose: OrderPurpose
    maximum: Decimal


def _confirmed_use(order):
    accounted = (_account(fill) for fill in order.fills)
    return sum((item.net_quote if order.side is TradeSide.BUY else item.net_base for item in accounted), Decimal(0))


def campaign_ledger(commitments, policy, *, paused=False):
    """Project the ledger from the durable orders; only reconciled exchange fills settle balances."""
    orders = tuple(item.order for item in commitments)
    report = campaign_report(orders, policy.capital)
    with localcontext() as ctx:
        ctx.prec, ctx.rounding = 100, ROUND_HALF_EVEN
        pending_quote = reserved_btc = Decimal(0)
        buy_filled = tp = entries = 0
        inconsistent = report["inconsistent"]
        for item in commitments:
            order = item.order
            used = _confirmed_use(order)
            inconsistent |= used > item.maximum
            outstanding = Decimal(0) if order.reconciled else max(Decimal(0), item.maximum - used)
            if order.side is TradeSide.BUY:
                entries += 1
                buy_filled += bool(order.fills)
                pending_quote += outstanding
            else:
                tp += item.purpose in (OrderPurpose.PARTIAL_TP_SELL, OrderPurpose.FINAL_TP_SELL)
                reserved_btc += outstanding

        settled_cost = report["quote_spent"]
        spendable = min(policy.capital - policy.capital_reserve, policy.exposure_limit) - settled_cost - pending_quote
        free_btc = report["residual_btc"] - reserved_btc
        inconsistent |= spendable < 0 or free_btc < 0
        closed = report["closed"] and not inconsistent
        unobserved = any(
            order.status == "UNKNOWN" or (order.status in TERMINAL and not order.reconciled)
            or sum((fill.base for fill in order.fills), Decimal(0)) != order.executed
            or sum((fill.quote for fill in order.fills), Decimal(0)) != order.quote
            for order in orders
        )
        if inconsistent or unobserved:
            state = CampaignState.RECONCILIATION_REQUIRED
        elif closed:
            state = CampaignState.CLOSED
        elif paused:
            state = CampaignState.PAUSED
        elif any(order.side is TradeSide.SELL and not order.reconciled for order in orders):
            state = CampaignState.EXIT_PENDING
        elif any(not order.reconciled for order in orders):
            state = CampaignState.ENTRY_PENDING
        elif report["quote_received"]:
            state = CampaignState.PARTIAL_EXIT
        elif buy_filled:
            state = CampaignState.ACTIVE
        else:
            state = CampaignState.PLANNED
        average_cost = settled_cost / report["net_btc_bought"] if report["net_btc_bought"] else None
        report.update(
            state=state, policy_version=policy.version, capital_limit=policy.capital, exposure_limit=policy.exposure_limit,
            capital_reserve=policy.capital_reserve, buy_allocations=policy.buy_allocations,
            buy_entry_count=entries, filled_buy_entries=buy_filled, tp_order_count=tp,
            pending_buy_quote=pending_quote, reserved_sell_btc=reserved_btc,
            available_buy_quote=max(Decimal(0), spendable), available_campaign_btc=max(Decimal(0), free_btc),
            locked_proceeds=Decimal(0) if closed else report["quote_received"],
            released_proceeds=report["quote_received"] if closed else Decimal(0),
            average_buy_cost=average_cost if not (report["unvalued_fees"] or inconsistent) else None,
            remaining_cost_basis=None if average_cost is None or report["unvalued_fees"] or inconsistent
            else average_cost * report["residual_btc"],
            closed=closed, inconsistent=inconsistent,
            remaining_capital=None if inconsistent else policy.capital - settled_cost - pending_quote,
            settled_cash=policy.capital - settled_cost + report["quote_received"],
        )
        if inconsistent:
            report.update(allocated_sell_cost_basis=None, realized_pnl=None, remaining_capital=None)
        return report


@dataclass(frozen=True, slots=True)
class ResidualExposure:
    btc: Decimal
    cost_basis: Decimal
    bid_notional: Decimal


def classify_below_lot_residual(ledger, evidence, *, now_ms):
    """Identify residual exposure for an offline lifecycle review."""
    if (
        ledger["state"] is not CampaignState.PARTIAL_EXIT
        or ledger["inconsistent"] or ledger["unresolved_orders"]
        or ledger["pending_buy_quote"] or ledger["reserved_sell_btc"]
        or ledger["remaining_cost_basis"] is None
        or any(not order.reconciled for order in ledger["orders"])
        or type(evidence) is not MarketEvidence
        or type(now_ms) is not int or type(evidence.observed_ms) is not int
        or not 0 <= now_ms - evidence.observed_ms < 5000
    ):
        return None
    symbol = evidence.symbol
    if (
        type(symbol) is not SymbolInfo or symbol.environment is not api.PublicEnvironment.DEMO_PUBLIC
        or (symbol.symbol, symbol.base_asset, symbol.quote_asset) != ("BTCUSDT", "BTC", "USDT")
        or not symbol.symbol_eligible or "MARKET" not in symbol.order_types
        or not symbol.baseline_filters_present or symbol.unsupported_filters
    ):
        return None
    with localcontext() as ctx:
        ctx.prec = 100
        minimum, _, step = _quantity_limits(symbol)
        btc = decimal(ledger["residual_btc"])
        if not 0 < btc < max(minimum, step):
            return None
        return ResidualExposure(btc, ledger["remaining_cost_basis"],
                                btc * decimal(evidence.reference_price, positive=True))
