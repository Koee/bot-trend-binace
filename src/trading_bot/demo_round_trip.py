"""Bounded Spot Demo technical round-trip, separate from strategy execution."""

import argparse
from decimal import Decimal as D, localcontext
from hashlib import sha256
import json
from pathlib import Path
from sqlite3 import Error as SQLiteError

from .demo_preflight import (
    PLAN, _ROOT, _VALIDATION_REASONS, _consume_receipt, _open_order_ids, _response, _server_time,
    collect_evidence,
)
from .market.demo_orders import CampaignPolicy, OrderPurpose, TradeSide, _notional, _quantity_limits
from .providers.binance_account import parse_account
from .providers.binance_auth import DEMO_PRIVATE_ORIGIN
from .providers.binance_demo_credentials import CredentialLoadError, load_demo_credentials_from_file
from .providers.binance_demo_execution import (
    ROUND_TRIP_SCOPES, DemoExecutionSession, DemoHTTPSFailure, DemoHTTPSGrant, DemoHTTPSTransport,
    ExecutionJournal, NativeRoundTripApproval, round_trip_plan,
)
from .providers.binance_demo_private import _monotonic_ms, _wall_ms

_DIRECTORY = "demo-round-trip-approvals"
_POLICY = CampaignPolicy("round-trip-v1", D(10), D(10), D(0), (D(10),), 1, 1)
_STAGES = (("buy_evidence", 13, 121), ("buy_execution", 6, 13),
           ("sell_evidence", 13, 121), ("sell_execution", 6, 13), ("final_reads", 4, 28))
_REQUESTS, _WEIGHT = (sum(stage[index] for stage in _STAGES) for index in (1, 2))
_TEMPLATE = round_trip_plan("0" * 32)
ROUND_TRIP_SCOPE_DIGEST = sha256(json.dumps([
    DEMO_PRIVATE_ORIGIN, "BTCUSDT", 300_000, _REQUESTS, _WEIGHT, "10", 5000, 1,
    [(leg.method, leg.path, leg.params) for leg in _TEMPLATE],
], separators=(",", ":")).encode()).hexdigest()

_SAFE_REASONS = _VALIDATION_REASONS | {
    "EXECUTION_LOCKED", "UNRESOLVED_EXECUTION", "RECONCILIATION_UNAVAILABLE", "UNRESOLVED_BUY",
    "INSUFFICIENT_CAMPAIGN_INVENTORY", "PROJECTED_EXIT_UNSELLABLE", "ORDER_PREFLIGHT_CHANGED",
    "ORDER_UNKNOWN", "ORDER_REJECTED", "ORDER_NOT_FILLED", "ORDER_NOT_RECONCILED", "ROUND_TRIP_SCOPE",
    "ROUND_TRIP_BALANCE_MISMATCH", "ROUND_TRIP_ORDER_STILL_OPEN", "ROUND_TRIP_ACCOUNT_MISMATCH",
    "CAMPAIGN_RECONCILIATION_REQUIRED", "INVALID_FILL_TIME", "FILL_TOTAL_MISMATCH",
}


def _verify_plan(plan):
    start = 0
    for _, count, weight in _STAGES:
        legs = plan[start:start + count]
        if len(legs) != count or sum(leg.weight for leg in legs) != weight:
            raise ValueError("ROUND_TRIP_PLAN_MISMATCH")
        start += count
    if start != len(plan):
        raise ValueError("ROUND_TRIP_PLAN_MISMATCH")


def _confirmed_order(session, side, amount, evidence, validate):
    purpose = OrderPurpose.INITIAL_BUY if side is TradeSide.BUY else OrderPurpose.FINAL_TP_SELL
    order = session.submit(side, amount, evidence, purpose=purpose, intent_id="round-trip-" + side.value,
                           handover_guard=validate)
    if order.status in ("UNKNOWN", "REJECTED"):
        raise ValueError("ORDER_" + order.status)
    order = session.reconcile(order.client_id)
    if not order.reconciled:
        raise ValueError("ORDER_NOT_RECONCILED")
    if order.status != "FILLED" or not order.fills:
        raise ValueError("ORDER_NOT_FILLED")
    if session.report()["inconsistent"]:
        raise ValueError("CAMPAIGN_RECONCILIATION_REQUIRED")
    return order


def _balance(account, asset):
    balance = account.balance(asset)
    return balance.total if balance is not None else D(0)


def _verify_final(session, transport, opening_account, buy, sell, monotonic):
    started = monotonic()
    closing_account = parse_account(_response(*session.preflight_request(PLAN[3], guard=transport.check)))
    if closing_account.account_type != "SPOT" or "SPOT" not in closing_account.permissions:
        raise ValueError("ROUND_TRIP_ACCOUNT_MISMATCH")
    open_ids = _open_order_ids(_response(*session.preflight_request(PLAN[7], guard=transport.check)))
    if not 0 <= monotonic() - started < 5000:
        raise ValueError("STALE_PREFLIGHT")
    if open_ids.intersection({buy.order_id, sell.order_id}):
        raise ValueError("ROUND_TRIP_ORDER_STILL_OPEN")
    ledger = session.report()
    expected = {"BTC": ledger["residual_btc"], "USDT": ledger["quote_received"] - ledger["quote_spent"]}
    expected.update({asset: -fee for asset, fee in ledger["fees"].items() if asset not in expected})
    with localcontext() as ctx:
        ctx.prec = 100
        if any(_balance(closing_account, asset) - _balance(opening_account, asset) != amount
               for asset, amount in expected.items()):
            raise ValueError("ROUND_TRIP_BALANCE_MISMATCH")


def _report(journal, transport, stage, reason, checks, sell_evidence):
    ledger = journal.campaign_report()
    orders = [{
        "side": order.side.value, "client_order_id": order.client_id, "exchange_order_id": order.order_id,
        "status": order.status, "reconciled": order.reconciled, "executed_btc": str(order.executed),
        "fills": [{"trade_id": fill.trade_id, "time_ms": fill.time_ms, "fee_asset": fill.fee_asset,
                   "fee": str(fill.fee)} for fill in order.fills],
    } for order in ledger["orders"]]
    residual = ledger["residual_btc"]
    residual_status = "NONE"
    if residual:
        residual_status = "RESIDUAL_NO_SECOND_SELL_AUTHORIZED"
        if ledger["unresolved_orders"]:
            residual_status = "RESIDUAL_PENDING_RECONCILIATION"
        elif sell_evidence is not None:
            minimum, _, step = _quantity_limits(sell_evidence.symbol)
            if residual < max(minimum, step):
                residual_status = "RESIDUAL_BELOW_OBSERVED_SELL_LOT"
            else:
                with localcontext() as ctx:
                    ctx.prec = 100
                    price = max(sell_evidence.execution_high,
                                sell_evidence.notional_price or sell_evidence.reference_price)
                    try:
                        _notional(sell_evidence.symbol, residual * price, D(0))
                    except ValueError as error:
                        if str(error) != "MIN_NOTIONAL":
                            raise
                        residual_status = "RESIDUAL_BELOW_OBSERVED_SELL_NOTIONAL"
        elif stage == "sell_evidence" and reason in ("MIN_NOTIONAL", "INSUFFICIENT_CAMPAIGN_INVENTORY"):
            residual_status = "RESIDUAL_UNSELLABLE_AT_PREFLIGHT"
    return dict(
        stage=stage, reason=reason, checks=checks, attempts=transport.attempts, request_weight=transport.weight,
        confirmed_http_responses=transport.confirmed_responses, endpoint_counts=transport.endpoint_counts,
        observed_rate_limit_headers=transport.observed_headers, orders=orders,
        order_submit_attempts=transport.endpoint_counts.get("POST /api/v3/order", {}).get("attempts", 0),
        quote_spent=str(ledger["quote_spent"]), quote_received=str(ledger["quote_received"]),
        pending_buy_quote=str(ledger["pending_buy_quote"]), reserved_sell_btc=str(ledger["reserved_sell_btc"]),
        fees={asset: str(fee) for asset, fee in ledger["fees"].items()},
        residual_btc=str(residual), residual_status=residual_status,
        realized_pnl=None if ledger["realized_pnl"] is None else str(ledger["realized_pnl"]),
        unvalued_fees=ledger["unvalued_fees"], unresolved_orders=ledger["unresolved_orders"],
        campaign_state=ledger["state"].value, cancellations=0, retries=0, fallbacks=0,
    )


def run_round_trip(journal, transport, credentials, *, wall=_wall_ms, monotonic=_monotonic_ms):
    """Run under a dedicated exact-plan grant and a new, isolated journal."""
    if type(transport) is not DemoHTTPSTransport:
        raise DemoHTTPSFailure("DEMO_ROUND_TRIP_LOCKED")
    transport.check()
    grant = transport._grant
    plan = round_trip_plan(grant.approval_id)
    if grant.scopes != ROUND_TRIP_SCOPES or grant.plan != plan:
        raise DemoHTTPSFailure("DEMO_ROUND_TRIP_LOCKED")
    _verify_plan(plan)
    journal.create_campaign(grant.approval_id, _POLICY, require_new=True)
    approval = NativeRoundTripApproval(grant.approval_id, grant.activated_ms, grant.expires_ms, budget=D(10),
                                       max_operations=12, allowed_operations=("submit", "order", "fills"),
                                       max_buy_submissions=1, max_sell_submissions=1, max_reconciliation_reads=4)
    session = DemoExecutionSession(journal, approval=approval, credentials=credentials, transport=transport,
                                   server_time=lambda origin: _server_time(transport, origin),
                                   wall_ms=wall, monotonic_ms=monotonic)
    checks = {"buy": {}, "sell": {}}
    stage = "buy_evidence"
    sell_evidence = None
    try:
        session._check("submit")
        buy_evidence, buy_amount, validate_buy = collect_evidence(
            transport, session, wall=wall, monotonic=monotonic, live=True, checks=checks["buy"], check_exit=True,
        )
        stage = "buy_execution"
        buy = _confirmed_order(session, TradeSide.BUY, buy_amount, buy_evidence, validate_buy)
        stage = "sell_evidence"
        owned_btc = session.report()["available_campaign_btc"]
        sell_evidence, sell_amount, validate_sell = collect_evidence(
            transport, session, wall=wall, monotonic=monotonic, live=True,
            checks=checks["sell"], side=TradeSide.SELL, owned_btc=owned_btc,
        )
        stage = "sell_execution"
        sell = _confirmed_order(session, TradeSide.SELL, sell_amount, sell_evidence, validate_sell)
        stage = "final_reads"
        _verify_final(session, transport, buy_evidence.account, buy, sell, monotonic)
    except (ValueError, TypeError, KeyError, OverflowError, OSError) as error:
        reason = str(error) if str(error) in _SAFE_REASONS else "ROUND_TRIP_VALIDATION_FAILED"
    except SQLiteError:
        reason = "ROUND_TRIP_JOURNAL_ERROR"
    else:
        reason, stage = "ROUND_TRIP_RECONCILED", "completed"
    return _report(journal, transport, stage, reason, checks, sell_evidence)


def _live(approval_id, root: Path):
    try:
        activated, expires = _consume_receipt(
            approval_id, root=root, wall=_wall_ms, monotonic=_monotonic_ms,
            directory=_DIRECTORY, digest=ROUND_TRIP_SCOPE_DIGEST,
        )
    except DemoHTTPSFailure:
        return {"reason": "DEMO_ROUND_TRIP_LOCKED", "attempts": 0, "credential_load_attempts": 0}, 2
    credentials_loads = 0
    transport = None
    try:
        grant = DemoHTTPSGrant(approval_id, expires, ROUND_TRIP_SCOPES, round_trip_plan(approval_id),
                               _REQUESTS, _WEIGHT, activated_ms=activated)
        transport = DemoHTTPSTransport(grant)
        transport.check()
        path = root / "data" / _DIRECTORY / (approval_id + ".sqlite")
        with path.open("xb"):
            pass
        journal = ExecutionJournal(path)
        credentials_loads = 1
        credentials = load_demo_credentials_from_file(root / ".env.demo-trade")
        report = run_round_trip(journal, transport, credentials)
    except CredentialLoadError as error:
        report = {"reason": f"CREDENTIAL_{error.reason.value}", "attempts": 0}
    except (OSError, ValueError, SQLiteError):
        report = {"reason": "DEMO_ROUND_TRIP_LOCAL_ERROR",
                  "attempts": transport.attempts if transport else 0,
                  "recovery_review_required": bool(transport and "POST /api/v3/order" in transport.endpoint_counts)}
    report.update(approval_consumed=True, credential_load_attempts=credentials_loads)
    return report, 0 if report["reason"] == "ROUND_TRIP_RECONCILED" else 1


def main():
    parser = argparse.ArgumentParser(description="One-use Binance Spot Demo round-trip")
    modes = parser.add_mutually_exclusive_group(required=True)
    modes.add_argument("--dry-run", action="store_true", help="Verify and print the approved request plan offline")
    modes.add_argument("--live", action="store_true")
    parser.add_argument("--approval-id")
    args = parser.parse_args()
    if args.live:
        report, code = _live(args.approval_id, _ROOT)
    else:
        if args.approval_id:
            parser.error("--approval-id requires --live")
        _verify_plan(_TEMPLATE)
        report = dict(reason="OFFLINE_PLAN_VALIDATED", attempts=0, credential_load_attempts=0,
                      request_limit=_REQUESTS, weight_limit=_WEIGHT, stages=_STAGES,
                      plan=[{"method": leg.method, "path": leg.path, "params": dict(leg.params),
                             "weight": leg.weight} for leg in _TEMPLATE])
        code = 0
    print(json.dumps(report))
    return code


if __name__ == "__main__":
    raise SystemExit(main())
