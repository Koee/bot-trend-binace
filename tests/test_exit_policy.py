from dataclasses import replace
from decimal import Decimal as D

import pytest

from test_adaptive_dca import evaluate, snapshot
from test_binance_symbols import payload
from test_campaign_ledger import APPROVAL, evidence, market, setup, submit
from test_demo_uat import no_exchange_transport
from test_multi_timeframe_analysis import analyze, dataset
from trading_bot.market.demo_orders import OrderPurpose as Purpose
from trading_bot.providers.binance_demo_execution import OFFLINE_RESEARCH_CAMPAIGN_POLICY
from trading_bot.strategy.exit_policy import ExitAction, ExitPolicy, SellFeeEstimate, SessionState, evaluate_exit

pytestmark = pytest.mark.parametrize("setup", [OFFLINE_RESEARCH_CAMPAIGN_POLICY], indirect=True)
FEES = SellFeeEstimate(D(".001"), D(0))


def decision(data, journal, evidence, **overrides):
    now = data.common_cutoff_ms
    inputs = dict(symbol=evidence.symbol, fees=FEES, observed_ms=now, now_ms=now,
                  session=SessionState(now - 1000, now + 3600000))
    return evaluate_exit(data, journal.campaign_report(), **(inputs | overrides))


def buy(session, evidence, amount="9", purpose=Purpose.INITIAL_BUY, price=10000):
    order = submit(session, purpose, amount, market(evidence, price), f"entry-{purpose.value}")
    return session.reconcile(order.client_id)


def settle_sale(candidate, session, venue, evidence, price, *, fee=D(0), asset="USDT"):
    venue.price, venue.fee, venue.fee_asset = D(price), fee, asset
    order = submit(session, candidate.purpose, str(candidate.quantity), market(evidence, price), candidate.intent_id)
    return session.reconcile(order.client_id)


def test_replan_after_dca_and_complete_fee_adjusted_exit(setup, evidence):
    venue, journal, _, make = setup
    session = make()
    venue.fee = D(".01")
    data = snapshot(10000)
    initial = evaluate(data, journal.campaign_report())
    assert initial.purpose is Purpose.INITIAL_BUY
    order = submit(session, initial.purpose, "9", market(evidence, 10000), initial.candidate_id)
    session.reconcile(order.client_id)
    first = decision(data, journal, evidence)
    assert first.action is ExitAction.WAIT and len(first.plan.levels) == 1
    assert first.acquisition_cost == D("9.01") and first.actual_fees == (("USDT", D(".01")),)
    assert D(10021) < first.break_even < D(10022)
    venue.price = D(8000)
    pullback = evaluate(snapshot(8000, shift_ms=300000), journal.campaign_report())
    assert pullback.purpose is Purpose.DCA_BUY
    order = submit(session, pullback.purpose, "9", market(evidence, 8000), pullback.candidate_id)
    session.reconcile(order.client_id)
    data = snapshot(11000, shift_ms=600000)
    policy = ExitPolicy(levels=2)
    report = journal.campaign_report()
    partial = decision(data, journal, evidence, policy=policy, plan=first.plan)
    assert partial.action is ExitAction.PARTIAL_TP_SELL
    assert partial.plan.plan_id != first.plan.plan_id
    assert partial.acquisition_cost == D("18.02") and partial.owned_btc == D(".002025")
    assert partial.quantity == D(".00101")
    assert partial.expected_net_proceeds == D("11.09889") and partial.realized_pnl is None
    assert partial == decision(data, journal, evidence, policy=policy)
    assert report == journal.campaign_report() and not partial.execution_ready
    settle_sale(partial, session, venue, evidence, 11000, fee=D(".01"))
    after = journal.campaign_report()
    assert after["locked_proceeds"] == D("11.10")
    assert evaluate(data, after).reason == "CONFIRMED_EXIT_FILL"
    assert decision(data, journal, evidence, policy=policy).reason == "ORIGINAL_EXIT_PLAN_REQUIRED"
    final = decision(data, journal, evidence, policy=policy, plan=partial.plan)
    assert final.action is ExitAction.FINAL_TP_SELL and final.completed_levels == (1,)
    assert final.intent_id != partial.intent_id and final.quantity == D(".00101")
    assert decision(snapshot(11100, shift_ms=900000), journal, evidence,
                    policy=policy, plan=partial.plan).intent_id == final.intent_id
    altered = replace(partial.plan, levels=(partial.plan.levels[0], replace(final.level, quantity=final.quantity * 2)))
    assert decision(data, journal, evidence, policy=policy, plan=altered).reason == "ORIGINAL_EXIT_PLAN_REQUIRED"
    settle_sale(final, session, venue, evidence, 11000, fee=D(".01"))
    residual = journal.campaign_report()
    assert residual["residual_btc"] == D(".000005") and not residual["closed"]
    assert decision(data, journal, evidence, policy=policy, plan=partial.plan).reason == "EXIT_RESIDUAL_REVIEW_REQUIRED"


def test_two_level_campaign_closes_only_after_reconciliation(setup, evidence):
    venue, journal, _, make = setup
    session = make()
    buy(session, evidence, amount="8")
    buy(session, evidence, amount="8", purpose=Purpose.DCA_BUY)
    data = snapshot(11000)
    policy = ExitPolicy(levels=2)
    partial = decision(data, journal, evidence, policy=policy)
    assert partial.quantity == D(".0008")
    settle_sale(partial, session, venue, evidence, 11000)
    final = decision(data, journal, evidence, policy=policy, plan=partial.plan)
    order = submit(session, final.purpose, str(final.quantity), market(evidence, 11000), final.intent_id)
    assert not journal.campaign_report()["closed"]
    assert decision(data, journal, evidence, plan=partial.plan).action is ExitAction.RECONCILIATION_REQUIRED
    session.reconcile(order.client_id)
    report = journal.campaign_report()
    assert report["closed"] and report["released_proceeds"] == D("17.6")
    assert report["realized_pnl"] == D("1.6")


@pytest.mark.parametrize("levels", [2, 3, 4, 5])
def test_profiles_filter_rounding_and_ordered_profit_targets(setup, evidence, levels):
    _, journal, _, make = setup
    session = make(replace(APPROVAL, max_buy_submissions=6))
    buy(session, evidence)
    for i in range(1, 6):
        order = submit(session, Purpose.DCA_BUY, "9", market(evidence, 10000), f"dca-{i}")
        session.reconcile(order.client_id)
    data = snapshot(12000)
    fees = SellFeeEstimate(D(0), D(".001"))
    result = decision(data, journal, evidence, policy=ExitPolicy(levels=levels), fees=fees)
    plan = result.plan
    assert len(plan.levels) == levels and plan.levels[0].target > result.break_even * D("1.005")
    assert result.break_even == D(10010)
    assert all(a.target < b.target for a, b in zip(plan.levels, plan.levels[1:]))
    assert all(level.quantity % D(".00001") == 0 for level in plan.levels)
    assert sum(level.quantity * D("1.001") for level in plan.levels) + plan.residual_btc == plan.original_btc


def test_capital_structure_and_optional_volatility_priority(setup, evidence):
    venue, journal, _, make = setup
    session = make()
    buy(session, evidence)
    buy(session, evidence, purpose=Purpose.DCA_BUY)
    lower = snapshot(8000, direction=-1)
    result = decision(lower, journal, evidence)
    assert result.action is ExitAction.RISK_EXIT
    assert result.risk_triggers == ("CAPITAL_LOSS_LIMIT", "MARKET_INVALIDATED")
    assert result.estimated_campaign_pnl == D("-3.6144") and result.realized_pnl is None
    assert evaluate(lower, journal.campaign_report()).decision.value == "CAMPAIGN_INVALIDATED"
    data = snapshot(11000)
    protective = decision(data, journal, evidence, policy=ExitPolicy(volatility_atr_ratio=D(".00001")))
    assert protective.purpose is Purpose.RISK_EXIT and protective.reason == "VOLATILITY_LIMIT"
    assert decision(data, journal, evidence, policy=ExitPolicy(volatility_atr_ratio=D(".01"))).purpose is Purpose.PARTIAL_TP_SELL
    smaller = decision(snapshot(3000, direction=-1), journal, evidence)
    assert smaller.reason == "MIN_NOTIONAL" and smaller.risk_triggers and smaller.quantity is None
    settle_sale(result, session, venue, evidence, 8000, fee=D(".01"))
    closed = journal.campaign_report()
    assert closed["closed"] and closed["realized_pnl"] == D("-3.61")


def test_session_stale_time_and_emergency_preserve_position(setup, evidence):
    venue, journal, _, make = setup
    buy(make(), evidence)
    data = snapshot(11000)
    now = data.common_cutoff_ms
    before = journal.campaign_report()
    expired = decision(data, journal, evidence, session=SessionState(now - 1000, now))
    assert expired.action is ExitAction.SESSION_EXIT_REQUIRED and expired.blocks_new_buys and expired.quantity is None
    assert expired.owned_btc == before["residual_btc"] and journal.campaign_report() == before
    aged = decision(data, journal, evidence, policy=ExitPolicy(max_campaign_age_ms=1000))
    assert aged.action is ExitAction.RISK_EXIT and aged.reason == "CAMPAIGN_AGE_LIMIT"
    stale = decision(data, journal, evidence, now_ms=now + 30000, session=SessionState(now - 1000, now + 60000, True))
    assert stale.action is ExitAction.BLOCKED and stale.price is None
    assert stale.risk_triggers == ("EMERGENCY",)
    emergency = decision(data, journal, evidence, session=SessionState(now - 1000, now + 1000, True))
    assert emergency.action is ExitAction.RISK_EXIT and emergency.reason == "EMERGENCY"
    venue.timeout = True
    submit(make(), Purpose.RISK_EXIT, str(emergency.quantity), market(evidence, 11000), emergency.intent_id)
    unknown = decision(data, journal, evidence)
    assert unknown.action is ExitAction.RECONCILIATION_REQUIRED and unknown.quantity is None


def test_third_asset_uncertainty_disables_profit_estimate(setup, evidence):
    venue, journal, _, make = setup
    venue.fee, venue.fee_asset = D(".01"), "BNB"
    buy(make(), evidence)
    data = snapshot(11000)
    result = decision(data, journal, evidence)
    assert result.reason == "UNVALUED_CAMPAIGN_COST" and result.unvalued_fees
    assert result.actual_fees == (("BNB", D(".01")),)
    assert result.break_even is None and result.estimated_campaign_pnl is None
    now = data.common_cutoff_ms
    risk = decision(data, journal, evidence, session=SessionState(now - 1000, now + 1000, True))
    assert risk.action is ExitAction.RISK_EXIT and risk.estimated_trade_pnl is None


def test_partial_sell_and_pending_buy_require_review(setup, evidence):
    venue, journal, _, make = setup
    session = make()
    venue.state = "NEW"
    order = submit(session, Purpose.INITIAL_BUY, "9", market(evidence, 10000), "pending-buy")
    data = snapshot(11000)
    assert decision(data, journal, evidence).action is ExitAction.RECONCILIATION_REQUIRED
    venue.fill(order.client_id, D(".0009"), "FILLED")
    session.reconcile(order.client_id)
    venue.state = "FILLED"
    buy(session, evidence, purpose=Purpose.DCA_BUY)
    policy = ExitPolicy(levels=2)
    partial = decision(data, journal, evidence, policy=policy)
    venue.state, venue.price = "PARTIALLY_FILLED", D(11000)
    order = submit(session, partial.purpose, str(partial.quantity), market(evidence, 11000), partial.intent_id)
    session.reconcile(order.client_id)
    pending = decision(data, journal, evidence, policy=policy, plan=partial.plan)
    assert pending.action is ExitAction.RECONCILIATION_REQUIRED and pending.reserved_btc > 0
    venue.orders[order.client_id][0]["status"] = "CANCELED"
    session.reconcile(order.client_id)
    canceled = decision(data, journal, evidence, policy=policy, plan=partial.plan)
    assert canceled.reason == "TP_ZERO_OR_PARTIAL_FILL_REVIEW" and canceled.quantity is None


def test_confirmed_resistance_and_no_executable_quantity(setup, evidence):
    _, journal, _, make = setup
    buy(make(), evidence)
    data = dataset(flat=True)
    changes = {interval: tuple(replace(candle, open=D(10040), close=D(10040), low=D(10039),
                                       high=D(10100 if interval == "15m" and index % 8 == 2 else 10041))
                               for index, candle in enumerate(candles))
               for interval, candles in data.dataset.items()}
    changed = replace(data, dataset=changes, per_timeframe={
        interval: replace(frame, quality=replace(frame.quality, selected_candles=changes[interval]))
        for interval, frame in data.per_timeframe.items()
    })
    observation = analyze(changed)
    waiting = decision(observation, journal, evidence)
    assert waiting.level.target == D(10100) and waiting.level.resistance_interval == "15m"
    assert waiting.reason == "TARGET_NOT_REACHED"
    capped = replace(evidence.symbol, symbol_filters=tuple(
        replace(rule, values=dict(rule.values) | {"maxNotional": D(8), "applyMaxToMarket": True})
        if rule.filter_type == "NOTIONAL" else rule for rule in evidence.symbol.symbol_filters
    ))
    blocked = decision(observation, journal, evidence, symbol=capped)
    assert blocked.reason == "NO_FEASIBLE_EXIT_QUANTITY" and blocked.residual_btc == D(".0009")


def test_actual_btc_commission_and_future_btc_debit(setup, evidence):
    venue, journal, _, make = setup
    venue.fee, venue.fee_asset = D(".00001"), "BTC"
    session = make()
    buy(session, evidence)
    fees = SellFeeEstimate(D(0), D(".01"))
    result = decision(snapshot(11000), journal, evidence, fees=fees)
    assert result.actual_fees == (("BTC", D(".00001")),)
    assert result.owned_btc == D(".00089") and result.acquisition_cost == 9
    assert D(10213) < result.break_even < D(10214)
    assert result.quantity == D(".00088")
    assert result.residual_btc == D(".0000012")
