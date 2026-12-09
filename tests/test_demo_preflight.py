from dataclasses import replace
from decimal import Decimal as D
import json
import ssl

import pytest

from test_binance_symbols import payload
from test_campaign_ledger import evidence, market, setup, submit
from test_demo_uat import no_exchange_transport
from trading_bot import demo_preflight as preflight
from trading_bot.market.demo_orders import Order, OrderPurpose, TradeSide, latest_confirmed_buy, reconcile_fills
from trading_bot.providers import binance_demo_execution as execution
from trading_bot.providers.binance_auth import AuthenticationMethod, DemoCredentials, DEMO_PRIVATE_ORIGIN
from trading_bot.providers.binance_commission import CommissionProvenance, parse_commission_schedule


def grant(plan=preflight.PLAN, *, scopes=("PUBLIC", "PRIVATE_READ", "ORDER_TEST"), expires=10000):
    return execution.DemoHTTPSGrant("fixture-grant", expires, frozenset(scopes), plan,
                                   len(plan), sum(leg.weight for leg in plan))


class Reply:
    def __init__(self, status, body):
        self.status, self.body = status, body

    def getheader(self, key, default):
        return default

    def read(self, n):
        return self.body[:n]


def mock_https(monkeypatch, sender):
    calls = []

    class Connection:
        def __init__(self, host, port, *, timeout, context):
            assert host == "demo-api.binance.com" and port == 443
            assert 0 < timeout <= 2 and context.verify_mode == ssl.CERT_REQUIRED and context.check_hostname

        def request(self, method, target, *, headers):
            path, _, query = target.partition("?")
            self.request_data = execution.SignedDemoRequest(
                method, DEMO_PRIVATE_ORIGIN, path, query, headers.get("X-MBX-APIKEY", ""),
            )
            calls.append(self.request_data)

        def getresponse(self):
            return Reply(*sender(self.request_data))

        def close(self):
            pass

    monkeypatch.setattr(execution.http.client, "HTTPSConnection", Connection)
    return calls


def test_native_construction_and_complete_preflight_offline(monkeypatch):
    venue = preflight._OfflineVenue()
    calls = mock_https(monkeypatch, venue)
    transport = execution.DemoHTTPSTransport(grant(), monotonic_ms=lambda: 0)
    credentials = DemoCredentials(method=AuthenticationMethod.HMAC_SHA256, api_key="offline-key", secret="offline-secret")
    report = preflight._run(transport, credentials, wall=lambda: venue.now, monotonic=lambda: 0, live=True)
    assert report == dict(mode="AUTHORIZED_DEMO", reason="ORDER_TEST_ACCEPTED",
                          attempts=15, request_weight=123, request_limit=15, weight_limit=123,
                          actual_order_submissions=0)
    assert [call.method for call in calls].count("POST") == 1 and calls[-1].endpoint == preflight.TEST.path
    assert all(not call.api_key for call in calls if call.endpoint == preflight.TIME.path)
    assert "signature=" in calls[-1].query and "recvWindow=5000" in calls[-1].query
    with pytest.raises(execution.DemoHTTPSFailure, match="REQUEST_BUDGET_EXHAUSTED"):
        transport.public(preflight.TIME.path)
    assert len(calls) == 15


def test_fee_projection_replays_december_8_economics(evidence):
    ask, bid, amount = D("47136.83"), D("47136.82"), D("8.95599770")
    filters = tuple(
        replace(rule, values=dict(rule.values, tickSize=D(".01"))) if rule.filter_type == "PRICE_FILTER" else rule
        for rule in evidence.symbol.symbol_filters
    )
    symbol = replace(evidence.symbol, symbol_filters=filters)
    market_evidence = replace(evidence, symbol=symbol, reference_price=ask, execution_low=ask, execution_high=ask)
    timing = preflight.ObservationTiming(0, 0)
    book = preflight.BookEvidence(evidence.symbol.environment, "BTCUSDT", (bid, D(1)), (ask, D(1)),
                                  ((bid, D(1)),), ((ask, D(1)),), 1, timing, timing, bid, evidence.observed_ms)
    schedule = parse_commission_schedule(
        preflight._OfflineVenue().payload("/api/v3/account/commission"), expected_symbol="BTCUSDT",
        provenance=CommissionProvenance.SYNTHETIC,
    )
    projection = preflight._project_sell(
        market_evidence, book, None, {}, schedule, amount=amount, budget=D(10), owned_btc=D(0),
        existing_cost=D(0), protected_btc=D(5), targets=((D("47155.17"), "15m"),),
        now_ms=evidence.observed_ms, round_trip=False,
    )
    assert projection["buy_vwap"] == ask and projection["buy_quantity"] == D(".00019")
    assert (projection["buy_fee"], projection["buy_fee_asset"]) == (D(".00000019"), "BTC")
    assert projection["net_acquired_btc"] == D(".00018981")
    assert projection["sell_quantity"] == D(".00018")
    assert projection["sell_fee_asset"] == "USDT"
    assert projection["sell_base_fee_allowance"] == D(".00000018")
    assert projection["residual_btc"] == D(".00000981")
    assert projection["residual_after_base_fee"] == D(".00000963")
    assert projection["base_fee_case"]["immediate_quote_proceeds"] == projection["sell_gross"]
    assert projection["base_fee_case"]["residual_cost_basis"] < projection["residual_cost_basis"]
    assert projection["campaign_cost"] == amount
    assert projection["residual_cost_basis"].quantize(D(".00000001")) == D(".46287518")
    assert projection["immediate_quote_proceeds"] == bid * D(".00018") * D(".999")
    assert projection["indicative_total_value"] - projection["immediate_quote_proceeds"] == pytest.approx(
        projection["indicative_residual_value"]
    )
    allocated = projection["allocated_sell_cost"]
    executable_net_multiplier = projection["sell_quantity"] * D(".999")
    assert projection["break_even_price"] * executable_net_multiplier == pytest.approx(allocated)
    assert projection["research_return_price"] * executable_net_multiplier == pytest.approx(allocated * D("1.005"))
    assert projection["cash_recovery_price"] * executable_net_multiplier == pytest.approx(amount)
    assert projection["target_price"] > ask and projection["target_net_return"] < 0
    target_pnl = projection["target_net_return"] * allocated
    assert target_pnl.quantize(D(".00000001")) == D("-.01367985")


def test_fee_projection_sweeps_rounded_btc_across_depth(evidence):
    timing = preflight.ObservationTiming(0, 0)
    bids = ((D(9990), D(".0004")), (D(9980), D(1)))
    asks = ((D(10000), D(".0005")), (D(10010), D(1)))
    book = preflight.BookEvidence(evidence.symbol.environment, "BTCUSDT", bids[0], asks[0],
                                  bids, asks, 1, timing, timing, None, None)
    assert book.sweep(TradeSide.BUY, D(".0009"), buy_quantity=True) == (
        (D(10000), D(10010)), D(".0009"), D("9.004"),
    )
    assert book.sweep(TradeSide.SELL, D(".001")) == (
        (D(9980), D(9990)), D(".001"), D("9.984"),
    )


@pytest.mark.parametrize("origin", ["https://api.binance.com", "https://testnet.binance.vision",
                                   "https://demo-api.binance.com.evil.example", "http://demo-api.binance.com"])
def test_native_rejects_non_demo_origin_before_connection(monkeypatch, origin):
    calls = mock_https(monkeypatch, lambda _: (200, b"{}"))
    transport = execution.DemoHTTPSTransport(grant(), monotonic_ms=lambda: 0)
    with pytest.raises(ValueError, match="DEMO_ROUTE_SCOPE"):
        transport(execution.SignedDemoRequest("GET", origin, preflight.PLAN[0].path, "symbol=BTCUSDT", ""))
    assert not calls


def test_expiry_wrong_route_and_scope_never_load_credentials_or_send(monkeypatch):
    calls = mock_https(monkeypatch, lambda _: (200, b"{}"))
    monkeypatch.setattr(preflight, "load_demo_credentials_from_file", lambda _: pytest.fail("credential access"))
    transport = execution.DemoHTTPSTransport(grant(expires=1000), monotonic_ms=lambda: 1000)
    with pytest.raises(ValueError, match="DEMO_HTTPS_LOCKED"):
        transport.public(preflight.TIME.path)
    with pytest.raises(ValueError, match="DEMO_HTTPS_LOCKED"):
        preflight.run_authorized_preflight(None, None)
    transport = execution.DemoHTTPSTransport(grant(), monotonic_ms=lambda: 0)
    with pytest.raises(ValueError, match="DEMO_ROUTE_SCOPE"):
        transport(execution.SignedDemoRequest("POST", DEMO_PRIVATE_ORIGIN, "/api/v3/order", "", ""))
    with pytest.raises(ValueError, match="DEMO_PARAMETER_SCOPE"):
        transport.public(preflight.PLAN[0].path, (("symbol", "ETHUSDT"),))
    for approval in (execution.OfflineExecutionApproval("fixture", 0, 1000),
                     execution.SyntheticSessionApproval("fixture", 0, 3600000)):
        session = execution.DemoExecutionSession(None, approval=approval, transport=transport,
                                                monotonic_ms=lambda: 0, server_time=lambda _: 0)
        with pytest.raises(ValueError, match="EXECUTION_LOCKED"):
            session.test_order(TradeSide.BUY, D(9), None)
    assert not calls


@pytest.mark.parametrize(("failure", "reason"), [
    (ssl.SSLCertVerificationError, "DEMO_TLS_FAILURE"), (TimeoutError, "DEMO_TRANSPORT_UNAVAILABLE"),
    (429, "DEMO_RATE_LIMIT"), (418, "DEMO_RATE_LIMIT"), (302, "DEMO_REDIRECT_BLOCKED"),
    (200, "INVALID_EXECUTION_RESPONSE"),
])
def test_transport_latches_first_failure_no_retry(monkeypatch, failure, reason):
    def sender(_):
        if isinstance(failure, type):
            raise failure("opaque")
        return failure, b"x" * (256 * 1024 + 1)

    calls = mock_https(monkeypatch, sender)
    plan = (preflight.TIME, preflight.TIME)
    transport = execution.DemoHTTPSTransport(grant(plan, scopes=("PUBLIC",)), monotonic_ms=lambda: 0)
    with pytest.raises(ValueError, match=reason):
        transport.public(preflight.TIME.path)
    with pytest.raises(ValueError, match="DEMO_HTTPS_LOCKED"):
        transport.public(preflight.TIME.path)
    assert len(calls) == transport.attempts == 1


@pytest.mark.parametrize(("failure", "reason"), [
    ("book", "CROSSED_BOOK_DEPTH"), ("depth", "INSUFFICIENT_DEPTH"),
    ("filter", "SYMBOL_OR_ACCOUNT_BLOCKED"), ("balance", "INSUFFICIENT_BALANCE"),
    ("reference", "STALE_OR_INVALID_REFERENCE_PRICE"), ("reference-missing", "REFERENCE_PRICE_REQUIRED"),
    ("fee", "CAMPAIGN_BUDGET"), ("time", "INVALID_TIME_REFERENCE"), ("asset", "MAX_ASSET_LIMIT"),
    ("test", "ORDER_TEST_REJECTED"), ("signature", "INVALID_SIGNATURE"), ("json", "DEMO_PREFLIGHT_INVALID_RESPONSE"),
])
def test_preflight_blocks_invalid_evidence_and_never_submits(failure, reason):
    class Venue(preflight._OfflineVenue):
        def payload(self, path):
            payload = super().payload(path)
            if path == "/api/v3/depth":
                if failure == "book":
                    payload["asks"] = [["9999", "1"]]
                if failure == "depth":
                    payload["asks"] = [["10000", "0.000001"]]
            if path == "/api/v3/ticker/bookTicker" and failure == "depth":
                payload["askQty"] = "0.000001"
            if path == "/api/v3/exchangeInfo" and failure == "filter":
                payload["symbols"][0]["filters"].pop(2)
            if path == "/api/v3/account" and failure == "balance":
                payload["balances"][0]["free"] = "9"
            if path == "/api/v3/account/commission" and failure == "fee":
                payload["standardCommission"]["taker"] = "0.2"
            if path == "/api/v3/myFilters" and failure == "asset":
                payload["assetFilters"] = [{"filterType": "MAX_ASSET", "asset": "USDT", "limit": "8"}]
            if path == "/api/v3/referencePrice":
                if failure == "reference":
                    payload["timestamp"] -= 6000
                if failure == "reference-missing":
                    payload["referencePrice"] = None
            if path == preflight.TIME.path and failure == "time":
                payload["serverTime"] = 0
            return payload

        def __call__(self, request):
            status, body = super().__call__(request)
            if request.endpoint == preflight.TEST.path:
                if failure == "test":
                    return 400, b'{"code":-1013}'
                if failure == "signature":
                    return 400, b'{"code":-1022}'
                if failure == "json":
                    return 200, b'{"duplicate":1,"duplicate":2}'
            return status, body

    report = preflight.dry_run(Venue())
    assert report["reason"] == reason and report["actual_order_submissions"] == 0
    assert (report["attempts"] == 15) is (failure in ("test", "signature", "json"))


def test_fill_time_schema_duplicate_and_chronology_persist_compatibly():
    now = preflight._OfflineVenue.now
    buy = Order("old", TradeSide.BUY, D(9), "FILLED", 1, D(".0009"), D(9))
    row = dict(symbol="BTCUSDT", id=90, orderId=1, isBuyer=True, isMaker=False, price="10000",
               qty="0.0009", quoteQty="9", commission="0", commissionAsset="USDT", time=now)
    recorded = reconcile_fills(buy, [row, row.copy()], require_time=True)
    assert len(recorded.fills) == 1
    assert execution._decode(execution._encode(recorded)) == recorded
    second = replace(buy, client_id="new", order_id=2)
    newer = reconcile_fills(second, [row | {"orderId": 2, "id": 1, "time": now + 1}], require_time=True)
    assert latest_confirmed_buy((newer, recorded)) == newer
    same_time = reconcile_fills(second, [row | {"orderId": 2, "id": 1}], require_time=True)
    with pytest.raises(ValueError, match="CHRONOLOGY_UNVERIFIED"):
        latest_confirmed_buy((recorded, same_time))
    with pytest.raises(ValueError, match="CONFLICTING_TRADE_ID"):
        reconcile_fills(buy, [row, row | {"time": now + 1}])
    for invalid in (now // 1000, now * 1000, True, None, str(now)):
        with pytest.raises(ValueError, match="INVALID_FILL_TIME"):
            reconcile_fills(buy, [row | {"time": invalid}], require_time=True)
    saved = json.loads(execution._encode(recorded))
    saved["fills"][0].pop("time_ms")
    old = execution._decode(json.dumps(saved))
    assert old.fills[0].time_ms is None and execution._covers_fills(old.fills, recorded.fills)


def test_native_read_only_recovery_confirms_timestamp_in_journal(monkeypatch, setup, evidence):
    venue, journal, clocks, make = setup
    venue.timeout = True
    order = submit(make(), OrderPurpose.INITIAL_BUY, "9", market(evidence, 10000), "native-recovery")
    assert order.status == "UNKNOWN"
    exchange_id = venue.orders[order.client_id][0]["orderId"]
    plan = (
        preflight.TIME,
        execution.DemoHTTPSLeg("GET", "/api/v3/order",
                             preflight.SYMBOL + (("origClientOrderId", order.client_id),)),
        preflight.TIME,
        execution.DemoHTTPSLeg("GET", "/api/v3/myTrades",
                             preflight.SYMBOL + (("orderId", str(exchange_id)), ("limit", "1000"))),
    )

    def sender(request):
        if request.endpoint == preflight.TIME.path:
            return 200, json.dumps({"serverTime": clocks["wall"]}).encode()
        status, body = venue.send(request)
        if request.endpoint.endswith("/myTrades"):
            body = json.dumps([fill | {"time": clocks["wall"]} for fill in json.loads(body)]).encode()
        return status, body

    calls = mock_https(monkeypatch, sender)
    native = execution.DemoHTTPSTransport(grant(plan, scopes=("PUBLIC", "RECOVERY"), expires=100),
                                        monotonic_ms=lambda: clocks["ms"])
    recovery = execution.NativeRecoveryApproval("fixture-grant", "campaign-a", (order.client_id,), 0, 100)
    credentials = DemoCredentials(method=AuthenticationMethod.HMAC_SHA256, api_key="offline-key", secret="offline-secret")
    reader = execution.DemoExecutionSession(
        journal, recovery_approval=recovery, credentials=credentials, transport=native,
        server_time=lambda _: json.loads(native.public(preflight.TIME.path)[1])["serverTime"],
        monotonic_ms=lambda: clocks["ms"], wall_ms=lambda: clocks["wall"],
    )
    with pytest.raises(ValueError, match="EXECUTION_LOCKED"):
        reader.test_order(TradeSide.BUY, D(9), evidence)
    confirmed = reader.recover(order.client_id)
    assert confirmed.reconciled and confirmed.fills[0].time_ms == clocks["wall"]
    assert execution.ExecutionJournal(journal._path).orders() == (confirmed,)
    assert len(calls) == 4 and native.weight == 11 and all(request.method == "GET" for request in calls)


def test_stale_account_snapshot_cannot_be_refreshed_by_new_book():
    class Venue(preflight._OfflineVenue):
        elapsed = 0

        def __call__(self, request):
            result = super().__call__(request)
            if request.endpoint == "/api/v3/myFilters":
                self.elapsed += 5001
                self.now += 5001
            return result

    venue = Venue()
    credentials = DemoCredentials(method=AuthenticationMethod.HMAC_SHA256, api_key="offline-key", secret="offline-secret")
    result = preflight._run(venue, credentials, wall=lambda: venue.now, monotonic=lambda: venue.elapsed, live=False)
    assert result["reason"] == "STALE_PREFLIGHT" and result["attempts"] == 13


def test_native_submit_timeout_is_an_attempt_and_cannot_auto_retry(monkeypatch):
    from trading_bot.providers.binance_auth import HmacSha256Signer

    def sender(request):
        if request.method == "POST":
            raise TimeoutError
        return 200, b'{"serverTime":1796300220000}'

    calls = mock_https(monkeypatch, sender)
    submit_leg = replace(preflight.TEST, path="/api/v3/order")
    plan = (preflight.TIME, submit_leg)
    transport = execution.DemoHTTPSTransport(grant(plan, scopes=("PUBLIC", "SUBMISSION")), monotonic_ms=lambda: 0)
    credentials = DemoCredentials(method=AuthenticationMethod.HMAC_SHA256, api_key="offline-key", secret="offline-secret")
    signature = HmacSha256Signer(credentials).sign(submit_leg.params, timestamp_ms=preflight._OfflineVenue.now)
    wire = execution.SignedDemoRequest("POST", DEMO_PRIVATE_ORIGIN, submit_leg.path, signature.query_string,
                                       credentials.api_key)
    transport.public(preflight.TIME.path)
    with pytest.raises(ValueError, match="DEMO_TRANSPORT_UNAVAILABLE"):
        transport(wire)
    with pytest.raises(ValueError, match="DEMO_HTTPS_LOCKED"):
        transport(wire)
    assert len(calls) == transport.attempts == 2


def _receipt(root, approval_id, *, scope=preflight.SCOPE_DIGEST, expires_offset=60_000):
    directory = root / "data" / "demo-preflight-approvals"
    directory.mkdir(parents=True, exist_ok=True)
    now = preflight._wall_ms()
    (directory / f"{approval_id}.json").write_text(json.dumps({
        "approval_id": approval_id, "scope": scope,
        "issued_ms": now - 1000, "expires_ms": now + expires_offset,
    }), encoding="utf-8")
    return directory


def test_cli_approval_is_scoped_and_consumed_before_mock_network(monkeypatch, capsys, tmp_path):
    import sys

    approved = "a" * 32
    vault = _receipt(tmp_path, approved)
    venue = preflight._OfflineVenue()
    venue.now = preflight._wall_ms()
    calls = mock_https(monkeypatch, venue)
    loaded = []

    def loader(path):
        assert (vault / f"{approved}.used").exists()
        loaded.append(path)
        return DemoCredentials(method=AuthenticationMethod.HMAC_SHA256, api_key="offline-key", secret="offline-secret")

    monkeypatch.setattr(preflight, "_ROOT", tmp_path)
    monkeypatch.setattr(preflight, "load_demo_credentials_from_file", loader)
    monkeypatch.setattr(sys, "argv", ["demo_preflight", "--live", "--approval-id", approved])
    assert preflight.main() == 0
    report = json.loads(capsys.readouterr().out)
    assert report["approval_consumed"] and report["credential_load_attempts"] == 1
    assert report["attempts"] == report["confirmed_http_responses"] == 15
    assert report["endpoint_counts"]["GET /api/v3/time"] == {"attempts": 5, "responses": 5}
    assert report["order_test_attempts"] == 1 and report["actual_order_submissions"] == 0
    assert report["checks"]["fee_inclusive_order_validation"] == "PASS"
    assert len(loaded) == 1 and loaded[0] == tmp_path / ".env.demo-trade"
    assert preflight.main() == 2
    assert json.loads(capsys.readouterr().out)["reason"] == "DEMO_PREFLIGHT_APPROVAL_USED"
    assert len(calls) == 15 and len(loaded) == 1


@pytest.mark.parametrize("failure", ["missing", "expired", "wrong-scope", "unsafe-id"])
def test_cli_invalid_approval_has_no_load_or_requests(monkeypatch, tmp_path, failure):
    approved = "b" * 32
    if failure == "expired":
        _receipt(tmp_path, approved, expires_offset=-1)
    if failure == "wrong-scope":
        _receipt(tmp_path, approved, scope="not-the-approved-scope")
    monkeypatch.setattr(preflight, "_ROOT", tmp_path)
    monkeypatch.setattr(preflight, "load_demo_credentials_from_file", lambda _: pytest.fail("credential load"))
    result, code = preflight._live("../" + approved if failure == "unsafe-id" else approved)
    assert code == 2 and result["attempts"] == result["credential_load_attempts"] == 0


def test_receipt_spent_if_credential_is_missing(monkeypatch, tmp_path):
    approved = "c" * 32
    vault = _receipt(tmp_path, approved)
    monkeypatch.setattr(preflight, "_ROOT", tmp_path)
    result, code = preflight._live(approved)
    assert code == 1 and result["attempts"] == 0 and result["credential_load_attempts"] == 1
    assert result["reason"] == "CREDENTIAL_SOURCE_NOT_FOUND" and result["approval_consumed"]
    assert (vault / f"{approved}.used").exists()
    assert preflight._live(approved)[1] == 2


def _book(*, ticker_update=None, depth_update=None, gap=20, age=0, **kwargs):
    venue = preflight._OfflineVenue()
    ticker = venue.payload("/api/v3/ticker/bookTicker") | (ticker_update or {})
    depth = venue.payload("/api/v3/depth") | (depth_update or {})
    return preflight.parse_book(
        ticker, depth, None, ticker_timing=preflight.ObservationTiming(0, 50),
        depth_timing=preflight.ObservationTiming(50 + gap, 100 + gap),
        now_ms=100 + gap + age, wall_ms=venue.now, **kwargs,
    )


@pytest.mark.parametrize("ticker_update", [
    {}, {"bidPrice": "9998", "askPrice": "10001"},
    {"bidQty": "4", "askQty": "2"},
    {"bidPrice": "9998", "askPrice": "10001", "askQty": "50"},
])
def test_sequential_book_uses_depth_price_and_liquidity(ticker_update):
    evidence = {}
    book = _book(ticker_update=ticker_update, diagnostics=evidence,
                 depth_update={"asks": [["10000", "0.0001"], ["10002", "1"]]})
    assert book.bid == (D(9999), D(1)) and book.ask == (D(10000), D("0.0001"))
    assert book.bounds(TradeSide.BUY, D(9)) == (D(10000), D(10002))
    assert evidence["primary_execution_source"] == "depth" and evidence["depth_last_update_id"] == 5
    assert evidence["observation_gap_ms"] == 20 and evidence["observation_span_ms"] == evidence["ticker_age_ms"] == 120
    assert D(evidence["ask_price_delta"]) == D(10000) - D(ticker_update.get("askPrice", "10000"))
    assert D(evidence["ask_quantity_delta"]) == D("0.0001") - D(ticker_update.get("askQty", "1"))


@pytest.mark.parametrize(("kwargs", "reason"), [
    ({"ticker_update": {"bidPrice": "10001"}}, "CROSSED_BOOK_TICKER"),
    ({"depth_update": {"asks": [["9998", "1"]]}}, "CROSSED_BOOK_DEPTH"),
    ({"depth_update": {"bids": [["9999", "1"], ["10000", "1"]]}}, "INVALID_DEPTH_ORDERING"),
    ({"depth_update": {"asks": [["10000", "0"]]}}, "INVALID_BOOK_DEPTH"),
    ({"depth_update": {"asks": []}}, "INVALID_BOOK_DEPTH"),
    ({"ticker_update": {"bidPrice": None}}, "INVALID_BOOK_TICKER"),
    ({"ticker_update": {"askQty": "NaN"}}, "INVALID_BOOK_TICKER"),
    ({"ticker_update": {"symbol": "ETHUSDT"}}, "INVALID_BOOK_TICKER"),
    ({"depth_update": {"symbol": "ETHUSDT"}}, "INVALID_BOOK_DEPTH"),
    ({"age": 4880}, "STALE_BOOK_OBSERVATION"),
    ({"gap": 901}, "BOOK_OBSERVATION_GAP"),
    ({"ticker_update": {"askPrice": "10010.01"}}, "BOOK_PRICE_DIVERGENCE"),
])
def test_sequential_book_rejects_independent_corruption_or_outliers(kwargs, reason):
    with pytest.raises(ValueError, match=reason):
        _book(**kwargs)


def test_book_policy_boundaries_and_configurable_tighter_gate():
    book = _book(ticker_update={"askPrice": "10010"}, gap=900)
    book.check_age(4999)
    with pytest.raises(ValueError, match="STALE_BOOK_OBSERVATION"):
        book.check_age(5000)
    with pytest.raises(ValueError, match="BOOK_OBSERVATION_GAP"):
        _book(policy=preflight.BookConsistencyPolicy(max_gap_ms=119))
    with pytest.raises(ValueError, match="BOOK_PRICE_DIVERGENCE"):
        _book(ticker_update={"askPrice": "10010"}, policy=preflight.BookConsistencyPolicy(max_divergence_bps=D(9)))


@pytest.mark.parametrize(("side", "amount"), [(TradeSide.BUY, D(9)), (TradeSide.SELL, D("0.0002"))])
def test_ticker_quantity_cannot_cover_missing_depth(side, amount):
    book = _book(depth_update={"bids": [["9999", "0.0001"]], "asks": [["10000", "0.0001"]]})
    with pytest.raises(ValueError, match="INSUFFICIENT_DEPTH"):
        book.bounds(side, amount)


def test_identical_observations_and_moving_ticker_both_allow_dry_run():
    class MovingTicker(preflight._OfflineVenue):
        def payload(self, path):
            result = super().payload(path)
            if path == "/api/v3/ticker/bookTicker":
                result.update(bidPrice="9998", askPrice="10001", askQty="2")
            return result

    assert _book().ask == (D(10000), D(1))
    for venue in (preflight._OfflineVenue(), MovingTicker()):
        result = preflight.dry_run(venue)
        assert result["reason"] == "ORDER_TEST_ACCEPTED"
        assert (result["attempts"], result["request_weight"], result["actual_order_submissions"]) == (15, 123, 0)
