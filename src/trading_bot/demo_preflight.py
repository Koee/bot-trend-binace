"""Offline rehearsal and an explicit, separately scoped Spot Demo order-test runner."""

import argparse
from dataclasses import dataclass, replace
from decimal import Decimal as D, ROUND_DOWN, localcontext
from hashlib import sha256
import json
from pathlib import Path
import re
from stat import S_ISREG

from .market.commission_engine import ExecutedTrade, LiquidityRole, estimate_commission
from .market.demo_orders import MarketEvidence, TradeSide, _notional, _quantity_limits, decimal, validate_market_order
from .providers import binance_public as api
from .providers.binance_account import AccountBalance, parse_account
from .providers.binance_auth import AuthenticationMethod, DEMO_PRIVATE_ORIGIN, DemoCredentials
from .providers.binance_commission import CommissionProvenance, parse_commission_schedule
from .providers.binance_demo_credentials import CredentialLoadError, load_demo_credentials_from_file
from .providers.binance_demo_execution import (
    DemoExecutionSession, DemoHTTPSFailure, DemoHTTPSGrant, DemoHTTPSLeg, DemoHTTPSTransport,
)
from .providers.binance_demo_private import _invalid_constant, _monotonic_ms, _unique_object, _wall_ms
from .providers.binance_symbols import parse_exchange_info

SYMBOL = (("symbol", "BTCUSDT"),)
TIME = DemoHTTPSLeg("GET", "/api/v3/time")
TEST = DemoHTTPSLeg("POST", "/api/v3/order/test", SYMBOL + (
    ("side", "BUY"), ("type", "MARKET"), ("quoteOrderQty", "9"),
    ("newClientOrderId", "asb-demo-preflight"), ("newOrderRespType", "RESULT"),
))
PLAN = (
    DemoHTTPSLeg("GET", "/api/v3/exchangeInfo", SYMBOL),
    DemoHTTPSLeg("GET", "/api/v3/executionRules", SYMBOL),
    TIME, DemoHTTPSLeg("GET", "/api/v3/account"),
    TIME, DemoHTTPSLeg("GET", "/api/v3/account/commission", SYMBOL),
    TIME, DemoHTTPSLeg("GET", "/api/v3/openOrders", SYMBOL),
    TIME, DemoHTTPSLeg("GET", "/api/v3/myFilters", SYMBOL),
    DemoHTTPSLeg("GET", "/api/v3/referencePrice", SYMBOL),
    DemoHTTPSLeg("GET", "/api/v3/ticker/bookTicker", SYMBOL),
    DemoHTTPSLeg("GET", "/api/v3/depth", SYMBOL + (("limit", "100"),)),
    TIME, TEST,
)
AUTOMATED_EVIDENCE_PLAN = tuple(PLAN[index] for index in (0, 1, 4, 5, 8, 9, 2, 3, 6, 7, 10, 11, 12))
_AUTOMATED_AGE_MS = {
    PLAN[0].path: 15_000, PLAN[1].path: 15_000, PLAN[5].path: 15_000, PLAN[9].path: 15_000,
    PLAN[3].path: 5_000, PLAN[7].path: 5_000, PLAN[10].path: 5_000, PLAN[11].path: 5_000, PLAN[12].path: 5_000,
}
WEIGHT = sum(leg.weight for leg in PLAN)
_ROOT = Path(__file__).resolve().parents[2]
_APPROVAL_TTL_MS = 300_000
_APPROVAL_ID = re.compile(r"[a-f0-9]{32}")
_SCOPES = frozenset({"PUBLIC", "PRIVATE_READ", "ORDER_TEST"})
SCOPE_DIGEST = sha256(json.dumps(
    [DEMO_PRIVATE_ORIGIN, 15, 123, "10", 5000, [[leg.method, leg.path, leg.params] for leg in PLAN]],
    separators=(",", ":"),
).encode()).hexdigest()


@dataclass(frozen=True, slots=True)
class BookConsistencyPolicy:
    max_gap_ms: int = 1000
    max_divergence_bps: D = D(10)

    def __post_init__(self):
        if (type(self.max_gap_ms) is not int or not 0 <= self.max_gap_ms <= 1000
                or type(self.max_divergence_bps) is not D
                or not 0 <= decimal(self.max_divergence_bps) <= 10):
            raise ValueError("INVALID_BOOK_POLICY")


@dataclass(frozen=True, slots=True)
class ObservationTiming:
    started_ms: int
    completed_ms: int

    def check_age(self, now_ms):
        if not 0 <= now_ms - self.started_ms < 5000:
            raise ValueError("STALE_BOOK_OBSERVATION")


@dataclass(frozen=True, slots=True)
class BookEvidence:
    environment: api.PublicEnvironment
    symbol: str
    bid: tuple[D, D]
    ask: tuple[D, D]
    bids: tuple[tuple[D, D], ...]
    asks: tuple[tuple[D, D], ...]
    depth_id: int
    ticker_timing: ObservationTiming
    depth_timing: ObservationTiming
    reference_price: D | None
    reference_ms: int | None

    def bounds(self, side, amount):
        bounds, _, _ = self.sweep(side, amount)
        return bounds

    def sweep(self, side, amount, *, buy_quantity=False):
        levels = self.asks if side is TradeSide.BUY else self.bids
        by_quote = side is TradeSide.BUY and not buy_quantity
        remaining = decimal(amount, positive=True)
        base = quote = D(0)
        for price, quantity in levels:
            if by_quote:
                taken = min(remaining, price * quantity)
                base += taken / price
                quote += taken
            else:
                taken = min(remaining, quantity)
                base += taken
                quote += taken * price
            remaining -= taken
            if remaining <= 0:
                return tuple(sorted((levels[0][0], price))), base, quote
        raise ValueError("INSUFFICIENT_DEPTH")

    def check_age(self, now_ms):
        self.ticker_timing.check_age(now_ms)
        self.depth_timing.check_age(now_ms)


def _levels(values, *, descending):
    if type(values) is not list or not 1 <= len(values) <= 100:
        raise ValueError("INVALID_BOOK_DEPTH")
    levels = []
    for item in values:
        if type(item) is not list or len(item) != 2 or any(type(v) is not str for v in item):
            raise ValueError("INVALID_BOOK_DEPTH")
        try:
            levels.append(tuple(decimal(v, positive=True) for v in item))
        except ValueError:
            raise ValueError("INVALID_BOOK_DEPTH") from None
    for first, second in zip(levels, levels[1:]):
        if (first[0] <= second[0] if descending else first[0] >= second[0]):
            raise ValueError("INVALID_DEPTH_ORDERING")
    return tuple(levels)


def parse_book(ticker, depth, reference, *, ticker_timing, depth_timing, now_ms, wall_ms,
               policy=BookConsistencyPolicy(), diagnostics=None):
    diagnostics = {} if diagnostics is None else diagnostics
    if type(policy) is not BookConsistencyPolicy:
        raise ValueError("INVALID_BOOK_POLICY")
    if (type(now_ms) is not int or type(wall_ms) is not int
            or any(type(timing) is not ObservationTiming or type(timing.started_ms) is not int
                   or type(timing.completed_ms) is not int or not 0 <= timing.started_ms <= timing.completed_ms
                   for timing in (ticker_timing, depth_timing))
            or not ticker_timing.completed_ms <= depth_timing.started_ms <= depth_timing.completed_ms <= now_ms):
        raise ValueError("INVALID_BOOK_EVIDENCE")
    gap = depth_timing.started_ms - ticker_timing.completed_ms
    span = depth_timing.completed_ms - ticker_timing.started_ms
    diagnostics.update(ticker_started_ms=ticker_timing.started_ms, ticker_completed_ms=ticker_timing.completed_ms,
                       depth_started_ms=depth_timing.started_ms, depth_completed_ms=depth_timing.completed_ms,
                       observation_gap_ms=gap, observation_span_ms=span)
    for label, timing in (("ticker", ticker_timing), ("depth", depth_timing)):
        diagnostics[label + "_age_ms"] = now_ms - timing.started_ms
        timing.check_age(now_ms)
        if timing.completed_ms - timing.started_ms > 2000:
            raise ValueError("INVALID_BOOK_EVIDENCE")
    if type(ticker) is not dict or ticker.get("symbol") != "BTCUSDT":
        raise ValueError("INVALID_BOOK_TICKER")
    fields = [ticker.get(k) for k in ("bidPrice", "bidQty", "askPrice", "askQty")]
    if any(type(v) is not str for v in fields):
        raise ValueError("INVALID_BOOK_TICKER")
    try:
        bid, bid_qty, ask, ask_qty = (decimal(v, positive=True) for v in fields)
    except ValueError:
        raise ValueError("INVALID_BOOK_TICKER") from None
    diagnostics.update(ticker_bid=[str(bid), str(bid_qty)], ticker_ask=[str(ask), str(ask_qty)])
    if bid >= ask:
        raise ValueError("CROSSED_BOOK_TICKER")
    if (type(depth) is not dict or depth.get("symbol", "BTCUSDT") != "BTCUSDT"
            or type(depth.get("lastUpdateId")) is not int or depth["lastUpdateId"] < 0):
        raise ValueError("INVALID_BOOK_DEPTH")
    bids, asks = _levels(depth.get("bids"), descending=True), _levels(depth.get("asks"), descending=False)
    diagnostics.update(depth_bid=list(map(str, bids[0])), depth_ask=list(map(str, asks[0])),
                       depth_last_update_id=depth["lastUpdateId"])
    if bids[0][0] >= asks[0][0]:
        raise ValueError("CROSSED_BOOK_DEPTH")
    with localcontext() as ctx:
        ctx.prec = 100
        bid_delta, ask_delta = bids[0][0] - bid, asks[0][0] - ask
        diagnostics.update(bid_price_delta=str(bid_delta), ask_price_delta=str(ask_delta),
                           bid_quantity_delta=str(bids[0][1] - bid_qty), ask_quantity_delta=str(asks[0][1] - ask_qty))
        if span > policy.max_gap_ms:
            raise ValueError("BOOK_OBSERVATION_GAP")
        if (abs(bid_delta) * 10_000 > bids[0][0] * policy.max_divergence_bps
                or abs(ask_delta) * 10_000 > asks[0][0] * policy.max_divergence_bps):
            raise ValueError("BOOK_PRICE_DIVERGENCE")
    price = timestamp = None
    if reference is not None:
        if type(reference) is not dict or reference.get("symbol") != "BTCUSDT" or "referencePrice" not in reference:
            raise ValueError("INVALID_REFERENCE_PRICE")
        if reference["referencePrice"] is not None:
            value, timestamp = reference["referencePrice"], reference.get("timestamp")
            if type(value) is not str or type(timestamp) is not int or not 0 <= wall_ms - timestamp <= 5000:
                raise ValueError("STALE_OR_INVALID_REFERENCE_PRICE")
            price = decimal(value, positive=True)
    diagnostics["primary_execution_source"] = "depth"
    return BookEvidence(api.PublicEnvironment.DEMO_PUBLIC, "BTCUSDT", bids[0], asks[0],
                        bids, asks, depth["lastUpdateId"], ticker_timing, depth_timing, price, timestamp)


def _rule(payload):
    records = payload.get("symbolRules") if type(payload) is dict else None
    if (type(records) is not list or len(records) != 1 or type(records[0]) is not dict
            or records[0].get("symbol") != "BTCUSDT" or type(records[0].get("rules")) is not list):
        raise ValueError("INVALID_EXECUTION_RULES")
    rules = records[0]["rules"]
    if not rules:
        return None
    names = {"bidLimitMultDown", "bidLimitMultUp", "askLimitMultDown", "askLimitMultUp"}
    if (len(rules) != 1 or type(rules[0]) is not dict or rules[0].get("ruleType") != "PRICE_RANGE"
            or rules[0].keys() - (names | {"ruleType"})):
        raise ValueError("UNSUPPORTED_EXECUTION_RULES")
    return {name: decimal(rules[0][name], positive=True) for name in names if name in rules[0]}


def _check_prices(book, symbol, side, amount, rules):
    with localcontext() as ctx:
        ctx.prec = 100
        low, high = book.bounds(side, amount)
        applicable = [rule for rule in symbol.symbol_filters
                      if "reference_or_average_price" in rule.runtime_requirements]
        reference = book.reference_price
        if reference is None and (applicable or rules is not None):
            raise ValueError("REFERENCE_PRICE_REQUIRED")
        if reference is not None and (applicable or rules is not None) and book.reference_ms is None:
            raise ValueError("REFERENCE_PRICE_REQUIRED")
        prefix = "bid" if side is TradeSide.BUY else "ask"
        bands = []
        if rules:
            bands.append((rules.get(prefix + "LimitMultDown"), rules.get(prefix + "LimitMultUp")))
        for rule in applicable:
            if rule.filter_type == "PERCENT_PRICE":
                bands.append((rule.values["multiplierDown"], rule.values["multiplierUp"]))
            if rule.filter_type == "PERCENT_PRICE_BY_SIDE":
                bands.append((rule.values[prefix + "MultiplierDown"], rule.values[prefix + "MultiplierUp"]))
        if any((lower is not None and low < reference * lower)
               or (upper is not None and high > reference * upper) for lower, upper in bands):
            raise ValueError("EXECUTION_PRICE_RANGE")
        price_filter = next((row.values for row in symbol.symbol_filters if row.filter_type == "PRICE_FILTER"), None)
        if price_filter is None:
            raise ValueError("SYMBOL_OR_ACCOUNT_BLOCKED")
        tick = price_filter["tickSize"]
        if (low < price_filter["minPrice"] or (price_filter["maxPrice"] and high > price_filter["maxPrice"])
                or (tick and (low % tick or high % tick))):
            raise ValueError("PRICE_FILTER_RANGE")
        return low, high


# None of these filters applies to a plain MARKET order with no list,
# amendment, trailing condition, iceberg, or other algorithmic parameters.
_INAPPLICABLE = frozenset({
    "ICEBERG_PARTS", "TRAILING_DELTA", "MAX_NUM_ORDER_LISTS", "MAX_NUM_ORDER_AMENDS",
    "MAX_NUM_ALGO_ORDERS", "MAX_NUM_ICEBERG_ORDERS", "EXCHANGE_MAX_NUM_ORDER_LISTS",
    "EXCHANGE_MAX_NUM_ALGO_ORDERS", "EXCHANGE_MAX_NUM_ICEBERG_ORDERS",
})


def standalone_market_filters(symbol):
    """Project the rules for plain MARKET submissions and retain excluded rule names."""
    excluded = tuple(sorted({row.filter_type for row in symbol.symbol_filters + symbol.exchange_filters
                             if row.filter_type in _INAPPLICABLE}))
    return replace(
        symbol,
        symbol_filters=tuple(row for row in symbol.symbol_filters if row.filter_type not in _INAPPLICABLE),
        exchange_filters=tuple(row for row in symbol.exchange_filters if row.filter_type not in _INAPPLICABLE),
    ), excluded


def _account_filters(raw_info, account_filters):
    if type(account_filters) is not dict:
        raise ValueError("INVALID_ACCOUNT_FILTERS")
    raw_symbol = raw_info["symbols"][0]

    def merged(public, private, *, asset=False):
        if type(public) is not list or type(private) is not list:
            raise ValueError("INVALID_ACCOUNT_FILTERS")
        rows = {}
        for source in (public, private):
            seen = set()
            for item in source:
                if type(item) is not dict or type(item.get("filterType")) is not str:
                    raise ValueError("INVALID_ACCOUNT_FILTERS")
                key = item["filterType"], item.get("asset") if asset else None
                if (asset and type(key[1]) is not str) or key in seen or (key in rows and rows[key] != item):
                    raise ValueError("INVALID_ACCOUNT_FILTERS")
                seen.add(key)
                rows[key] = item
        return list(rows.values())

    limits = {}
    for item in merged(raw_info.get("assetFilters", []), account_filters.get("assetFilters"), asset=True):
        if item["filterType"] != "MAX_ASSET":
            raise ValueError("INVALID_ACCOUNT_FILTERS")
        limits[item["asset"]] = decimal(item.get("limit"), positive=True)
    combined = raw_info | {
        "symbols": [raw_symbol | {"filters": merged(raw_symbol["filters"], account_filters.get("symbolFilters"))}],
        "exchangeFilters": merged(raw_info.get("exchangeFilters", []), account_filters.get("exchangeFilters")),
        "assetFilters": [],
    }
    symbol = parse_exchange_info(combined, api.PublicEnvironment.DEMO_PUBLIC)
    # Project only verified, applicable rules into the existing MARKET validator.
    symbol, _ = standalone_market_filters(symbol)
    return symbol, limits


_VALIDATION_REASONS = frozenset({
    "INSUFFICIENT_DEPTH", "INVALID_BOOK_DEPTH", "INVALID_BOOK_EVIDENCE", "INVALID_BOOK_TICKER",
    "CROSSED_BOOK_TICKER", "CROSSED_BOOK_DEPTH", "INVALID_DEPTH_ORDERING", "STALE_BOOK_OBSERVATION",
    "BOOK_OBSERVATION_GAP", "BOOK_PRICE_DIVERGENCE", "INVALID_BOOK_POLICY",
    "INVALID_REFERENCE_PRICE", "STALE_OR_INVALID_REFERENCE_PRICE",
    "INVALID_EXECUTION_RULES", "UNSUPPORTED_EXECUTION_RULES", "REFERENCE_PRICE_REQUIRED",
    "INVALID_ACCOUNT_FILTERS", "MAX_ASSET_LIMIT",
    "EXECUTION_PRICE_RANGE", "PRICE_FILTER_RANGE", "SYMBOL_OR_ACCOUNT_BLOCKED", "STALE_PREFLIGHT",
    "INSUFFICIENT_BALANCE", "CAMPAIGN_BUDGET", "QUOTE_ORDER_QTY_UNVERIFIED", "INVALID_TIME_REFERENCE",
    "MIN_NOTIONAL", "MAX_NOTIONAL", "OPEN_ORDER_CAPACITY_UNVERIFIED", "ORDER_TEST_REJECTED",
    "INVALID_OPEN_ORDERS", "INVALID_DECIMAL", "INVALID_SIGNATURE", "DEMO_REQUEST_REJECTED",
    "DEMO_TLS_FAILURE", "DEMO_RATE_LIMIT", "DEMO_REDIRECT_BLOCKED", "DEMO_TRANSPORT_UNAVAILABLE",
    "INVALID_EXECUTION_RESPONSE", "DEMO_HTTPS_LOCKED", "REQUEST_BUDGET_EXHAUSTED",
})


def _decode(status, body, *, allow_missing_reference=False):
    payload = json.loads(body.decode("utf-8"), object_pairs_hook=_unique_object, parse_constant=_invalid_constant)
    return _response(status, payload, allow_missing_reference=allow_missing_reference)


def _response(status, payload, *, allow_missing_reference=False):
    if status == 200:
        return payload
    code = payload.get("code") if type(payload) is dict else None
    if code == -1022:
        raise ValueError("INVALID_SIGNATURE")
    if allow_missing_reference and status == 400 and code == -2043:
        return None
    raise ValueError("DEMO_REQUEST_REJECTED")


def _public(transport, leg):
    return _decode(*transport.public(leg.path, leg.params),
                   allow_missing_reference=leg.path == "/api/v3/referencePrice")


def _server_time(transport, origin):
    if origin != DEMO_PRIVATE_ORIGIN:
        raise ValueError("DEMO_HTTPS_LOCKED")
    payload = _public(transport, TIME)
    return payload.get("serverTime") if type(payload) is dict else None


def _open_order_ids(orders):
    if type(orders) is not list or any(
        type(item) is not dict or item.get("symbol") != "BTCUSDT"
        or type(item.get("orderId")) is not int or item["orderId"] < 0 for item in orders
    ) or len({item["orderId"] for item in orders}) != len(orders):
        raise ValueError("INVALID_OPEN_ORDERS")
    return {item["orderId"] for item in orders}


def _project_sell(evidence, book, rules, asset_limits, schedule, *, amount, budget, owned_btc,
                  existing_cost, protected_btc, targets, now_ms, round_trip):
    info = evidence.symbol
    buy_rate = evidence.buy_quote_fee_rate_cap
    sell_rate = evidence.sell_base_fee_rate_cap
    with localcontext() as ctx:
        ctx.prec, ctx.rounding = 100, ROUND_DOWN
        _, maximum, step = _quantity_limits(info)
        _, swept_btc, _ = book.sweep(TradeSide.BUY, amount)
        gross = swept_btc // step * step
        conservative_gross = (amount / evidence.execution_high) // step * step
        if not gross or not conservative_gross:
            raise ValueError("INSUFFICIENT_CAMPAIGN_INVENTORY")
        _, _, buy_cost = book.sweep(TradeSide.BUY, gross, buy_quantity=True)
        buy_fee = estimate_commission(
            ExecutedTrade(info.symbol, "BTC", "USDT", TradeSide.BUY, gross, buy_cost),
            LiquidityRole.TAKER, schedule,
        ).undiscounted
        net = gross - buy_fee.total
        owned = owned_btc + net
        conservative_owned = owned_btc + conservative_gross * (1 - buy_rate)
        projected_free = conservative_owned.quantize(D("0.000000000000000001"))
        sellable = projected_free / (1 + sell_rate)
        quantity = min(sellable, maximum) // step * step
        if not quantity or (not round_trip and sellable // step * step > maximum):
            raise ValueError("INVALID_QUANTITY")

        exit_low, exit_high = _check_prices(book, info, TradeSide.SELL, quantity, rules)
        notional_low = min(exit_low, book.reference_price or exit_low)
        notional_high = max(exit_high, book.reference_price or exit_high)
        if (("BTC" in asset_limits and quantity > asset_limits["BTC"])
                or ("USDT" in asset_limits and quantity * notional_high > asset_limits["USDT"])):
            raise ValueError("MAX_ASSET_LIMIT")
        if not round_trip:
            _notional(info, quantity * notional_low, quantity * notional_high)
        # Project free BTC only from this campaign and this candidate. The
        # exchange free balance limits the existing position, never augments it.
        balance = evidence.account.balance("BTC")
        exchange_free = balance.free if balance is not None else D(0)
        if owned_btc and exchange_free - protected_btc < owned_btc:
            raise ValueError("INSUFFICIENT_CAMPAIGN_INVENTORY")
        projected_account = replace(evidence.account, balances=(
            *tuple(item for item in evidence.account.balances if item.asset != "BTC"),
            AccountBalance("BTC", projected_free, D(0)),
        ))
        projected_evidence = replace(
            evidence, account=projected_account, reference_price=book.bid[0],
            execution_low=exit_low, execution_high=exit_high, notional_price=notional_low,
        )
        if validate_market_order(TradeSide.SELL, quantity, projected_evidence, now_ms=now_ms,
                                 budget=D(0), owned_btc=projected_free) != quantity:
            raise ValueError("INVALID_QUANTITY")
        if round_trip:
            return None
        if sell_rate >= 1:
            raise ValueError("INVALID_MARKET_EVIDENCE")

        _, _, sell_gross = book.sweep(TradeSide.SELL, quantity)
        sell_fee = estimate_commission(
            ExecutedTrade(info.symbol, "BTC", "USDT", TradeSide.SELL, quantity, sell_gross),
            LiquidityRole.TAKER, schedule,
        ).undiscounted
        sell_net = sell_gross - sell_fee.total
        # Received-asset BUY fees reduce BTC and are not added to quote spend.
        cost = existing_cost + buy_cost
        allocated = cost * quantity / owned
        residual = owned - quantity
        residual_mark = residual * book.bid[0]
        base_fee = quantity * sell_rate
        base_fee_allocated = cost * (quantity + base_fee) / owned
        break_even = allocated / (quantity * (1 - sell_rate))
        target = next((price for price, _ in targets if price > book.ask[0]), None)
        return dict(
            evidence="PRE_TRADE_ESTIMATE", fee_inclusive_allocation=budget, buy_quote=amount,
            buy_vwap=buy_cost / gross, buy_price_upper=evidence.execution_high,
            buy_quantity=gross, buy_fee_rate=buy_rate, buy_fee=buy_fee.total, buy_fee_asset=buy_fee.asset,
            net_acquired_btc=net, acquisition_cost=buy_cost, campaign_btc=owned, campaign_cost=cost,
            conservative_campaign_btc=projected_free, sell_quantity=quantity, sell_vwap=sell_gross / quantity,
            sell_gross=sell_gross, sell_fee_rate=sell_rate, sell_fee=sell_fee.total, sell_fee_asset=sell_fee.asset,
            sell_base_fee_allowance=base_fee, residual_btc=residual,
            residual_after_base_fee=residual - base_fee, residual_cost_basis=cost - allocated,
            base_fee_case=dict(immediate_quote_proceeds=sell_gross, expected_net_pnl=sell_gross - base_fee_allocated,
                               residual_cost_basis=cost - base_fee_allocated),
            allocated_sell_cost=allocated, expected_net_pnl=sell_net - allocated,
            indicative_residual_value=residual_mark, indicative_total_value=sell_net + residual_mark,
            immediate_quote_proceeds=sell_net, break_even_price=break_even,
            research_return_price=break_even * D("1.005"), cash_recovery_price=cost / (quantity * (1 - sell_rate)),
            target_status="TARGET_ESTABLISHED" if target is not None else "TARGET_NOT_ESTABLISHED",
            target_price=target, target_net_return=(target * quantity * (1 - sell_rate) - allocated) / allocated
            if target is not None else None,
        )


def collect_evidence(transport, session, *, wall, monotonic, live, checks, side=TradeSide.BUY,
                     owned_btc=D(0), book_policy=BookConsistencyPolicy(), check_exit=False,
                     buy_budget=None, sell_quantity=None, protected_btc=D(0), quote_reserve=D(0),
                     account_observer=None, existing_cost=D(0), targets=(), automated=False):
    if ((buy_budget is not None or check_exit) and side is not TradeSide.BUY
            or sell_quantity is not None and side is not TradeSide.SELL):
        raise ValueError("INVALID_PREFLIGHT_INTENT")
    budget = D(10) if buy_budget is None else decimal(buy_budget, positive=True)
    protected_btc = decimal(protected_btc)
    quote_reserve = decimal(quote_reserve)

    timings = {}
    if automated:
        checks["evidence_timing"] = timings

    def read(leg, *, signed=False):
        timing = {}

        def start():
            timing.update(start_ms=monotonic(), observed_ms=wall())

        start()
        try:
            if signed:
                return _response(*session.preflight_request(leg, guard=transport.check, pre_dispatch=start))
            return _public(transport, leg)
        finally:
            timing["completed_ms"] = monotonic()
            timings[leg.path] = timing

    observed_from, monotonic_from = wall(), monotonic()
    checks["validator"] = "symbol_filters"
    raw_symbol = read(PLAN[0])
    if (type(raw_symbol) is not dict or type(raw_symbol.get("symbols")) is not list
            or len(raw_symbol["symbols"]) != 1):
        raise ValueError("SYMBOL_OR_ACCOUNT_BLOCKED")
    public_info = parse_exchange_info(raw_symbol, api.PublicEnvironment.DEMO_PUBLIC)
    if not public_info.symbol_eligible or not public_info.baseline_filters_present or "MARKET" not in public_info.order_types:
        raise ValueError("SYMBOL_OR_ACCOUNT_BLOCKED")
    checks["symbol"] = "PASS"
    checks["validator"] = "execution_rules"
    rules = _rule(read(PLAN[1]))
    checks["execution_rules"] = "PASS"
    prefetched = {}
    if automated:
        for key, index in (("commission_schedule", 5), ("account_filters", 9)):
            checks["validator"] = key
            prefetched[index] = read(PLAN[index], signed=True)
    checks["validator"] = "account_balance"
    raw_account = read(PLAN[3], signed=True)
    account = parse_account(raw_account)
    if account.account_type != "SPOT" or account.can_trade is not True or "SPOT" not in account.permissions:
        raise ValueError("SYMBOL_OR_ACCOUNT_BLOCKED")
    if account_observer is not None:
        account_observer(account, timings[PLAN[3].path]["observed_ms"] if automated else observed_from)
    btc_balance = account.balance("BTC")
    if protected_btc and (btc_balance is None or btc_balance.total < protected_btc):
        raise ValueError("INSUFFICIENT_CAMPAIGN_INVENTORY")
    balance = account.balance("USDT")
    if side is TradeSide.BUY and (
        balance is None or balance.free < (D(9) if buy_budget is None else budget + quote_reserve)
    ):
        raise ValueError("INSUFFICIENT_BALANCE")
    checks["account_schema"] = "PASS"
    checks["validator"] = "commission_schedule"
    raw_fees = prefetched[5] if automated else read(PLAN[5], signed=True)
    schedule = parse_commission_schedule(raw_fees, expected_symbol="BTCUSDT",
                                         provenance=CommissionProvenance.RETRIEVAL_UNVERIFIED if live else CommissionProvenance.SYNTHETIC)
    with localcontext() as ctx:
        ctx.prec = 100
        raw_cap = sum(group.taker + group.buyer for group in (schedule.standard, schedule.special, schedule.tax))
        fee_inclusive = D(9) * (1 + raw_cap)
        sell_cap = sum(group.taker + group.seller for group in (schedule.standard, schedule.special, schedule.tax))
    checks["commission"] = "PASS"
    if side is TradeSide.BUY and buy_budget is None and fee_inclusive > budget:
        raise ValueError("CAMPAIGN_BUDGET")
    if side is TradeSide.BUY and buy_budget is None and balance.free < fee_inclusive:
        raise ValueError("INSUFFICIENT_BALANCE")
    checks["account_balance"] = "PASS"
    checks["validator"] = "open_orders"
    orders = _open_order_ids(read(PLAN[7], signed=True))
    checks["open_orders"] = "PASS"
    checks["validator"] = "account_filters"
    filters = prefetched[9] if automated else read(PLAN[9], signed=True)
    info, asset_limits = _account_filters(raw_symbol, filters)
    if info.permission_sets and any(not set(group).intersection(account.permissions) for group in info.permission_sets):
        raise ValueError("SYMBOL_OR_ACCOUNT_BLOCKED")
    if info.unsupported_filters:
        raise ValueError("SYMBOL_OR_ACCOUNT_BLOCKED")
    checks["account_filters_schema"] = "PASS"
    book_start, book_mono = wall(), monotonic()
    checks["validator"] = "reference_price"
    reference = read(PLAN[10])
    ticker_start = monotonic()
    checks["validator"] = "book_ticker"
    ticker = read(PLAN[11])
    ticker_end = monotonic()
    depth_start = monotonic()
    checks["validator"] = "book_depth"
    depth = read(PLAN[12])
    depth_end, book_end = monotonic(), wall()
    checks["validator"] = "book_collection_window"
    checks["observed_condition"] = {"age_ms": depth_end - book_mono, "wall_age_ms": book_end - book_start,
                                    "limit_ms": 2000}
    if not 0 <= depth_end - book_mono <= 2000 or not 0 <= book_end - book_start <= 2000:
        raise ValueError("INVALID_BOOK_EVIDENCE")
    checks["validator"] = "book_consistency"
    book = parse_book(ticker, depth, reference, ticker_timing=ObservationTiming(ticker_start, ticker_end),
                      depth_timing=ObservationTiming(depth_start, depth_end), now_ms=depth_end, wall_ms=book_end,
                      policy=book_policy, diagnostics=checks.setdefault("book_evidence", {}))
    checks["bid_ask"] = "PASS"
    checks["validator"] = "market_order_price_bounds"
    reference = book.ask[0] if side is TradeSide.BUY else book.bid[0]
    with localcontext() as ctx:
        ctx.prec = 100
        amount = D(9)
        if buy_budget is not None:
            amount = (budget / (1 + raw_cap)).quantize(
                D(1).scaleb(-info.quote_asset_precision), rounding=ROUND_DOWN,
            )
        if side is TradeSide.SELL:
            _, maximum, step = _quantity_limits(info)
            free_btc = btc_balance.free if btc_balance else D(0)
            spendable = min(owned_btc, max(D(0), free_btc - protected_btc))
            allowed = min(spendable / (1 + sell_cap), maximum)
            if sell_quantity is not None:
                allowed = min(allowed, decimal(sell_quantity, positive=True))
            amount = allowed // step * step
            if not amount:
                raise ValueError("INSUFFICIENT_CAMPAIGN_INVENTORY")
        low, high = _check_prices(book, info, side, amount, rules)
        base_upper = amount / low if side is TradeSide.BUY else amount
        quote_upper = amount if side is TradeSide.BUY else amount * max(high, book.reference_price or high)
        if (("USDT" in asset_limits and quote_upper > asset_limits["USDT"])
                or ("BTC" in asset_limits and base_upper > asset_limits["BTC"])):
            raise ValueError("MAX_ASSET_LIMIT")
    checks["depth_and_price_rules"] = "PASS"
    raw = raw_symbol["symbols"][0]
    evidence = MarketEvidence(info, account, book_start if automated else observed_from, reference, low, high, raw_cap,
                              sell_cap if side is TradeSide.SELL or check_exit or buy_budget is not None else D(0),
                              quote_order_qty_allowed=raw.get("quoteOrderQtyMarketAllowed") is True,
                              symbol_open_orders=len(orders), notional_price=book.reference_price)

    def validate():
        now = wall()
        mono = monotonic()
        if automated:
            for path, window in timings.items():
                limit = _AUTOMATED_AGE_MS[path]
                age = mono - window["start_ms"]
                wall_age = now - window["observed_ms"]
                window.update(age_ms=age, wall_age_ms=wall_age, limit_ms=limit)
                if not (0 <= age < limit and 0 <= wall_age < limit and abs(age - wall_age) <= 100):
                    checks["validator"] = "evidence_freshness"
                    checks["observed_condition"] = {"endpoint": path, **window}
                    raise ValueError("STALE_PREFLIGHT")
        checks["validator"] = "reference_and_book_freshness"
        checks["observed_condition"] = {"reference_age_ms": now - book.reference_ms if book.reference_ms is not None else None,
                                        "collection_age_ms": mono - monotonic_from, "limit_ms": 5000}
        if ((not automated and not 0 <= mono - monotonic_from < 5000)
                or (book.reference_ms is not None and not 0 <= now - book.reference_ms < 5000)):
            raise ValueError("STALE_PREFLIGHT")
        book.check_age(mono)
        checks["validator"] = "market_order_filters"
        if validate_market_order(side, amount, evidence, now_ms=now, budget=budget, owned_btc=owned_btc) != amount:
            raise ValueError("ORDER_PREFLIGHT_CHANGED")

    validate()
    if check_exit:
        checks["validator"] = "projected_sell"
        try:
            projection = _project_sell(
                evidence, book, rules, asset_limits, schedule, amount=amount, budget=budget,
                owned_btc=owned_btc, existing_cost=existing_cost, protected_btc=protected_btc,
                targets=targets, now_ms=wall(), round_trip=buy_budget is None,
            )
        except ValueError as error:
            checks["projected_sell_reason"] = str(error)
            raise ValueError("PROJECTED_EXIT_UNSELLABLE") from error
        if projection is not None:
            checks["entry_exit_projection"] = projection
        checks["projected_sell"] = "PASS"
    checks["fee_inclusive_order_validation"] = "PASS"
    return evidence, amount, validate


def _run(transport, credentials, *, wall, monotonic, live, checks=None, book_policy=BookConsistencyPolicy()):
    checks = {} if checks is None else checks
    session = DemoExecutionSession(None, credentials=credentials, server_time=lambda origin: _server_time(transport, origin),
                                   transport=transport, wall_ms=wall, monotonic_ms=monotonic)
    try:
        _, _, validate = collect_evidence(transport, session, wall=wall, monotonic=monotonic, live=live,
                                          checks=checks, book_policy=book_policy)
        status, response = session.preflight_request(TEST, guard=transport.check, pre_dispatch=validate)
        if status != 200 or response != {}:
            if type(response) is dict and response.get("code") == -1022:
                raise ValueError("INVALID_SIGNATURE")
            raise ValueError("ORDER_TEST_REJECTED")
        reason = "ORDER_TEST_ACCEPTED"
    except (ValueError, TypeError, KeyError, OverflowError, OSError) as error:
        reason = str(error) if str(error) in _VALIDATION_REASONS else "DEMO_PREFLIGHT_INVALID_RESPONSE"
    return dict(mode="AUTHORIZED_DEMO" if live else "OFFLINE_MOCK", reason=reason,
                attempts=transport.attempts, request_weight=transport.weight,
                request_limit=len(PLAN), weight_limit=WEIGHT, actual_order_submissions=0)


def run_authorized_preflight(grant: DemoHTTPSGrant, credential_file: Path, *, book_policy=BookConsistencyPolicy()):
    """Run the exact preflight plan after the CLI has consumed its approval."""
    if type(book_policy) is not BookConsistencyPolicy:
        raise DemoHTTPSFailure("INVALID_BOOK_POLICY")
    transport = DemoHTTPSTransport(grant)
    transport.check()
    if (grant.plan, grant.scopes, grant.max_requests, grant.max_weight) != (PLAN, _SCOPES, len(PLAN), WEIGHT):
        raise DemoHTTPSFailure("DEMO_PREFLIGHT_LOCKED")
    checks = {}
    try:
        credentials = load_demo_credentials_from_file(credential_file)
    except CredentialLoadError as error:
        report = dict(mode="AUTHORIZED_DEMO", reason=f"CREDENTIAL_{error.reason.value}", attempts=0,
                      request_weight=0, request_limit=len(PLAN), weight_limit=WEIGHT,
                      actual_order_submissions=0)
    else:
        report = _run(transport, credentials, wall=_wall_ms, monotonic=_monotonic_ms, live=True, checks=checks,
                      book_policy=book_policy)
    return report | {
        "checks": checks, "confirmed_http_responses": transport.confirmed_responses,
        "endpoint_counts": transport.endpoint_counts, "observed_rate_limit_headers": transport.observed_headers,
        "credential_load_attempts": 1,
        "order_test_attempts": transport.endpoint_counts.get("POST " + TEST.path, {}).get("attempts", 0),
        "cancellations": 0, "retries": 0, "fallbacks": 0,
    }


def _consume_receipt(approval_id, *, root, wall, monotonic, directory, digest):
    if type(approval_id) is not str or _APPROVAL_ID.fullmatch(approval_id) is None:
        raise DemoHTTPSFailure("DEMO_PREFLIGHT_LOCKED")
    vault = root / "data" / directory
    receipt = vault / f"{approval_id}.json"
    marker = vault / f"{approval_id}.used"
    try:
        if receipt.is_symlink() or not S_ISREG(receipt.stat().st_mode):
            raise ValueError
        with receipt.open("rb") as stream:
            raw = stream.read(2049)
        if len(raw) > 2048:
            raise ValueError
        data = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique_object, parse_constant=_invalid_constant)
        now, mono = wall(), monotonic()
        if (
            type(data) is not dict or data.keys() != {"approval_id", "scope", "issued_ms", "expires_ms"}
            or data["approval_id"] != approval_id or data["scope"] != digest
            or type(data["issued_ms"]) is not int or type(data["expires_ms"]) is not int
            or not 0 < data["issued_ms"] <= now < data["expires_ms"] <= data["issued_ms"] + _APPROVAL_TTL_MS
        ):
            raise ValueError
        # A failed load, failure mid-run or crash still spends the receipt.
        with marker.open("xb"):
            pass
    except FileExistsError:
        raise DemoHTTPSFailure("DEMO_PREFLIGHT_APPROVAL_USED") from None
    except (OSError, ValueError):
        raise DemoHTTPSFailure("DEMO_PREFLIGHT_LOCKED") from None
    return mono, mono + data["expires_ms"] - now


def _consume_approval(approval_id, *, root, wall, monotonic):
    activated, expires = _consume_receipt(approval_id, root=root, wall=wall, monotonic=monotonic,
                                          directory="demo-preflight-approvals", digest=SCOPE_DIGEST)
    return DemoHTTPSGrant(approval_id, expires, _SCOPES, PLAN, len(PLAN), WEIGHT, activated_ms=activated)


def _live(approval_id):
    try:
        grant = _consume_approval(approval_id, root=_ROOT, wall=_wall_ms, monotonic=_monotonic_ms)
    except DemoHTTPSFailure as error:
        return {"reason": str(error), "attempts": 0, "request_weight": 0, "credential_load_attempts": 0,
                "approval_consumed": False}, 2
    try:
        report = run_authorized_preflight(grant, _ROOT / ".env.demo-trade")
    except DemoHTTPSFailure:
        report = {"reason": "DEMO_PREFLIGHT_LOCKED", "attempts": 0, "request_weight": 0,
                  "credential_load_attempts": 0}
    report["approval_consumed"] = True
    return report, 0 if report["reason"] == "ORDER_TEST_ACCEPTED" else 1


class _OfflineVenue:
    now = 1_796_300_220_000

    def __init__(self):
        self.attempts = self.weight = 0

    def check(self):
        pass

    def public(self, path, params):
        from urllib.parse import urlencode
        from .providers.binance_demo_execution import SignedDemoRequest
        return self(SignedDemoRequest("GET", DEMO_PRIVATE_ORIGIN, path, urlencode(params), ""))

    def __call__(self, request):
        from urllib.parse import parse_qsl
        import re
        if self.attempts >= len(PLAN):
            raise DemoHTTPSFailure("REQUEST_BUDGET_EXHAUSTED")
        leg = PLAN[self.attempts]
        params = dict(parse_qsl(request.query))
        if leg.scope != "PUBLIC":
            if (
                not re.fullmatch(r"[a-f0-9]{64}", params.pop("signature", ""))
                or not params.pop("timestamp", "").isdigit() or params.pop("recvWindow", "") != "5000"
                or request.api_key != "offline-key"
            ):
                raise ValueError("INVALID_SIGNATURE")
        if (request.origin, request.method, request.endpoint, params) != (
            DEMO_PRIVATE_ORIGIN, leg.method, leg.path, dict(leg.params),
        ):
            raise ValueError("DEMO_PREFLIGHT_INVALID_RESPONSE")
        self.attempts += 1
        self.weight += leg.weight
        return 200, json.dumps(self.payload(leg.path)).encode()

    def payload(self, path):
        lot = dict(minQty="0.000001", maxQty="2", stepSize="0.000001")
        rates = dict(maker="0", taker="0", buyer="0", seller="0")
        return {
            TIME.path: {"serverTime": self.now},
            TEST.path: {},
            "/api/v3/exchangeInfo": {"symbols": [dict(
                symbol="BTCUSDT", status="TRADING", baseAsset="BTC", quoteAsset="USDT",
                baseAssetPrecision=6, quoteAssetPrecision=6, isSpotTradingAllowed=True,
                quoteOrderQtyMarketAllowed=True, orderTypes=["MARKET"], permissions=["SPOT"], filters=[
                    dict(filterType="PRICE_FILTER", minPrice="0", maxPrice="0", tickSize="0.01"),
                    dict(filterType="LOT_SIZE", **lot), dict(filterType="MARKET_LOT_SIZE", **lot),
                    dict(filterType="MIN_NOTIONAL", minNotional="7.1", applyToMarket=True, avgPriceMins=5),
                ],
            )], "exchangeFilters": [], "assetFilters": [], "rateLimits": []},
            "/api/v3/executionRules": {"symbolRules": [{"symbol": "BTCUSDT", "rules": [
                dict(ruleType="PRICE_RANGE", bidLimitMultDown="0.95", bidLimitMultUp="1.05"),
            ]}]},
            "/api/v3/account": dict(accountType="SPOT", canTrade=True, canDeposit=False, canWithdraw=False,
                                    permissions=["SPOT"], updateTime=self.now,
                                    balances=[dict(asset="USDT", free="10", locked="0")]),
            "/api/v3/account/commission": dict(
                symbol="BTCUSDT", standardCommission=rates | {"taker": "0.001"},
                specialCommission=rates, taxCommission=rates,
                discount=dict(enabledForAccount=False, enabledForSymbol=False, discountAsset="BNB", discount="0"),
            ),
            "/api/v3/openOrders": [],
            "/api/v3/myFilters": dict(symbolFilters=[], exchangeFilters=[], assetFilters=[], rateLimits=[]),
            "/api/v3/referencePrice": dict(symbol="BTCUSDT", referencePrice="10000", timestamp=self.now),
            "/api/v3/ticker/bookTicker": dict(symbol="BTCUSDT", bidPrice="9999", bidQty="1", askPrice="10000", askQty="1"),
            "/api/v3/depth": dict(lastUpdateId=5, bids=[["9999", "1"]], asks=[["10000", "1"]]),
        }[path]


def dry_run(venue=None):
    venue = _OfflineVenue() if venue is None else venue
    credentials = DemoCredentials(method=AuthenticationMethod.HMAC_SHA256, api_key="offline-key", secret="offline-secret")
    return _run(venue, credentials, wall=lambda: venue.now, monotonic=lambda: 0, live=False)


def main():
    parser = argparse.ArgumentParser(description="Offline Spot Demo preflight rehearsal")
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--dry-run", action="store_true")
    mode.add_argument("--live", action="store_true", help="Reserved for the separately authorized MVP-05A.2 gate")
    parser.add_argument("--approval-id", help="ID of the locally recorded one-use approval receipt")
    args = parser.parse_args()
    if args.live:
        report, code = _live(args.approval_id)
        print(json.dumps(report))
        return code
    if args.approval_id is not None:
        parser.error("--approval-id requires --live")
    report = dry_run()
    print(json.dumps(report))
    return 0 if report["reason"] == "ORDER_TEST_ACCEPTED" else 1


if __name__ == "__main__":
    raise SystemExit(main())
