from dataclasses import replace
from decimal import Decimal as D, localcontext
import json
import sqlite3
from threading import Event, Thread
from urllib.parse import parse_qs

import pytest

from test_demo_execution import NOW, evidence
from test_binance_symbols import payload
from test_demo_uat import no_exchange_transport
from trading_bot.market.demo_orders import (
    CampaignCommitment, CampaignPolicy, CampaignState as State, Fill, Order, OrderPurpose as Purpose, TradeSide,
    campaign_ledger,
)
from trading_bot.providers.binance_auth import AuthenticationMethod, DemoCredentials
from trading_bot.providers.binance_demo_execution import (
    CampaignExecutionApproval, DemoExecutionSession, ExecutionJournal, OfflineRecoveryApproval,
    OFFLINE_RESEARCH_CAMPAIGN_POLICY,
)


POLICY = CampaignPolicy("research-v1", D(100), D(80), D(20), tuple(map(D, (10, 10, 15, 20, 25))), 4, 3)
APPROVAL = CampaignExecutionApproval("campaign-a", 0, 1000, budget=D(100), max_operations=120,
                                     max_buy_submissions=5, max_sell_submissions=4, max_reconciliation_reads=30)


class Venue:
    def __init__(self):
        self.calls = []
        self.orders = {}
        self.price = D(10000)
        self.fee = D(0)
        self.fee_asset = "USDT"
        self.state = "FILLED"
        self.timeout = False
        self.duplicate = False
        self.conflict = False
        self.trade_id = None

    def send(self, request):
        assert request.origin == "https://demo-api.binance.com"
        self.calls.append(request)
        params = {key: items[0] for key, items in parse_qs(request.query).items()}
        if request.endpoint.endswith("/test"):
            return 200, b"{}"
        if request.method == "POST":
            order_id = len(self.orders) + 1
            quantity = D(params["quoteOrderQty"]) / self.price if "quoteOrderQty" in params else D(params["quantity"])
            client_id = params["newClientOrderId"]
            order = dict(symbol="BTCUSDT", clientOrderId=client_id, orderId=order_id, type="MARKET",
                         side=params["side"], origQty=str(quantity), status="NEW", executedQty="0",
                         cummulativeQuoteQty="0")
            self.orders[client_id] = [order, [], self.price]
            if self.state != "NEW":
                executed = quantity / 2 if self.state == "PARTIALLY_FILLED" else quantity
                self.fill(client_id, executed, self.state, fee=self.fee, asset=self.fee_asset)
            if self.timeout:
                raise TimeoutError("fixture")
        if request.endpoint.endswith("/myTrades"):
            trades = next(item[1] for item in self.orders.values() if item[0]["orderId"] == int(params["orderId"]))
            if self.duplicate:
                trades = [*trades, trades[0] | ({"commission": "0.01"} if self.conflict else {})]
            return 200, json.dumps(list(reversed(trades))).encode()
        client_id = params.get("newClientOrderId") or params["origClientOrderId"]
        return 200, json.dumps(self.orders[client_id][0]).encode()

    def fill(self, client_id, qty, status, *, fee=D(0), asset="USDT"):
        order, fills, price = self.orders[client_id]
        slot = order["orderId"] * 10 + len(fills) if self.trade_id is None else self.trade_id
        quote = qty * price
        fills.append(dict(symbol="BTCUSDT", orderId=order["orderId"], id=slot, isBuyer=order["side"] == "BUY",
                          isMaker=False, price=str(price), qty=str(qty), quoteQty=str(quote),
                          commission=str(fee), commissionAsset=asset))
        order.update(status=status, executedQty=str(D(order["executedQty"]) + qty),
                     cummulativeQuoteQty=str(D(order["cummulativeQuoteQty"]) + quote))


@pytest.fixture
def setup(tmp_path, request):
    venue = Venue()
    path = tmp_path / "campaign.sqlite3"
    journal = ExecutionJournal(path)
    journal.create_campaign("campaign-a", getattr(request, "param", POLICY))
    clocks = {"ms": 10, "wall": NOW}
    creds = DemoCredentials(method=AuthenticationMethod.HMAC_SHA256, api_key="fixture-key", secret="fixture-secret")

    def time(origin):
        assert origin == APPROVAL.origin
        return NOW

    def make(approval=APPROVAL, *, recovery=None, sender=venue.send):
        return DemoExecutionSession(ExecutionJournal(path), approval=approval, recovery_approval=recovery,
                                    credentials=creds, server_time=time, transport=sender,
                                    monotonic_ms=lambda: clocks["ms"], wall_ms=lambda: clocks["wall"])

    return venue, journal, clocks, make


def submit(session, purpose, amount, e, label):
    return session.submit(purpose.side, D(amount), e, purpose=purpose, intent_id=label)


def market(evidence, price, *, fee="0.002"):
    value = D(price)
    return replace(evidence, reference_price=value, execution_low=value-1, execution_high=value+1,
                   buy_quote_fee_rate_cap=D(fee), sell_base_fee_rate_cap=D(0))


def test_december_8_demo_fills_preserve_fee_adjusted_residual_cost():
    buy = Fill(374444747, 89545135328, TradeSide.BUY, D("47136.83"), D("0.00019000"),
               D("8.95599770"), D("0.00000019"), "BTC", False, 1796695933910)
    sell = Fill(374444889, 89545157383, TradeSide.SELL, D("47155.17"), D("0.00018000"),
                D("8.48793060"), D("0.00848793"), "USDT", False, 1796695940619)
    buy_order = Order("reference-buy", buy.side, D(9), "FILLED", buy.order_id,
                      buy.base, buy.quote, (buy,), True)
    sell_order = Order("reference-sell", sell.side, sell.base, "FILLED", sell.order_id,
                       sell.base, sell.quote, (sell,), True)
    ledger = campaign_ledger((
        CampaignCommitment(buy_order, "reference-entry", Purpose.INITIAL_BUY, D("9.009")),
        CampaignCommitment(sell_order, "reference-exit", Purpose.FINAL_TP_SELL, D("0.00018018")),
    ), OFFLINE_RESEARCH_CAMPAIGN_POLICY)

    assert sell.price > buy.price
    assert ledger["gross_btc_bought"] == D("0.00019000")
    assert ledger["net_btc_bought"] == D("0.00018981")
    assert ledger["quote_spent"] == D("8.95599770")
    assert ledger["gross_sell_proceeds"] == D("8.48793060")
    assert ledger["quote_received"] == D("8.47944267")
    assert ledger["allocated_sell_cost_basis"].quantize(D("0.00000001")) == D("8.49312252")
    assert ledger["realized_pnl"].quantize(D("0.00000001")) == D("-0.01367985")
    assert ledger["residual_btc"] == D("0.00000981")
    assert ledger["remaining_cost_basis"].quantize(D("0.00000001")) == D("0.46287518")
    assert ledger["allocated_sell_cost_basis"] + ledger["remaining_cost_basis"] == ledger["quote_spent"]
    assert ledger["locked_proceeds"] == ledger["quote_received"]
    assert ledger["state"] is State.PARTIAL_EXIT


def test_integrated_buy_dca_partial_tp_final_sell(setup, evidence):
    venue, journal, _, make = setup
    session = make()
    assert session.report()["state"] is State.PLANNED
    venue.fee, venue.fee_asset = D(".00001"), "BTC"
    first = submit(session, Purpose.INITIAL_BUY, "8", market(evidence, 10000), "first")
    assert session.report()["pending_buy_quote"] == D("8.016")
    assert session.report()["residual_btc"] == 0
    session.reconcile(first.client_id)

    venue.price, venue.fee, venue.fee_asset = D(9000), D(".01"), "USDT"
    dca = submit(session, Purpose.DCA_BUY, "9", market(evidence, 9000), "dca")
    session.reconcile(dca.client_id)
    report = session.report()
    assert report["state"] is State.ACTIVE and report["filled_buy_entries"] == 2
    assert report["residual_btc"] == D(".00179") and report["quote_spent"] == D("17.01")
    with localcontext() as ctx:
        ctx.prec = 70
        assert abs(report["average_buy_cost"] - D("17.01") / D(".00179")) < D("1e-65")

    venue.price, venue.fee = D(11000), D(".02")
    tp = submit(session, Purpose.PARTIAL_TP_SELL, ".00070", market(evidence, 11000), "tp")
    assert session.report()["reserved_sell_btc"] == D(".00070")
    session.reconcile(tp.client_id)
    report = journal.campaign_report()
    assert report["state"] is State.PARTIAL_EXIT and report["locked_proceeds"] == D("7.68")
    assert report["available_buy_quote"] == D("62.99") and report["residual_btc"] == D(".00109")
    assert report["remaining_capital"] == D("82.99") and report["settled_cash"] == D("90.67")
    with localcontext() as ctx:
        ctx.prec = 60
        assert abs(report["realized_pnl"] - (D("7.68") - D("17.01") * D(".00070") / D(".00179"))) < D("1e-55")
    with pytest.raises(ValueError, match="BUY_AFTER_EXIT"):
        submit(session, Purpose.DCA_BUY, "8", market(evidence, 11000), "blocked")

    venue.price, venue.fee = D(12000), D(".03")
    final = submit(make(), Purpose.FINAL_TP_SELL, ".00109", market(evidence, 12000), "final")
    make().reconcile(final.client_id)
    result = journal.campaign_report()
    assert result["state"] is State.CLOSED and result["closed"]
    assert result["realized_pnl"] == D("3.72") and result["residual_btc"] == 0
    assert result["fees"] == {"BTC": D(".00001"), "USDT": D(".06")}
    assert result["released_proceeds"] == D("20.73") and result["locked_proceeds"] == 0
    assert result["remaining_capital"] == D("82.99") and result["settled_cash"] == D("103.72")
    assert result["pending_buy_quote"] == result["reserved_sell_btc"] == 0
    assert len(result["orders"]) == 4
    with journal.transaction() as db:
        assert db.execute("SELECT lifecycle FROM campaign_policy").fetchone() == ("CLOSED",)


def test_partial_unknown_recovery_and_restart(setup, evidence):
    venue, journal, clocks, make = setup
    venue.state, venue.timeout = "PARTIALLY_FILLED", True
    session = make()
    order = submit(session, Purpose.INITIAL_BUY, "9", market(evidence, 10000), "initial")
    assert order.status == "UNKNOWN"
    initial = journal.campaign_report()
    assert initial["state"] is State.RECONCILIATION_REQUIRED and initial["pending_buy_quote"] == D("9.018")
    assert make().report()["commitments"] == initial["commitments"]
    clocks["ms"] = 1001
    with pytest.raises(ValueError, match="EXECUTION_LOCKED"):
        make().reconcile(order.client_id)
    with pytest.raises(ValueError, match="RECOVERY_LOCKED"):
        make(None).recover(order.client_id)
    recovery = OfflineRecoveryApproval("recover_1", "campaign-a", (order.client_id,), 1001, 2000)
    with pytest.raises(ValueError, match="RECOVERY_SCOPE_MISMATCH"):
        make(None, recovery=replace(recovery, campaign_id="other")).recover(order.client_id)
    recovering = make(None, recovery=recovery)
    with pytest.raises(ValueError, match="EXECUTION_LOCKED"):
        submit(recovering, Purpose.DCA_BUY, "9", market(evidence, 10000), "blocked")
    partial = recovering.recover(order.client_id)
    assert partial.status == "PARTIALLY_FILLED" and not partial.reconciled
    assert recovering.report()["pending_buy_quote"] == D("4.518")
    assert recovering.report()["buy_entry_count"] == recovering.report()["filled_buy_entries"] == 1
    venue.fill(order.client_id, D(".00045"), "FILLED")
    done = make(None, recovery=recovery).recover(order.client_id)
    assert done.reconciled and done.executed == D(".0009")
    count = len(venue.calls)
    assert make(None, recovery=recovery).recover(order.client_id) == done and len(venue.calls) == count
    assert journal.campaign_report()["pending_buy_quote"] == 0
    assert all(req.method == "GET" for req in venue.calls[1:])
    with journal.transaction() as db:
        assert db.execute("SELECT count FROM recovery_grants WHERE grant_id='recover_1'").fetchone() == (4,)
        assert db.execute("SELECT COUNT(*) FROM trade_identity").fetchone() == (2,)


def test_duplicate_and_conflicting_fills_do_not_double_apply(setup, evidence):
    venue, journal, _, make = setup
    session = make()
    venue.duplicate = True
    first = submit(session, Purpose.INITIAL_BUY, "9", market(evidence, 10000), "initial")
    assert len(session.reconcile(first.client_id).fills) == 1
    venue.conflict = True
    second = submit(session, Purpose.DCA_BUY, "9", market(evidence, 10000), "dca")
    with pytest.raises(ValueError, match="CONFLICTING_TRADE_ID"):
        session.reconcile(second.client_id)
    assert journal.campaign_report()["quote_spent"] == 9
    venue.duplicate = venue.conflict = False
    assert session.reconcile(second.client_id).reconciled
    assert journal.campaign_report()["quote_spent"] == 18


def test_cross_order_trade_identity_is_unique(setup, evidence):
    venue, journal, _, make = setup
    session = make()
    venue.trade_id = 91
    first = submit(session, Purpose.INITIAL_BUY, "9", market(evidence, 10000), "initial")
    session.reconcile(first.client_id)
    second = submit(session, Purpose.DCA_BUY, "9", market(evidence, 10000), "dca")
    with pytest.raises(ValueError, match="CONFLICTING_TRADE_ID"):
        session.reconcile(second.client_id)
    assert journal.campaign_report()["quote_spent"] == 9


def test_sell_reservations_prevent_oversell_and_include_fee(setup, evidence):
    venue, _, _, make = setup
    session = make()
    first = submit(session, Purpose.INITIAL_BUY, "9", market(evidence, 10000), "initial")
    session.reconcile(first.client_id)
    venue.state = "NEW"
    reserve_market = replace(market(evidence, 10000), sell_base_fee_rate_cap=D(".001"))
    tp = submit(session, Purpose.PARTIAL_TP_SELL, ".00080", reserve_market, "tp")
    assert tp.status == "NEW"
    assert session.report()["reserved_sell_btc"] == D(".00080080")
    with pytest.raises(ValueError, match="MIN_NOTIONAL"):
        submit(session, Purpose.PARTIAL_TP_SELL, ".00080", reserve_market, "second-tp")
    with pytest.raises(ValueError, match="UNRESOLVED_SELL"):
        submit(session, Purpose.RISK_EXIT, ".00009", reserve_market, "exit")
    assert len([r for r in venue.calls if r.method == "POST"]) == 2
    venue.orders[tp.client_id][0]["status"] = "CANCELED"
    assert session.reconcile(tp.client_id).reconciled
    assert session.report()["reserved_sell_btc"] == 0


def test_campaign_and_intents_isolation_buy_limit_and_order_test(setup, evidence):
    _, journal, _, make = setup
    e = market(evidence, 10000)
    session = make(replace(APPROVAL, max_buy_submissions=1))
    session.test_order(TradeSide.BUY, D(9), e, purpose=Purpose.INITIAL_BUY, intent_id="dry_run")
    assert session.report()["buy_entry_count"] == 0
    first = submit(session, Purpose.INITIAL_BUY, "9", e, "initial")
    session.reconcile(first.client_id)
    with pytest.raises(ValueError, match="DUPLICATE_INTENT"):
        submit(session, Purpose.DCA_BUY, "9", e, "initial")
    with pytest.raises(ValueError, match="BUY_ENTRY_LIMIT"):
        submit(session, Purpose.DCA_BUY, "9", e, "next")
    with pytest.raises(ValueError, match="CAMPAIGN_SCOPE_MISMATCH"):
        journal.create_campaign("other", POLICY)
    with pytest.raises(ValueError, match="CAMPAIGN_SCOPE_MISMATCH"):
        submit(make(replace(APPROVAL, campaign_id="other")), Purpose.DCA_BUY, "9", e, "next")


def test_exposure_reserve_and_concurrent_commitments(tmp_path, evidence):
    policy = CampaignPolicy("tight", D(100), D(20), D(80), (D(10), D(15), D(15)), 2, 2)
    journal = ExecutionJournal(tmp_path / "tight.sqlite3")
    journal.create_campaign("campaign-a", policy)
    venue = Venue()
    credentials = DemoCredentials(method=AuthenticationMethod.HMAC_SHA256, api_key="fixture", secret="fixture")
    entered, release = Event(), Event()

    def make(sender):
        return DemoExecutionSession(journal, approval=APPROVAL, credentials=credentials,
                                    server_time=lambda _: NOW, transport=sender,
                                    monotonic_ms=lambda: 10, wall_ms=lambda: NOW)

    first_session = make(venue.send)
    e = market(evidence, 10000)
    with pytest.raises(ValueError, match="CAMPAIGN_BUDGET"):
        submit(first_session, Purpose.INITIAL_BUY, "10", e, "fee-over")
    first = submit(first_session, Purpose.INITIAL_BUY, "9", e, "initial")
    first_session.reconcile(first.client_id)
    assert first_session.report()["available_buy_quote"] == D(11)
    with pytest.raises(ValueError, match="CAMPAIGN_BUDGET"):
        submit(first_session, Purpose.DCA_BUY, "11", e, "cap")

    venue.state = "NEW"

    def held(req):
        entered.set()
        assert release.wait(5)
        return venue.send(req)

    worker = Thread(target=lambda: submit(make(held), Purpose.DCA_BUY, "9", e, "dca"))
    worker.start()
    try:
        assert entered.wait(5)
        assert journal.campaign_report()["pending_buy_quote"] == D("9.018")
        with pytest.raises(ValueError, match="CAMPAIGN_STATE_BLOCKED"):
            submit(first_session, Purpose.DCA_BUY, "9", e, "overlap")
    finally:
        release.set()
        worker.join(5)
    with pytest.raises(ValueError, match="CAMPAIGN_BUDGET"):
        submit(first_session, Purpose.DCA_BUY, "9", e, "overlap")


def test_third_asset_and_residual_prevent_false_closure(setup, evidence):
    venue, journal, _, make = setup
    venue.fee, venue.fee_asset = D(".0001"), "BNB"
    session = make()
    first = submit(session, Purpose.INITIAL_BUY, "9", market(evidence, 10000), "initial")
    session.reconcile(first.client_id)
    venue.fee, venue.fee_asset = D(0), "USDT"
    final = submit(session, Purpose.RISK_EXIT, ".00088", market(evidence, 10000), "risk")
    session.reconcile(final.client_id)
    report = journal.campaign_report()
    assert report["state"] is State.PARTIAL_EXIT and report["residual_btc"] == D(".00002")
    assert report["unvalued_fees"] and report["realized_pnl"] is None
    assert report["locked_proceeds"] == D("8.80") and not report["closed"]


def test_legacy_schema_migration_preserves_orders(tmp_path):
    path = tmp_path / "legacy.sqlite3"
    with sqlite3.connect(path) as db:
        db.execute("CREATE TABLE orders (side TEXT PRIMARY KEY, client_id TEXT UNIQUE, payload TEXT)")
        payload = dict(client_id="asb-original", side="BUY", amount="9", status="UNKNOWN",
                       order_id=None, executed="0", quote="0", fills=[], reconciled=False)
        db.execute("INSERT INTO orders VALUES (?,?,?)", ("BUY", "asb-original", json.dumps(payload)))
    journal = ExecutionJournal(path)
    assert journal.orders()[0].client_id == "asb-original" and journal.orders()[0].status == "UNKNOWN"
    with pytest.raises(ValueError, match="LEGACY_CAMPAIGN_ALREADY_BOUND"):
        journal.create_campaign("new", POLICY)


@pytest.mark.parametrize(("case", "reason"), [
    ("production", "EXECUTION_LOCKED"), ("default", "EXECUTION_LOCKED"), ("expiry", "EXECUTION_LOCKED"),
])
def test_campaign_authorization_boundaries(setup, evidence, case, reason):
    venue, _, clocks, make = setup
    auth = APPROVAL
    if case == "production":
        auth = replace(auth, origin="https://api.binance.com")
    elif case == "default":
        auth = None
    else:
        clocks["ms"] = APPROVAL.expires_ms
    with pytest.raises(ValueError, match=reason):
        submit(make(auth), Purpose.INITIAL_BUY, "9", market(evidence, 10000), "one")
    assert not venue.calls


def test_recovery_wall_expiry_budget_and_write_isolation(setup, evidence):
    venue, journal, clocks, make = setup
    order = submit(make(), Purpose.INITIAL_BUY, "9", market(evidence, 10000), "one")
    grant = OfflineRecoveryApproval("narrow", "campaign-a", (order.client_id,), 10, 110, max_operations=2)
    recovery = make(APPROVAL, recovery=grant)
    with pytest.raises(ValueError, match="EXECUTION_LOCKED"):
        submit(recovery, Purpose.DCA_BUY, "9", market(evidence, 10000), "write")
    with pytest.raises(ValueError, match="RECOVERY_BUDGET_EXHAUSTED"):
        recovery.recover(order.client_id)
    assert journal.campaign_report()["pending_buy_quote"] == D("9.018")
    clocks["wall"] = NOW + 100
    with pytest.raises(ValueError, match="RECOVERY_LOCKED"):
        make(None, recovery=grant).recover(order.client_id)
    assert len(venue.calls) == 2


def test_older_partial_observation_cannot_roll_back_settled_fill(setup, evidence):
    venue, journal, _, make = setup
    venue.state = "PARTIALLY_FILLED"
    session = make()
    order = submit(session, Purpose.INITIAL_BUY, "9", market(evidence, 10000), "one")
    settled = session.reconcile(order.client_id)
    venue.orders[order.client_id][0].update(status="NEW", executedQty="0", cummulativeQuoteQty="0")
    with pytest.raises(ValueError, match="ORDER_TOTAL_MISMATCH"):
        make().reconcile(order.client_id)
    assert journal.orders() == (settled,)
    assert journal.campaign_report()["quote_spent"] == D("4.5")


def test_pending_entries_share_capital_and_block_an_exit_until_reconciled(setup, evidence):
    venue, journal, _, make = setup
    e = market(evidence, 10000)
    session = make()
    first = submit(session, Purpose.INITIAL_BUY, "9", e, "initial")
    session.reconcile(first.client_id)
    venue.state = "NEW"
    pending = submit(session, Purpose.DCA_BUY, "9", e, "dca1")
    other = submit(make(), Purpose.DCA_BUY, "12", e, "dca2")
    assert journal.campaign_report()["pending_buy_quote"] == D("21.042")
    assert journal.campaign_report()["state"] is State.ENTRY_PENDING
    with pytest.raises(ValueError, match="UNRESOLVED_BUY"):
        submit(session, Purpose.RISK_EXIT, ".001", e, "exit")
    journal.pause_campaign()
    assert journal.campaign_report()["state"] is State.PAUSED
    with pytest.raises(ValueError, match="INVALID_CAMPAIGN_TRANSITION"):
        journal.pause_campaign(False)
    for order in (pending, other):
        venue.orders[order.client_id][0]["status"] = "CANCELED"
        assert session.reconcile(order.client_id).reconciled
    assert journal.campaign_report()["pending_buy_quote"] == 0
    assert journal.pause_campaign(False)["state"] is State.ACTIVE

@pytest.mark.parametrize("setup", [OFFLINE_RESEARCH_CAMPAIGN_POLICY], indirect=True)
def test_new_research_policy_accepts_exactly_six_fee_bounded_entries(setup, evidence):
    _, journal, _, make = setup
    policy = journal.campaign_report()["policy"]
    assert policy.buy_allocations == tuple(map(D, (10, 10, 12, 14, 16, 18)))
    assert sum(policy.buy_allocations) == policy.exposure_limit == 80
    assert policy.capital == 100 and policy.capital_reserve == 20 and policy.max_tp_orders == 5
    session = make(replace(APPROVAL, max_buy_submissions=7))
    e = market(evidence, 10000)
    with pytest.raises(ValueError, match="CAMPAIGN_BUDGET"):
        submit(session, Purpose.INITIAL_BUY, "10", e, "fee-does-not-fit")
    for index, ceiling in enumerate(policy.buy_allocations, start=1):
        purpose = Purpose.INITIAL_BUY if index == 1 else Purpose.DCA_BUY
        order = submit(session, purpose, str(ceiling - D(".10")), e, f"entry_{index}")
        pending = journal.campaign_report()
        assert pending["buy_entry_count"] == pending["buy_submission_attempts"] == index
        assert pending["filled_buy_entries"] == index - 1
        assert pending["occupied_buy_slots"][index] == order.client_id
        assert pending["pending_buy_quote"] == (ceiling - D(".10")) * D("1.002")
        assert pending["quote_spent"] + pending["pending_buy_quote"] <= 80
        assert pending["remaining_capital"] >= 20
        session.reconcile(order.client_id)
    report = session.report()
    assert report["quote_spent"] == D("79.4") and report["available_buy_quote"] == D(".6")
    assert report["filled_buy_entries"] == 6 and report["pending_buy_quote"] == 0
    with pytest.raises(ValueError, match="BUY_ENTRY_LIMIT"):
        submit(session, Purpose.DCA_BUY, "8", e, "entry_7")


@pytest.mark.parametrize("setup", [OFFLINE_RESEARCH_CAMPAIGN_POLICY], indirect=True)
def test_zero_fill_attempt_releases_slot_but_partial_fill_does_not(setup, evidence):
    venue, journal, _, make = setup
    e = market(evidence, 10000)
    session = make(replace(APPROVAL, max_buy_submissions=6))
    venue.state = "NEW"
    first = submit(session, Purpose.INITIAL_BUY, "9", e, "initial-attempt")
    venue.orders[first.client_id][0]["status"] = "CANCELED"
    session.reconcile(first.client_id)
    assert journal.campaign_report()["buy_entry_count"] == 0
    assert journal.campaign_report()["buy_submission_attempts"] == 1
    with pytest.raises(ValueError, match="DUPLICATE_INTENT"):
        submit(session, Purpose.INITIAL_BUY, "9", e, "initial-attempt")
    venue.state = "PARTIALLY_FILLED"
    second = submit(session, Purpose.INITIAL_BUY, "9", e, "new-initial-intent")
    session.reconcile(second.client_id)
    report = journal.campaign_report()
    assert report["buy_entry_count"] == report["filled_buy_entries"] == 1
    assert report["buy_submission_attempts"] == 2
    assert report["pending_buy_quote"] == D("4.518")
    assert report["occupied_buy_slots"] == {1: second.client_id}
    venue.orders[second.client_id][0]["status"] = "CANCELED"
    session.reconcile(second.client_id)
    assert journal.campaign_report()["occupied_buy_slots"] == {1: second.client_id}


@pytest.mark.parametrize("setup", [OFFLINE_RESEARCH_CAMPAIGN_POLICY], indirect=True)
def test_dca_block_starts_at_confirmed_tp_fill_and_proceeds_stay_locked(setup, evidence):
    venue, journal, _, make = setup
    e = market(evidence, 10000)
    session = make()
    first = submit(session, Purpose.INITIAL_BUY, "9", e, "initial")
    session.reconcile(first.client_id)
    venue.state = "NEW"
    untouched = submit(session, Purpose.PARTIAL_TP_SELL, ".0008", e, "unfilled-tp")
    with pytest.raises(ValueError, match="UNRESOLVED_SELL"):
        submit(session, Purpose.DCA_BUY, "9", e, "while-sell-active")
    venue.orders[untouched.client_id][0]["status"] = "CANCELED"
    session.reconcile(untouched.client_id)
    venue.state = "FILLED"
    dca = submit(session, Purpose.DCA_BUY, "9", e, "dca-after-zero-fill")
    session.reconcile(dca.client_id)
    before = journal.campaign_report()["available_buy_quote"]
    venue.state = "PARTIALLY_FILLED"
    tp = submit(session, Purpose.PARTIAL_TP_SELL, ".0016", e, "filled-tp")
    session.reconcile(tp.client_id)
    assert journal.campaign_report()["locked_proceeds"] == 8
    assert journal.campaign_report()["available_buy_quote"] == before
    with pytest.raises(ValueError, match="BUY_AFTER_EXIT"):
        submit(session, Purpose.DCA_BUY, "9", e, "dca-after-tp")


def test_buy_slot_migration_preserves_existing_policy_and_commitments(setup, evidence):
    _, journal, _, make = setup
    session = make()
    e = market(evidence, 10000)
    first = submit(session, Purpose.INITIAL_BUY, "9", e, "legacy-initial")
    session.reconcile(first.client_id)
    before = journal.campaign_report()
    with journal.transaction() as db:
        db.execute("ALTER TABLE commitments DROP COLUMN buy_slot")
    after = make().report()
    assert after == before
    assert after["policy"] == POLICY and after["occupied_buy_slots"] == {1: first.client_id}
