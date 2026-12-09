from dataclasses import replace
from decimal import Decimal as D
from urllib.parse import parse_qs
from threading import Event, Thread

import json
import pytest

from test_demo_uat import no_exchange_transport
from test_binance_symbols import payload
from trading_bot.market.demo_orders import MarketEvidence, TradeSide, validate_market_order
from trading_bot.providers import binance_public as api
from trading_bot.providers.binance_account import parse_account
from trading_bot.providers.binance_auth import AuthenticationMethod, DemoCredentials, HmacSha256Signer
from trading_bot.providers.binance_demo_execution import DemoExecutionSession, ExecutionJournal, OfflineExecutionApproval
from trading_bot.providers.binance_symbols import parse_exchange_info

NOW = 1796610000000


@pytest.fixture
def evidence(payload):
    row = payload["symbols"][0]
    row["filters"] = [f for f in row["filters"] if f["filterType"] in (
        "PRICE_FILTER", "LOT_SIZE", "MARKET_LOT_SIZE", "MIN_NOTIONAL", "NOTIONAL",
    )]
    lot, market = row["filters"][1:3]
    lot.update(minQty="0.00001", maxQty="2", stepSize="0.00001")
    market.update(minQty="0.00001", stepSize="0.00001")
    payload["assetFilters"] = []
    payload["exchangeFilters"] = []
    info = parse_exchange_info(payload, api.PublicEnvironment.DEMO_PUBLIC)
    account = parse_account({
        "accountType": "SPOT", "canTrade": True, "canDeposit": False, "canWithdraw": False,
        "updateTime": NOW, "permissions": ["SPOT"],
        "balances": [{"asset": "USDT", "free": "100", "locked": "0"},
                     {"asset": "BTC", "free": "5", "locked": "0"}],
    })
    return MarketEvidence(info, account, NOW, D(10000), D(9990), D(10010), D(".001"), D(".001"),
                          quote_order_qty_allowed=True)


class Exchange:
    def __init__(self):
        self.times = []
        self.calls = []
        self.orders = {}
        self.status = {}
        self.unknown = False
        self.fee_asset = "BTC"
        self.invalid_fill = False
        self.rejected = False
        self.buy_fee = "0.000001"

    def time(self, origin):
        assert origin == "https://demo-api.binance.com"
        self.times.append(origin)
        return NOW

    def send(self, request):
        assert request.origin == "https://demo-api.binance.com"
        self.calls.append(request)
        fields = {k: v[0] for k, v in parse_qs(request.query).items()}
        if request.endpoint.endswith("/test"):
            return 200, b"{}"
        if request.method == "POST":
            if self.rejected:
                return 400, b'{"code":-1013}'
            tag = fields["newClientOrderId"]
            side = fields["side"]
            quantity = fields.get("quantity", "0.0009")
            self.orders[tag] = (side, quantity, str(D(quantity) * 10000), len(self.orders) + 1)
            if self.unknown:
                raise TimeoutError("sensitive transport diagnostic")
        if request.endpoint.endswith("/openOrders"):
            return 200, b"[]"
        if request.endpoint.endswith("/myTrades"):
            key = int(fields["orderId"])
            side, qty, quote, _ = next(x for x in self.orders.values() if x[3] == key)
            if self.status.get(side) == "PARTIALLY_FILLED":
                qty, quote = str(D(qty) / 2), str(D(quote) / 2)
            fee = self.buy_fee if side == "BUY" else "0.01"
            return 200, json.dumps([dict(symbol="BTCUSDT", orderId=key, id=key, price="10000",
                                         qty=qty, quoteQty="1" if self.invalid_fill else quote,
                                         commission=fee, commissionAsset=self.fee_asset if side == "BUY" else "USDT",
                                         isBuyer=side == "BUY", isMaker=False)]).encode()
        tag = fields.get("origClientOrderId", fields.get("newClientOrderId"))
        side, qty, quote, key = self.orders[tag]
        state = self.status.get(side, "FILLED")
        executed = str(D(qty) / 2) if state == "PARTIALLY_FILLED" else qty
        cumulative = str(D(quote) / 2) if state == "PARTIALLY_FILLED" else quote
        return 200, json.dumps(dict(symbol="BTCUSDT", side=side, type="MARKET", clientOrderId=tag, orderId=key,
                                    status=state, origQty=qty, executedQty=executed,
                                    cummulativeQuoteQty=cumulative)).encode()


@pytest.fixture
def setup(tmp_path):
    exchange = Exchange()
    journal = ExecutionJournal(tmp_path / "execution.sqlite3")
    auth = OfflineExecutionApproval("fixture", 0, 1000)
    creds = DemoCredentials(method=AuthenticationMethod.HMAC_SHA256, api_key="fixture-key", secret="fixture-secret")

    def make(approval=auth):
        return DemoExecutionSession(journal, approval=approval, credentials=creds, server_time=exchange.time,
                                    transport=exchange.send, monotonic_ms=lambda: 10, wall_ms=lambda: NOW)

    return exchange, journal, auth, creds, make


def test_exact_signed_requests_full_roundtrip_and_residual(setup, evidence):
    exchange, _, _, creds, make = setup
    session = make()
    test_id = session.test_order(TradeSide.BUY, D(9), evidence)
    buy = session.submit(TradeSide.BUY, D(9), evidence)
    assert buy.client_id != test_id and not buy.reconciled
    assert session.reconcile(buy.client_id).reconciled
    assert session.report()["residual_btc"] == D(".000899")
    sell = session.submit(TradeSide.SELL, D("5"), evidence)
    assert sell.amount == D(".00089") and sell.client_id != buy.client_id
    assert session.reconcile(sell.client_id).reconciled
    final = session.report()
    assert final["quote_spent"] == 9 and final["quote_received"] == D("8.89")
    assert final["fees"] == {"BTC": D(".000001"), "USDT": D(".01")}
    assert final["residual_btc"] == D(".000009") and not final["closed"]
    assert final["remaining_capital"] == D("9.89")
    assert abs(final["realized_pnl"] - D("-0.019899888765294772")) < D("1e-17")
    assert session.open_orders() == ()
    signed = exchange.calls[1]
    expected = HmacSha256Signer(creds).sign(
        (("symbol", "BTCUSDT"), ("side", "BUY"), ("type", "MARKET"), ("quoteOrderQty", "9"),
         ("newClientOrderId", buy.client_id), ("newOrderRespType", "FULL")), timestamp_ms=NOW-2,
    )
    assert signed.query == expected.query_string
    assert exchange.calls[2].method == "GET" and "origClientOrderId=" + buy.client_id in exchange.calls[2].query
    sell_request = next(req for req in exchange.calls if "side=SELL" in req.query)
    assert "quantity=0.00089" in sell_request.query and "quoteOrderQty" not in sell_request.query
    assert len(exchange.times) == len(exchange.calls) == 8
    assert all("fixture" not in repr(req) and "signature=" not in repr(req) for req in exchange.calls)


def test_timeout_journal_is_durable_and_no_duplicate_after_restart(setup, evidence):
    exchange, journal, _, _, make = setup
    exchange.unknown = True

    def intercept(request):
        assert journal.orders()[0].status == "UNKNOWN"
        return exchange.send(request)

    session = make()
    session._transport = intercept
    order = session.submit(TradeSide.BUY, D(9), evidence)
    assert order.status == "UNKNOWN"
    restarted = make()
    for side in TradeSide:
        with pytest.raises(ValueError, match="UNRESOLVED_EXECUTION"):
            restarted.submit(side, D(9), evidence)
    assert len(exchange.calls) == 1
    assert restarted.reconcile(order.client_id).status == "FILLED"
    with pytest.raises(ValueError, match="ORDER_SLOT_UNAVAILABLE"):
        restarted.submit(TradeSide.BUY, D(9), evidence)


def test_partial_fill_blocks_sell_and_mismatch_preserves_prior(setup, evidence):
    exchange, journal, _, _, make = setup
    exchange.status["BUY"] = "PARTIALLY_FILLED"
    session = make()
    buy = session.submit(TradeSide.BUY, D(9), evidence)
    partial = session.reconcile(buy.client_id)
    assert partial.executed == D(".00045") and not partial.reconciled
    with pytest.raises(ValueError, match="UNRESOLVED_EXECUTION"):
        session.submit(TradeSide.SELL, D(".0001"), evidence)
    exchange.status["BUY"] = "FILLED"
    exchange.invalid_fill = True
    with pytest.raises(ValueError, match="FILL_TOTAL_MISMATCH"):
        session.reconcile(buy.client_id)
    assert journal.orders() == (partial,)


def test_definite_rejection_consumes_buy_slot(setup, evidence):
    exchange, _, _, _, make = setup
    exchange.rejected = True
    session = make()
    order = session.submit(TradeSide.BUY, D(9), evidence)
    assert order.status == "REJECTED" and order.reconciled
    with pytest.raises(ValueError, match="ORDER_SLOT_UNAVAILABLE"):
        session.submit(TradeSide.BUY, D(9), evidence)
    with pytest.raises(ValueError, match="INSUFFICIENT_CAMPAIGN_INVENTORY"):
        session.submit(TradeSide.SELL, D(".1"), evidence)


def test_third_asset_fee_leaves_pnl_unresolved(setup, evidence):
    exchange, _, _, _, make = setup
    exchange.fee_asset = "BNB"
    session = make()
    buy = session.submit(TradeSide.BUY, D(9), evidence)
    session.reconcile(buy.client_id)
    sell = session.submit(TradeSide.SELL, D(".0009"), evidence)
    session.reconcile(sell.client_id)
    report = session.report()
    assert report["fees"]["BNB"] == D(".000001") and report["unvalued_fees"]
    assert report["realized_pnl"] is None and not report["closed"]


@pytest.mark.parametrize("changes", [
    None, {"origin": "https://api.binance.com"}, {"expires_ms": 10}, {"budget": D(11)},
    {"symbol": "ETHUSDT"}, {"allowed_operations": ("open",)},
])
def test_default_or_invalid_authorization_never_calls_transport(setup, evidence, changes):
    exchange, journal, auth, _, make = setup
    with pytest.raises(ValueError, match="EXECUTION_LOCKED"):
        make(None if changes is None else replace(auth, **changes)).submit(TradeSide.BUY, D(9), evidence)
    assert not exchange.times and not exchange.calls and not journal.orders()


@pytest.mark.parametrize(("case", "reason"), [
    ("production", "SYMBOL_OR_ACCOUNT_BLOCKED"), ("balance", "INSUFFICIENT_BALANCE"),
    ("precision", "QUOTE_PRECISION"), ("notional", "MIN_NOTIONAL"), ("budget", "CAMPAIGN_BUDGET"),
    ("quantity", "INVALID_DECIMAL"), ("stale", "STALE_PREFLIGHT"),
    ("quote_permission", "QUOTE_ORDER_QTY_UNVERIFIED"),
])
def test_validation_failures_before_wire(setup, evidence, case, reason):
    exchange, _, _, _, make = setup
    amount = D(9)
    if case == "production":
        evidence = replace(evidence, symbol=replace(evidence.symbol, environment=api.PublicEnvironment.PRODUCTION_PUBLIC))
    elif case == "balance":
        evidence = replace(evidence, account=replace(evidence.account, balances=()))
    elif case == "precision":
        amount = D("9.0000001")
    elif case == "notional":
        amount = D(6)
    elif case == "budget":
        amount = D(10)
    elif case == "quantity":
        amount = D(0)
    elif case == "stale":
        evidence = replace(evidence, observed_ms=NOW-5001)
    else:
        evidence = replace(evidence, quote_order_qty_allowed=False)
    with pytest.raises(ValueError, match=reason):
        make().submit(TradeSide.BUY, amount, evidence)
    assert not exchange.calls and not exchange.times


def test_persistent_request_budget_and_scope(setup, evidence):
    exchange, _, auth, _, make = setup
    bounded = replace(auth, max_operations=2)
    order = make(bounded).submit(TradeSide.BUY, D(9), evidence)
    with pytest.raises(ValueError, match="REQUEST_BUDGET_EXHAUSTED"):
        make(bounded).reconcile(order.client_id)
    with pytest.raises(ValueError, match="JOURNAL_SCOPE_MISMATCH"):
        make(replace(bounded, campaign_id="other")).reconcile(order.client_id)
    assert len(exchange.calls) == 1


def test_sell_respects_available_balance_and_combined_step(evidence):
    balances = tuple(replace(b, free=D(".000805")) if b.asset == "BTC" else b for b in evidence.account.balances)
    data = replace(evidence, account=replace(evidence.account, balances=balances))
    assert validate_market_order(TradeSide.SELL, D(1), data, now_ms=NOW, budget=D(10), owned_btc=D(".0009")) == D(".00080")


def test_reconciled_sell_can_close_when_no_residual_exists(setup, evidence):
    exchange, _, _, _, make = setup
    exchange.buy_fee = "0"
    session = make()
    buy = session.submit(TradeSide.BUY, D(9), evidence)
    session.reconcile(buy.client_id)
    sell = session.submit(TradeSide.SELL, D(".0009"), replace(evidence, sell_base_fee_rate_cap=D(0)))
    session.reconcile(sell.client_id)
    report = session.report()
    assert report["closed"] and report["residual_btc"] == 0
    assert report["realized_pnl"] == D("-.01")


def test_simultaneous_submit_cannot_send_second_buy(setup, evidence):
    exchange, _, _, _, make = setup
    entered, release = Event(), Event()

    def held(request):
        entered.set()
        assert release.wait(5)
        return exchange.send(request)

    first = make()
    first._transport = held
    output = []
    worker = Thread(target=lambda: output.append(first.submit(TradeSide.BUY, D(9), evidence)))
    worker.start()
    try:
        assert entered.wait(5)
        with pytest.raises(ValueError, match="UNRESOLVED_EXECUTION"):
            make().submit(TradeSide.BUY, D(9), evidence)
    finally:
        release.set()
        worker.join(5)
    assert len(output) == len(exchange.calls) == 1


def test_expiration_before_dispatch_keeps_intent_and_sends_no_order(setup, evidence):
    exchange, journal, auth, creds, _ = setup
    now = 10

    def time(origin):
        nonlocal now
        now = 1000
        return exchange.time(origin)

    session = DemoExecutionSession(journal, approval=auth, credentials=creds, server_time=time,
                                   transport=exchange.send, monotonic_ms=lambda: now,
                                   wall_ms=lambda: NOW+now)
    order = session.submit(TradeSide.BUY, D(9), evidence)
    assert order.status == "UNKNOWN" and journal.orders() == (order,)
    assert len(exchange.times) == 1 and not exchange.calls
