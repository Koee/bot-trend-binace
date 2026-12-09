from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from dataclasses import asdict, replace
from decimal import Decimal as D
import json
import sqlite3
import sys
from shutil import copyfile

import pytest

from trading_bot.demo_automated import request_proposal, run_mocked
from trading_bot import demo_automated
from trading_bot import demo_preflight
from trading_bot.demo_preflight import _OfflineVenue
from trading_bot.demo_round_trip import run_round_trip
from trading_bot.providers.binance_auth import AuthenticationMethod, DemoCredentials
from trading_bot.providers.binance_demo_execution import (
    AutomatedDemoHTTPSTransport, ExecutionJournal, OFFLINE_RESEARCH_CAMPAIGN_POLICY, SyntheticVenue,
)
from trading_bot.providers.demo_automated_grant import (
    AutomatedAdmission, AutomatedGrant, FunctionalUATGrant, _ROUTES, functional_uat_budget,
)
from trading_bot.simulated_trading import SimulatedMarket
from trading_bot.strategy.trading_session import TradingSession
from test_demo_round_trip import CREDS, setup_run


def grant(extension=0):
    return AutomatedGrant(
        "1" * 32, "2" * 32, "3" * 32, 1000, 3601000, 3601000 + extension,
        "conservative-research-v1", "conservative-exit-research-v1", "demo-risk-research-v1",
    )


@pytest.fixture
def funding(tmp_path):
    scope = grant()
    gate = AutomatedAdmission(tmp_path)
    gate.activate(scope, 1000)
    gate.claim_credential_load(scope)
    journal = ExecutionJournal(tmp_path / "funding.sqlite")
    journal.create_campaign(scope.campaign_id, OFFLINE_RESEARCH_CAMPAIGN_POLICY)
    current = journal.campaign_report()

    def verify(free, predecessors=(), *, ledger=current, now=1000, observed=1000, budget="10", registry=gate):
        return registry.verify_quote_funding(scope, D(free), D(budget), ledger, predecessors,
                                             observed_ms=observed, now=now)

    return scope, gate, current, verify


def predecessor(current, proceeds, identity="old-1"):
    return current | {"campaign_id": identity, "locked_proceeds": D(proceeds), "quote_received": D(proceeds)}


@pytest.mark.parametrize(("free", "passes"), [
    ("100", False), ("108.47944266", False), ("108.47944267", True),
])
def test_independently_funded_campaign_boundary(funding, free, passes):
    scope, gate, current, verify = funding
    old = predecessor(current, "8.47944267")
    if passes:
        verify(free, (old,))
        assert gate.quote_funding(scope)["capital"] == "100"
        assert gate.quote_funding(scope)["protected_proceeds_at_check"] == "8.47944267"
    else:
        with pytest.raises(ValueError, match="INSUFFICIENT_BALANCE"):
            verify(free, (old,))
        assert gate.quote_funding(scope) is None


def test_dynamic_obligations_and_post_purchase_funding_survive_restart(funding, tmp_path):
    scope, gate, current, verify = funding
    predecessors = (predecessor(current, "8.47944267"), predecessor(current, "2.5", "old-2"))
    verify("110.97944267", predecessors)
    reopened = AutomatedAdmission(tmp_path)
    assert reopened.quote_funding(scope) == gate.quote_funding(scope)
    spent = current | {"quote_spent": D(10), "available_buy_quote": D(70)}
    verify("100.97944267", predecessors, ledger=spent, observed=2000, now=2000, registry=reopened)
    assert reopened.quote_funding(scope)["settled_spend_at_check"] == "10"
    after_tp = spent | {"locked_proceeds": D(5), "quote_received": D(5)}
    with pytest.raises(ValueError, match="INSUFFICIENT_BALANCE"):
        verify("100.97944267", predecessors, ledger=after_tp, observed=2000, now=2000, registry=reopened)
    verify("105.97944267", predecessors, ledger=after_tp, observed=2000, now=2000, registry=reopened)
    with pytest.raises(ValueError, match="CAMPAIGN_BUDGET"):
        verify("200", predecessors, ledger=spent | {"available_buy_quote": D(9)}, observed=2000, now=2000)


@pytest.mark.parametrize("changes", [
    {"locked_proceeds": D("1")}, {"inconsistent": True}, {"unresolved_orders": True},
    {"pending_buy_quote": D(1)}, {"reserved_sell_btc": D("0.001")}, {"unvalued_fees": True},
])
def test_unverified_obligations_fail_closed(funding, changes):
    _, _, current, verify = funding
    with pytest.raises(ValueError, match="AUTOMATED_FUNDING_EVIDENCE"):
        verify("200", (predecessor(current, "8.47944267") | changes,))


def test_stale_balance_and_missing_obligation_fail_closed(funding):
    _, _, current, verify = funding
    old = predecessor(current, "8.47944267")
    del old["locked_proceeds"]
    with pytest.raises(ValueError, match="AUTOMATED_FUNDING_EVIDENCE"):
        verify("200", (old,))
    with pytest.raises(ValueError, match="AUTOMATED_FUNDING_EVIDENCE"):
        verify("200", now=6000)


def test_single_workspace_admission_survives_races_and_restart(tmp_path):
    scope = grant()
    first = AutomatedAdmission(tmp_path)
    second = AutomatedAdmission(tmp_path)
    other = replace(scope, approval_id="4" * 32, session_id="5" * 32, campaign_id="6" * 32)

    def activate(gate, candidate):
        try:
            gate.activate(candidate, 1000)
            return candidate
        except ValueError:
            return None

    with ThreadPoolExecutor(2) as pool:
        results = list(pool.map(lambda args: activate(*args), ((first, scope), (second, other))))
    (winner,) = [value for value in results if value is not None]
    first.claim_credential_load(winner)
    with pytest.raises(ValueError, match="CREDENTIAL_BUDGET"):
        second.claim_credential_load(winner)
    assert activate(AutomatedAdmission(tmp_path), winner) is None
    loser = other if winner == scope else scope
    for candidate in (winner, loser):
        journal = ExecutionJournal(tmp_path / (candidate.campaign_id + ".sqlite"))
        journal.create_campaign(candidate.campaign_id, OFFLINE_RESEARCH_CAMPAIGN_POLICY)
        report = journal.campaign_report()
        if candidate == winner:
            first.verify_quote_funding(candidate, D(100), D(10), report, (), observed_ms=1000, now=1000)
        else:
            with pytest.raises(ValueError, match="AUTOMATED_FUNDING_EVIDENCE"):
                second.verify_quote_funding(candidate, D(100), D(10), report, (), observed_ms=1000, now=1000)


def test_residual_coexistence_requires_policy_and_non_executable_verified_projection(tmp_path):
    scope = grant()
    gate = AutomatedAdmission(tmp_path)
    with pytest.raises(ValueError, match="PREDECESSOR_BLOCKED"):
        gate.activate(scope, 1000, predecessors=((False, object()),))
    approved = replace(scope, residual_coexistence=True)
    with pytest.raises(ValueError, match="PREDECESSOR_BLOCKED"):
        gate.activate(approved, 1000, predecessors=((False, None),))
    gate.activate(approved, 1000, verify_residual=True)
    gate.claim_credential_load(approved)
    with pytest.raises(ValueError, match="ADMISSION_BLOCKED"):
        gate.reserve(approved, "sell_order", "POST /api/v3/order", 1000)
    with pytest.raises(ValueError, match="ADMISSION_BLOCKED"):
        AutomatedAdmission(tmp_path).activate(
            replace(approved, approval_id="4" * 32, session_id="5" * 32, campaign_id="6" * 32), 1000,
        )


def test_live_scope_validation(tmp_path):
    gate = AutomatedAdmission(tmp_path)
    for scope in (grant(900001), replace(grant(), origin="https://api.binance.com"),
                  replace(grant(), risk_version="unapproved")):
        with pytest.raises(ValueError, match="GRANT_INVALID"):
            gate.activate(scope, 1000)


def test_persistent_attempt_deadlines_and_protected_categories(tmp_path):
    scope = grant(900000)
    gate = AutomatedAdmission(tmp_path)
    gate.activate(scope, scope.start_ms)
    gate.claim_credential_load(scope)
    for index in range(6):
        gate.reserve(scope, "buy_order", "POST /api/v3/order", scope.start_ms + index * 60_000)
    gate = AutomatedAdmission(tmp_path)
    assert gate.totals(scope)["buy_order"] == (6, 6)
    with pytest.raises(ValueError, match="REQUEST_BUDGET"):
        gate.reserve(scope, "buy_order", "POST /api/v3/order", scope.start_ms + 360000)
    with pytest.raises(ValueError, match="DEADLINE"):
        gate.reserve(scope, "buy_order", "POST /api/v3/order", scope.entry_ms)
    with pytest.raises(ValueError, match="ROUTE_SCOPE"):
        gate.reserve(scope, "analysis", "POST /api/v3/order", scope.entry_ms)
    gate.reserve(scope, "sell_order", "POST /api/v3/order", scope.entry_ms)
    with pytest.raises(ValueError, match="DEADLINE"):
        gate.reserve(scope, "sell_order", "POST /api/v3/order", scope.final_ms)
    forged = replace(scope, entry_ms=scope.entry_ms - 1)
    with pytest.raises(ValueError, match="ADMISSION_BLOCKED"):
        gate.reserve(forged, "price", "GET /api/v3/ticker/bookTicker", scope.entry_ms)


def test_endpoint_caps_sum_to_accepted_proposal():
    normal = [routes for name, routes in _ROUTES.items() if name != "coexistence"]
    count = sum(count for category in normal for count, _ in category.values())
    weight = sum(count * weight for category in normal for count, weight in category.values())
    proposal = request_proposal()
    assert (count, weight) == (proposal["request_limit"], proposal["planned_weight_limit"])


def test_functional_uat_cli_completes_two_mocked_cycles(tmp_path, monkeypatch, capsys):
    journal_dir = tmp_path / "uat"
    monkeypatch.setattr(sys, "argv", [
        "demo_automated", "--dry-run", "--scenario", "functional-uat", "--retain-dry-run", str(journal_dir),
    ])
    assert demo_automated.main() == 0
    report = json.loads(capsys.readouterr().out)
    assert report["mode"] == "MOCKED_HTTPS" and report["outcome"] == "FUNCTIONAL_UAT_RECONCILED"
    assert report["fund"] == {
        "fund_id": "f" * 32, "capital": "100", "slot_a": "10", "slot_b": "10", "reserve": "20",
        "unallocated": "60", "slot": 1, "settled_a": "9.90000", "funded": 1,
    }
    assert D(report["buy_spend"]) == D("19.8")
    first, second = report["cycles"]
    assert D(first["residual_btc"]) == D(second["residual_btc"]) == D(".00000901")
    assert D(second["quote_funding"]["protected_proceeds_at_check"]) == D(first["net_quote_proceeds"])
    orders = first["orders"] + second["orders"]
    assert [item["side"] for item in orders] == ["BUY", "SELL", "BUY", "SELL"]
    assert [item["exchange_id"] for item in orders] == [1, 2, 3, 4]
    assert all(item["intent_origin"] == "FUNCTIONAL_UAT" and item["reconciled"]
               and item["allocated_acquisition_cost"] and item["fills"][0]["time_ms"] for item in orders)
    assert D(report["functional_test_cost"]) > 0
    assert all(cycle["telemetry"]["event_counts"]["entry_exit_projection"] == 1 for cycle in report["cycles"])
    assert report["attempts"] <= report["budget"]["attempts"] == 448
    assert report["request_weight"] <= report["budget"]["weight"] == 1356
    with closing(sqlite3.connect(AutomatedAdmission(journal_dir).path)) as db:
        assert db.execute("SELECT credential_load FROM admission").fetchall() == [(1,)]
        attempts = db.execute("SELECT COUNT(*) FROM requests").fetchone()
    with pytest.raises(ValueError, match="FUNCTIONAL_UAT_JOURNAL_EXISTS"):
        run_mocked(journal_dir, "functional-uat")
    with closing(sqlite3.connect(AutomatedAdmission(journal_dir).path)) as db:
        assert db.execute("SELECT COUNT(*) FROM requests").fetchone() == attempts


@pytest.mark.parametrize(("fault", "orders", "outcome"), [
    ("executable-residual", 2, "RESIDUAL_COEXISTENCE_REJECTED"),
    ("unresolved", 1, "FUNCTIONAL_UAT_TRANSITION_BLOCKED"),
    ("commission", 0, "FUNCTIONAL_UAT_TRANSITION_BLOCKED"),
    ("initial-funding", 0, "FUNCTIONAL_UAT_TRANSITION_BLOCKED"),
    ("second-funding", 2, "FUNCTIONAL_UAT_SECOND_CYCLE_INCOMPLETE"),
])
def test_functional_uat_blocks_unsafe_progression(tmp_path, fault, orders, outcome):
    report = run_mocked(tmp_path, "functional-uat", uat_fault=fault)
    assert report["outcome"] == outcome
    assert sum(len(cycle["orders"]) for cycle in report["cycles"]) == orders
    if fault == "second-funding":
        assert "INSUFFICIENT_BALANCE" in report["cycles"][-1]["reasons"]
    if fault == "initial-funding":
        assert "INSUFFICIENT_BALANCE" in report["cycles"][0]["reasons"]
        assert report["fund"]["funded"] == 0


def test_functional_uat_grant_budget_and_deadlines(tmp_path):
    scope = FunctionalUATGrant("a" * 32, "f" * 32, "b" * 32, "c" * 32, "d" * 32, 1000)
    first, second = scope.slot(0), scope.slot(1)
    admission = AutomatedAdmission(tmp_path)
    with pytest.raises(ValueError, match="FUNCTIONAL_UAT_TRANSITION_REQUIRED"):
        admission.activate(second, second.start_ms)
    admission.activate(first, first.start_ms)
    admission.claim_credential_load(first)
    assert functional_uat_budget()["endpoints"]["POST /api/v3/order"] == (4, 1)
    with pytest.raises(ValueError, match="FUNCTIONAL_UAT_GRANT_INVALID"):
        admission.reserve(replace(first, final_ms=first.final_ms + 1), "price", "GET /api/v3/ticker/bookTicker", 1000)
    with pytest.raises(ValueError, match="AUTOMATED_FUNDING_EVIDENCE"):
        admission.reserve(first, "buy_order", "POST /api/v3/order", 1000)
    with pytest.raises(ValueError, match="AUTOMATED_DEADLINE"):
        admission.reserve(first, "buy_order", "POST /api/v3/order", first.entry_ms)
    with pytest.raises(ValueError, match="AUTOMATED_DEADLINE"):
        admission.reserve(first, "sell_order", "POST /api/v3/order", first.start_ms + 780_000)


def test_functional_uat_actual_cli_is_locked_without_named_receipt(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(demo_automated, "_ROOT", tmp_path)
    monkeypatch.setattr(sys, "argv", [
        "demo_automated", "--live-functional-uat", "--approval-id", "a" * 32,
    ])

    def credential_load(*args):
        pytest.fail("credential loading requires a valid receipt")

    monkeypatch.setattr(demo_automated, "load_demo_credentials_from_file", credential_load)
    assert demo_automated.main() == 2
    assert json.loads(capsys.readouterr().out)["attempts"] == 0


def test_accelerated_automated_session_through_mocked_https(tmp_path):
    result = run_mocked(tmp_path, "ladder")
    assert result["mode"] == "MOCKED_HTTPS"
    assert result["final_verification"] == "VERIFIED", result
    assert result["attempts"] == result["confirmed_responses"] <= 1048
    assert result["request_weight"] <= 3220
    assert result["orders"][0]["purpose"] == "INITIAL_BUY", result
    assert any(order["purpose"] == "DCA_BUY" for order in result["orders"]), result
    assert any(order["purpose"] == "PARTIAL_TP_SELL" for order in result["orders"]), result
    assert result["orders"][-1]["purpose"] == "FINAL_TP_SELL", result
    assert all(order["reconciled"] and order["fills"][0]["time_ms"] for order in result["orders"])
    attempts, weight = result["request_totals"]["analysis"]
    assert attempts <= 96 and weight <= 144
    projections = [event for _, event in candle_events(tmp_path, "entry_exit_projection")]
    initial = next(event for event in projections if event["purpose"] == "INITIAL_BUY")
    dca = next(event for event in projections if event["purpose"] == "DCA_BUY")
    assert D(initial["campaign_btc"]) == D(initial["net_acquired_btc"])
    assert D(dca["campaign_btc"]) > D(dca["net_acquired_btc"])
    assert D(dca["campaign_cost"]) > D(dca["acquisition_cost"])
    assert D(dca["sell_quantity"]) > D(dca["net_acquired_btc"])
    assert result["request_totals"]["buy_preflight"] == (13 * len(projections), 121 * len(projections))


@pytest.mark.parametrize("fault", ["sell-notional", "buy-commission", "stale-commission"])
def test_automated_entry_requires_projected_exit_and_commission(tmp_path, monkeypatch, fault):
    original_payload = _OfflineVenue.payload
    original_init = SimulatedMarket.__init__
    market = None

    def init(self, venue):
        nonlocal market
        original_init(self, venue)
        market = self

    def payload(self, path):
        result = original_payload(self, path)
        if fault == "sell-notional" and path == "/api/v3/exchangeInfo":
            result["symbols"][0]["filters"][-1]["minNotional"] = "9.97"
        if fault == "buy-commission" and path == "/api/v3/account/commission":
            del result["standardCommission"]
        if fault == "stale-commission" and path == "/api/v3/account/commission":
            market.elapsed += 15_000
        return result

    monkeypatch.setattr(SimulatedMarket, "__init__", init)
    monkeypatch.setattr(_OfflineVenue, "payload", payload)
    result = run_mocked(tmp_path, "ladder", entry_duration_ms=45_000)
    assert not result["orders"] and result["reserved_quote"] == 0
    assert result["request_totals"].get("buy_order") is None
    if fault == "sell-notional":
        assert "PROJECTED_EXIT_UNSELLABLE" in result["reasons"]
        assert result["telemetry"]["latest_entry_projection"]["reason"] == "MIN_NOTIONAL"
        assert result["request_totals"]["buy_preflight"] == (13, 121)
        baseline = tmp_path / "without-projection"
        baseline.mkdir()
        monkeypatch.setattr(demo_preflight, "_project_sell", lambda *a, **kw: {"evidence": "PROJECTION_DISABLED"})
        prior = run_mocked(baseline, "ladder", entry_duration_ms=45_000)
        assert [order["purpose"] for order in prior["orders"]] == ["INITIAL_BUY"]
        assert prior["request_totals"]["buy_preflight"] == (13, 121)
    elif fault == "stale-commission":
        assert "STALE_PREFLIGHT" in result["reasons"]
        evidence = result["telemetry"]["latest_preflight_evidence"]
        assert evidence["observed"]["endpoint"] == "/api/v3/exchangeInfo"
        assert evidence["observed"]["age_ms"] >= 15_000


@pytest.mark.parametrize("extra_depth_latency", [0, 400])
def test_functional_uat_preflight_replays_actual_wire_latency(tmp_path, extra_depth_latency):
    wire = {
        "exchangeInfo": [360], "executionRules": [375], "time": [312, 594, 375, 344],
        "account": [484], "account/commission": [328], "openOrders": [610], "myFilters": [359],
        "referencePrice": [343], "ticker/bookTicker": [0, 375], "depth": [375 + extra_depth_latency],
    }
    assert sum(value for values in wire.values() for value in values) == 5234 + extra_depth_latency
    timings = {"/api/v3/" + key: iter(value + 40 for value in values) for key, values in wire.items()}
    result = run_mocked(tmp_path, "functional-uat", request_latencies=timings)
    first = result["cycles"][0]
    with closing(sqlite3.connect((tmp_path / ("c" * 32 + ".sqlite")).as_uri() + "?mode=ro", uri=True)) as db:
        payload = json.loads(db.execute("""SELECT payload FROM session_events
            WHERE kind='preflight_evidence' ORDER BY sequence LIMIT 1""").fetchone()[0])
    assert first["request_totals"]["buy_preflight"] == (13, 121)
    if not extra_depth_latency:
        assert result["outcome"] == "FUNCTIONAL_UAT_RECONCILED"
        assert payload["reason"] == "VALIDATED"
        assert payload["timings"]["/api/v3/exchangeInfo"]["age_ms"] > 5000
        assert payload["timings"]["/api/v3/account"]["age_ms"] < 5000
    else:
        assert not first["orders"]
        assert payload["reason"] == "BOOK_OBSERVATION_GAP"
        assert payload["book_timing"]["observation_span_ms"] > 1000


def test_unexitable_dca_pauses_entries_and_preserves_protective_sell(tmp_path, monkeypatch):
    from trading_bot import simulated_trading

    monkeypatch.setattr(simulated_trading, "START", simulated_trading.START // 300_000 * 300_000 + 5_000)
    original_payload = _OfflineVenue.payload
    original_project = demo_preflight._project_sell
    original_wall = SimulatedMarket.wall
    rejected_dca = False

    def payload(self, path):
        result = original_payload(self, path)
        if path == "/api/v3/exchangeInfo" and self.now - simulated_trading.START >= 300_000:
            rule = next(rule for rule in result["symbols"][0]["filters"] if rule["filterType"] == "MARKET_LOT_SIZE")
            rule["maxQty"] = "0.0015"
        return result

    def project(*args, **kwargs):
        nonlocal rejected_dca
        try:
            return original_project(*args, **kwargs)
        except ValueError:
            rejected_dca = bool(kwargs["owned_btc"])
            raise

    def wall(self):
        if rejected_dca:
            self.venue.price = D(7500)
        return original_wall(self)

    monkeypatch.setattr(_OfflineVenue, "payload", payload)
    monkeypatch.setattr(demo_preflight, "_project_sell", project)
    monkeypatch.setattr(SimulatedMarket, "wall", wall)
    report = run_mocked(tmp_path, "ladder", entry_duration_ms=350_000)
    assert report["final_verification"] == "VERIFIED"
    assert [order["purpose"] for order in report["orders"]] == ["INITIAL_BUY", "RISK_EXIT"]
    projection = report["telemetry"]["latest_entry_projection"]
    assert (projection["purpose"], projection["outcome"], projection["reason"]) == (
        "DCA_BUY", "BLOCKED", "INVALID_QUANTITY",
    )


def candle_events(root, kind):
    path = (root / "campaign.sqlite").as_uri() + "?mode=ro"
    with closing(sqlite3.connect(path, uri=True)) as db:
        return [(time, json.loads(payload)) for time, payload in db.execute(
            "SELECT time_ms,payload FROM session_events WHERE kind=? ORDER BY sequence", (kind,),
        )]


def test_candle_aware_availability_against_legacy_over_mocked_https(tmp_path, monkeypatch):
    original_init = TradingSession.__init__
    original_transport = SimulatedMarket.transport

    def mixed_regime(self, **kwargs):
        direction = self.direction
        try:
            if "interval=4h" in kwargs["url"]:
                self.direction = 1
            return original_transport(self, **kwargs)
        finally:
            self.direction = direction

    monkeypatch.setattr(SimulatedMarket, "transport", mixed_regime)

    def legacy(self, *args, **kwargs):
        original_init(self, *args, **kwargs)
        self._candle_aware = False

    results = []
    for name in ("legacy", "candle"):
        root = tmp_path / name
        root.mkdir()
        with monkeypatch.context() as patch:
            if name == "legacy":
                patch.setattr(TradingSession, "__init__", legacy)
            result = run_mocked(root, "no-trade", entry_duration_ms=820_000)
        evaluations = [(ts, event) for ts, event in candle_events(root, "evaluation") if event["evaluation"] == "buy"]
        results.append((len(evaluations), sum(event["analysis_fresh"] for _, event in evaluations)))
        assert not result["orders"] and result["final_verification"] == "VERIFIED"
        assert result["request_totals"]["analysis"] == (24, 36)
        if name == "candle":
            snapshots = candle_events(root, "analysis_result")
            assert [ts - snapshots[0][0] for ts, _ in snapshots] == [0, 485_000, 785_000]
            assert all(event["analysis_fresh"] == (ts < event["analysis_expires_ms"])
                       for ts, event in evaluations)
            for _, event in snapshots:
                assert set(event["closed_open_ms"]) == {"4h", "1h", "15m", "5m"}
                assert set(event["regime_frames"]) == {"4h", "1h"}
                assert event["regime"] == "TRANSITION" and event["regime_reason"] == "CONFLICTING_TIMEFRAMES"
                assert event["regime_frames"]["4h"]["classification"] == "BULLISH"
                assert event["regime_frames"]["1h"]["classification"] == "BEARISH"
                assert event["regime_frames"]["4h"]["conditions"]["BULLISH"]["structure"] == "PASS"
                assert event["regime_frames"]["1h"]["conditions"]["BULLISH"]["directional_indicator"] == "FAIL"
    assert results == [(161, 18), (161, 101)]


@pytest.mark.parametrize("fault", ["delayed", "missing", "invalid", "exchange-clock"])
def test_candle_aware_invalid_analysis_blocks_fresh_price(tmp_path, monkeypatch, fault):
    original_transport = SimulatedMarket.transport
    original_payload = _OfflineVenue.payload

    def klines(self, **kwargs):
        response = original_transport(self, **kwargs)
        if self.elapsed and "interval=5m" in kwargs["url"]:
            rows = json.loads(response.body)
            if fault == "delayed":
                rows.pop(-2)
            elif fault == "missing":
                rows.pop(-10)
            elif fault == "invalid":
                rows[-2][2] = "0"
            return replace(response, body=json.dumps(rows).encode())
        return response

    def payload(self, path):
        result = original_payload(self, path)
        if path == "/api/v3/time" and fault == "exchange-clock" and self.now % 300_000 < 50_000:
            return {"serverTime": result["serverTime"] + 60_000}
        return result

    monkeypatch.setattr(SimulatedMarket, "transport", klines)
    monkeypatch.setattr(_OfflineVenue, "payload", payload)
    report = run_mocked(tmp_path, "no-trade", entry_duration_ms=520_000)
    analysis = candle_events(tmp_path, "analysis_result")
    assert analysis[0][1]["analysis_fresh"]
    assert not analysis[-1][1]["analysis_fresh"]
    assert len(analysis) == 2
    assert report["telemetry"]["latest_price"]["confirmed"]
    assert report["telemetry"]["latest_decision"]["analysis_fresh"] is False
    assert not report["orders"]


def test_candle_expiry_before_automated_submit(tmp_path, monkeypatch):
    from trading_bot import simulated_trading

    monkeypatch.setattr(simulated_trading, "START", simulated_trading.START // 300_000 * 300_000 + 280_000)
    original_preflight = demo_automated.AutomatedApplication._preflight

    def preflight(self, *args):
        result = original_preflight(self, *args)
        self.wall.__self__.elapsed += 25_000
        return result

    monkeypatch.setattr(demo_automated.AutomatedApplication, "_preflight", preflight)
    report = run_mocked(tmp_path, "ladder", entry_duration_ms=55_000)
    assert "STALE_OR_UNVERIFIED_MARKET" in report["reasons"]
    assert report["telemetry"]["event_counts"]["preflight"] == 1
    assert not report["orders"] and report["reserved_quote"] == 0


def test_ambiguous_automated_order_preserves_reservation(tmp_path):
    result = run_mocked(tmp_path, "unknown")
    assert result["final_verification"] == "RECONCILIATION_REQUIRED", result
    assert len(result["orders"]) == 1 and result["orders"][0]["status"] == "UNKNOWN"
    assert result["reserved_quote"] > 0 and result["unresolved_orders"]
    state = AutomatedAdmission(tmp_path).totals(replace(grant(), approval_id="a" * 32))
    assert state["buy_order"] == (1, 1)


def test_hybrid_stop_preempts_buy_through_mocked_https(tmp_path, monkeypatch):
    wall = SimulatedMarket.wall
    monkeypatch.setattr(SimulatedMarket, "wall", lambda self: wall(self) + (1000 if self.elapsed >= 45_000 else 0))
    result = run_mocked(tmp_path, "stop")
    assert result["final_verification"] == "VERIFIED", result
    assert [order["purpose"] for order in result["orders"]] == ["INITIAL_BUY", "RISK_EXIT"], result
    assert any(event["decision"] == "RISK_EXIT" and not event["analysis_fresh"]
               for _, event in candle_events(tmp_path, "evaluation"))


def test_sell_only_extension_uses_original_entry_deadline(tmp_path):
    result = run_mocked(tmp_path, "stop", extension=True, entry_duration_ms=45_000)
    assert result["final_verification"] == "VERIFIED", result
    buy, sale = result["orders"]
    assert buy["fills"][0]["time_ms"] < result["entry_deadline_ms"] <= sale["fills"][0]["time_ms"]
    assert sale["purpose"] == "RISK_EXIT"


@pytest.mark.parametrize("scenario", [
    "no-trade", "insufficient", "exact", "restart-trade", "executable-residual", "stale-probe",
    "unknown-filter", "applicable-filter",
])
def test_live_entry_mocked_with_verified_residual_predecessor(monkeypatch, tmp_path, scenario, capsys):
    journal, exchange, _, transport = setup_run(monkeypatch, tmp_path, "below-lot-residual")
    assert run_round_trip(journal, transport, CREDS, wall=lambda: exchange.fixture.now,
                          monotonic=lambda: exchange.clock)["reason"] == "ROUND_TRIP_RECONCILED"
    locked_proceeds = journal.campaign_report()["locked_proceeds"]
    old_dir = tmp_path / "data" / "demo-round-trip-approvals"
    old_dir.mkdir(parents=True)
    old_path = old_dir / "old.sqlite"
    copyfile(journal._path, old_path)
    before = old_path.read_bytes()

    market = SimulatedMarket(SyntheticVenue())
    market.direction = -1 if scenario == "no-trade" else 1
    fixture = _OfflineVenue()
    duration = 120000 if scenario == "restart-trade" else 30000
    scope = replace(grant(), start_ms=market.wall(), entry_ms=market.wall() + duration,
                    final_ms=market.wall() + duration, residual_coexistence=True,
                    predecessor_campaign_ids=(journal.campaign_report()["campaign_id"],))
    vault = tmp_path / "data" / "demo-automated-approvals"
    vault.mkdir()
    (vault / (scope.approval_id + ".json")).write_text(json.dumps(asdict(scope)), encoding="utf-8")
    loads = []
    balances = {"USDT": D(100) + locked_proceeds, "BTC": D("0.00000981")}
    crossed = scenario == "restart-trade"
    visited = []
    symbol_filters = [
        dict(filterType="ICEBERG_PARTS", limit=100),
        dict(filterType="MAX_NUM_ALGO_ORDERS", maxNumAlgoOrders=5),
        dict(filterType="MAX_NUM_ICEBERG_ORDERS", maxNumIcebergOrders=5),
        dict(filterType="MAX_NUM_ORDER_AMENDS", maxNumOrderAmends=10),
        dict(filterType="MAX_NUM_ORDER_LISTS", maxNumOrderLists=20),
        dict(filterType="TRAILING_DELTA", minTrailingAboveDelta=10, maxTrailingAboveDelta=2000,
             minTrailingBelowDelta=10, maxTrailingBelowDelta=2000),
    ]
    exchange_filter_names = (
        "EXCHANGE_MAX_NUM_ALGO_ORDERS", "EXCHANGE_MAX_NUM_ICEBERG_ORDERS", "EXCHANGE_MAX_NUM_ORDER_LISTS",
    )
    inapplicable_filters = sorted([row["filterType"] for row in symbol_filters] + list(exchange_filter_names))

    def load(path):
        loads.append(path.name)
        return DemoCredentials(method=AuthenticationMethod.HMAC_SHA256,
                               api_key="mock-trading-key", secret="mock-trading-secret")

    def send(self, request, entry):
        fixture.now = market.wall()
        if request.endpoint == "/api/v3/klines":
            response = market.transport(method=request.method, url=request.origin + request.endpoint + "?" + request.query,
                                        headers={}, timeout=2)
            status, body = response.status, response.body
        elif scenario == "restart-trade" and request.endpoint in ("/api/v3/order", "/api/v3/myTrades"):
            status, body = market.venue(request)
            if request.method == "POST":
                order, fill = next(reversed(market.venue.orders.values()))
                fill["time"] = market.wall()
                direction = 1 if order["side"] == "BUY" else -1
                balances["BTC"] += direction * D(fill["qty"])
                balances["USDT"] -= direction * D(fill["quoteQty"]) + D(fill["commission"])
        elif request.method == "POST":
            assert scenario == "exact" and request.endpoint == "/api/v3/order"
            status, body = 400, b'{"code":-1013}'
        else:
            payload = fixture.payload(request.endpoint)
            if request.endpoint == "/api/v3/exchangeInfo":
                payload["symbols"][0]["filters"].extend(symbol_filters)
                payload["exchangeFilters"] = [dict(filterType=name) for name in exchange_filter_names]
                if scenario == "unknown-filter":
                    payload["symbols"][0]["filters"].append(dict(filterType="FUTURE_MARKET_FILTER"))
                if scenario == "applicable-filter":
                    payload["symbols"][0]["filters"].append(dict(filterType="MAX_POSITION", maxPosition="1"))
                for rule in payload["symbols"][0]["filters"]:
                    if rule["filterType"] == "LOT_SIZE" and scenario != "executable-residual":
                        rule.update(minQty="0.00001", stepSize="0.00001")
            elif request.endpoint == "/api/v3/ticker/bookTicker" and crossed:
                payload.update(bidPrice="10000", askPrice="10000")
            elif request.endpoint == "/api/v3/ticker/bookTicker" and scenario == "stale-probe":
                market.elapsed += 5000
            elif scenario == "restart-trade" and request.endpoint == "/api/v3/account":
                payload["balances"] = [dict(asset=asset, free=str(amount), locked="0")
                                       for asset, amount in balances.items()]
            elif scenario == "restart-trade" and request.endpoint == "/api/v3/referencePrice":
                payload["referencePrice"] = str(market.venue.price)
            elif scenario == "restart-trade" and request.endpoint == "/api/v3/ticker/bookTicker":
                payload.update(bidPrice=str(market.venue.price - D(".01")), askPrice=str(market.venue.price))
            elif scenario == "restart-trade" and request.endpoint == "/api/v3/depth":
                payload.update(bids=[[str(market.venue.price - D(".01")), "1"]],
                               asks=[[str(market.venue.price), "1"]])
            elif request.endpoint == "/api/v3/account":
                free = D(100) + (locked_proceeds if scenario == "exact" else D(0))
                payload["balances"][0].update(free=str(free), locked="5")
                payload["balances"].append(dict(asset="BTC", free="0.00000981", locked="0"))
            status, body = 200, json.dumps(payload).encode()
        self.confirmed_responses += 1
        entry["responses"] += 1
        return status, body

    monkeypatch.setattr(AutomatedDemoHTTPSTransport, "_send", send)
    monkeypatch.setattr(demo_automated, "_wall_ms", market.wall)
    monkeypatch.setattr(demo_automated, "_monotonic_ms", market.clock)
    monkeypatch.setattr(demo_automated, "sleep", lambda seconds: setattr(market, "elapsed", market.elapsed + 5000))
    monkeypatch.setattr(demo_automated, "load_demo_credentials_from_file", load)
    if scenario in ("restart-trade", "executable-residual", "stale-probe", "unknown-filter", "applicable-filter"):
        def cli(*args):
            with monkeypatch.context() as context:
                context.setattr(demo_automated, "_ROOT", tmp_path)
                context.setattr(sys, "argv", ["demo_automated", *args])
                code = demo_automated.main()
            return code, json.loads(capsys.readouterr().out)

        code, blocked = cli("--live", "--approval-id", scope.approval_id)
        assert code == 1
        assert blocked["reason"] == {
            "restart-trade": "BOOK_TICKER_SPREAD_INVALID", "executable-residual": "RESIDUAL_COEXISTENCE_REJECTED",
            "stale-probe": "COEXISTENCE_EVIDENCE_STALE",
            "unknown-filter": "COEXISTENCE_SYMBOL_FILTERS_REJECTED",
            "applicable-filter": "COEXISTENCE_SYMBOL_FILTERS_REJECTED",
        }[scenario]
        assert blocked["observed"] and blocked["expected"] and blocked["source"]
        if scenario in ("unknown-filter", "applicable-filter"):
            assert blocked["observed"]["unsupported_filter_count"] == 1
            assert blocked["observed"]["inapplicable_filters"] == inapplicable_filters
        failed_path = vault / (scope.campaign_id + ".sqlite")
        failed_bytes = failed_path.read_bytes()
        with pytest.raises(ValueError, match="SESSION_NOT_STARTED"):
            demo_automated._local_report(failed_path)
        assert cli("--retire-unstarted", scope.approval_id)[0] == 0
        assert failed_path.read_bytes() == failed_bytes
        assert cli("--live", "--approval-id", scope.approval_id)[1]["reason"] == "AUTOMATED_ADMISSION_BLOCKED"
        if scenario != "restart-trade":
            return
        crossed = False
        market.elapsed += 60_000
        scope = replace(scope, approval_id="4" * 32, session_id="5" * 32, campaign_id="6" * 32,
                        start_ms=market.wall(), entry_ms=market.wall() + duration, final_ms=market.wall() + duration)
        (vault / (scope.approval_id + ".json")).write_text(json.dumps(asdict(scope)), encoding="utf-8")

        def advance(seconds):
            state = demo_automated._status(tmp_path, scope.campaign_id)
            visited.append(state)
            market.elapsed += 5000
            if market.wall() - scope.start_ms >= 45000:
                market.venue.price = D(7500)
            if len(market.venue.orders) == 2:
                assert cli("--stop", scope.campaign_id)[0] == 0

        monkeypatch.setattr(demo_automated, "sleep", advance)
        code, result = cli("--live", "--approval-id", scope.approval_id)
        assert code == 0 and result["final_verification"] == "VERIFIED", result
        assert [order["purpose"] for order in result["orders"]] == ["INITIAL_BUY", "RISK_EXIT"]
        assert all(order["reconciled"] and order["fills"] for order in result["orders"])
        assert "OPERATOR_STOP_REQUESTED" in result["reasons"]
        admission_event = result["telemetry"]["lifecycle"]["RESIDUAL_ADMISSION_CONFIRMED"]
        assert admission_event["inapplicable_filters"] == inapplicable_filters
        assert any(state["state"] == "RUNNING" and state["telemetry"]["latest_analysis"]["valid"]
                   and state["telemetry"]["latest_decision"] for state in visited)
        assert cli("--retire-unstarted", scope.approval_id)[0] == 2
        assert old_path.read_bytes() == before
        return
    result = demo_automated._live(scope.approval_id, tmp_path)
    assert result["final_verification"] == "VERIFIED", result
    assert not result["residual_btc"]
    if scenario == "exact":
        assert [order["status"] for order in result["orders"]] == ["REJECTED"]
        assert D(result["quote_funding"]["protected_proceeds_at_check"]) == locked_proceeds
    else:
        assert not result["orders"]
    assert str(result["residual_exposure"][0]["btc"]) == "0.00000981"
    assert result["request_totals"]["coexistence"] == (2, 22)
    if scenario == "insufficient":
        assert result["request_totals"]["buy_preflight"] == (13, 121)
        assert "INSUFFICIENT_BALANCE" in result["reasons"]
        assert result["quote_funding"] is None
    assert loads == [".env.demo-trade"]
    assert old_path.read_bytes() == before
    with pytest.raises(ValueError, match="AUTOMATED_ADMISSION_BLOCKED"):
        demo_automated._live(scope.approval_id, tmp_path)
    old_path.rename(old_path.with_suffix(".retired"))
    with pytest.raises(ValueError, match="AUTOMATED_FUNDING_EVIDENCE"):
        demo_automated._live(scope.approval_id, tmp_path)
    assert loads == [".env.demo-trade"]
