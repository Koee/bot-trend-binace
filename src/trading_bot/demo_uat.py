"""Build a read-only display snapshot from accepted Demo analysis components."""

import argparse
import json
from dataclasses import dataclass
from enum import StrEnum
from math import isfinite
from pathlib import Path
from threading import Lock, Timer
from time import monotonic, time_ns
from urllib.parse import parse_qs, urlsplit

from .analysis.multi_timeframe_analysis import AnalysisStatus, analyze_multi_timeframe
from .market import market_data_service
from .market.multi_timeframe import REQUIRED_INTERVALS, MultiTimeframeCoordinator, MultiTimeframePolicy
from .providers import binance_public as api
from .providers.binance_klines import INTERVAL_MS
from .providers.binance_demo_credentials import load_demo_credentials_from_file
from .providers.binance_demo_private import (
    AccountReadAuthorization, BinanceDemoPrivateClient, CommissionReadAuthorization, CredentialStatus,
)


def _series(result, component, *, overlay=False):
    point = result.points[-1] if result.points else None
    view = {
        "value": str(point.value) if point and point.value is not None else None,
        "close_ms": point.close_time_ms if point else None,
        "reason": result.reason.value,
        "minimum": getattr(result, "minimum_required_count", None),
        "warmup": result.warmup_status.value,
        "availability": component.availability.value,
    }
    if overlay:
        view["series"] = [str(point.value) if point.value is not None else None for point in result.points]
    return view


def _frame(frame):
    components = {item.component: item for item in frame.components}
    indicators = {
        f"EMA {item.period}": _series(item, components[f"EMA_{item.period}"], overlay=True)
        for item in frame.ema
    }
    for name, component, result in (
        ("ATR 14", "ATR", frame.atr), ("RSI 14", "RSI", frame.rsi),
        ("+DI", "PLUS_DI", frame.dmi.plus_di), ("-DI", "MINUS_DI", frame.dmi.minus_di),
        ("DX 14", "DX", frame.dmi.dx), ("ADX 14", "ADX", frame.adx), ("RVOL 20", "RVOL", frame.rvol),
    ):
        indicators[name] = _series(result, components[component])
    structure = frame.structure
    zones = frame.zones
    return {
        "reason": "VALIDATED_CLOSED",
        "last_close_ms": frame.latest_closed_candle.close_time_ms,
        "volume_unit": frame.rvol.volume_unit,
        "candles": [
            [c.open_time_ms, c.close_time_ms, str(c.open), str(c.high), str(c.low), str(c.close), str(c.base_volume)]
            for c in frame.candles
        ],
        "indicators": indicators,
        "structure_reason": structure.reason.value,
        "structure_availability": components["MARKET_STRUCTURE"].availability.value,
        "zones_reason": zones.reason.value,
        "zones_availability": components["PRICE_ZONES"].availability.value,
        "zones": [
            [zone.kind.value, str(zone.minimum_price), str(zone.maximum_price), str(zone.center_price),
             zone.member_count, zone.latest_confirmation_availability_ms]
            for zone in (*zones.supports, *zones.resistances)
        ],
        "confirmed": [
            [e.kind.value, e.label.value, str(e.price), e.pivot_open_time_ms,
             e.confirmation_close_time_ms, e.available_at_ms]
            for e in structure.events_available_at(frame.source.analysis_cutoff_ms)
        ],
        "candidates": [
            [e.kind.value, str(e.price), e.pivot_open_time_ms, e.observed_right_bars]
            for e in structure.unconfirmed_candidates
        ],
    }


def _private_status(result):
    if result is None:
        return {"reason": "NOT_RUN", "ready": False, "attempts": 0}
    return {
        "reason": result.reason.value, "ready": result.ready,
        "http_status": result.http_status, "attempts": result.total_attempts,
    }


def build_snapshot(
    market, *, quality_policy, account=None, commission=None, account_observed_ms=None,
    show_balances=False, show_fees=False, market_observed_ms=None, source_mode="SYNTHETIC",
    commission_observed_ms=None,
):
    """Project validated outputs to display fields and discard private payloads."""
    frames = {}
    cutoff = None
    market_reason = "NOT_RUN"
    analysis_status = "UNAVAILABLE"
    diagnostics = []
    if market is not None:
        market_reason = market.reason.value
        if market.environment is not api.PublicEnvironment.DEMO_PUBLIC or market.symbol != "BTCUSDT":
            market_reason = "SOURCE_MISMATCH"
        elif market.ready:
            analysis = analyze_multi_timeframe(market, quality_policy=quality_policy)
            analysis_status = analysis.status.value
            diagnostics = [
                {"interval": item.interval, "component": item.component, "reason": item.reason.value}
                for item in analysis.diagnostics
            ]
            if analysis.status in (AnalysisStatus.PARTIAL_RESEARCH, AnalysisStatus.RESEARCH_AVAILABLE):
                frames = {frame.source.interval: _frame(frame) for frame in analysis.timeframes}
                cutoff = analysis.common_cutoff_ms
            else:
                market_reason = analysis_status
    account_view = _private_status(account)
    if account_view["ready"]:
        account_view.update(account_type=account.account.account_type, observed_ms=account_observed_ms)
        if show_balances is True:
            account_view["balances"] = {
                asset: {"free": str(balance.free), "locked": str(balance.locked)}
                for asset in ("BTC", "USDT")
                if (balance := account.account.balance(asset)) is not None
            }
    commission_view = _private_status(commission)
    if commission is not None:
        commission_view["verification"] = commission.verification_status
        commission_view["provenance"] = commission.provenance
        if commission.ready:
            commission_view["observed_ms"] = commission_observed_ms
        if commission.ready and show_fees is True:
            schedule = commission.schedule
            commission_view["rates"] = {
                group: {side: str(getattr(rates, side)) for side in ("maker", "taker", "buyer", "seller")}
                for group, rates in (("Standard", schedule.standard), ("Special", schedule.special), ("Tax", schedule.tax))
            }
            discount = schedule.discount
            commission_view["discount"] = {
                "asset": discount.asset, "eligible": discount.eligible,
                "standard_multiplier": str(discount.standard_multiplier),
            }
    data_state = source_mode if frames else ("BLOCKED" if market is not None else "UNAVAILABLE")
    return {
        "environment": "Binance Spot Demo", "symbol": "BTCUSDT",
        "source_environment": api.PublicEnvironment.DEMO_PUBLIC.value,
        "data_state": data_state, "analysis_status": analysis_status, "diagnostics": diagnostics,
        "observed_ms": market_observed_ms if frames else None,
        "fresh_until_ms": (
            market_observed_ms + quality_policy.max_snapshot_age_ms
            if frames and market_observed_ms is not None and source_mode == "LIVE_DEMO" else None
        ),
        "market_reason": market_reason, "cutoff_ms": cutoff,
        "account": account_view, "commission": commission_view, "frames": frames,
        "historical": "LOCKED", "execution": "LOCKED", "risk": "PENDING",
        "strategy_ready": False, "execution_ready": False,
    }


def collect_demo_snapshot(coordinator, private_client, policy, *, show_private=False):
    """One market, account and commission invocation, stopping on the first failure."""
    market = coordinator.fetch_market_dataset("BTCUSDT")
    snapshot = build_snapshot(
        market, quality_policy=policy.candle_quality, market_observed_ms=time_ns() // 1_000_000,
        source_mode="LIVE_DEMO",
    )
    account = commission = None
    if snapshot["frames"]:
        account = private_client.get_account(authorization=AccountReadAuthorization())
        observed_ms = time_ns() // 1_000_000 if account.ready else None
        if account.ready:
            commission = private_client.get_commission(symbol="BTCUSDT", authorization=CommissionReadAuthorization())
        commission_observed_ms = time_ns() // 1_000_000 if commission is not None and commission.ready else None
        account_view = build_snapshot(
            None, quality_policy=None, account=account, commission=commission, account_observed_ms=observed_ms,
            commission_observed_ms=commission_observed_ms, show_balances=show_private, show_fees=show_private,
        )
        snapshot.update(account=account_view["account"], commission=account_view["commission"])
        for name in ("account", "commission"):
            card = snapshot[name]
            if card.get("observed_ms") is not None:
                card["fresh_until_ms"] = card["observed_ms"] + policy.candle_quality.max_snapshot_age_ms

    snapshot["mode"] = "Live Demo · Read-only snapshot"
    private_results = tuple(r for r in (account, commission) if r is not None)
    evidence = {
        "market_reason": snapshot["market_reason"],
        "market_attempts": market.api_operation_attempts,
        "market_confirmed_http": sum(result.attempts for result in market.per_timeframe.values() if result.ready),
        "observed_ms": snapshot["observed_ms"],
        "per_frame": {
            interval: {
                "reason": result.reason, "attempts": result.attempts,
                "closed": len(snapshot["frames"].get(interval, {}).get("candles", ())),
            }
            for interval, result in market.per_timeframe.items()
        },
        "credential_loads": sum(r.credential_status is not CredentialStatus.NOT_ATTEMPTED for r in private_results),
    }
    for operation in ("account", "commission"):
        card = snapshot[operation]
        evidence[operation] = {key: card[key] for key in ("reason", "ready", "attempts", "http_status") if key in card}
        if "observed_ms" in card:
            evidence[operation]["observed_ms"] = card["observed_ms"]
    if account is not None:
        evidence["account"]["confirmed_http"] = int(account.timing is not None) + int(account.http_status is not None)
    if commission is not None:
        evidence["commission"]["confirmed_http"] = commission.confirmed_http_responses
    return snapshot, evidence


def _synthetic_market():
    """Exercise the real coordinator and parser against a deterministic in-memory feed."""
    base_ms = 1_796_300_220_000
    tick = 100

    def monotonic():
        return tick

    def wall():
        return base_ms + tick - 100

    def transport(*, url, **_):
        nonlocal tick
        tick += 10
        target = urlsplit(url)
        if target.path == "/api/v3/time":
            payload = {"serverTime": wall()}
        elif target.path == "/api/v3/klines":
            query = parse_qs(target.query)
            step = INTERVAL_MS[query["interval"][0]]
            count = int(query["limit"][0])
            forming = wall() // step * step
            payload = []
            for index in range(count):
                opened = forming - (count - 1 - index) * step
                price = 42_000 + (12 - abs(index % 24 - 12)) * 42
                if index == count - 2:
                    price += 120
                closed = price + (45 if index % 3 else -45)
                payload.append([
                    opened, str(price), str(max(price, closed) + 35), str(min(price, closed) - 35),
                    str(closed), str(2 + index % 5), opened + step - 1, "84000", 4, "1", "42000", "0",
                ])
        else:
            raise ValueError("UNSUPPORTED_SYNTHETIC_ROUTE")
        return api.HTTPResponse(200, {}, json.dumps(payload).encode())

    environment = api.PublicEnvironment.DEMO_PUBLIC
    policy = MultiTimeframePolicy()
    service = market_data_service.MarketDataService(
        api.BinancePublicClient(environment, transport=transport), policy.candle_quality,
        monotonic_ms=monotonic, wall_ms=wall,
    )
    coordinator = MultiTimeframeCoordinator(service, policy, environment=environment, monotonic_ms=monotonic)
    market = coordinator.fetch_market_dataset()
    return market, policy, wall()


def synthetic_snapshot():
    market, policy, observation = _synthetic_market()
    return build_snapshot(market, quality_policy=policy.candle_quality, market_observed_ms=observation)


class MonitorState(StrEnum):
    STOPPED = "STOPPED"
    RUNNING = "RUNNING"
    REFRESHING = "REFRESHING"
    STOPPING = "STOPPING"
    BLOCKED = "BLOCKED"


@dataclass(frozen=True, slots=True)
class MonitorAuthorization:
    expires_monotonic: float
    max_cycles: int
    max_attempts: int
    origin: str = "https://demo-api.binance.com"
    symbol: str = "BTCUSDT"
    intervals: tuple[str, ...] = REQUIRED_INTERVALS
    operation: str = "PUBLIC_MARKET_REFRESH"
    synthetic_only: bool = True
    activated_monotonic: float | None = None


class DemoPublicRefresh:
    """One coordinator run over an exact, audited sequence of anonymous GET requests."""

    def __init__(self, transport=None, *, clock=None, wall_ms=None):
        self._transport = api._https_transport if transport is None else transport
        self._clock = market_data_service._monotonic_ms if clock is None else clock
        self._wall_ms = market_data_service._wall_ms if wall_ms is None else wall_ms

    def acquire(self, guard, ledger):
        origin = "https://demo-api.binance.com"
        policy = MultiTimeframePolicy()
        clock = self._clock
        endpoints = tuple(
            endpoint for interval in REQUIRED_INTERVALS for endpoint in (
                "/api/v3/time", f"/api/v3/klines?symbol=BTCUSDT&interval={interval}&limit=200",
            )
        )

        def bounded_transport(*, method, url, headers, timeout):
            index = ledger["attempts"]
            if (
                index >= len(endpoints) or method != "GET" or url != origin + endpoints[index]
                or headers != {"Accept": "application/json", "Accept-Encoding": "identity"}
            ):
                ledger["failure"] = "REQUEST_SCOPE_VIOLATION"
                raise RuntimeError("REQUEST_SCOPE_VIOLATION")
            remaining, reason = guard()
            if reason:
                ledger["failure"] = reason
                raise RuntimeError(reason)
            ledger["attempts"] += 1
            response = self._transport(method=method, url=url, headers=headers, timeout=min(timeout, remaining))
            ledger["confirmed_http"] += 1
            return response

        env = api.PublicEnvironment.DEMO_PUBLIC
        public = api.BinancePublicClient(env, transport=bounded_transport)
        service = market_data_service.MarketDataService(
            public, policy.candle_quality, monotonic_ms=clock, wall_ms=self._wall_ms,
        )
        coordinator = MultiTimeframeCoordinator(service, policy, environment=env, monotonic_ms=clock)
        return coordinator.fetch_market_dataset("BTCUSDT"), policy


def _schedule_timer(delay, callback):
    timer = Timer(delay, callback)
    timer.daemon = True
    timer.start()
    return timer


class MarketMonitor:
    """Bounded market controller with explicit synthetic and live acquisition modes."""

    def __init__(self, snapshot, authorization=None, *, interval_seconds=300,
                 clock=monotonic, wall_ms=None, schedule=_schedule_timer, live_adapter=None):
        if type(interval_seconds) is not int or interval_seconds < 1:
            raise ValueError("INVALID_REFRESH_INTERVAL")
        self._published = json.dumps(snapshot, allow_nan=False)
        self._authorization = authorization
        self._live = live_adapter
        self._activation_ms = None if live_adapter is None else (wall_ms() if wall_ms else time_ns() // 1_000_000)
        self._interval = interval_seconds
        self._clock = clock
        self._wall_ms = wall_ms if wall_ms is not None else lambda: time_ns() // 1_000_000
        self._schedule = schedule
        self._lock = Lock()
        self._state = MonitorState.STOPPED
        self._running = self._closed = False
        self._timer = self._ticket = self._next_ms = None
        self._cycles = self._attempts = 0
        self._last_attempt_ms = self._error = None
        self._last_monotonic = None
        self._earliest_scheduled_ms = None
        self._history = []

    def _eligibility(self):
        auth = self._authorization
        if (
            type(auth) is not MonitorAuthorization
            or auth.origin != "https://demo-api.binance.com" or auth.symbol != "BTCUSDT"
            or auth.intervals != REQUIRED_INTERVALS or auth.operation != "PUBLIC_MARKET_REFRESH"
            or auth.synthetic_only is not (self._live is None)
            or any(type(n) is not int or n < 1 for n in (auth.max_cycles, auth.max_attempts))
            or type(auth.expires_monotonic) not in (float, int) or not isfinite(auth.expires_monotonic)
        ):
            return "AUTHORIZATION_REQUIRED"
        if self._live is not None and (
            type(self._live) is not DemoPublicRefresh
            or auth.max_cycles > 3 or auth.max_attempts > 24
            or type(auth.activated_monotonic) not in (float, int) or not isfinite(auth.activated_monotonic)
            or not 0 < auth.expires_monotonic - auth.activated_monotonic <= 1200
        ):
            return "AUTHORIZATION_REQUIRED"
        now = self._clock()
        if (
            not isfinite(now) or (self._last_monotonic is not None and now < self._last_monotonic)
            or (self._live is not None and now < auth.activated_monotonic)
        ):
            return "CLOCK_UNCERTAIN"
        self._last_monotonic = now
        if now >= auth.expires_monotonic:
            return "AUTHORIZATION_EXPIRED"
        if self._cycles >= auth.max_cycles:
            return "CYCLE_LIMIT_REACHED"
        if self._attempts + 8 > auth.max_attempts:
            return "API_BUDGET_EXHAUSTED"
        return None

    def _cancel(self):
        if self._timer is not None:
            self._timer.cancel()
        self._timer = self._ticket = self._next_ms = None

    def _block(self, reason):
        self._cancel()
        self._running = False
        self._state, self._error = MonitorState.BLOCKED, reason

    def _arm(self):
        try:
            now_ms = self._wall_ms()
            interval_ms = self._interval * 1000
            grace = MultiTimeframePolicy().candle_quality.close_grace_ms
            target = ((now_ms - grace) // interval_ms + 1) * interval_ms + grace
            if self._earliest_scheduled_ms is not None:
                earliest_slot = ((self._earliest_scheduled_ms - grace + interval_ms - 1) // interval_ms) * interval_ms + grace
                target = max(target, earliest_slot)
            remaining = self._authorization.expires_monotonic - self._clock()
            delay = min((target - now_ms) / 1000, remaining)
            ticket = self._ticket = object()
            self._next_ms = target if delay == (target - now_ms) / 1000 else None
            self._timer = self._schedule(max(0, delay), lambda: self._refresh(ticket))
        except Exception:
            self._block("SCHEDULER_FAILURE")

    def command(self, name):
        if name == "refresh":
            return self._refresh()
        with self._lock:
            if self._closed:
                return False
            if name == "stop":
                self._cancel()
                self._running = False
                self._state = MonitorState.STOPPING if self._state in (
                    MonitorState.REFRESHING, MonitorState.STOPPING,
                ) else MonitorState.STOPPED
                return True
            if name != "start" or self._running or self._state in (MonitorState.REFRESHING, MonitorState.STOPPING):
                return False
            if self._error:
                return False
            if self._live is not None and not self._cycles:
                return False
            if reason := self._eligibility():
                self._block(reason)
                return False
            self._state, self._running, self._error = MonitorState.RUNNING, True, None
            self._arm()
            return self._running

    def _allow_dispatch(self):
        with self._lock:
            if self._closed or self._state is not MonitorState.REFRESHING:
                return 0, "STOPPED_IN_FLIGHT"
            reason = self._eligibility()
            return self._authorization.expires_monotonic - self._last_monotonic, reason

    def _refresh(self, ticket=None):
        with self._lock:
            if self._closed or self._error or self._state in (MonitorState.REFRESHING, MonitorState.STOPPING):
                return False
            if ticket is not None and (not self._running or ticket is not self._ticket):
                return False
            if self._live is not None and (ticket is None) != (self._cycles == 0):
                return False
            if reason := self._eligibility():
                self._block(reason)
                return False
            scheduled_at = self._next_ms if ticket is not None else None
            attempt_ms = self._wall_ms()
            if type(attempt_ms) is not int or (
                self._last_attempt_ms is not None and attempt_ms < self._last_attempt_ms
            ):
                self._block("CLOCK_UNCERTAIN")
                return False
            self._cancel()
            self._state = MonitorState.REFRESHING
            self._last_attempt_ms = attempt_ms
            self._earliest_scheduled_ms = (scheduled_at if scheduled_at is not None else attempt_ms) + self._interval * 1000

        attempts = 8  # Conservatively charge the full reserved cycle when accounting is unavailable.
        published = None
        failure = None
        market = None
        observation = None
        ledger = {"attempts": 0, "confirmed_http": 0, "failure": None}
        try:
            if self._live is None:
                market, policy, _ = _synthetic_market()
                reported = market.api_operation_attempts
            else:
                market, policy = self._live.acquire(self._allow_dispatch, ledger)
                reported = ledger["attempts"]
            if ledger["failure"]:
                failure = ledger["failure"]
            elif type(reported) is not int or not 0 <= reported <= 8 or (
                self._live is not None and market.api_operation_attempts != reported
            ):
                failure = "INVALID_REQUEST_ACCOUNTING"
            else:
                attempts = reported
                observation = self._wall_ms()
                market_view = build_snapshot(
                    market, quality_policy=policy.candle_quality, market_observed_ms=observation,
                    source_mode="LIVE_DEMO" if self._live is not None else "SYNTHETIC",
                )
                if market_view["frames"]:
                    if market_view["observed_ms"] < attempt_ms:
                        raise ValueError("CLOCK_UNCERTAIN")
                    market_view["fresh_until_ms"] = market_view["observed_ms"] + policy.candle_quality.max_snapshot_age_ms
                    previous = json.loads(self._published)
                    for name in ("account", "commission"):
                        market_view[name] = previous[name]
                    published = json.dumps(market_view, allow_nan=False)
                else:
                    failure = "RATE_LIMIT" if any(
                        item.api_error is not None and item.api_error.reason is api.ErrorReason.RATE_LIMIT
                        for item in market.per_timeframe.values()
                    ) else market_view["market_reason"]
        except Exception:
            failure = "REFRESH_FAILURE"
        if self._live is not None:
            attempts = ledger["attempts"]

        with self._lock:
            self._cycles += 1
            self._attempts += attempts
            if failure and failure != "STOPPED_IN_FLIGHT":
                self._block(failure)
            elif self._state is MonitorState.STOPPING:
                self._state = MonitorState.STOPPED
            else:
                reason = self._eligibility()
                if reason not in ("AUTHORIZATION_EXPIRED", "CLOCK_UNCERTAIN"):
                    self._published = published
                if reason:
                    self._block(reason)
                elif self._running:
                    self._state = MonitorState.RUNNING
                    self._arm()
                else:
                    self._state = MonitorState.STOPPED
            replaced = published is not None and self._published is published
            if self._live is not None:
                self._history.append({
                    "trigger": "manual" if ticket is None else "scheduled", "started_ms": attempt_ms,
                    "attempts": attempts, "confirmed_http": ledger["confirmed_http"],
                    "published": replaced, "observed_ms": observation if replaced else None,
                    "cutoff_ms": market.common_analysis_cutoff_ms if replaced else None,
                    "closed_counts": dict(market.selected_count_by_interval) if replaced else {},
                    "error": failure or (self._error if not replaced else None),
                })
            return replaced

    def view(self):
        with self._lock:
            snapshot = json.loads(self._published)
            snapshot["monitor"] = {
                "state": self._state.value, "cycle_count": self._cycles, "api_attempts": self._attempts,
                "last_attempt_ms": self._last_attempt_ms, "next_attempt_ms": self._next_ms,
                "error": self._error, "can_command": not self._closed,
            }
            if self._live is not None:
                auth = self._authorization
                snapshot["monitor"].update(
                    scope="LIVE_DEMO", activation_ms=self._activation_ms,
                    cycles=[dict(item, closed_counts=dict(item["closed_counts"])) for item in self._history],
                )
                if type(auth) is MonitorAuthorization and all(
                    type(value) in (int, float) and isfinite(value)
                    for value in (auth.activated_monotonic, auth.expires_monotonic)
                ) and type(auth.max_cycles) is int and type(auth.max_attempts) is int:
                    snapshot["monitor"].update(
                        expires_ms=self._activation_ms + round((auth.expires_monotonic - auth.activated_monotonic) * 1000),
                        remaining_cycles=auth.max_cycles - self._cycles,
                        remaining_attempts=auth.max_attempts - self._attempts,
                    )
            return snapshot

    def close(self):
        with self._lock:
            self._closed = True
            self._running = False
            self._cancel()
            self._state = MonitorState.STOPPING if self._state in (
                MonitorState.REFRESHING, MonitorState.STOPPING,
            ) else MonitorState.STOPPED


def main():
    from .dashboard import open_dashboard

    parser = argparse.ArgumentParser(description="Local read-only Binance Spot Demo dashboard")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--empty", action="store_true", help="Preview the missing-data state")
    parser.add_argument("--live-demo-once", action="store_true", help="Run one explicitly approved Demo verification")
    parser.add_argument("--show-private", action="store_true", help="Display approved BTC/USDT balances and fees on loopback")
    parser.add_argument("--synthetic-monitor", action="store_true", help="Enable three offline simulated refresh cycles")
    parser.add_argument("--live-public-monitor", action="store_true", help="Activate one explicitly approved 20-minute Demo public session")
    args = parser.parse_args()
    if not 0 <= args.port <= 65535:
        parser.error("port must be between 0 and 65535")
    if (args.empty and args.live_demo_once) or (args.show_private and not args.live_demo_once):
        parser.error("incompatible options")
    if sum((args.synthetic_monitor, args.live_demo_once, args.live_public_monitor)) > 1:
        parser.error("select only one runtime mode")
    if args.live_demo_once:
        env = api.PublicEnvironment.DEMO_PUBLIC
        public = api.BinancePublicClient(env)
        policy = MultiTimeframePolicy()
        service = market_data_service.MarketDataService(public, policy.candle_quality)
        coordinator = MultiTimeframeCoordinator(service, policy, environment=env)
        credential_path = Path.cwd() / ".env"
        private = BinanceDemoPrivateClient(
            public_time_client=public,
            credential_loader=lambda: load_demo_credentials_from_file(credential_path),
        )
        snapshot, evidence = collect_demo_snapshot(coordinator, private, policy, show_private=args.show_private)
        print(json.dumps(evidence), flush=True)
    else:
        snapshot = build_snapshot(None, quality_policy=None) if args.empty or args.synthetic_monitor or args.live_public_monitor else synthetic_snapshot()
        snapshot["mode"] = "Offline · No snapshot" if args.empty else "Offline · Synthetic market data"
    monitor = MarketMonitor(snapshot, MonitorAuthorization(monotonic() + 1200, 3, 24)) if args.synthetic_monitor else None
    if args.live_public_monitor:
        activated = monotonic()
        authorization = MonitorAuthorization(activated + 1200, 3, 24, synthetic_only=False,
                                             activated_monotonic=activated)
        monitor = MarketMonitor(snapshot, authorization, live_adapter=DemoPublicRefresh())
    try:
        with open_dashboard(snapshot, args.port, monitor=monitor) as server:
            print(f"Dashboard: http://127.0.0.1:{server.server_port}", flush=True)
            server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        if monitor is not None:
            monitor.close()


if __name__ == "__main__":
    main()
