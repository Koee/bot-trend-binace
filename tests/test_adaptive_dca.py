from dataclasses import replace
from decimal import Decimal as D

import pytest

from test_binance_symbols import payload
from test_campaign_ledger import APPROVAL, evidence, market, setup, submit
from test_demo_uat import no_exchange_transport
from test_multi_timeframe_analysis import analyze, dataset
from trading_bot.analysis.indicators import IndicatorReason
from trading_bot.analysis.market_regime import Regime, classify_market_regime
from trading_bot.market.demo_orders import OrderPurpose as Purpose
from trading_bot.providers.binance_demo_execution import OFFLINE_RESEARCH_CAMPAIGN_POLICY
from trading_bot.strategy.adaptive_dca import Decision, evaluate_buy


def snapshot(price=10000, *, direction=1, h1=None, break_support=False, shift_ms=0):
    data = dataset(shift_ms=shift_ms)
    frames, acquisitions = {}, {}
    for interval, candles in data.dataset.items():
        changed = []
        for index, candle in enumerate(candles):
            if interval in ("4h", "1h"):
                sign = direction if interval == "4h" or h1 is None else h1
                close = D(10000 + sign * (2 * index + (0, 10, 18, 10, 4, 0)[index % 6]))
                opened, high, low = close, close + 2, close - 2
            elif interval == "15m":
                close = D(price - 20 if break_support and index == len(candles) - 1 else price)
                opened, high, low = close, close + 2, close - (2 if index % 8 == 2 else 1)
            else:
                close = D(price + (-2 if index % 2 == 0 else 1))
                if index == len(candles) - 1:
                    close = D(price)
                opened, high, low = close - 1, close + 1, close - 2
            changed.append(replace(candle, open=opened, high=high, low=low, close=close))
        frames[interval] = tuple(changed)
        acquisition = data.per_timeframe[interval]
        acquisitions[interval] = replace(acquisition, quality=replace(acquisition.quality, selected_candles=frames[interval]))
    result = analyze(replace(data, dataset=frames, per_timeframe=acquisitions))
    assert result.dataset_valid
    return result


def evaluate(data, report, **kwargs):
    return evaluate_buy(data, report, **({"observed_ms": data.common_cutoff_ms,
                        "now_ms": data.common_cutoff_ms, "risk_blocked": False} | kwargs))


@pytest.mark.parametrize(("direction", "h1", "expected"), [
    (1, None, Regime.BULLISH), (-1, None, Regime.BEARISH),
    (0, None, Regime.SIDEWAYS), (1, -1, Regime.TRANSITION),
])
def test_regimes(direction, h1, expected):
    data = snapshot(direction=direction, h1=h1)
    assert classify_market_regime(data).regime is expected
    assert classify_market_regime(data) == classify_market_regime(data)


@pytest.mark.parametrize("setup", [OFFLINE_RESEARCH_CAMPAIGN_POLICY], indirect=True)
def test_six_research_candidates_and_synthetic_fills(setup, evidence):
    venue, journal, _, make = setup
    session = make(replace(APPROVAL, max_buy_submissions=7))
    for slot, (price, ceiling) in enumerate(zip(
        (10000, 8000, 6250, 5000, 4000, 3125), OFFLINE_RESEARCH_CAMPAIGN_POLICY.buy_allocations, strict=True,
    ), start=1):
        data = snapshot(price, shift_ms=slot * 300000)
        before = journal.campaign_report()
        candidate = evaluate(data, before)
        assert all(frame.ema[-1].reason is IndicatorReason.INSUFFICIENT_CANDLES for frame in data.timeframes)
        purpose = Purpose.INITIAL_BUY if slot == 1 else Purpose.DCA_BUY
        assert candidate.decision is Decision(purpose.value), candidate
        assert (candidate.slot, candidate.purpose, candidate.allocation_ceiling) == (slot, purpose, ceiling)
        assert candidate == evaluate(data, before)
        assert candidate.candidate_id == evaluate(snapshot(price), before).candidate_id
        assert not candidate.execution_ready and journal.campaign_report() == before
        venue.price = D(price)
        order = submit(session, purpose, str(ceiling - D(".10")), market(evidence, price), candidate.candidate_id)
        pending = journal.campaign_report()
        assert pending["pending_buy_quote"] > 0
        assert pending["quote_spent"] + pending["pending_buy_quote"] <= 80
        assert evaluate(data, pending).reason == "UNRESOLVED_EXECUTION"
        session.reconcile(order.client_id)
    report = journal.campaign_report()
    assert report["filled_buy_entries"] == 6 and report["quote_spent"] == D("79.4")
    assert report["remaining_capital"] >= 20
    assert evaluate(snapshot(2500), report).reason == "BUY_SLOT_LIMIT"


@pytest.mark.parametrize("setup", [OFFLINE_RESEARCH_CAMPAIGN_POLICY], indirect=True)
def test_wait_stale_risk_and_invalid_projection(setup):
    _, journal, _, _ = setup
    report = journal.campaign_report()
    data = snapshot()
    assert evaluate(data, report, now_ms=data.common_cutoff_ms + 30000).reason == "STALE_OR_UNVERIFIED_MARKET"
    assert evaluate(data, report, risk_blocked=True).reason == "RISK_RESTRICTED"
    assert evaluate(data, report | {"available_buy_quote": D(1000)}).reason == "INVALID_CAMPAIGN_PROJECTION"
    assert evaluate(replace(data, timeframes=data.timeframes[:-1]), report).regime.regime is Regime.UNKNOWN
    other = snapshot(shift_ms=300000)
    mixed = replace(data, timeframes=(*data.timeframes[:-1], other.timeframes[-1]))
    assert evaluate(mixed, report).reason == "INVALID_MARKET_SNAPSHOT"
    h4 = data.timeframes[0]
    detached = replace(data, timeframes=(replace(h4, adx=other.timeframes[0].adx), *data.timeframes[1:]))
    assert evaluate(detached, report).reason == "MISSING_DIRECTION_EVIDENCE"
    assert evaluate(snapshot(direction=-1), report).reason == "REGIME_BLOCKED"
    assert evaluate(snapshot(h1=-1), report).reason == "REGIME_BLOCKED"
    assert evaluate(snapshot(break_support=True), report).reason == "NO_ELIGIBLE_SUPPORT"
    frame = data.timeframes[-1]
    rvol = replace(frame.rvol, points=(*frame.rvol.points[:-1], replace(frame.rvol.points[-1], value=None)))
    bad = replace(data, timeframes=(*data.timeframes[:-1], replace(frame, rvol=rvol)))
    decision = evaluate(bad, report)
    assert decision.decision is Decision.WAIT and decision.reason == "MISSING_M5_EVIDENCE"


@pytest.mark.parametrize("setup", [OFFLINE_RESEARCH_CAMPAIGN_POLICY], indirect=True)
def test_spacing_invalidation_and_confirmed_partial_tp(setup, evidence):
    venue, journal, _, make = setup
    session = make()
    context = market(evidence, 10000)
    first = submit(session, Purpose.INITIAL_BUY, "9", context, "initial")
    session.reconcile(first.client_id)
    report = journal.campaign_report()
    assert evaluate(snapshot(), report).reason == "DCA_SPACING_NOT_MET"
    assert evaluate(snapshot(direction=-1), report).decision is Decision.CAMPAIGN_INVALIDATED
    broken = evaluate(snapshot(break_support=True), report)
    assert broken.decision is Decision.CAMPAIGN_INVALIDATED and broken.invalidation_level is not None
    assert evaluate(snapshot(8000, direction=0), report).decision is Decision.DCA_BUY
    venue.state = "NEW"
    sell = submit(session, Purpose.PARTIAL_TP_SELL, ".0008", context, "tp")
    assert evaluate(snapshot(8000), journal.campaign_report()).reason == "UNRESOLVED_EXECUTION"
    venue.fill(sell.client_id, D(".0008"), "FILLED")
    session.reconcile(sell.client_id)
    after = journal.campaign_report()
    assert after["locked_proceeds"] == D(8) and after["available_buy_quote"] == report["available_buy_quote"]
    assert evaluate(snapshot(8000), after).reason == "CONFIRMED_EXIT_FILL"


@pytest.mark.parametrize("setup", [OFFLINE_RESEARCH_CAMPAIGN_POLICY], indirect=True)
def test_unknown_order_blocks_candidate(setup, evidence):
    venue, journal, _, make = setup
    session = make()
    venue.timeout = True
    submit(session, Purpose.INITIAL_BUY, "9", market(evidence, 10000), "unknown")
    assert evaluate(snapshot(), journal.campaign_report()).reason == "UNRESOLVED_EXECUTION"


@pytest.mark.parametrize("setup", [OFFLINE_RESEARCH_CAMPAIGN_POLICY], indirect=True)
def test_partial_fill_counts_one_slot_and_preserves_duplicate_intent(setup, evidence):
    venue, journal, _, make = setup
    session = make()
    context = market(evidence, 10000)
    data = snapshot()
    first = evaluate(data, journal.campaign_report())
    venue.state = "PARTIALLY_FILLED"
    order = submit(session, first.purpose, "9", context, first.candidate_id)
    session.reconcile(order.client_id)
    report = journal.campaign_report()
    assert report["occupied_buy_slots"] == {1: order.client_id}
    assert report["filled_buy_entries"] == 1 and report["pending_buy_quote"] > 0
    assert evaluate(data, report).reason == "UNRESOLVED_EXECUTION"
    venue.orders[order.client_id][0]["status"] = "CANCELED"
    session.reconcile(order.client_id)
    with pytest.raises(ValueError, match="DUPLICATE_INTENT"):
        submit(session, first.purpose, "9", context, first.candidate_id)
    next_entry = evaluate(snapshot(8000), journal.campaign_report())
    assert (next_entry.decision, next_entry.slot, next_entry.last_buy_price) == (Decision.DCA_BUY, 2, D(10000))


@pytest.mark.parametrize("setup", [OFFLINE_RESEARCH_CAMPAIGN_POLICY], indirect=True)
def test_future_candle_and_swings_cannot_supply_entry_evidence(setup):
    _, journal, _, _ = setup
    data = snapshot()
    m5 = data.timeframes[-1]
    future = replace(m5.candles[-1], close_time_ms=data.common_cutoff_ms + 1)
    bad = replace(m5, source=replace(m5.source, candles=(*m5.candles[:-1], future)))
    assert evaluate(replace(data, timeframes=(*data.timeframes[:-1], bad)), journal.campaign_report()).reason == "INVALID_MARKET_SNAPSHOT"
    m15 = data.timeframes[-2]
    future_structure = snapshot(shift_ms=300000).timeframes[-2].structure
    bad = replace(m15, structure=future_structure)
    assert evaluate(replace(data, timeframes=(*data.timeframes[:-2], bad, m5)), journal.campaign_report()).reason == "MISSING_M15_EVIDENCE"
