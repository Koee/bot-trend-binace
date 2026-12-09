"""Bounded BTCUSDT Demo automated session."""

import argparse
from collections import Counter, deque
from contextlib import closing, contextmanager, nullcontext
from dataclasses import asdict
import json
import sqlite3
from decimal import Decimal as D, localcontext
from pathlib import Path
from tempfile import TemporaryDirectory
from time import sleep
from traceback import extract_tb
from urllib.parse import parse_qsl, urlsplit
from uuid import uuid4

from .demo_preflight import (
    AUTOMATED_EVIDENCE_PLAN, PLAN, TIME, _ROOT, _OfflineVenue, _decode, _open_order_ids, _response, _server_time,
    collect_evidence,
)
from .demo_preflight import standalone_market_filters
from .providers.binance_auth import AuthenticationMethod, DemoCredentials, DEMO_PRIVATE_ORIGIN
from .providers.binance_account import parse_account
from .providers.binance_demo_credentials import CredentialLoadError, load_demo_credentials_from_file
from .providers.binance_demo_execution import (
    AutomatedDemoHTTPSTransport, DemoExecutionSession, DemoHTTPSLeg, ExecutionJournal,
    NativeAutomatedApproval, OBSERVED_HEADER_NAMES, OFFLINE_RESEARCH_CAMPAIGN_POLICY, SyntheticVenue, _ledger,
    round_trip_plan,
)
from .providers.binance_demo_private import _monotonic_ms, _wall_ms, _unique_object
from .providers import binance_public as api
from .providers.binance_symbols import parse_exchange_info
from .providers.demo_automated_grant import AutomatedAdmission, AutomatedGrant, FunctionalUATGrant, functional_uat_budget
from .market.demo_orders import CampaignState, MarketEvidence, _quantity_limits, classify_below_lot_residual, decimal
from .strategy.exit_policy import SellFeeEstimate
from .strategy.trading_session import PriceObservation, RiskObservation, TradingSession


class StartupFailure(ValueError):
    def __init__(self, stage, condition, expected, *, observed=None, cause=None):
        super().__init__(condition)
        frame = extract_tb(cause.__traceback__)[-1] if cause is not None and cause.__traceback__ else None
        self.details = dict(reason=condition, startup_stage=stage, expected=expected,
                            exception_type=type(cause).__name__ if cause is not None else "StartupFailure")
        if frame is not None:
            self.details["source"] = f"{Path(frame.filename).name}:{frame.lineno}:{frame.name}"
        else:
            self.details["source"] = "demo_automated.py:_make_application"
        if observed is not None:
            self.details["observed"] = observed


@contextmanager
def _startup(stage, condition, expected):
    try:
        yield
    except StartupFailure:
        raise
    except Exception as error:
        # Error messages can carry sensitive inputs. Pass through only known fixed codes.
        safe = {
            "AUTOMATED_GRANT_INVALID", "AUTOMATED_ADMISSION_BLOCKED", "AUTOMATED_PREDECESSOR_BLOCKED",
            "AUTOMATED_CREDENTIAL_BUDGET", "AUTOMATED_FUNDING_EVIDENCE", "CAMPAIGN_ALREADY_EXISTS",
            "CAMPAIGN_NOT_FOUND", "DEMO_TRANSPORT_UNAVAILABLE", "DEMO_TLS_FAILURE",
            "DEMO_RATE_LIMIT", "DEMO_HTTPS_LOCKED", "TELEMETRY_UNAVAILABLE",
        }
        reason = str(error) if isinstance(error, ValueError) and str(error) in safe else condition
        if isinstance(error, CredentialLoadError):
            reason = error.reason.value
        raise StartupFailure(stage, reason, expected, cause=error) from None


def request_proposal(*, exit_extension=False):
    policy = OFFLINE_RESEARCH_CAMPAIGN_POLICY
    max_buys = len(policy.buy_allocations)
    max_sells = policy.max_sell_orders
    analysis_runs = 15 if exit_extension else 12
    price_reads = 900 if exit_extension else 720
    orders = max_buys + max_sells
    accepted = round_trip_plan("0" * 32)
    evidence = PLAN[:13]
    buy = accepted[13:19]
    sell = accepted[32:38]
    final = accepted[-4:]
    stages = {
        "analysis": (analysis_runs * 8, analysis_runs * 12),
        "price": (price_reads, price_reads * 2),
        "preflight": (orders * len(evidence), orders * sum(leg.weight for leg in evidence)),
        "buy": (max_buys * len(buy), max_buys * sum(leg.weight for leg in buy)),
        "sell": (max_sells * len(sell), max_sells * sum(leg.weight for leg in sell)),
        "final": (len(final), sum(leg.weight for leg in final)),
    }
    return {
        "reason": "OFFLINE_PROPOSAL", "execution": "LOCKED", "origin": DEMO_PRIVATE_ORIGIN,
        "symbol": "BTCUSDT", "entry_minutes": 60, "exit_extension_minutes": 15 if exit_extension else 0,
        "max_buy_attempts": max_buys, "max_sell_attempts": max_sells, "max_tp_attempts": policy.max_tp_orders,
        "max_credential_load_attempts": 1, "stages": stages,
        "request_limit": sum(count for count, _ in stages.values()),
        "planned_weight_limit": sum(weight for _, weight in stages.values()),
        "coexistence_probe": {"requests": 2, "planned_weight": 22},
        "attempts": 0, "credential_load_attempts": 0,
    }


class _SessionTelemetry:
    def __init__(self, journal, grant, wall):
        self.journal, self.grant, self.wall = journal, grant, wall
        self.failed = False
        self._reads = None
        journal.enable_session_telemetry()

    def __call__(self, kind, *, required=False, **payload):
        if required and self.failed:
            raise ValueError("TELEMETRY_UNAVAILABLE")
        key = f"{kind}:{payload['attempt']}" if kind in ("http_attempt", "http_result") else uuid4().hex
        event = key, self.grant.session_id, self.grant.campaign_id, self.wall(), kind, payload
        if self._reads is not None and not required and kind in ("http_attempt", "http_result"):
            self._reads.append(event)
            return
        try:
            self.journal.append_session_event(*event)
        except (sqlite3.Error, OSError):
            self.failed = True
            if required:
                raise ValueError("TELEMETRY_UNAVAILABLE") from None

    @contextmanager
    def batch_reads(self):
        self._reads = []
        try:
            yield
        finally:
            events, self._reads = self._reads, None
            try:
                self.journal.append_session_events(events)
            except (sqlite3.Error, OSError):
                self.failed = True
                raise ValueError("TELEMETRY_UNAVAILABLE") from None


def _telemetry_report(db, session_id):
    if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='session_events'").fetchone() is None:
        return {"evidence": "NOT_OBSERVED"}
    counts, regimes, duration, reasons, blocks = (Counter() for _ in range(5))
    evaluations, grouped, status_counts = Counter(), Counter(), Counter()
    header_peaks, header_latest, header_observations = {}, {}, Counter()
    lifecycle, snapshots = {}, {}
    requests, seen_results, endpoints = {}, set(), {}
    window, window_weight, peak_rolling = deque(), 0, 0
    minimum_reserve, maximum_exposure, last_mark = None, None, None
    previous_analysis = None
    last_time, latest_price, latest_analysis, latest_decision = None, None, None, None
    latest_entry_projection = latest_preflight_evidence = None
    for timestamp, kind, raw in db.execute("""SELECT time_ms,kind,payload FROM session_events
            WHERE session_id=? ORDER BY sequence""", (session_id,)):
        event = json.loads(raw)
        counts[kind] += 1
        last_time = timestamp
        if kind == "lifecycle":
            lifecycle[event["state"]] = {"time_ms": timestamp, **event}
        elif kind == "analysis_result":
            latest_analysis = {"time_ms": timestamp, **event}
            previous_analysis = None
            if event["valid"]:
                regimes[event["regime"]] += 1
                snapshots[event["snapshot_id"]] = event["regime"]
        elif kind == "evaluation":
            latest_decision = {"time_ms": timestamp, **event}
            decision, subtype = event["decision"], event["evaluation"]
            evaluations[f"{subtype}:{decision}"] += 1
            group = {"INITIAL_BUY": "BUY", "DCA_BUY": "DCA", "PARTIAL_TP_SELL": "TP",
                     "FINAL_TP_SELL": "TP", "RISK_EXIT": "SL"}.get(decision, decision)
            grouped[group] += 1
            reasons.update(event["reason_codes"])
            if decision in ("BLOCKED", "RECONCILIATION_REQUIRED", "SESSION_EXIT_REQUIRED", "CAMPAIGN_INVALIDATED"):
                blocks.update(event["reason_codes"])
            if subtype == "exit":
                identity = event["snapshot_id"]
                if event["analysis_fresh"] and identity in snapshots:
                    if (previous_analysis is not None and previous_analysis[0] == identity
                            and 0 < timestamp - previous_analysis[1] <= 10000):
                        duration[snapshots[identity]] += timestamp - previous_analysis[1]
                    previous_analysis = (identity, timestamp)
                else:
                    previous_analysis = None
        elif kind == "execution_block":
            blocks[event["reason"]] += 1
        elif kind == "entry_exit_projection":
            latest_entry_projection = {"time_ms": timestamp, **event}
        elif kind == "preflight_evidence":
            latest_preflight_evidence = {"time_ms": timestamp, **event}
        elif kind == "price_observation" and not event["confirmed"]:
            counts["price_unconfirmed"] += 1
            previous_analysis = None
        elif kind == "price_observation":
            latest_price = {"time_ms": timestamp, **event}
        elif kind == "funding_sample":
            if event["obligations_validated"]:
                reserve = D(event["independent_reserve"])
                minimum_reserve = reserve if minimum_reserve is None else min(minimum_reserve, reserve)
        elif kind == "ledger_sample":
            exposure = D(event["exposure"])
            maximum_exposure = exposure if maximum_exposure is None else max(exposure, maximum_exposure)
            if event["position_mark"] is not None:
                last_mark = event["position_mark"]
        elif kind == "http_attempt":
            requests[event["attempt"]] = event
            weight = event["planned_weight"]
            endpoint = endpoints.setdefault(event["endpoint"], dict(attempts=0, responses=0, planned_weight=0))
            endpoint["attempts"] += 1
            endpoint["planned_weight"] += weight
            while window and timestamp - window[0][0] >= 60000:
                window_weight -= window.popleft()[1]
            window.append((timestamp, weight))
            window_weight += weight
            peak_rolling = max(peak_rolling, window_weight)
        elif kind == "http_result":
            seen_results.add(event["attempt"])
            status_counts[str(event["status"]) if event["status"] is not None else "NOT_OBSERVED"] += 1
            if event["status"] is not None:
                endpoints.setdefault(event["endpoint"], dict(attempts=0, responses=0, planned_weight=0))["responses"] += 1
            for name, value in event["headers"].items():
                header_latest[name] = value
                header_peaks[name] = max(header_peaks.get(name, 0), value)
                header_observations[name] += 1
    return dict(
        evidence="RECORDED" if last_time is not None else "NOT_OBSERVED", lifecycle=lifecycle,
        latest_price=latest_price, latest_analysis=latest_analysis, latest_decision=latest_decision,
        latest_entry_projection=latest_entry_projection,
        latest_preflight_evidence=latest_preflight_evidence,
        last_event_ms=last_time, event_counts=dict(counts), market_regime_counts=dict(regimes),
        confirmed_price_observations=counts["price_observation"] - counts["price_unconfirmed"],
        observed_regime_duration_ms=dict(duration) or "NOT_OBSERVED",
        strategy_evaluations=dict(evaluations), strategy_decision_counts=dict(grouped),
        evaluation_reason_counts=dict(reasons), blocked_reason_counts=dict(blocks),
        minimum_observed_independent_reserve=minimum_reserve if minimum_reserve is not None else "NOT_OBSERVED",
        maximum_observed_fee_inclusive_exposure=maximum_exposure if maximum_exposure is not None else "NOT_OBSERVED",
        last_position_mark=last_mark if last_mark is not None else "NOT_OBSERVED",
        http_status_counts=dict(status_counts), attempts_without_result=len(requests.keys() - seen_results),
        endpoint_accounting=endpoints,
        locally_recorded_attempts=len(requests), locally_recorded_planned_weight=sum(
            item["planned_weight"] for item in requests.values()),
        peak_rolling_weight_60s=peak_rolling, observed_exchange_headers={
            name: dict(latest=header_latest.get(name, "NOT_OBSERVED"), peak=header_peaks.get(name, "NOT_OBSERVED"),
                       observations=header_observations[name],
                       missing_on_responses=sum(value["responses"] for value in endpoints.values())
                       - header_observations[name]) for name in OBSERVED_HEADER_NAMES},
    )


class AutomatedApplication:
    def __init__(self, journal, transport, admission, *, wall, monotonic, predecessors=(),
                 predecessor_ledgers=(), read_predecessors=None, telemetry=None):
        self.journal, self.transport, self.admission = journal, transport, admission
        grant = transport.authorization
        self.grant, self.wall, self.monotonic = grant, wall, monotonic
        self.predecessors = predecessors
        self._predecessor_ledgers = predecessor_ledgers
        self._read_predecessors = read_predecessors
        self.telemetry = telemetry
        self.opening_account = None
        approval = NativeAutomatedApproval(
            grant.campaign_id, transport._grant.activated_ms, transport._grant.expires_ms, budget=D(100),
            max_operations=72 if grant.uat is None else 12, allowed_operations=("submit", "order", "fills"),
            max_buy_submissions=6 if grant.uat is None else 1, max_sell_submissions=6 if grant.uat is None else 1,
            max_reconciliation_reads=24 if grant.uat is None else 4,
            approval_id=grant.approval_id,
        )
        clock = lambda origin: _server_time(transport, origin)
        self.reader = DemoExecutionSession(journal, approval=approval, credentials=transport.credentials,
                                           transport=transport, server_time=clock, wall_ms=wall, monotonic_ms=monotonic)
        self.session = TradingSession(
            journal, wall_ms=wall, monotonic_ms=monotonic, execution_transport=transport, server_time=clock,
            market_transport=self._analysis, price_source=self._price, market_evidence_source=lambda: None,
            fees=SellFeeEstimate(D(".001"), D(".001")), approval=approval, intent_preflight=self._preflight,
            telemetry=telemetry,
        )

    def _analysis(self, *, method, url, headers, timeout):
        parts = urlsplit(url)
        if (parts.scheme, parts.netloc, parts.fragment) != ("https", "demo-api.binance.com", ""):
            raise ValueError("AUTOMATED_ROUTE_SCOPE")
        params = tuple(parse_qsl(parts.query, strict_parsing=True))
        leg = DemoHTTPSLeg(method, parts.path, params)
        with self.transport.scope(("analysis", leg)):
            status, body = self.transport.public(leg.path, leg.params)
        return api.HTTPResponse(status, {}, body)

    def _price(self):
        leg = DemoHTTPSLeg("GET", "/api/v3/ticker/bookTicker", (("symbol", "BTCUSDT"),))
        with self.transport.scope(("price", leg)):
            payload = _decode(*self.transport.public(leg.path, leg.params))
        if type(payload) is not dict or payload.get("symbol") != "BTCUSDT":
            raise ValueError("EXECUTION_PRICE_UNAVAILABLE")
        bid, ask = (decimal(payload[key], positive=True) for key in ("bidPrice", "askPrice"))
        if bid >= ask:
            raise ValueError("EXECUTION_PRICE_UNAVAILABLE")
        return PriceObservation(api.PublicEnvironment.DEMO_PUBLIC, "BTCUSDT", self.wall(), bid, ask)

    def _preflight(self, purpose, amount, report, targets=()):
        side = purpose.side.value.lower()
        self.admission.order_ready(self.grant, side, self.wall())
        category = side + "_preflight"
        legs = tuple((category, leg) for leg in AUTOMATED_EVIDENCE_PLAN)
        observed = None
        checks = {}

        def retain_account(account, observed_ms):
            nonlocal observed
            observed = (account, observed_ms)

        try:
            return self._preflight_with_account(purpose, amount, report, side, legs, retain_account, checks, targets)
        except (ValueError, KeyError, TypeError, ArithmeticError) as error:
            if self.telemetry is not None:
                if "projected_sell_reason" in checks:
                    self.telemetry("entry_exit_projection", purpose=purpose, outcome="BLOCKED",
                                   reason=checks["projected_sell_reason"])
                self._preflight_diagnostic(purpose, checks, error)
                self.telemetry("funding_failure" if side == "buy" and str(error) in (
                    "INSUFFICIENT_BALANCE", "AUTOMATED_FUNDING_EVIDENCE", "CAMPAIGN_BUDGET",
                ) else "preflight_failure", purpose=purpose, reason=str(error)
                    if str(error) in ("INSUFFICIENT_BALANCE", "AUTOMATED_FUNDING_EVIDENCE", "CAMPAIGN_BUDGET")
                    else "PREFLIGHT_UNAVAILABLE")
            if not isinstance(error, ValueError):
                raise ValueError("PREFLIGHT_EVIDENCE_UNAVAILABLE") from None
            raise
        finally:
            if observed is not None and self.telemetry is not None:
                account, observed_ms = observed
                free = account.balance("USDT")
                self.telemetry("account_observation", provenance="preflight_account", observed_ms=observed_ms,
                               free_usdt=free.free if free else None, candidate_buy=amount if side == "buy" else None)

    def _preflight_diagnostic(self, purpose, checks, error=None):
        if self.telemetry is None:
            return
        frame = extract_tb(error.__traceback__)[-1] if error is not None else None
        code = str(error) if error is not None else "VALIDATED"
        if not (code.isascii() and code.isupper() and code.replace("_", "").isalnum()):
            code = "PREFLIGHT_EVIDENCE_UNAVAILABLE"
        self.telemetry("preflight_evidence", purpose=purpose, reason=code,
                       validator=checks.get("validator"), source=frame.name if frame else "collect_evidence",
                       expected="valid evidence and endpoint-specific freshness at handover",
                       observed=checks.get("observed_condition"), timings=checks.get("evidence_timing", {}),
                       book_timing={key: value for key, value in checks.get("book_evidence", {}).items()
                                    if key.endswith("_ms")})

    def _preflight_with_account(self, purpose, amount, report, side, legs, retain_account, checks, targets):
        owned = report["available_campaign_btc"]
        remaining_cost = report["remaining_cost_basis"]
        if side == "buy" and (report["unresolved_orders"] or report["reserved_sell_btc"] or report["unvalued_fees"]
                              or (owned and remaining_cost is None)):
            raise ValueError("AUTOMATED_FUNDING_EVIDENCE")
        with self.transport.scope(*legs), self.telemetry.batch_reads() if self.telemetry else nullcontext():
            result = collect_evidence(
                self.transport, self.reader, wall=self.wall, monotonic=self.monotonic, live=True, checks=checks,
                side=purpose.side, owned_btc=owned,
                protected_btc=sum((item.btc for item in self.predecessors), D(0)),
                quote_reserve=report["capital_reserve"],
                account_observer=retain_account,
                automated=True,
                **({"buy_budget": amount, "check_exit": True, "existing_cost": remaining_cost or D(0),
                    "targets": targets} if side == "buy" else {"sell_quantity": amount}),
            )
        evidence, quantity, validate = result
        validate()
        if side == "buy":
            checks["validator"] = "independent_quote_funding"
            if self.grant.uat is not None and result[0].symbol_open_orders:
                raise ValueError("AUTOMATED_FUNDING_EVIDENCE")
            if self._read_predecessors is None:
                if self._predecessor_ledgers:
                    raise ValueError("AUTOMATED_FUNDING_EVIDENCE")
                predecessors = ()
            else:
                try:
                    predecessors = self._read_predecessors()
                except (OSError, sqlite3.Error, ValueError, KeyError):
                    raise ValueError("AUTOMATED_FUNDING_EVIDENCE") from None
                if predecessors != self._predecessor_ledgers:
                    raise ValueError("AUTOMATED_FUNDING_EVIDENCE")
            free = evidence.account.balance("USDT").free
            observed_ms = checks["evidence_timing"][PLAN[3].path]["observed_ms"]
            try:
                self.admission.verify_quote_funding(
                    self.grant, free, amount, report, predecessors,
                    observed_ms=observed_ms, now=self.wall(),
                )
            except ValueError as error:
                if str(error) == "INSUFFICIENT_BALANCE":
                    self._funding_sample(report, predecessors, free, amount, observed_ms, False)
                raise
            self._funding_sample(report, predecessors, free, amount, observed_ms, True)
            if self.telemetry is not None:
                self.telemetry("entry_exit_projection", purpose=purpose, outcome="VALIDATED",
                               **checks["entry_exit_projection"])
        if self.opening_account is None:
            self.opening_account = result[0].account
        validate()
        checks["validator"] = "execution_fee_allowance"
        maximum_fee = min(self.session._fees.btc_rate, self.session._fees.quote_rate)
        checks["observed_condition"] = {"fee_rate": evidence.sell_base_fee_rate_cap, "maximum": maximum_fee}
        if evidence.sell_base_fee_rate_cap > maximum_fee:
            raise ValueError("PREFLIGHT_EVIDENCE_UNAVAILABLE")
        self._preflight_diagnostic(purpose, checks)
        self.transport.record_preflight(purpose, quantity, evidence)

        def validate_handover():
            try:
                validate()
            except ValueError as error:
                self._preflight_diagnostic(purpose, checks, error)
                raise

        return evidence, quantity, validate_handover

    def _funding_sample(self, ledger, predecessors, free, amount, observed_ms, passed):
        if self.telemetry is None:
            return
        with localcontext() as ctx:
            ctx.prec = 100
            protected = ledger["locked_proceeds"] + sum((old["locked_proceeds"] for old in predecessors), D(0))
            if self.grant.uat is not None:
                protected += sum((old["quote_received"] - old["locked_proceeds"] for old in predecessors
                                  if old["campaign_id"] == self.grant.uat.campaign_a), D(0))
            independent = free - protected
            self.telemetry(
                "funding_sample", required=passed, passed=passed, obligations_validated=True,
                observed_ms=observed_ms, provenance="preflight_account_and_campaign_ledgers",
                free_usdt=free, locked_proceeds=protected, independently_available_usdt=independent,
                confirmed_spend=ledger["quote_spent"], outstanding_reservations=ledger["pending_buy_quote"],
                candidate_buy=amount, remaining_exposure=ledger["available_buy_quote"],
                independent_reserve=max(D(0), independent - ledger["available_buy_quote"])
                if self.grant.uat is None else min(D(20), independent),
            )

    def final_verify(self):
        report = self.journal.campaign_report()
        if report["unresolved_orders"]:
            return "RECONCILIATION_REQUIRED"
        with self.transport.scope(*(("final", leg) for leg in (TIME, PLAN[3], TIME, PLAN[7]))):
            closing = parse_account(_response(*self.reader.preflight_request(PLAN[3], guard=self.transport.check)))
            open_ids = _open_order_ids(_response(*self.reader.preflight_request(PLAN[7], guard=self.transport.check)))
        if (self.grant.uat is not None and open_ids) or closing.account_type != "SPOT" or "SPOT" not in closing.permissions or any(
            order.order_id in open_ids for order in report["orders"]
        ):
            raise ValueError("AUTOMATED_FINAL_RECONCILIATION")
        protected_btc = sum((item.btc for item in self.predecessors), D(0))
        btc = closing.balance("BTC")
        if protected_btc and (btc is None or btc.total < protected_btc + report["residual_btc"]):
            raise ValueError("AUTOMATED_FINAL_RECONCILIATION")
        if self.opening_account is not None:
            def total(account, asset):
                balance = account.balance(asset)
                return balance.total if balance is not None else D(0)

            deltas = {"BTC": report["residual_btc"], "USDT": report["quote_received"] - report["quote_spent"]}
            deltas.update({asset: -value for asset, value in report["fees"].items() if asset not in deltas})
            if any(total(closing, asset) - total(self.opening_account, asset) != delta for asset, delta in deltas.items()):
                raise ValueError("AUTOMATED_FINAL_RECONCILIATION")
        return "VERIFIED"

    def run(self, advance, *, mocked=False, stop_requested=None):
        self.session.start(self.grant.session_id)
        if self.telemetry is not None:
            self.telemetry("lifecycle", required=True, state="STARTED", mode="MOCKED_HTTPS" if mocked else "DEMO",
                           entry_deadline_ms=self.grant.entry_ms, final_deadline_ms=self.grant.final_ms)
        reasons = set()
        try:
            while self.wall() < self.grant.final_ms - 15_000:
                if stop_requested is not None and stop_requested():
                    reasons.add("OPERATOR_STOP_REQUESTED")
                    break
                current = self.journal.orders()
                if self.grant.uat is not None and len(current) == 2 and all(order.reconciled for order in current):
                    break
                prior = len(current)
                report = self.session.tick(RiskObservation(entries_allowed=True, exits_allowed=True))
                reasons.add(report["reason"])
                if self.grant.uat is not None and report["state"].value == "PAUSED" and not self.journal.orders():
                    break
                if report["state"].value in ("BLOCKED", "COMPLETED", "STOPPED") or report["unresolved_orders"]:
                    # A known filled order gets its already budgeted reads immediately.
                    orders = self.journal.orders()
                    if len(orders) != prior and any(not order.reconciled and order.status != "UNKNOWN"
                                                    for order in orders):
                        report = self.session.tick(RiskObservation())
                        reasons.add(report["reason"])
                        if (not report["unresolved_orders"] and report["state"].value == "RUNNING"
                                and self.journal.orders()[-1].status == "FILLED"):
                            advance()
                            continue
                    break
                advance()
            final = self.final_verify()
        except KeyboardInterrupt:
            final = "OPERATOR_STOP"
        except (ValueError, OSError, KeyError, ArithmeticError):
            final = "FINAL_VERIFICATION_UNAVAILABLE"
        report = self.session.stop()
        ledger = self.journal.campaign_report()
        if (self.grant.uat is None and final == "VERIFIED" and not ledger["residual_btc"] and not ledger["unresolved_orders"]
                and not ledger["inconsistent"]):
            self.admission.release_flat(self.grant)
        if self.telemetry is not None:
            self.telemetry("ledger_sample", state=report["campaign_state"], reason=final,
                           exposure=ledger["quote_spent"] + ledger["pending_buy_quote"], position_mark=None)
            self.telemetry("lifecycle", state="ENDED", final_verification=final, disposition=report["reason"],
                           telemetry_incomplete=self.telemetry.failed)
        with closing(sqlite3.connect(self.journal._path.as_uri() + "?mode=ro", uri=True)) as db:
            telemetry_report = _telemetry_report(db, self.grant.session_id)
        return dict(
            mode="MOCKED_HTTPS" if mocked else "DEMO", session_id=self.grant.session_id,
            campaign_id=self.grant.campaign_id, entry_deadline_ms=self.grant.entry_ms,
            final_deadline_ms=self.grant.final_ms, final_verification=final,
            attempts=self.transport.attempts, confirmed_responses=self.transport.confirmed_responses,
            request_weight=self.transport.weight, request_totals=self.admission.totals(self.grant),
            endpoint_counts=self.transport.endpoint_counts, reasons=sorted(reasons),
            telemetry=telemetry_report,
            campaign_state=report["campaign_state"], residual_btc=report["residual_btc"],
            quote_funding=self.admission.quote_funding(self.grant),
            disposition=("ORDER_BOUND_RECOVERY_REQUIRED" if ledger["unresolved_orders"] else
                         "PRESERVE_INVENTORY_AND_REVIEW" if ledger["residual_btc"] else "NO_OPEN_INVENTORY"),
            exposure=report["invested_quote"], reserved_quote=report["reserved_quote"],
            reserved_btc=report["reserved_btc"], fees=report["fees"], realized_pnl=report["realized_pnl"],
            remaining_cost_basis=ledger["remaining_cost_basis"], locked_proceeds=ledger["locked_proceeds"],
            net_quote_proceeds=ledger["quote_received"],
            unresolved_orders=report["unresolved_orders"], residual_exposure=[asdict(item) for item in self.predecessors],
            orders=[dict(purpose=item.purpose, side=item.order.side, status=item.order.status,
                         client_id=item.order.client_id, exchange_id=item.order.order_id,
                         campaign_id=report["campaign_id"], executed_quantity=item.order.executed,
                         average_price=item.order.average_price,
                         intent_origin="FUNCTIONAL_UAT" if self.grant.uat is not None else "STRATEGY",
                         allocated_acquisition_cost=(ledger["allocated_sell_cost_basis"]
                             if item.order.side.value == "SELL" else ledger["quote_spent"])
                         if self.grant.uat is not None else None,
                         remaining_inventory=(ledger["residual_btc"] if item.order.side.value == "SELL"
                                              else ledger["net_btc_bought"]) if self.grant.uat is not None else None,
                         realized_pnl=ledger["realized_pnl"]
                         if self.grant.uat is not None and item.order.side.value == "SELL" else None,
                         reconciled=item.order.reconciled, fills=[dict(trade_id=fill.trade_id, base=fill.base,
                         quote=fill.quote, fee=fill.fee, fee_asset=fill.fee_asset, time_ms=fill.time_ms)
                         for fill in item.order.fills]) for item in ledger["commitments"]],
        )


def _make_application(root, grant, journal, credentials, *, wall, monotonic, predecessors=(), mock_sender=None,
                      read_predecessors=None, continuation=False, on_mock_transport=None):
    residuals = tuple(report for report in predecessors if not report["closed"])
    with _startup("predecessor_ledger", "AUTOMATED_PREDECESSOR_BLOCKED",
                  "reconciled partial exits with known cost basis and no outstanding reservations"):
        if any(report["state"] is not CampaignState.PARTIAL_EXIT or report["unresolved_orders"]
               or report["inconsistent"] or report["pending_buy_quote"] or report["reserved_sell_btc"]
               or report["remaining_cost_basis"] is None for report in residuals):
            raise ValueError("AUTOMATED_PREDECESSOR_BLOCKED")
    with _startup("account_admission", "ADMISSION_REGISTRY_UNAVAILABLE",
                  "valid unused grant and no other active admission"):
        admission = AutomatedAdmission(root)
        if not continuation:
            admission.activate(grant, wall(), verify_residual=bool(residuals))
    with _startup("credential_load", "CREDENTIAL_LOAD_FAILED", "one load of the designated Demo credential"):
        if continuation:
            if grant.uat is None or grant != grant.uat.slot(1) or callable(credentials):
                raise ValueError("FUNCTIONAL_UAT_TRANSITION_BLOCKED")
            resolved = credentials
        else:
            admission.claim_credential_load(grant)
            resolved = credentials() if callable(credentials) else credentials
    with _startup("runtime_initialization", "STARTUP_STORAGE_OR_TRANSPORT_FAILED",
                  "available execution journal and authorized Demo transport"):
        transport = AutomatedDemoHTTPSTransport(grant, admission, resolved, wall_ms=wall, monotonic_ms=monotonic)
        journal = ExecutionJournal(journal)
        telemetry = _SessionTelemetry(journal, grant, wall)
        telemetry("lifecycle", state="ADMITTED", approval_id=grant.approval_id, required=True)
        transport.telemetry = telemetry
    if mock_sender is not None:
        transport._send = mock_sender
        if on_mock_transport is not None:
            on_mock_transport(transport)
    exposures = ()
    if residuals:
        symbol_leg = PLAN[0]
        price_leg = PLAN[11]
        observed = wall()
        with transport.scope(("coexistence", symbol_leg), ("coexistence", price_leg)):
            with _startup("coexistence_exchange_info", "INVALID_EXCHANGE_INFO", "valid Demo BTCUSDT exchangeInfo"):
                symbol = parse_exchange_info(
                    _decode(*transport.public(symbol_leg.path, symbol_leg.params)), api.PublicEnvironment.DEMO_PUBLIC,
                )
            with _startup("coexistence_book_ticker", "INVALID_BOOK_TICKER",
                          "BTCUSDT bookTicker with positive decimal bid and ask prices"):
                price = _decode(*transport.public(price_leg.path, price_leg.params))
                if not isinstance(price, dict) or price.get("symbol") != "BTCUSDT":
                    raise StartupFailure("coexistence_book_ticker", "BOOK_TICKER_SYMBOL_MISMATCH",
                                         "BTCUSDT response symbol")
                bid, ask = (decimal(price[key], positive=True) for key in ("bidPrice", "askPrice"))
        if bid >= ask:
            raise StartupFailure("coexistence_book_ticker", "BOOK_TICKER_SPREAD_INVALID", "bid < ask",
                                 observed={"bid": str(bid), "ask": str(ask)})
        now = wall()
        if not 0 <= now - observed < 5000:
            raise StartupFailure("coexistence_freshness", "COEXISTENCE_EVIDENCE_STALE",
                                 "evidence age from 0 through 4999 ms", observed={"age_ms": now - observed})
        symbol, inapplicable_filters = standalone_market_filters(symbol)
        if not symbol.symbol_eligible or "MARKET" not in symbol.order_types or (
            not symbol.baseline_filters_present or symbol.unsupported_filters
        ):
            raise StartupFailure("coexistence_filters", "COEXISTENCE_SYMBOL_FILTERS_REJECTED",
                                 "eligible standalone MARKET BTCUSDT with baseline filters and no unsupported applicable filters",
                                 observed=dict(symbol_eligible=symbol.symbol_eligible,
                                               market_allowed="MARKET" in symbol.order_types,
                                               baseline_filters_present=symbol.baseline_filters_present,
                                               inapplicable_filters=inapplicable_filters,
                                               unsupported_filter_count=len(symbol.unsupported_filters)))
        evidence = MarketEvidence(symbol, None, observed, bid, bid, ask, D(0), D(0))
        with _startup("residual_coexistence", "RESIDUAL_CLASSIFICATION_FAILED",
                      "fully reconciled predecessor with residual below the combined minimum lot"):
            minimum, _, step = _quantity_limits(symbol)
            exposures = tuple(classify_below_lot_residual(report, evidence, now_ms=now)
                              for report in residuals)
            if any(exposure is None for exposure in exposures):
                raise StartupFailure("residual_coexistence", "RESIDUAL_COEXISTENCE_REJECTED",
                                     "fully reconciled predecessor with residual below the combined minimum lot",
                                     observed={"minimum_lot_btc": str(max(minimum, step)),
                                               "residual_btc": [str(old["residual_btc"]) for old in residuals]})
    if residuals or continuation:
        with _startup("residual_admission_commit", "RESIDUAL_ADMISSION_COMMIT_FAILED",
                      "matching pending admission slot and verified residual exposure"):
            admission.confirm_residual_admission(grant, exposures)
            telemetry("lifecycle", state="RESIDUAL_ADMISSION_CONFIRMED",
                      inapplicable_filters=inapplicable_filters)
    with _startup("session_initialization", "SESSION_INITIALIZATION_FAILED",
                  "new campaign journal and matching execution and strategy configuration"):
        journal.create_campaign(grant.campaign_id, OFFLINE_RESEARCH_CAMPAIGN_POLICY, require_new=True)
        return AutomatedApplication(journal, transport, admission, wall=wall, monotonic=monotonic,
                                    predecessors=exposures, predecessor_ledgers=predecessors,
                                    read_predecessors=read_predecessors, telemetry=telemetry)


def _functional_uat(root, scope, journal_dir, credentials, *, wall, monotonic, advance,
                    read_predecessors, mock_sender=None, stop_requested=None, on_mock_transport=None):
    first, second = scope.slot(0), scope.slot(1)
    first.validate(wall())
    paths = tuple(journal_dir / (grant.campaign_id + ".sqlite") for grant in (first, second))
    if any(path.exists() for path in paths):
        raise ValueError("FUNCTIONAL_UAT_JOURNAL_EXISTS")
    predecessors = read_predecessors()
    if sorted(old["campaign_id"] for old in predecessors) != sorted(scope.predecessor_campaign_ids):
        raise ValueError("AUTOMATED_FUNDING_EVIDENCE")
    app = _make_application(root, first, paths[0], credentials, wall=wall, monotonic=monotonic,
                            predecessors=predecessors, mock_sender=mock_sender, read_predecessors=read_predecessors,
                            on_mock_transport=on_mock_transport)
    initial = app.run(advance, mocked=mock_sender is not None, stop_requested=stop_requested)
    results = [initial]
    original = app.journal.campaign_report()
    reason = "FUNCTIONAL_UAT_TRANSITION_BLOCKED"
    if (initial["final_verification"] == "VERIFIED" and len(initial["orders"]) == 2
            and all(order["status"] == "FILLED" and order["reconciled"] for order in initial["orders"])
            and "OPERATOR_STOP_REQUESTED" not in initial["reasons"]):
        while wall() < second.start_ms and not (stop_requested and stop_requested()):
            advance()
        if not (stop_requested and stop_requested()):
            def read_second_predecessors():
                with closing(sqlite3.connect(paths[0].resolve().as_uri() + "?mode=ro", uri=True)) as db:
                    return (*read_predecessors(), _ledger(db))

            try:
                second_predecessors = read_second_predecessors()
                if second_predecessors != (*predecessors, original):
                    raise ValueError("AUTOMATED_FUNDING_EVIDENCE")
                app.admission.advance_uat(second, wall(), original, initial["final_verification"])
                subsequent = _make_application(
                    root, second, paths[1], app.transport.credentials, wall=wall, monotonic=monotonic,
                    predecessors=second_predecessors, mock_sender=mock_sender,
                    read_predecessors=read_second_predecessors, continuation=True, on_mock_transport=on_mock_transport,
                )
                results.append(subsequent.run(advance, mocked=mock_sender is not None, stop_requested=stop_requested))
                reason = "FUNCTIONAL_UAT_SECOND_CYCLE_INCOMPLETE"
            except StartupFailure as error:
                reason = error.details["reason"]
            except (ValueError, sqlite3.Error, OSError):
                reason = "FUNCTIONAL_UAT_TRANSITION_BLOCKED"
    complete = (len(results) == 2 and results[1]["final_verification"] == "VERIFIED"
                and len(results[1]["orders"]) == 2
                and all(order["status"] == "FILLED" and order["reconciled"] for order in results[1]["orders"]))
    totals = [app.admission.totals(grant) for grant in (first, second)]
    pnl = (sum((item["realized_pnl"] for item in results), D(0))
           if all(item["realized_pnl"] is not None for item in results) else None)
    return dict(
        mode="MOCKED_HTTPS" if mock_sender is not None else "DEMO",
        intent_origin="FUNCTIONAL_UAT", session_id=scope.session_id,
        outcome="FUNCTIONAL_UAT_RECONCILED" if complete else reason,
        fund=app.admission.fund_status(first), cycles=results, budget=functional_uat_budget(),
        attempts=sum(count for slot in totals for count, _ in slot.values()),
        request_weight=sum(weight for slot in totals for _, weight in slot.values()),
        request_totals=totals,
        buy_spend=sum((item["exposure"] for item in results), D(0)),
        realized_pnl=pnl, functional_test_cost=max(D(0), -pnl) if pnl is not None else None,
    )


def run_mocked(root, scenario, *, extension=False, entry_duration_ms=3_600_000, uat_fault=None,
               request_latencies=None):
    from .simulated_trading import SimulatedMarket

    venue = SyntheticVenue()
    market = SimulatedMarket(venue)
    preflight = _OfflineVenue()
    functional = scenario == "functional-uat"
    balances = {"BTC": D(0) if functional else D("0.00000981"),
                "USDT": D("99.99") if functional and uat_fault == "initial-funding" else D(100)}
    transport = None

    def capture_transport(value):
        nonlocal transport
        transport = value

    grant = AutomatedGrant(
        "a" * 32, "b" * 32, "c" * 32, market.wall(), market.wall() + entry_duration_ms,
        market.wall() + entry_duration_ms + (900_000 if extension else 0),
        "conservative-research-v1", "conservative-exit-research-v1", "demo-risk-research-v1",
    )
    credentials = DemoCredentials(method=AuthenticationMethod.HMAC_SHA256,
                                  api_key="offline-automated-fixture", secret="offline-automated-secret")
    venue.lose_next_response = scenario == "unknown" or (functional and uat_fault == "unresolved")

    def respond(request, entry):
        route = request.endpoint
        if request_latencies is not None and route in request_latencies:
            market.elapsed += next(request_latencies[route], 0)
        preflight.now = market.wall()
        price, bid = str(venue.price), str(venue.price - D(".01"))
        if route == "/api/v3/klines":
            response = market.transport(method=request.method, url=request.origin + route + "?" + request.query,
                                        headers={}, timeout=2)
            status, body = response.status, response.body
        elif route in ("/api/v3/order", "/api/v3/myTrades"):
            try:
                status, body = venue(request)
            finally:
                if request.method == "POST":
                    order, fill = next(reversed(venue.orders.values()))
                    fill["time"] = market.wall()
                    direction = 1 if order["side"] == "BUY" else -1
                    if functional and direction > 0:
                        qty = D(fill["qty"]) // D(".00001") * D(".00001")
                        quote = qty * venue.price
                        order.update(origQty=str(qty), executedQty=str(qty), cummulativeQuoteQty=str(quote))
                        fill.update(qty=str(qty), quoteQty=str(quote), commission=format(qty * venue.fee_rate, "f"),
                                    commissionAsset="BTC")
                        status, body = 200, json.dumps(order).encode()
                    balances["BTC"] += direction * D(fill["qty"]) - (
                        D(fill["commission"]) if fill["commissionAsset"] == "BTC" else D(0)
                    )
                    balances["USDT"] -= direction * D(fill["quoteQty"]) + (
                        D(fill["commission"]) if fill["commissionAsset"] == "USDT" else D(0)
                    )
        else:
            payload = preflight.payload(route)
            second_slot = market.elapsed >= 900_000
            if functional and route == "/api/v3/exchangeInfo":
                step = "0.000001" if second_slot and uat_fault == "executable-residual" else "0.00001"
                for item in payload["symbols"][0]["filters"]:
                    if item["filterType"] in ("LOT_SIZE", "MARKET_LOT_SIZE"):
                        item.update(stepSize=step, minQty=step)
                    if second_slot and uat_fault == "executable-residual" and item["filterType"] == "MIN_NOTIONAL":
                        item["minNotional"] = "0.01"
            if functional and route == "/api/v3/account/commission" and uat_fault == "commission":
                del payload["standardCommission"]
            if route == "/api/v3/account":
                payload["balances"] = [dict(asset=asset, free=str(amount), locked="0")
                                       for asset, amount in balances.items()]
                if functional and second_slot and uat_fault == "second-funding":
                    next(row for row in payload["balances"] if row["asset"] == "USDT")["free"] = str(balances["USDT"] - D(1))
            elif route == "/api/v3/referencePrice":
                payload["referencePrice"] = price
            elif route == "/api/v3/ticker/bookTicker":
                payload.update(bidPrice=bid, askPrice=price)
            elif route == "/api/v3/depth":
                payload.update(bids=[[bid, "1"]], asks=[[price, "1"]])
            status, body = 200, json.dumps(payload).encode()
        transport.confirmed_responses += 1
        entry["responses"] += 1
        transport._last_response_metadata = (status, {"X-MBX-USED-WEIGHT-1M": 100 + transport.weight})
        return status, body

    def advance():
        market.elapsed += 5000
        cycle = market.elapsed // 300_000
        if scenario == "ladder":
            venue.price = D(10000 - min(cycle, 6) * 25) if cycle < 7 else D(11500)
        elif scenario == "stop" and market.elapsed >= 45_000:
            venue.price = D(7500)

    if scenario == "no-trade":
        market.direction = -1
    if functional:
        scope = FunctionalUATGrant("a" * 32, "f" * 32, "b" * 32, "c" * 32, "d" * 32, market.wall())
        return _functional_uat(root, scope, root, lambda: credentials, wall=market.wall, monotonic=market.clock,
                               advance=advance, read_predecessors=tuple, mock_sender=respond,
                               on_mock_transport=capture_transport)
    app = _make_application(root, grant, root / "campaign.sqlite", credentials, wall=market.wall,
                            monotonic=market.clock, mock_sender=respond, on_mock_transport=capture_transport)
    return app.run(advance, mocked=True)


def _read_grant(approval_id, root):
    if not _is_id(approval_id):
        return None
    vault = root / "data" / "demo-automated-approvals"
    receipt = vault / (approval_id + ".json")
    if receipt.is_symlink() or not receipt.is_file():
        return None
    with receipt.open("rb") as stream:
        payload = stream.read(4097)
    if len(payload) > 4096:
        return None
    approved = json.loads(payload, object_pairs_hook=_unique_object)
    grant = AutomatedGrant(**approved)
    if grant.approval_id != approval_id:
        return None
    return grant


def _read_functional_uat_grant(approval_id, root):
    if not _is_id(approval_id):
        return None
    path = root / "data" / "demo-automated-approvals" / (approval_id + ".functional-uat.json")
    if path.is_symlink() or not path.is_file():
        return None
    with path.open("rb") as stream:
        payload = stream.read(4097)
    if len(payload) > 4096:
        raise ValueError("FUNCTIONAL_UAT_GRANT_INVALID")
    approved = json.loads(payload, object_pairs_hook=_unique_object)
    if type(approved) is not dict or approved.pop("intent_origin", None) != "FUNCTIONAL_UAT":
        raise ValueError("FUNCTIONAL_UAT_GRANT_INVALID")
    scope = FunctionalUATGrant(**approved)
    scope.validate()
    if scope.approval_id != approval_id:
        raise ValueError("FUNCTIONAL_UAT_GRANT_INVALID")
    return scope


def _empty_startup_journal(db):
    return all(db.execute(f"SELECT 1 FROM {table} LIMIT 1").fetchone() is None for table in (
        "campaign", "campaign_policy", "orders", "commitments", "attempts",
        "trade_identity", "recovery_grants", "trading_session",
    ))


def _retire_unstarted(approval_id, root):
    grant = _read_grant(approval_id, root)
    if grant is None:
        raise ValueError("AUTOMATED_RETIREMENT_BLOCKED")
    journal = root / "data" / "demo-automated-approvals" / (grant.campaign_id + ".sqlite")
    with closing(sqlite3.connect(journal.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        if not _empty_startup_journal(db):
            raise ValueError("AUTOMATED_RETIREMENT_BLOCKED")
    AutomatedAdmission(root).retire_unstarted(grant)


def _retire_flat_functional_uat(approval_id, root):
    scope = _read_functional_uat_grant(approval_id, root)
    if scope is None:
        raise ValueError("AUTOMATED_RETIREMENT_BLOCKED")
    vault = root / "data" / "demo-automated-approvals"
    # The CLI writes this terminal report only after TradingSession.stop().
    terminal = json.loads((vault / (scope.session_id + ".functional-uat.report.json")).read_text(encoding="utf-8"))
    cycles = terminal.get("cycles", ())
    if (terminal.get("session_id") != scope.session_id or terminal.get("mode") != "DEMO"
            or terminal.get("outcome") != "FUNCTIONAL_UAT_TRANSITION_BLOCKED"
            or len(cycles) != 1 or cycles[0]["campaign_id"] != scope.campaign_a
            or cycles[0]["final_verification"] != "VERIFIED" or (vault / (scope.campaign_b + ".sqlite")).exists()):
        raise ValueError("AUTOMATED_RETIREMENT_BLOCKED")
    path = vault / (scope.campaign_a + ".sqlite")
    report = _local_report(path)
    ended = report["telemetry"]["lifecycle"].get("ENDED", {})
    if (report["state"] != "STOPPED" or report["session_id"] != scope.session_id
            or report["campaign_state"] != CampaignState.PLANNED or report["orders"]
            or report["residual_btc"] or report["pending_buy_quote"] or report["reserved_sell_btc"]
            or report["locked_proceeds"] or report["unresolved_orders"]
            or ended.get("final_verification") != "VERIFIED" or ended.get("telemetry_incomplete") is not False):
        raise ValueError("AUTOMATED_RETIREMENT_BLOCKED")
    AutomatedAdmission(root).retire_flat_functional_uat(scope.slot(0))


def _predecessor_reader(root, excluded):
    vault = root / "data" / "demo-automated-approvals"
    registry = root / "data" / "demo-automated-admission.sqlite"

    def read_predecessors():
        reports = []
        for location in (root / "data" / "demo-round-trip-approvals", vault):
            for path in sorted(location.glob("*.sqlite")):
                if path in excluded:
                    continue
                with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
                    if location == vault and _empty_startup_journal(db) and registry.is_file():
                        with closing(sqlite3.connect(registry.resolve().as_uri() + "?mode=ro", uri=True)) as approvals:
                            retired = approvals.execute("SELECT 1 FROM admission WHERE campaign=? AND active=-1",
                                                        (path.stem,)).fetchone()
                        if retired is not None:
                            continue
                    old = _ledger(db)
                if old["state"] not in (CampaignState.CLOSED, CampaignState.PLANNED) or old["locked_proceeds"]:
                    reports.append(old)
        return tuple(reports)

    return read_predecessors


def _live(approval_id, root):
    with _startup("authorization", "AUTHORIZATION_RECORD_INVALID", "matching named one-use receipt"):
        grant = _read_grant(approval_id, root)
    if grant is None:
        return None
    now = _wall_ms()
    with _startup("authorization", "AUTHORIZATION_RECORD_INVALID", "current grant with exact Demo scope and policies"):
        grant.validate(now)
        if grant.uat is not None:
            raise ValueError("AUTOMATED_GRANT_INVALID")
    vault = root / "data" / "demo-automated-approvals"
    active_journal = vault / (grant.campaign_id + ".sqlite")
    read_predecessors = _predecessor_reader(root, {active_journal})
    with _startup("predecessor_journals", "PREDECESSOR_JOURNAL_UNAVAILABLE",
                  "readable, initialized campaign journals or explicitly retired empty startup journals"):
        predecessors = read_predecessors()
    if (grant.residual_coexistence != bool(grant.predecessor_campaign_ids)
            or sorted(old["campaign_id"] for old in predecessors) != sorted(grant.predecessor_campaign_ids)):
        raise StartupFailure("predecessor_identity", "AUTOMATED_FUNDING_EVIDENCE",
                             "exact predecessor identity set bound by the receipt")
    app = _make_application(root, grant, active_journal,
                            lambda: load_demo_credentials_from_file(root / ".env.demo-trade"),
                            wall=_wall_ms, monotonic=_monotonic_ms, predecessors=predecessors,
                            read_predecessors=read_predecessors)
    stop_marker = vault / (grant.campaign_id + ".stop")
    with _startup("trading_session", "AUTOMATED_SESSION_FAILURE", "TradingSession can start under the admitted grant"):
        return app.run(lambda: sleep(5), stop_requested=stop_marker.exists)


def _live_functional_uat(approval_id, root):
    with _startup("authorization", "FUNCTIONAL_UAT_GRANT_INVALID", "matching one-use FUNCTIONAL_UAT receipt"):
        scope = _read_functional_uat_grant(approval_id, root)
        if scope is None:
            return None
        scope.slot(0).validate(_wall_ms())
    vault = root / "data" / "demo-automated-approvals"
    campaigns = (scope.campaign_a, scope.campaign_b)
    excluded = {vault / (campaign + ".sqlite") for campaign in campaigns}
    with _startup("functional_uat", "FUNCTIONAL_UAT_UNAVAILABLE", "admissible fund and two unused campaign journals"):
        return _functional_uat(
            root, scope, vault, lambda: load_demo_credentials_from_file(root / ".env.demo-trade"),
            wall=_wall_ms, monotonic=_monotonic_ms, advance=lambda: sleep(5),
            read_predecessors=_predecessor_reader(root, excluded),
            stop_requested=lambda: any((vault / (campaign + ".stop")).exists() for campaign in campaigns),
        )


def _is_id(value):
    return type(value) is str and len(value) == 32 and all(c in "0123456789abcdef" for c in value)


def _status(root, campaign_id):
    if not _is_id(campaign_id):
        raise ValueError("INVALID_CAMPAIGN_ID")
    path = root / "data" / "demo-automated-approvals" / (campaign_id + ".sqlite")
    report = _local_report(path)
    report["mode"] = "DEMO_READ_ONLY"
    return report


def _local_report(path):
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        record = db.execute("SELECT payload FROM trading_session WHERE singleton=1").fetchone()
        if record is None:
            raise ValueError("SESSION_NOT_STARTED")
        state = json.loads(record[0])
        ledger = _ledger(db)
        telemetry = _telemetry_report(db, state["session_id"])
    return {
        "mode": "LOCAL_READ_ONLY", "campaign_id": ledger["campaign_id"],
        "session_id": state["session_id"], "entry_deadline_ms": state["deadline"],
        "start_ms": state["start"], "analysis_attempts": state["analysis_attempts"],
        "price_observations": state["price_observations"],
        "final_deadline_ms": state["execution_deadline"], "state": state["state"], "reason": state["reason"],
        "campaign_state": ledger["state"], "residual_btc": ledger["residual_btc"],
        "unresolved_orders": ledger["unresolved_orders"], "pending_buy_quote": ledger["pending_buy_quote"],
        "reserved_sell_btc": ledger["reserved_sell_btc"], "fees": ledger["fees"],
        "realized_pnl": ledger["realized_pnl"],
        "remaining_cost_basis": ledger["remaining_cost_basis"], "locked_proceeds": ledger["locked_proceeds"],
        "orders": [asdict(order) for order in ledger["orders"]], "telemetry": telemetry,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_mutually_exclusive_group(required=True)
    modes.add_argument("--dry-run", action="store_true")
    modes.add_argument("--live", action="store_true")
    modes.add_argument("--live-functional-uat", action="store_true")
    modes.add_argument("--status", metavar="CAMPAIGN_ID")
    modes.add_argument("--stop", metavar="CAMPAIGN_ID")
    modes.add_argument("--retire-unstarted", metavar="APPROVAL_ID")
    modes.add_argument("--retire-flat-functional-uat", metavar="APPROVAL_ID")
    modes.add_argument("--report-journal", type=Path)
    parser.add_argument("--propose-exit-extension", action="store_true")
    parser.add_argument("--retain-dry-run", type=Path, metavar="NEW_DIRECTORY")
    parser.add_argument("--approval-id")
    parser.add_argument("--scenario", choices=("ladder", "stop", "no-trade", "unknown", "functional-uat"),
                        default="ladder")
    args = parser.parse_args()
    if args.retire_unstarted is not None or args.retire_flat_functional_uat is not None:
        retired_id = args.retire_unstarted or args.retire_flat_functional_uat
        try:
            (_retire_unstarted if args.retire_unstarted else _retire_flat_functional_uat)(retired_id, _ROOT)
        except (ValueError, OSError, TypeError, KeyError, sqlite3.Error):
            print(json.dumps({"reason": "AUTOMATED_RETIREMENT_BLOCKED"}))
            return 2
        reason = "UNSTARTED_ADMISSION_RETIRED" if args.retire_unstarted else "FLAT_FUNCTIONAL_UAT_RETIRED"
        print(json.dumps({"reason": reason, "approval_id": retired_id}))
        return 0
    if args.stop is not None:
        try:
            status = _status(_ROOT, args.stop)
            if status["state"] not in ("RUNNING", "PAUSED", "RECONCILIATION_REQUIRED"):
                raise ValueError("AUTOMATED_SESSION_NOT_RUNNING")
            marker = _ROOT / "data" / "demo-automated-approvals" / (args.stop + ".stop")
            marker.touch(exist_ok=True)
            print(json.dumps({"reason": "OPERATOR_STOP_REQUESTED", "campaign_id": args.stop}))
        except (ValueError, OSError, sqlite3.Error):
            print(json.dumps({"reason": "AUTOMATED_SESSION_STOP_UNAVAILABLE"}))
            return 2
        return 0
    if args.status or args.report_journal is not None:
        try:
            report = (_status(_ROOT, args.status) if args.status
                      else _local_report(args.report_journal))
            print(json.dumps(report, default=str))
        except (ValueError, OSError, sqlite3.Error):
            print(json.dumps({"reason": "AUTOMATED_SESSION_STATUS_UNAVAILABLE"}))
            return 2
        return 0
    if args.live or args.live_functional_uat:
        try:
            report = (_live_functional_uat if args.live_functional_uat else _live)(args.approval_id, _ROOT)
        except StartupFailure as error:
            print(json.dumps(error.details))
            return 1
        if report is not None:
            print(json.dumps(report, default=str))
            if args.live_functional_uat:
                return 0 if report["outcome"] == "FUNCTIONAL_UAT_RECONCILED" else 1
            return 0 if report["final_verification"] == "VERIFIED" else 1
        print(json.dumps({"reason": "AUTOMATED_DEMO_LOCKED", "attempts": 0, "credential_load_attempts": 0}))
        return 2
    if args.retain_dry_run is not None:
        args.retain_dry_run.mkdir()
        report = run_mocked(args.retain_dry_run.resolve(), args.scenario, extension=args.propose_exit_extension)
    else:
        with TemporaryDirectory() as directory:
            report = run_mocked(Path(directory), args.scenario, extension=args.propose_exit_extension)
    print(json.dumps(report, default=str))
    return 0 if args.scenario != "functional-uat" or report["outcome"] == "FUNCTIONAL_UAT_RECONCILED" else 1


if __name__ == "__main__":
    raise SystemExit(main())
