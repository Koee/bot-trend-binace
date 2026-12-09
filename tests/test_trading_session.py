"""Runnable offline UAT using the real coordinator, strategies and execution journal."""

import json
import subprocess
import sys
from dataclasses import replace
from decimal import Decimal as D
from urllib.parse import parse_qs, urlsplit

import pytest

from test_binance_symbols import payload
from test_campaign_ledger import APPROVAL, evidence, setup
from test_demo_uat import no_exchange_transport
from test_multi_timeframe import BASE
from trading_bot.market.demo_orders import CampaignState
from trading_bot.providers import binance_public as api
from trading_bot.providers.binance_demo_execution import (
    ExecutionJournal, OFFLINE_RESEARCH_CAMPAIGN_POLICY, OfflineRecoveryApproval,
)
from trading_bot.providers.binance_klines import INTERVAL_MS
from trading_bot.strategy.exit_policy import ExitPolicy, SellFeeEstimate
from trading_bot.strategy.trading_session import PriceObservation, RiskObservation, RunState, TradingSession

pytestmark = pytest.mark.parametrize("setup", [OFFLINE_RESEARCH_CAMPAIGN_POLICY], indirect=True)
ALLOW = RiskObservation(True, True)


class Simulation:
    def __init__(self, setup, evidence):
        self.venue, self.journal, _, _ = setup
        self.evidence = replace(evidence, buy_quote_fee_rate_cap=D(0), sell_base_fee_rate_cap=D(0))
        self.evidence = replace(self.evidence, symbol=replace(evidence.symbol, symbol_filters=tuple(
            replace(rule, values=dict(rule.values) | {"stepSize": D(".000001")})
            if rule.filter_type in ("LOT_SIZE", "MARKET_LOT_SIZE") else rule for rule in evidence.symbol.symbol_filters
        )))
        self.approval = replace(APPROVAL, expires_ms=1_200_000, max_buy_submissions=7)
        self.wall = BASE
        self.mono = 0
        self.price = D(10000)
        self.direction = 1
        self.price_missing = False
        self.price_age = 0
        self.preflight_age = 0
        self.public_attempts = 0
        self.on_submit = None

    def advance(self, ms, *, price=None, direction=None):
        self.wall += ms
        self.mono += ms
        if price is not None:
            self.price = self.venue.price = D(price)
        if direction is not None:
            self.direction = direction

    def execution(self, request):
        if self.on_submit is not None and request.method == "POST":
            self.on_submit()
        return self.venue.send(request)

    def market(self, *, method, url, headers, timeout):
        self.public_attempts += 1
        target = urlsplit(url)
        assert method == "GET" and target.netloc == "demo-api.binance.com"
        if target.path == "/api/v3/time":
            result = {"serverTime": self.wall}
        else:
            query = parse_qs(target.query)
            interval = query["interval"][0]
            assert query["symbol"] == ["BTCUSDT"] and query["limit"] == ["200"]
            step = INTERVAL_MS[interval]
            first = self.wall // step * step - 199 * step
            result = []
            for index in range(200):
                opened = first + index * step
                close = open_price = self.price
                if interval in ("4h", "1h"):
                    close = open_price = 10000 + self.direction * (2 * index + (0, 10, 18, 10, 4, 0)[index % 6])
                    high, low = close + 2, close - 2
                elif interval == "15m":
                    high, low = close + 2, close - (2 if index % 8 == 2 else 1)
                else:
                    close += 0 if index == 198 else -2 if index % 2 == 0 else 1
                    open_price, high, low = close - 1, close + 1, close - 2
                result.append([opened, str(open_price), str(high), str(low), str(close), "2",
                               opened + step - 1, "20", 4, "1", "10", "0"])
        return api.HTTPResponse(200, {}, json.dumps(result).encode())

    def controller(self, *, restart=False, authorized=True, **kwargs):
        journal = ExecutionJournal(self.journal._path) if restart else self.journal
        return TradingSession(
            journal, approval=self.approval if authorized else None, wall_ms=lambda: self.wall,
            monotonic_ms=lambda: self.mono, execution_transport=self.execution, server_time=lambda _: self.wall,
            market_transport=self.market, price_source=lambda: None if self.price_missing else PriceObservation(
                api.PublicEnvironment.DEMO_PUBLIC, "BTCUSDT", self.wall - self.price_age, self.price, self.price),
            market_evidence_source=lambda: replace(self.evidence, observed_ms=self.wall - self.preflight_age),
            fees=SellFeeEstimate(D(".001"), D(0)),
            exit_policy=ExitPolicy(levels=2), **kwargs,
        )


def test_complete_profitable_campaign_and_tp_restart(setup, evidence):
    sim = Simulation(setup, evidence)
    runner = sim.controller()
    started = runner.start("profitable")
    assert started["deadline_ms"] - started["start_ms"] == 3_600_000
    assert runner.tick(ALLOW)["last_intent"].startswith("research_")
    assert runner.tick(ALLOW)["owned_btc"] == D(".001")
    sim.advance(300_000, price="9765.625")
    runner.tick(ALLOW)
    after_buy = runner.tick(ALLOW)
    assert after_buy["buy_entries"] == 2 and after_buy["invested_quote"] == 20
    sim.advance(300_000, price=11000)
    runner.tick(ALLOW)
    partial = runner.tick(ALLOW)
    assert partial["tp_completed"] == (1,) and partial["locked_proceeds"] == D("11.132")
    assert partial["remaining_exposure"] == 60
    restarted = sim.controller(restart=True)
    restored = restarted.tick(ALLOW)
    assert restored["reason"] == "EXPLICIT_RESUME_REQUIRED"
    assert restored["plan"] == partial["plan"] and restored["tp_completed"] == (1,)
    assert restored["deadline_ms"] == started["deadline_ms"]
    restarted.resume()
    sim.advance(300_000)
    final = restarted.tick(ALLOW)
    assert final["last_intent"] == partial["plan"].levels[-1].intent_id
    assert final["order_attempts"] == 4
    done = restarted.tick(ALLOW)
    assert done["campaign_state"] is CampaignState.CLOSED and done["realized_pnl"] == D("2.264")
    assert done["tp_completed"] == (1, 2) and not done["execution_ready"]


def test_stale_analysis_price_stop_and_degraded_protection(setup, evidence):
    sim = Simulation(setup, evidence)
    runner = sim.controller()
    runner.start("loss")
    runner.tick(ALLOW)
    runner.tick(ALLOW)
    sim.advance(45_000, price=3000)
    sim.price_missing = True
    stale = runner.tick(ALLOW)
    assert stale["protection_degraded"] and stale["owned_btc"] == D(".001")
    sim.price_missing = False
    sim.advance(5_000, price=7500)
    triggered = runner.tick(ALLOW)
    assert triggered["risk_triggers"] == ("CAPITAL_LOSS_LIMIT",)
    assert triggered["last_intent"].startswith("risk_") and triggered["analysis_attempts"] == 8
    result = runner.tick(ALLOW)
    assert result["realized_pnl"] == D("-2.50") and result["campaign_state"] is CampaignState.CLOSED


def test_unknown_restart_recovery_and_expiry(setup, evidence):
    sim = Simulation(setup, evidence)
    runner = sim.controller()
    started = runner.start("recovery")
    sim.venue.timeout = True
    unknown = runner.tick(ALLOW)
    assert unknown["state"] is RunState.RECONCILIATION_REQUIRED and unknown["reserved_quote"] == 10
    order = sim.journal.orders()[0]
    restarted = sim.controller(restart=True)
    assert restarted.tick(ALLOW)["order_attempts"] == 1
    grant = OfflineRecoveryApproval("recover", "campaign-a", (order.client_id,), 0, 1000)
    settled = restarted.recover(grant, order.client_id)
    assert settled["owned_btc"] == D(".001") and settled["reserved_quote"] == 0
    sim.advance(3_600_000)
    expired = restarted.tick(ALLOW)
    assert expired["reason"] == "SESSION_EXIT_REQUIRED" and expired["deadline_ms"] == started["deadline_ms"]
    assert expired["owned_btc"] == settled["owned_btc"] and expired["order_attempts"] == 1


def test_lifecycle_zero_trades_and_separate_cadences(setup, evidence):
    sim = Simulation(setup, evidence)
    with pytest.raises(ValueError, match="EXECUTION_LOCKED"):
        sim.controller(authorized=False).start("default")
    runner = sim.controller()
    runner.start("empty")
    with pytest.raises(ValueError, match="SESSION_ALREADY_STARTED"):
        runner.start("duplicate")
    sim.direction = -1
    assert runner.tick(ALLOW)["reason"] == "REGIME_BLOCKED"
    sim.advance(5_000)
    paused = runner.pause()
    assert paused["state"] is RunState.PAUSED
    second = runner.tick(ALLOW)
    assert second["price_observations"] == 2 and second["analysis_attempts"] == 8
    runner.resume()
    sim.advance(295_000)
    third = runner.tick(ALLOW)
    assert third["price_observations"] == 3 and third["analysis_attempts"] == 16
    sim.advance(3_300_000)
    done = runner.tick(ALLOW)
    assert done["state"] is RunState.COMPLETED and done["order_attempts"] == 0
    assert not sim.venue.calls


def test_concurrent_operation_stop_and_below_notional_exit(setup, evidence):
    sim = Simulation(setup, evidence)
    runner = sim.controller()
    runner.start("no-overlap")

    def competing():
        with pytest.raises(ValueError, match="SESSION_OPERATION_BUSY"):
            sim.controller(restart=True).tick(ALLOW)

    sim.on_submit = competing
    runner.tick(ALLOW)
    sim.on_submit = None
    runner.tick(ALLOW)
    sim.advance(300_000, price=2000, direction=-1)
    blocked = runner.tick(ALLOW)
    assert blocked["reason"] == "MIN_NOTIONAL" and blocked["order_attempts"] == 1
    assert "MARKET_INVALIDATED" in blocked["risk_triggers"] and blocked["owned_btc"] == D(".001")
    stopped = runner.stop()
    assert stopped["state"] is RunState.STOPPED and runner.tick(ALLOW)["owned_btc"] == stopped["owned_btc"]


def test_restarts_with_interrupted_flag_and_managed_session_exit(setup, evidence):
    sim = Simulation(setup, evidence)
    runner = sim.controller()
    runner.start("managed-exit")
    runner.tick(ALLOW)
    runner.tick(ALLOW)
    with sim.journal.transaction() as db:
        db.execute("UPDATE trading_session SET operating=1")
    restarted = sim.controller(restart=True)
    assert restarted.tick(ALLOW)["reason"] == "EXPLICIT_RESUME_REQUIRED"
    restarted.resume()
    sim.advance(5000)
    sim.price_age = 5000
    degraded = restarted.tick(RiskObservation(True, False, exit_requested=True))
    assert degraded["reason"] == "EXECUTION_PRICE_UNAVAILABLE" and degraded["session_exit_required"]
    sim.advance(5000)
    sim.price_age = 0
    blocked = restarted.tick(RiskObservation(True, False))
    assert blocked["reason"] == "EXIT_RISK_PERMISSION_REQUIRED" and blocked["order_attempts"] == 1
    managed = restarted.tick(ALLOW)
    assert managed["order_attempts"] == 2 and managed["risk_triggers"] == ("SESSION_EXIT_REQUESTED",)
    assert restarted.tick(ALLOW)["state"] is RunState.COMPLETED


def test_shorter_write_grant_cannot_be_renewed_by_resume(setup, evidence):
    sim = Simulation(setup, evidence)
    runner = sim.controller()
    started = runner.start("short-write-window")
    runner.tick(ALLOW)
    runner.tick(ALLOW)
    sim.advance(1_200_000, price=11000)
    blocked = runner.tick(ALLOW)
    assert blocked["reason"] == "SESSION_EXECUTION_LOCKED" and blocked["order_attempts"] == 1
    assert blocked["owned_btc"] == D(".001") and not blocked["session_exit_required"]
    restarted = sim.controller(restart=True)
    with pytest.raises(ValueError, match="SESSION_EXECUTION_LOCKED"):
        restarted.resume()
    assert restarted.report()["deadline_ms"] == started["deadline_ms"]


def test_fresh_bid_never_refreshes_old_account_and_filters(setup, evidence):
    sim = Simulation(setup, evidence)
    runner = sim.controller()
    runner.start("independent-evidence")
    runner.tick(ALLOW)
    runner.tick(ALLOW)
    sim.advance(45_000, price=7500)
    sim.preflight_age = 5000
    blocked = runner.tick(ALLOW)
    assert blocked["reason"] == "PREFLIGHT_EVIDENCE_UNAVAILABLE"
    assert blocked["risk_triggers"] == ("CAPITAL_LOSS_LIMIT",)
    assert blocked["estimated_unrealized_pnl"] == D("-2.5075")
    assert blocked["order_attempts"] == 1 and blocked["owned_btc"] == D(".001")


def test_session_scoped_grant_rejects_non_simulated_transport(setup, evidence):
    from trading_bot.providers.binance_demo_execution import SyntheticSessionApproval

    sim = Simulation(setup, evidence)
    sim.approval = SyntheticSessionApproval(
        "campaign-a", 0, 3_600_000, budget=D(100), allowed_operations=("submit", "order", "fills"),
    )
    with pytest.raises(ValueError, match="EXECUTION_LOCKED"):
        sim.controller().start("transport-denied")
    assert not sim.venue.calls


def test_runnable_simulation_reuses_real_ladder_and_reports_fills(setup, tmp_path):
    from trading_bot.simulated_trading import run_simulation

    report, dashboard = run_simulation(tmp_path / "runtime.sqlite")
    assert report["mode"] == "SIMULATED" and report["elapsed_ms"] == 3_600_000
    assert report["mock_signed_requests"]["POST /api/v3/order"] == 8
    assert report["attempts_at_20_minutes"] < report["order_attempts"]
    assert report["buy_entries"] == 6 and "BUY_SLOT_LIMIT" in report["reason_history"]
    assert D(report["invested_quote"]) <= 80 and report["tp_completed"] == [1, 2]
    assert report["restarted"] and D(report["realized_pnl"]) > 0 and len(report["confirmed_fills"]) == 8
    assert dashboard["trading_session"] == report


def test_expired_write_grant_preserves_unknown_reservation_across_process(setup, evidence):
    sim = Simulation(setup, evidence)
    runner = sim.controller()
    runner.start("restart-after-expiry")
    sim.venue.timeout = True
    submitted = runner.tick(ALLOW)
    order = sim.journal.orders()[0]
    sim.advance(1_200_000)
    assert runner.tick(ALLOW)["reserved_quote"] == 10
    program = (
        "import json,sys\n"
        "from pathlib import Path\n"
        "from trading_bot.providers.binance_demo_execution import ExecutionJournal\n"
        "state,ledger,attempts,busy=ExecutionJournal(Path(sys.argv[1])).trading_session_snapshot()\n"
        "print(json.dumps([state['deadline'],state['execution_deadline'],str(ledger['pending_buy_quote']),"
        "ledger['orders'][0].client_id,attempts['submit'],busy]))\n"
    )
    child = subprocess.run([sys.executable, "-B", "-c", program, str(sim.journal._path)],
                           check=True, capture_output=True, text=True, timeout=15)
    deadline, grant_deadline, reserved, client, attempts, busy = json.loads(child.stdout)
    assert [deadline, grant_deadline, D(reserved), client, attempts, busy] == [
        submitted["deadline_ms"], submitted["execution_deadline_ms"], D(10), order.client_id, 1, False,
    ]
    resumed = sim.controller(restart=True)
    grant = OfflineRecoveryApproval("after-expiry", "campaign-a", (order.client_id,),
                                    1_200_000, 1_210_000)
    recovered = resumed.recover(grant, order.client_id)
    assert recovered["order_attempts"] == 1 and recovered["reserved_quote"] == 0
    with pytest.raises(ValueError, match="SESSION_EXECUTION_LOCKED"):
        resumed.resume()
