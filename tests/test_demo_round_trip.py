from decimal import Decimal as D
import json
from urllib.parse import parse_qsl

import pytest

from test_demo_preflight import mock_https
from test_demo_uat import no_exchange_transport
from trading_bot import demo_preflight as preflight
from trading_bot import demo_round_trip as runner
from trading_bot.demo_automated import request_proposal
from trading_bot.market.demo_orders import CampaignState, TradeSide, classify_below_lot_residual
from trading_bot.providers import binance_demo_execution as execution
from trading_bot.providers.binance_auth import AuthenticationMethod, DemoCredentials

ID = "a" * 32
CREDS = DemoCredentials(method=AuthenticationMethod.HMAC_SHA256, api_key="offline-key", secret="offline-secret")


@pytest.mark.parametrize(("extension", "attempts", "weight"), [(False, 1048, 3220), (True, 1252, 3616)])
def test_automated_request_proposal(extension, attempts, weight):
    proposal = request_proposal(exit_extension=extension)
    assert (proposal["request_limit"], proposal["planned_weight_limit"]) == (attempts, weight)
    assert proposal["stages"]["preflight"] == (156, 1452)
    assert proposal["stages"]["buy"] == proposal["stages"]["sell"] == (36, 78)
    assert proposal["execution"] == "LOCKED"
    assert proposal["attempts"] == proposal["credential_load_attempts"] == 0


class Exchange:
    def __init__(self, journal, failure):
        self.fixture = preflight._OfflineVenue()
        self.journal = journal
        self.failure = failure
        self.clock = 0
        self.requests = 0
        self.balances = {"BTC": D("0.5"), "USDT": D(100), "BNB": D(1)}
        self.orders = {}
        self.fills = {}

    def send(self, request):
        self.requests += 1
        params = dict(parse_qsl(request.query))
        route = request.endpoint
        if self.failure == "expire" and self.requests == 13:
            self.clock = 300_000
        if request.method == "POST":
            assert route == "/api/v3/order"
            side, client = params["side"], params["newClientOrderId"]
            ledger = self.journal.campaign_report()
            assert ledger["unresolved_orders"] and ledger["orders"][-1].client_id == client
            assert ledger["pending_buy_quote"] > 0 if side == "BUY" else ledger["reserved_sell_btc"] > 0
            if self.failure == "reject-" + side:
                return 400, b'{"code":-1013}'
            if self.failure == "unknown-" + side:
                raise TimeoutError
            key = len(self.orders) + 1
            base = D(".0009") if side == "BUY" else D(params["quantity"])
            assert side == "BUY" or base <= D(".000899")
            partial = self.failure in ("partial-open", "partial-terminal") and side == "BUY"
            executed = base / 2 if partial else base
            status = "FILLED" if not partial else "PARTIALLY_FILLED"
            price = D(10000)
            quote = price * executed
            fee_asset, fee = ("BTC", D(".000001")) if side == "BUY" else ("USDT", quote * D(".001"))
            if self.failure == "below-lot-residual" and side == "BUY":
                fee = D(".00000019")
            if self.failure == "third-fee" and side == "SELL":
                fee_asset, fee = "BNB", D(".0001")
            self.balances["BTC"] += executed if side == "BUY" else -executed
            self.balances["USDT"] += -quote if side == "BUY" else quote
            self.balances[fee_asset] -= fee
            order = dict(symbol="BTCUSDT", orderId=key, clientOrderId=client, type="MARKET",
                         side=side, status=status, origQty=format(base, "f"), executedQty=format(executed, "f"),
                         cummulativeQuoteQty=format(quote, "f"))
            self.orders[client] = order
            self.fills[key] = [dict(symbol="BTCUSDT", orderId=key, id=key,
                                    isBuyer=side == "BUY", isMaker=False, price="10000",
                                    qty=format(executed, "f"), quoteQty=format(quote, "f"),
                                    commission=format(fee, "f"), commissionAsset=fee_asset,
                                    time=self.fixture.now + self.clock)]
            payload = order
        elif route == "/api/v3/order":
            payload = self.orders[params["origClientOrderId"]]
            if self.failure == "partial-terminal":
                payload = payload | {"status": "EXPIRED"}
        elif route == "/api/v3/myTrades":
            payload = self.fills[int(params["orderId"])]
            if self.failure == "bad-time":
                payload = [payload[0] | {"time": 1}]
        else:
            payload = self.fixture.payload(route)
            if route == "/api/v3/account":
                balances = self.balances.copy()
                if self.failure == "final-mismatch" and len(self.orders) == 2:
                    balances["BTC"] += D(".1")
                payload["balances"] = [dict(asset=asset, free=format(value, "f"), locked="0")
                                       for asset, value in balances.items()]
            elif route == "/api/v3/exchangeInfo" and self.failure == "unsellable":
                # BUY notional fits, conservative projected SELL does not.
                payload["symbols"][0]["filters"][-1]["minNotional"] = "8.985"
            elif route == "/api/v3/exchangeInfo" and self.failure == "below-lot-residual":
                for rule in payload["symbols"][0]["filters"]:
                    if rule["filterType"] == "LOT_SIZE":
                        rule.update(minQty="0.00001", stepSize="0.00001")
            elif route == "/api/v3/depth" and self.failure == "sell-depth" and self.orders:
                payload["bids"] = [["9999", "0.000001"]]
            elif route == "/api/v3/ticker/bookTicker" and self.failure == "sell-depth" and self.orders:
                payload["bidQty"] = "0.000001"
        return 200, json.dumps(payload).encode()


def setup_run(monkeypatch, tmp_path, failure=None):
    journal = execution.ExecutionJournal(tmp_path / "round-trip.sqlite")
    exchange = Exchange(journal, failure)
    calls = mock_https(monkeypatch, exchange.send)
    plan = execution.round_trip_plan(ID)
    grant = execution.DemoHTTPSGrant(ID, 300_000, execution.ROUND_TRIP_SCOPES, plan, 42, 296)
    transport = execution.DemoHTTPSTransport(grant, monotonic_ms=lambda: exchange.clock)
    return journal, exchange, calls, transport


def run(journal, exchange, transport):
    return runner.run_round_trip(journal, transport, CREDS, monotonic=lambda: exchange.clock,
                                 wall=lambda: exchange.fixture.now + exchange.clock)


def test_full_native_round_trip_persists_fills_and_residual(monkeypatch, tmp_path):
    journal, exchange, calls, transport = setup_run(monkeypatch, tmp_path)
    result = run(journal, exchange, transport)
    assert result["reason"] == "ROUND_TRIP_RECONCILED", result
    assert result["attempts"] == result["confirmed_http_responses"] == len(calls) == 42
    assert result["request_weight"] == 296 and result["order_submit_attempts"] == 2
    assert D(result["residual_btc"]) == D(".000001") and D(result["realized_pnl"]) < 0
    assert result["residual_status"] == "RESIDUAL_BELOW_OBSERVED_SELL_NOTIONAL"
    assert result["fees"] == {"BTC": "0.000001", "USDT": "0.008980000"}
    assert not result["unresolved_orders"]
    assert exchange.balances["BTC"] == D(".500001")
    reopened = execution.ExecutionJournal(journal._path)
    assert all(order.reconciled and order.fills[0].time_ms == exchange.fixture.now for order in reopened.orders())
    fresh = execution.DemoHTTPSTransport(transport._grant, monotonic_ms=lambda: exchange.clock)
    with pytest.raises(ValueError, match="CAMPAIGN_ALREADY_EXISTS"):
        run(reopened, exchange, fresh)
    assert fresh.attempts == 0
    assert len(calls) == 42
    with pytest.raises(ValueError, match="REQUEST_BUDGET_EXHAUSTED"):
        transport.public(preflight.TIME.path)


@pytest.mark.parametrize(("failure", "reason", "submits", "pending"), [
    ("unknown-BUY", "ORDER_UNKNOWN", 1, True),
    ("unknown-SELL", "ORDER_UNKNOWN", 2, True),
    ("reject-BUY", "ORDER_REJECTED", 1, False),
    ("reject-SELL", "ORDER_REJECTED", 2, False),
    ("partial-open", "ORDER_NOT_RECONCILED", 1, True),
    ("partial-terminal", "ORDER_NOT_FILLED", 1, False),
    ("bad-time", "INVALID_FILL_TIME", 1, True),
    ("sell-depth", "INSUFFICIENT_DEPTH", 1, False),
    ("final-mismatch", "ROUND_TRIP_BALANCE_MISMATCH", 2, False),
])
def test_round_trip_fails_closed(monkeypatch, tmp_path, failure, reason, submits, pending):
    journal, exchange, calls, transport = setup_run(monkeypatch, tmp_path, failure)
    result = run(journal, exchange, transport)
    assert result["reason"] == reason, result
    assert result["order_submit_attempts"] == submits
    assert result["unresolved_orders"] is pending
    if failure == "unknown-BUY":
        assert D(result["pending_buy_quote"]) > 9
    if failure == "unknown-SELL":
        assert D(result["reserved_sell_btc"]) > 0
    assert result["attempts"] == len(calls) <= 42 and result["request_weight"] <= 296


@pytest.mark.parametrize("failure", ["expire", "unsellable"])
def test_no_buy_when_exit_projection_or_expiry_blocks(monkeypatch, tmp_path, failure):
    journal, exchange, calls, transport = setup_run(monkeypatch, tmp_path, failure)
    result = run(journal, exchange, transport)
    assert result["reason"] != "ROUND_TRIP_RECONCILED", result
    assert result["order_submit_attempts"] == 0 and len(calls) == 13


def test_third_asset_fee_report_has_no_fabricated_pnl(monkeypatch, tmp_path):
    journal, exchange, _, transport = setup_run(monkeypatch, tmp_path, "third-fee")
    result = run(journal, exchange, transport)
    assert result["reason"] == "ROUND_TRIP_RECONCILED", result
    assert result["unvalued_fees"] and result["realized_pnl"] is None and result["fees"]["BNB"] == "0.0001"


def test_residual_review_leaves_campaign_and_sellable_inventory_isolated(monkeypatch, tmp_path):
    journal, exchange, _, transport = setup_run(monkeypatch, tmp_path, "below-lot-residual")
    collect = runner.collect_evidence
    evidence = {}

    def capture(*args, **kwargs):
        result = collect(*args, **kwargs)
        if kwargs.get("side") is TradeSide.SELL:
            evidence["sell"] = result[0]
        return result

    monkeypatch.setattr(runner, "collect_evidence", capture)
    result = run(journal, exchange, transport)
    assert result["reason"] == "ROUND_TRIP_RECONCILED", result
    ledger = journal.campaign_report()
    sell = evidence["sell"]
    residual = classify_below_lot_residual(ledger, sell, now_ms=sell.observed_ms)
    assert residual.btc == D("0.00000981")
    assert residual.cost_basis == ledger["remaining_cost_basis"] > 0
    assert residual.bid_notional == residual.btc * sell.reference_price
    assert ledger["state"] is CampaignState.PARTIAL_EXIT and not ledger["closed"]
    assert classify_below_lot_residual(ledger, sell, now_ms=sell.observed_ms + 5000) is None
    assert classify_below_lot_residual(
        ledger | {"unresolved_orders": True}, sell, now_ms=sell.observed_ms,
    ) is None
    assert classify_below_lot_residual(
        ledger | {"residual_btc": D("0.001")}, sell, now_ms=sell.observed_ms,
    ) is None
    with pytest.raises(ValueError, match="CAMPAIGN_ALREADY_EXISTS"):
        journal.create_campaign("another-campaign", runner._POLICY, require_new=True)
    separate = execution.ExecutionJournal(tmp_path / "isolated.sqlite")
    separate.create_campaign("another-campaign", runner._POLICY, require_new=True)
    assert separate.campaign_report()["available_campaign_btc"] == 0
    assert journal.campaign_report() == ledger


def test_native_scope_cannot_be_used_by_synthetic_approval(monkeypatch, tmp_path):
    journal, exchange, calls, transport = setup_run(monkeypatch, tmp_path)
    approval = execution.SyntheticSessionApproval(ID, 0, 300_000, budget=D(10))
    session = execution.DemoExecutionSession(journal, approval=approval, credentials=CREDS,
                                             transport=transport, monotonic_ms=lambda: exchange.clock)
    with pytest.raises(ValueError, match="EXECUTION_LOCKED"):
        session.submit(runner.TradeSide.BUY, D(9), None)
    assert not calls


def test_round_trip_receipt_is_separate_and_one_use(monkeypatch, tmp_path):
    expiry = 1_000_000
    for name, digest in (
        ("demo-preflight-approvals", preflight.SCOPE_DIGEST),
        (runner._DIRECTORY, runner.ROUND_TRIP_SCOPE_DIGEST),
    ):
        directory = tmp_path / "data" / name
        directory.mkdir(parents=True)
        (directory / (ID + ".json")).write_text(json.dumps(dict(
            approval_id=ID, issued_ms=expiry - 1000, expires_ms=expiry, scope=digest,
        )), encoding="utf-8")
    directory = tmp_path / "data" / runner._DIRECTORY
    loads = []

    def load(path):
        assert (directory / (ID + ".used")).exists()
        loads.append(path)
        return CREDS

    monkeypatch.setattr(runner, "_wall_ms", lambda: expiry - 100)
    monkeypatch.setattr(runner, "load_demo_credentials_from_file", load)
    monkeypatch.setattr(runner, "run_round_trip", lambda *_: {"reason": "ROUND_TRIP_RECONCILED", "attempts": 0})
    result, code = runner._live(ID, tmp_path)
    assert code == 0 and result["approval_consumed"]
    assert loads == [tmp_path / ".env.demo-trade"]
    assert runner._live(ID, tmp_path)[1] == 2 and len(loads) == 1
    assert not (tmp_path / "data" / "demo-preflight-approvals" / (ID + ".used")).exists()
