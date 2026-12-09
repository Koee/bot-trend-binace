"""Cooperative trading session over the existing execution journal."""

from dataclasses import asdict, dataclass, replace
from decimal import Decimal, ROUND_DOWN, localcontext
from enum import StrEnum
from hashlib import sha256
import json

from ..analysis.market_regime import (
    CandleAnalysisWindow, StrategyPolicy, analysis_is_fresh, classify_market_regime, validated_frames,
)
from ..analysis.multi_timeframe_analysis import analyze_multi_timeframe
from ..demo_uat import DemoPublicRefresh
from ..market.demo_orders import (
    CampaignState, MarketEvidence, OrderPurpose, TradeSide, decimal, validate_market_order,
)
from ..market.market_data_service import _wall_discontinuity
from ..providers import binance_public as api
from ..providers.binance_auth import AuthenticationMethod, DemoCredentials
from ..providers.binance_demo_execution import (
    AutomatedDemoHTTPSTransport, CampaignExecutionApproval, DemoExecutionSession, ExecutionJournal,
    NativeAutomatedApproval, _scope_json, _valid_id,
    OFFLINE_RESEARCH_CAMPAIGN_POLICY, is_campaign_approval,
)
from .adaptive_dca import evaluate_buy
from .exit_policy import (
    ExitAction, ExitPlan, ExitPolicy, SellFeeEstimate, SessionState, TpLevel, _resistances, evaluate_exit,
)

D = Decimal
_SESSION_MS = 3_600_000
_ANALYSIS_MS = 300_000
_PRICE_MAX_AGE_MS = 5_000


class RunState(StrEnum):
    RUNNING = "RUNNING"
    PAUSED = "PAUSED"
    STOPPED = "STOPPED"
    SESSION_EXPIRED = "SESSION_EXPIRED"
    RECONCILIATION_REQUIRED = "RECONCILIATION_REQUIRED"
    BLOCKED = "BLOCKED"
    COMPLETED = "COMPLETED"


@dataclass(frozen=True, slots=True)
class PriceObservation:
    environment: api.PublicEnvironment
    symbol: str
    observed_ms: int
    bid: Decimal
    ask: Decimal


@dataclass(frozen=True, slots=True)
class RiskObservation:
    entries_allowed: bool = False
    exits_allowed: bool = False
    emergency: bool = False
    exit_requested: bool = False


def _encode_plan(plan):
    return json.loads(json.dumps(asdict(plan), default=str))


def _policy_data(policy, cls):
    defaults = cls()
    return {key: D(value) if isinstance(getattr(defaults, key), Decimal) else value
            for key, value in policy.items()}


def _decode_plan(data):
    if data is None:
        return None
    policy = _policy_data(data["policy"], ExitPolicy)
    policy["market_policy"] = StrategyPolicy(**_policy_data(policy["market_policy"], StrategyPolicy))
    if policy["volatility_atr_ratio"] is not None:
        policy["volatility_atr_ratio"] = D(policy["volatility_atr_ratio"])
    return ExitPlan(
        data["plan_id"], data["campaign_id"], ExitPolicy(**policy),
        SellFeeEstimate(**{key: D(value) for key, value in data["fees"].items()}),
        tuple(data["buy_trade_ids"]), data["cutoff_ms"], D(data["original_btc"]), D(data["cost_per_btc"]),
        tuple(TpLevel(level["number"], D(level["target"]), D(level["quantity"]), level["intent_id"],
                      OrderPurpose(level["purpose"]), level["resistance_interval"]) for level in data["levels"]),
        D(data["residual_btc"]),
    )


class TradingSession:
    """Each tick runs due work once. All I/O is supplied by an offline fixture."""

    def __init__(
        self, journal: ExecutionJournal, *, wall_ms, monotonic_ms, execution_transport, server_time,
        market_transport, price_source, market_evidence_source, fees: SellFeeEstimate,
        approval: CampaignExecutionApproval | None = None, exit_policy: ExitPolicy = ExitPolicy(),
        position_interval_ms: int = 5000,
        intent_preflight=None, telemetry=None,
    ):
        if (
            type(journal) is not ExecutionJournal
            or type(fees) is not SellFeeEstimate or type(exit_policy) is not ExitPolicy
            or type(position_interval_ms) is not int or not 1000 <= position_interval_ms <= _PRICE_MAX_AGE_MS
            or not all(callable(hook) for hook in (
                wall_ms, monotonic_ms, execution_transport, server_time, market_transport, price_source,
                market_evidence_source,
            ))
        ):
            raise ValueError("INVALID_SYNTHETIC_SESSION")
        self._journal = journal
        self._native = type(approval) is NativeAutomatedApproval
        self._candle_aware = self._native
        self._analysis_window = self._clock_anchor = None
        self._intent_preflight = intent_preflight
        self._telemetry = telemetry
        self._planning_evidence = None
        if self._native != (type(execution_transport) is AutomatedDemoHTTPSTransport and callable(intent_preflight)):
            raise ValueError("INVALID_AUTOMATED_SESSION")
        self._authorization = execution_transport.authorization if self._native else None
        self._functional_uat = self._native and self._authorization.uat is not None
        self._wall, self._mono = wall_ms, monotonic_ms
        self._approval, self._policy, self._fees = approval, exit_policy, fees
        self._evidence_source, self._price_source = market_evidence_source, price_source
        self._position_interval = position_interval_ms
        self._refresh = DemoPublicRefresh(transport=market_transport, clock=monotonic_ms, wall_ms=wall_ms)
        self._execution_args = dict(
            credentials=execution_transport.credentials if self._native else DemoCredentials(method=AuthenticationMethod.HMAC_SHA256,
                                        api_key="synthetic-session-key", secret="synthetic-session-secret"),
            server_time=server_time, transport=execution_transport, monotonic_ms=monotonic_ms, wall_ms=wall_ms,
        )
        self._execution = DemoExecutionSession(journal, approval=approval, **self._execution_args)
        self._snapshot = self._market_observed = self._observation = None
        self._last_buy = self._last_exit = None
        self._attached = False

    def _emit(self, kind, **fields):
        if self._telemetry is not None:
            self._telemetry(kind, **fields)

    def start(self, session_id: str, *, duration_ms: int = _SESSION_MS):
        approval = self._execution._check("submit")
        if (
            not is_campaign_approval(approval) or not _valid_id(session_id)
            or type(duration_ms) is not int or not 1 <= duration_ms <= _SESSION_MS
            or approval.budget != OFFLINE_RESEARCH_CAMPAIGN_POLICY.capital
            or self._journal.campaign_report()["policy"] != OFFLINE_RESEARCH_CAMPAIGN_POLICY
        ):
            raise ValueError("INVALID_SESSION_START")
        now, mono = self._wall(), self._mono()
        if type(now) is not int or now <= 0:
            raise ValueError("SESSION_CLOCK_UNCERTAIN")
        deadline = now + duration_ms
        if self._native:
            if session_id != self._authorization.session_id:
                raise ValueError("INVALID_SESSION_START")
            deadline = self._authorization.entry_ms
        elif approval.expires_ms - mono > duration_ms:
            raise ValueError("EXECUTION_GRANT_OUTLASTS_SESSION")
        self._journal.start_trading_session(dict(
            session_id=session_id, campaign_id=approval.campaign_id, start=now, deadline=deadline,
            execution_deadline=self._authorization.final_ms if self._native else now + approval.expires_ms - mono,
            approval=_scope_json(approval),
            policy=_encode_plan(self._policy), fee_policy=_encode_plan(self._fees),
            state=RunState.RUNNING, last_clock=now, next_analysis=(
                self._authorization.final_ms if self._functional_uat else now
            ), next_price=now,
            analysis_attempts=0, price_observations=0, plan=None, reason="STARTED", exit_requested=False,
        ), approval)
        self._attached = True
        return self.report()

    def pause(self):
        return self._control(RunState.PAUSED)

    def stop(self):
        return self._control(RunState.STOPPED)

    def resume(self):
        return self._control(RunState.RUNNING)

    def _control(self, target):
        with self._journal.trading_session_operation() as record:
            now = self._clock(record)
            report = self._journal.campaign_report()
            if target is RunState.RUNNING:
                self._require_write(record, now)
                if report["unresolved_orders"] or report["state"] not in (
                    CampaignState.PLANNED, CampaignState.ACTIVE, CampaignState.PARTIAL_EXIT,
                ) or record["state"] in (RunState.STOPPED, RunState.COMPLETED, RunState.SESSION_EXPIRED):
                    raise ValueError("SESSION_RESUME_BLOCKED")
                self._attached = True
            record.update(state=target, reason=target.value)
            self._journal.save_trading_session(record)
        return self.report()

    def _clock(self, record):
        now = self._wall()
        if type(now) is not int or now < record["last_clock"]:
            raise ValueError("SESSION_CLOCK_UNCERTAIN")
        record["last_clock"] = now
        return now

    def _require_write(self, record, now):
        if (
            now >= self._work_deadline(record)
            or not is_campaign_approval(self._approval)
            or record["approval"] != _scope_json(self._approval)
            or record["policy"] != _encode_plan(self._policy)
            or record["fee_policy"] != _encode_plan(self._fees)
        ):
            raise ValueError("SESSION_EXECUTION_LOCKED")
        self._execution._check("submit")

    def _work_deadline(self, record):
        return record["execution_deadline"] if self._native else min(record["deadline"], record["execution_deadline"])

    def _observation_deadline(self, record):
        return record["execution_deadline"] if self._native else record["deadline"]

    def recover(self, grant, client_id):
        """Explicit read-only recovery, including after Stop or expiry."""
        with self._journal.trading_session_operation() as record:
            self._clock(record)
            adapter = DemoExecutionSession(self._journal, recovery_approval=grant, **self._execution_args)
            adapter.recover(client_id)
            record["reason"] = "READ_ONLY_RECOVERY"
            self._journal.save_trading_session(record)
        return self.report()

    def _acquire_due(self, record, now):
        if self._clock_anchor is not None and _wall_discontinuity(
            self._clock_anchor.wall_ms, now, self._mono() - self._clock_anchor.anchor_ms,
        ):
            self._analysis_window = None
            record["analysis_expires_ms"] = None
        if now >= record["next_analysis"]:
            record["next_analysis"] = now + _ANALYSIS_MS
            accounting = {"attempts": 0, "confirmed_http": 0, "failure": None}
            self._journal.save_trading_session(record)
            self._snapshot = self._market_observed = None
            self._analysis_window = None
            self._emit("analysis_scheduled")

            def guard():
                remaining = (self._observation_deadline(record) - self._wall()) / 1000
                return max(0.0, remaining), None if remaining > 0 else "SESSION_EXPIRED"

            try:
                data, policy = self._refresh.acquire(guard, accounting)
                self._market_observed = self._wall()
                self._snapshot = analyze_multi_timeframe(data, quality_policy=policy.candle_quality)
                if self._candle_aware:
                    self._market_observed = self._wall()
                    self._bind_analysis_window(record, data, now)
                    if not data.ready and accounting["failure"] is None:
                        accounting["failure"] = data.reason
            finally:
                record["analysis_attempts"] += accounting["attempts"]
                self._journal.save_trading_session(record)
                snapshot = self._snapshot
                valid = snapshot is not None and snapshot.dataset_valid
                self._snapshot_id = None
                if valid:
                    candles = tuple(frame.candles for frame in snapshot.timeframes)
                    self._snapshot_id = sha256(repr(candles).encode()).hexdigest()
                if self._telemetry is not None:
                    regime = classify_market_regime(snapshot, policy=self._policy.market_policy,
                                                    diagnostics=True) if valid else None
                    frames = {} if regime is None else {
                        item.interval: {"classification": item.classification, "conditions": item.conditions}
                        for item in regime.evidence
                    }
                    if regime is not None:
                        for interval in ("4h", "1h"):
                            frames.setdefault(interval, {
                                "classification": "UNKNOWN",
                                "conditions": dict.fromkeys(
                                    ("structure", "ema", "adx", "directional_indicator", "rsi"), "NOT_EVALUATED",
                                ),
                            })
                    self._emit("analysis_result", snapshot_id=self._snapshot_id, valid=valid,
                               cutoff_ms=snapshot.common_cutoff_ms if valid else None,
                               regime=regime.regime if regime else None, regime_reason=regime.reason if regime else None,
                               regime_frames=frames, analysis_fresh=self._analysis_fresh(self._wall()),
                               analysis_expires_ms=record.get("analysis_expires_ms"),
                               closed_open_ms={interval: item.latest_selected_open_time_ms
                                               for interval, item in data.alignment.items()} if valid else {},
                               attempts=accounting["attempts"], response_count=accounting["confirmed_http"],
                               failure=accounting["failure"])
        if now >= record["next_price"]:
            record["next_price"] = now + self._position_interval
            record["price_observations"] += 1
            self._observation = None
            self._journal.save_trading_session(record)
            try:
                self._observation = self._price_source()
            finally:
                self._emit("price_observation", confirmed=self._observation is not None,
                           bid=self._observation.bid if self._observation is not None else None,
                           ask=self._observation.ask if self._observation is not None else None)

    def _bind_analysis_window(self, record, data, started):
        record["analysis_expires_ms"] = None
        mono = self._mono()
        window = CandleAnalysisWindow.from_dataset(self._snapshot, data, self._market_observed, mono)
        if window is None:
            return
        prior = self._clock_anchor
        self._clock_anchor = window
        if prior is not None and not window.consistent_with(prior):
            return
        self._analysis_window = window
        record["analysis_expires_ms"] = window.wall_ms + window.expires_ms - mono
        refresh = window.wall_ms + window.refresh_ms - mono
        # Startup consumes the first 300-second slot. Miss a boundary rather
        # than spend a second unit in that slot or retry a delayed publication.
        earliest = record["start"] + ((started - record["start"]) // _ANALYSIS_MS + 1) * _ANALYSIS_MS
        if refresh < earliest - self._position_interval:
            refresh += _ANALYSIS_MS
        record["next_analysis"] = max(earliest, refresh)

    def _analysis_arguments(self):
        window = self._analysis_window
        return dict(observed_ms=self._market_observed if window is not None or not self._candle_aware else None,
                    analysis_window=window, monotonic_ms=self._mono())

    def _analysis_fresh(self, now):
        return analysis_is_fresh(self._snapshot, self._policy.market_policy, now_ms=now, **self._analysis_arguments())

    def _price(self, now):
        obs = self._observation
        if (
            type(obs) is not PriceObservation or obs.environment is not api.PublicEnvironment.DEMO_PUBLIC
            or obs.symbol != "BTCUSDT" or type(obs.observed_ms) is not int
            or not 0 <= now - obs.observed_ms < _PRICE_MAX_AGE_MS
            or type(obs.bid) is not Decimal or type(obs.ask) is not Decimal
        ):
            raise ValueError("EXECUTION_PRICE_UNAVAILABLE")
        bid, ask = decimal(obs.bid, positive=True), decimal(obs.ask, positive=True)
        if bid > ask:
            raise ValueError("EXECUTION_PRICE_UNAVAILABLE")
        return obs

    def _market(self, now, side, evidence):
        obs = self._price(now)
        if evidence is None:
            raise ValueError("PREFLIGHT_EVIDENCE_UNAVAILABLE")
        bid, ask = obs.bid, obs.ask
        return replace(evidence, observed_ms=min(obs.observed_ms, evidence.observed_ms),
                       reference_price=ask if side is TradeSide.BUY else bid, execution_low=bid, execution_high=ask)

    def tick(self, risk: RiskObservation = RiskObservation()):
        if type(risk) is not RiskObservation or any(type(value) is not bool for value in asdict(risk).values()):
            raise ValueError("INVALID_RISK_OBSERVATION")
        with self._journal.trading_session_operation() as record:
            now = self._clock(record)
            report = self._journal.campaign_report()
            self._evaluation_count = 0
            self._evaluation_reasons = set()
            record["exit_requested"] |= risk.exit_requested
            record["risk_triggers"] = ()
            try:
                self._tick(record, report, now, risk)
            except ValueError as error:
                record["reason"] = _safe_reason(error)
                if record["reason"] == "PROJECTED_EXIT_UNSELLABLE":
                    record["state"] = RunState.PAUSED
                elif record["reason"] not in ("EXECUTION_PRICE_UNAVAILABLE", "PREFLIGHT_EVIDENCE_UNAVAILABLE",
                                            "STALE_OR_UNVERIFIED_MARKET",
                                            "AUTOMATED_ROLLING_LIMIT"):
                    record["state"] = RunState.BLOCKED
            self._journal.save_trading_session(record)
            if self._telemetry is not None:
                reason = record["reason"]
                if (self._evaluation_count and reason not in self._evaluation_reasons
                        and not reason.startswith("ORDER_")):
                    self._emit("execution_block", reason=reason)
                self._emit("ledger_sample", state=record["state"], reason=reason,
                           exposure=report["quote_spent"] + report["pending_buy_quote"],
                           btc=report["residual_btc"], position_mark=record.get("position_mark"))
        return self.report()

    def _tick(self, record, report, now, risk):
        if report["unresolved_orders"]:
            record["reason"] = "RECONCILIATION_REQUIRED"
            if self._attached and record["state"] in (RunState.RUNNING, RunState.PAUSED) and now < self._work_deadline(record):
                pending = next(order for order in report["orders"] if not order.reconciled)
                if pending.status != "UNKNOWN":
                    self._execution.reconcile(pending.client_id)
                    if self._journal.campaign_report()["state"] is CampaignState.CLOSED:
                        record.update(state=RunState.COMPLETED, reason="CAMPAIGN_CLOSED")
            return
        if report["state"] is CampaignState.CLOSED:
            record.update(state=RunState.COMPLETED, reason="CAMPAIGN_CLOSED")
            return
        if record["state"] in (RunState.STOPPED, RunState.COMPLETED):
            return
        if now >= self._observation_deadline(record):
            record.update(state=RunState.SESSION_EXPIRED if report["residual_btc"] else RunState.COMPLETED,
                          reason="SESSION_EXIT_REQUIRED" if report["residual_btc"] else "SESSION_NO_OPEN_POSITION")
            return
        if not self._attached:
            record["reason"] = "EXPLICIT_RESUME_REQUIRED"
            return
        self._acquire_due(record, now)
        now = self._clock(record)
        if now >= self._observation_deadline(record):
            record.update(state=RunState.SESSION_EXPIRED, reason="SESSION_EXIT_REQUIRED")
            return
        if self._functional_uat:
            self._decide_uat(record, report, now, risk)
        else:
            self._decide(record, report, now, risk)

    def _decide_uat(self, record, report, now, risk):
        price = self._price(now)
        orders = report["orders"]
        if not orders:
            record["reason"] = "FUNCTIONAL_UAT_ENTRY_UNAVAILABLE"
            if (record["state"] == RunState.RUNNING and now < record["deadline"]
                    and risk.entries_allowed and not risk.emergency and not record["exit_requested"]):
                self._native_order(record, report, OrderPurpose.INITIAL_BUY, "functional_uat_buy", D(10))
            return
        if len(orders) != 1 or orders[0].status != "FILLED" or not orders[0].reconciled:
            return
        record["reason"] = "FUNCTIONAL_UAT_POSITION_OBSERVED"
        if not risk.exits_allowed or now >= self._authorization.start_ms + 780_000:
            return
        mark = self._position_mark(report, price.bid)
        protective = (risk.emergency or record["exit_requested"]
                      or (mark is not None and mark - report["quote_spent"] <= -self._policy.campaign_loss_quote))
        purpose = OrderPurpose.RISK_EXIT if protective else OrderPurpose.FINAL_TP_SELL
        self._native_order(record, report, purpose, "functional_uat_sell", report["available_campaign_btc"])

    def _decide(self, record, report, now, risk):
        self._last_buy = None
        plan = _decode_plan(record["plan"])
        evidence = self._evidence_source()
        if (
            type(evidence) is not MarketEvidence or type(evidence.observed_ms) is not int
            or not 0 <= now - evidence.observed_ms < _PRICE_MAX_AGE_MS
            or evidence.sell_base_fee_rate_cap != self._fees.btc_rate
        ):
            evidence = None
        if self._native:
            evidence = self._planning_evidence
        self._last_exit = exit_result = evaluate_exit(
            self._snapshot, report, symbol=evidence.symbol if evidence else None, fees=self._fees,
            now_ms=now, **self._analysis_arguments(),
            session=SessionState(record["start"], self._observation_deadline(record), risk.emergency,
                                 record["exit_requested"]),
            policy=self._policy, plan=plan,
        )
        self._evaluation("exit", exit_result.action, exit_result.reason, now, exit_result.risk_triggers)
        record["risk_triggers"] = exit_result.risk_triggers
        if exit_result.plan is not None:
            record["plan"] = _encode_plan(exit_result.plan)
        if self._snapshot is not None and self._snapshot.dataset_valid:
            record["analysis_cutoff"] = self._snapshot.common_cutoff_ms
            candle_history = tuple(frame.candles for frame in self._snapshot.timeframes)
            record["analysis_digest"] = sha256(repr(candle_history).encode()).hexdigest()
        if report["residual_btc"]:
            observation = self._price(now)
            mark = self._position_mark(report, observation.bid)
            record["position_mark"] = None if mark is None else (
                str(mark), str(report["residual_btc"]), observation.observed_ms,
            )
            risk_intent = self._risk_intent(record, report, exit_result, mark)
            if self._telemetry is not None:
                self._evaluation("position_risk", "RISK_EXIT" if risk_intent else "WAIT",
                                 record["risk_triggers"][0] if risk_intent else "NO_POSITION_RISK_TRIGGER",
                                 now, record["risk_triggers"])
            if risk_intent:
                if not risk.exits_allowed:
                    record["reason"] = "EXIT_RISK_PERMISSION_REQUIRED"
                    return
                purpose, identity, amount = risk_intent
                if self._native:
                    self._native_order(record, report, purpose, identity, amount)
                    return
                market = self._market(now, purpose.side, evidence)
                self._submit(record, report, market, purpose, identity, amount)
                return
            if exit_result.purpose is not None:
                if exit_result.purpose is OrderPurpose.RISK_EXIT or not risk.exits_allowed:
                    record["reason"] = "EXIT_TRIGGER_OR_PERMISSION_UNVERIFIED"
                elif observation.bid < exit_result.level.target:
                    record["reason"] = "EXECUTION_BID_BELOW_TARGET"
                else:
                    if self._native:
                        self._native_order(record, report, exit_result.purpose, exit_result.intent_id,
                                           exit_result.quantity, target=exit_result.level.target)
                        return
                    market = self._market(now, exit_result.purpose.side, evidence)
                    self._submit(record, report, market, exit_result.purpose, exit_result.intent_id, exit_result.quantity)
                return
        if exit_result.blocks_new_buys:
            record["reason"] = exit_result.reason
            return
        buy = self._last_buy = evaluate_buy(
            self._snapshot, report, now_ms=now, **self._analysis_arguments(),
            risk_blocked=not risk.entries_allowed or risk.emergency or record["exit_requested"] or now >= record["deadline"]
            or record["state"] != RunState.RUNNING,
            policy=self._policy.market_policy,
        )
        self._evaluation("buy", buy.decision, buy.reason, now)
        record["reason"] = buy.reason
        if buy.purpose is None:
            return
        if self._native:
            self._native_order(record, report, buy.purpose, buy.candidate_id, buy.allocation_ceiling, buy=buy)
            return
        market = self._market(now, TradeSide.BUY, evidence)
        if not buy.entry_zone.minimum_price <= market.reference_price <= (
            buy.entry_zone.maximum_price + buy.m15_atr * buy.policy.entry_zone_atr
        ):
            record["reason"] = "EXECUTION_ASK_OUTSIDE_ZONE"
            return
        if buy.purpose is OrderPurpose.DCA_BUY:
            if buy.last_buy_price - market.reference_price < buy.minimum_spacing:
                record["reason"] = "EXECUTION_DCA_SPACING_NOT_MET"
                return
        with localcontext() as ctx:
            ctx.prec, ctx.rounding = 100, ROUND_DOWN
            amount = (buy.allocation_ceiling / (1 + market.buy_quote_fee_rate_cap)).quantize(
                D(1).scaleb(-market.symbol.quote_asset_precision))
        self._submit(record, report, market, buy.purpose, buy.candidate_id, amount)

    def _evaluation(self, evaluation, decision, reason, now, additional=()):
        if self._telemetry is None:
            return
        snapshot_id = getattr(self, "_snapshot_id", None)
        cutoff = self._snapshot.common_cutoff_ms if snapshot_id is not None else None
        age = now - cutoff if cutoff is not None else None
        self._evaluation_count += 1
        self._evaluation_reasons.add(reason)
        self._emit("evaluation", evaluation=evaluation, decision=decision, reason=reason,
                   reason_codes=tuple(dict.fromkeys((reason, *additional))),
                   snapshot_id=snapshot_id, analysis_age_ms=age,
                   analysis_fresh=self._analysis_fresh(now),
                   analysis_expires_ms=(self._analysis_window.wall_ms + self._analysis_window.expires_ms
                                        - self._analysis_window.anchor_ms if self._analysis_window else None))

    def _position_mark(self, report, bid):
        if report["remaining_cost_basis"] is None:
            return None
        with localcontext() as ctx:
            ctx.prec, ctx.rounding = 100, ROUND_DOWN
            return report["residual_btc"] / (1 + self._fees.btc_rate) * bid * (1 - self._fees.quote_rate)

    def _risk_intent(self, record, report, decision, mark):
        with localcontext() as ctx:
            ctx.prec, ctx.rounding = 100, ROUND_DOWN
            total = None if mark is None else report["quote_received"] + mark - report["quote_spent"]
        reasons = tuple(trigger for trigger in decision.risk_triggers if trigger != "CAPITAL_LOSS_LIMIT")
        if total is not None and total <= -self._policy.campaign_loss_quote:
            reasons += ("CAPITAL_LOSS_LIMIT",)
        if not reasons and record["exit_requested"]:
            reasons = ("SESSION_EXIT_REQUESTED",)
        record["risk_triggers"] = reasons
        if not reasons:
            return None
        identity = "risk_" + sha256(repr((record["campaign_id"], "RISK_EXIT")).encode()).hexdigest()[:28]
        if any(item.purpose is OrderPurpose.RISK_EXIT for item in report["commitments"]):
            raise ValueError("RISK_EXIT_REVIEW_REQUIRED")
        return OrderPurpose.RISK_EXIT, identity, report["available_campaign_btc"]

    def _native_order(self, record, report, purpose, intent, amount, *, buy=None, target=None):
        now = self._clock(record)
        self._require_write(record, now)
        if purpose.side is TradeSide.BUY:
            if now >= record["deadline"]:
                raise ValueError("SESSION_EXECUTION_LOCKED")
            amount = min(amount, report["available_buy_quote"])
        self._emit("intent", purpose=purpose, intent_id=intent, amount=amount, required=True,
                   intent_origin="FUNCTIONAL_UAT" if self._functional_uat else "STRATEGY")
        try:
            frames = validated_frames(self._snapshot) if buy is not None else None
            targets = _resistances(frames) if frames is not None else ()
            market, final_amount, validate = self._intent_preflight(purpose, amount, report, targets)
        except ValueError as error:
            self._emit("preflight", intent_id=intent, outcome="BLOCKED", reason=_safe_reason(error))
            raise
        self._emit("preflight", intent_id=intent, outcome="VALIDATED", quantity=final_amount, required=True)
        if market.sell_base_fee_rate_cap > min(self._fees.btc_rate, self._fees.quote_rate):
            raise ValueError("PREFLIGHT_EVIDENCE_UNAVAILABLE")
        self._planning_evidence = market
        if buy is not None:
            if not buy.entry_zone.minimum_price <= market.reference_price <= (
                buy.entry_zone.maximum_price + buy.m15_atr * buy.policy.entry_zone_atr
            ):
                record["reason"] = "EXECUTION_ASK_OUTSIDE_ZONE"
                return
            if purpose is OrderPurpose.DCA_BUY and buy.last_buy_price - market.reference_price < buy.minimum_spacing:
                record["reason"] = "EXECUTION_DCA_SPACING_NOT_MET"
                return
        if target is not None and (market.execution_low < target or final_amount != amount):
            record["reason"] = "PLAN_QUANTITY_UNAVAILABLE"
            return
        def validate_decision():
            current = self._wall()
            if (buy is not None or target is not None) and not self._analysis_fresh(current):
                raise ValueError("STALE_OR_UNVERIFIED_MARKET")
            validate()

        validate_decision()
        self._submit(record, report, market, purpose, intent, final_amount, validate=validate_decision)

    def _submit(self, record, report, market, purpose, intent, amount, *, validate=None):
        now = self._clock(record)
        self._require_write(record, now)
        if record["state"] not in (RunState.RUNNING, RunState.PAUSED):
            raise ValueError("SESSION_EXECUTION_LOCKED")
        if self._journal.campaign_report() != report or report["unresolved_orders"]:
            raise ValueError("CAMPAIGN_PROJECTION_CHANGED")
        budget = report["available_buy_quote"]
        quantity = validate_market_order(purpose.side, amount, market, now_ms=now,
                                         budget=budget, owned_btc=report["available_campaign_btc"])
        if purpose in (OrderPurpose.PARTIAL_TP_SELL, OrderPurpose.FINAL_TP_SELL) and quantity != amount:
            raise ValueError("PLAN_QUANTITY_UNAVAILABLE")
        record.update(reason="INTENT_SELECTED", last_intent=intent, last_purpose=purpose.value)
        self._journal.save_trading_session(record)

        def guard():
            current = self._clock(record)
            self._require_write(record, current)
            if validate is None:
                self._price(current)
            else:
                if purpose.side is TradeSide.BUY and current >= record["deadline"]:
                    raise ValueError("SESSION_EXECUTION_LOCKED")
                validate()
            if current - market.observed_ms >= _PRICE_MAX_AGE_MS:
                raise ValueError("PREFLIGHT_EVIDENCE_UNAVAILABLE")
            if self._telemetry is not None:
                reserved = self._journal.campaign_report()
                self._emit("ledger_sample", required=True, reason="DURABLE_RESERVATION",
                           exposure=reserved["quote_spent"] + reserved["pending_buy_quote"],
                           btc=reserved["residual_btc"], position_mark=None, intent_id=intent)

        order = self._execution.submit(purpose.side, quantity, market, purpose=purpose, intent_id=intent,
                                       handover_guard=guard)
        self._emit("order_outcome", intent_id=intent, client_id=order.client_id,
                   exchange_id=order.order_id, status=order.status)
        record["reason"] = "ORDER_" + order.status
        if order.status == "REJECTED":
            record["state"] = RunState.BLOCKED

    def report(self):
        record, report, attempts, busy = self._journal.trading_session_snapshot()
        # Use the ledger for mutable accounting and completed levels, including after restart.
        plan = _decode_plan(record["plan"])
        completed = () if plan is None else tuple(
            level.number for level in plan.levels if any(
                item.intent_id == level.intent_id and item.order.reconciled and item.order.executed == level.quantity
                for item in report["commitments"]
            )
        )
        mark = record.get("position_mark")
        cost = report["remaining_cost_basis"]
        unrealized = None
        if (mark is not None and cost is not None and not report["unresolved_orders"] and D(mark[1]) == report["residual_btc"]
                and 0 <= self._wall() - mark[2] < _PRICE_MAX_AGE_MS):
            unrealized = D(mark[0]) - cost
        return dict(
            source="DEMO" if self._native else "SYNTHETIC",
            session_id=record["session_id"], start_ms=record["start"],
            deadline_ms=record["deadline"], execution_deadline_ms=record["execution_deadline"],
            state=RunState.RECONCILIATION_REQUIRED if report["unresolved_orders"] else RunState(record["state"]),
            campaign_state=report["state"], campaign_id=report["campaign_id"], reason=record["reason"], busy=busy,
            analysis_cutoff=record.get("analysis_cutoff"), analysis_digest=record.get("analysis_digest"),
            analysis_fresh=self._analysis_fresh(self._wall()), analysis_expires_ms=record.get("analysis_expires_ms"),
            analysis_attempts=record["analysis_attempts"], price_observations=record["price_observations"],
            latest_market_snapshot=self._snapshot, latest_buy=self._last_buy, latest_exit=self._last_exit,
            regime=(self._last_exit.regime if self._last_exit and self._last_exit.regime else
                    self._last_buy.regime if self._last_buy else None),
            plan=plan, tp_completed=completed, last_intent=record.get("last_intent"),
            buy_entries=report["buy_entry_count"], order_attempts=attempts.get("submit", 0),
            confirmed_fills=tuple(fill for order in report["orders"] for fill in order.fills),
            invested_quote=report["quote_spent"], reserved_quote=report["pending_buy_quote"],
            remaining_exposure=report["available_buy_quote"], owned_btc=report["residual_btc"],
            reserved_btc=report["reserved_sell_btc"], locked_proceeds=report["locked_proceeds"],
            realized_pnl=report["realized_pnl"], fees=report["fees"],
            estimated_unrealized_pnl=unrealized,
            residual_btc=report["residual_btc"], unresolved_orders=report["unresolved_orders"],
            protection_degraded=record["reason"] in ("EXECUTION_PRICE_UNAVAILABLE", "PREFLIGHT_EVIDENCE_UNAVAILABLE"),
            session_exit_required=bool(report["residual_btc"]) and (
                record["exit_requested"] or self._wall() >= record["deadline"]),
            risk_triggers=tuple(record.get("risk_triggers", ())), execution_ready=False,
        )


def _safe_reason(error):
    reason = str(error)
    if reason in {
        "CAMPAIGN_PROJECTION_CHANGED", "EXECUTION_PRICE_UNAVAILABLE", "PREFLIGHT_EVIDENCE_UNAVAILABLE",
        "SESSION_EXECUTION_LOCKED",
        "SESSION_CLOCK_UNCERTAIN", "RISK_EXIT_REVIEW_REQUIRED", "PLAN_QUANTITY_UNAVAILABLE",
        "REQUEST_BUDGET_EXHAUSTED", "RECOVERY_BUDGET_EXHAUSTED", "MIN_NOTIONAL", "MAX_NOTIONAL",
        "INSUFFICIENT_CAMPAIGN_INVENTORY", "INSUFFICIENT_BALANCE", "SYMBOL_OR_ACCOUNT_BLOCKED",
        "CAMPAIGN_BUDGET", "BUY_ENTRY_LIMIT", "SELL_ORDER_LIMIT", "TP_ORDER_LIMIT", "DUPLICATE_INTENT",
        "EXECUTION_LOCKED", "STALE_PREFLIGHT", "STALE_OR_UNVERIFIED_MARKET",
        "OPEN_ORDER_CAPACITY_UNVERIFIED", "BUY_AFTER_EXIT",
        "PROJECTED_EXIT_UNSELLABLE",
        "FUNCTIONAL_UAT_INTENT_BLOCKED",
        "AUTOMATED_ROLLING_LIMIT", "AUTOMATED_REQUEST_BUDGET", "AUTOMATED_DEADLINE",
        "TELEMETRY_UNAVAILABLE",
    }:
        return reason
    return "SESSION_INPUT_BLOCKED"
