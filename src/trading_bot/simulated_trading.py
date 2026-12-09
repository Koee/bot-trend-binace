"""Run the existing trading application against a deterministic in-memory exchange."""

import argparse
import json
from dataclasses import asdict
from decimal import Decimal as D
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import parse_qs, urlsplit

from .dashboard import open_dashboard
from .demo_uat import _frame, build_snapshot
from .market.demo_orders import MarketEvidence
from .providers import binance_public as api
from .providers.binance_account import parse_account
from .providers.binance_demo_execution import (
    CampaignExecutionApproval, ExecutionJournal, OFFLINE_RESEARCH_CAMPAIGN_POLICY, OfflineRecoveryApproval,
    SyntheticSessionApproval, SyntheticVenue,
)
from .providers.binance_klines import INTERVAL_MS
from .providers.binance_symbols import parse_exchange_info
from .strategy.exit_policy import ExitPolicy, SellFeeEstimate
from .strategy.trading_session import PriceObservation, RiskObservation, TradingSession

START = 1796300220000
WINDOW = 3_600_000


class SimulatedMarket:
    def __init__(self, venue):
        self.venue = venue
        self.elapsed = 0
        self.direction = 1
        self.requests = {}
        self.preflights = 0
        lot = dict(minQty="0.000001", maxQty="2", stepSize="0.000001")
        self.symbol = parse_exchange_info(dict(
            symbols=[dict(symbol="BTCUSDT", status="TRADING", baseAsset="BTC", quoteAsset="USDT",
                          baseAssetPrecision=6, quoteAssetPrecision=6, isSpotTradingAllowed=True,
                          orderTypes=["MARKET"], permissions=[], permissionSets=[["SPOT"]], filters=[
                              dict(filterType="PRICE_FILTER", minPrice="0", maxPrice="0", tickSize="0.01"),
                              dict(filterType="LOT_SIZE", **lot), dict(filterType="MARKET_LOT_SIZE", **lot),
                              dict(filterType="MIN_NOTIONAL", minNotional="7.1", applyToMarket=True, avgPriceMins=0),
                          ])], exchangeFilters=[], rateLimits=[], assetFilters=[],
        ), api.PublicEnvironment.DEMO_PUBLIC)
        self.account = parse_account(dict(
            accountType="SPOT", canTrade=True, canDeposit=False, canWithdraw=False, updateTime=START,
            permissions=["SPOT"],
            balances=[dict(asset="USDT", free="100", locked="0"), dict(asset="BTC", free="1", locked="0")],
        ))

    def wall(self):
        return START + self.elapsed

    def clock(self):
        return self.elapsed

    def price(self):
        value = self.venue.price
        return PriceObservation(api.PublicEnvironment.DEMO_PUBLIC, "BTCUSDT", self.wall(), value, value)

    def preflight(self):
        self.preflights += 1
        price = self.venue.price
        return MarketEvidence(self.symbol, self.account, self.wall(), price, price, price,
                              D(".001"), D(0), quote_order_qty_allowed=True)

    def transport(self, *, method, url, headers, timeout):
        route = urlsplit(url)
        self.requests[route.path] = self.requests.get(route.path, 0) + 1
        if method != "GET" or route.netloc != "demo-api.binance.com":
            raise ValueError("SYNTHETIC_MARKET_SCOPE")
        if route.path == "/api/v3/time":
            return api.HTTPResponse(200, {}, json.dumps({"serverTime": self.wall()}).encode())
        query = parse_qs(route.query)
        if route.path != "/api/v3/klines" or query["symbol"] != ["BTCUSDT"] or query["limit"] != ["200"]:
            raise ValueError("SYNTHETIC_MARKET_SCOPE")
        interval = query["interval"][0]
        step = INTERVAL_MS[interval]
        first = self.wall() // step * step - 199 * step
        rows = []
        for index in range(200):
            start = first + index * step
            close = opened = self.venue.price
            if interval in ("4h", "1h"):
                close = opened = 10000 + self.direction * (2 * index + (0, 10, 18, 10, 4, 0)[index % 6])
                high, low = close + 2, close - 2
            elif interval == "15m":
                high, low = close + 2, close - (2 if index % 8 == 2 else 1)
            else:
                close += 0 if index == 198 else -2 if index % 2 == 0 else 1
                opened, high, low = close - 1, close + 1, close - 2
            rows.append([start, str(opened), str(high), str(low), str(close), "2",
                         start + step - 1, "20", 4, "1", "10", "0"])
        return api.HTTPResponse(200, {}, json.dumps(rows).encode())


def run_simulation(path: Path, scenario: str = "ladder", *, short_grant: bool = False):
    venue = SyntheticVenue()
    market = SimulatedMarket(venue)
    journal = ExecutionJournal(path)
    journal.create_campaign("sim-campaign", OFFLINE_RESEARCH_CAMPAIGN_POLICY)
    grant_type = CampaignExecutionApproval if short_grant else SyntheticSessionApproval
    grant = grant_type("sim-campaign", 0, 1_200_000 if short_grant else WINDOW, budget=D(100),
                       allowed_operations=("submit", "order", "fills"), max_operations=160,
                       max_buy_submissions=7, max_sell_submissions=6, max_reconciliation_reads=40)

    def controller(db):
        return TradingSession(
            db, wall_ms=market.wall, monotonic_ms=market.clock, execution_transport=venue,
            server_time=lambda _: market.wall(), market_transport=market.transport, price_source=market.price,
            market_evidence_source=market.preflight, fees=SellFeeEstimate(D(".001"), D(0)),
            approval=grant, exit_policy=ExitPolicy(levels=2),
        )

    session = controller(journal)
    session.start("sim-session")
    reasons, restarted, attempts_at_20 = set(), False, None
    latest_decisions = {"latest_buy": None, "latest_exit": None}
    snapshot = None
    for elapsed in range(0, WINDOW + 1, 5000):
        market.elapsed = elapsed
        cycle = elapsed // 300_000
        market.direction = -1 if scenario == "no-trade" else 1
        if scenario == "ladder":
            # Six entries at successive refreshes, then a seventh eligible pullback.
            venue.price = D(10000 - min(cycle, 6) * 25) if cycle < 7 else D(11500)
        elif scenario == "stop":
            venue.price = D(10000 if elapsed < 45_000 else 7500)
        elif scenario == "expiry":
            venue.price = D(10000 if cycle < 4 else 10100)
        elif scenario == "unknown" and elapsed == 0:
            venue.lose_next_response = True
        report = session.tick(RiskObservation(True, True))
        reasons.add(report["reason"])
        buy, sale = report["latest_buy"], report["latest_exit"]
        if buy is not None:
            latest_decisions["latest_buy"] = f"{buy.decision} · {buy.reason}"
        if sale is not None:
            latest_decisions["latest_exit"] = f"{sale.action} · {sale.reason}"
        if report["risk_triggers"]:
            latest_decisions["latest_exit"] = " · ".join(report["risk_triggers"])
        snapshot = report["latest_market_snapshot"] or snapshot
        if elapsed == 1_200_000:
            attempts_at_20 = report["order_attempts"]
        if scenario == "unknown" and not restarted and report["unresolved_orders"]:
            pending = journal.orders()[0]
            session = controller(ExecutionJournal(path))
            grant_read = OfflineRecoveryApproval("sim-recovery", "sim-campaign", (pending.client_id,),
                                                 elapsed, elapsed + 10_000)
            report = session.recover(grant_read, pending.client_id)
            session.resume()
            restarted = True
        if scenario == "ladder" and not restarted and report["tp_completed"] == (1,):
            session = controller(ExecutionJournal(path))
            session.resume()
            restarted = True
    result = {key: value for key, value in report.items()
              if key not in ("latest_market_snapshot", "latest_buy", "latest_exit")}
    ledger = journal.campaign_report()
    result.update(latest_decisions)
    result.update(mode="SIMULATED", scenario=scenario, elapsed_ms=market.elapsed,
                  available_btc=ledger["available_campaign_btc"],
                  dca_status="LOCKED_AFTER_SELL_FILL" if any(
                      item.order.side.value == "SELL" and item.order.fills for item in ledger["commitments"]
                  ) else "ENTRY_WINDOW_CLOSED",
                  mock_market_requests=market.requests, local_preflight_observations=market.preflights,
                  mock_signed_requests={f"{verb} {path}": count for (verb, path), count in venue.attempts.items()},
                  orders=[asdict(item.order) | {"purpose": item.purpose} for item in ledger["commitments"]],
                  reason_history=sorted(reasons), restarted=restarted, attempts_at_20_minutes=attempts_at_20,
                  grant_at_20_minutes="EXPIRED" if short_grant else "ACTIVE")
    data = build_snapshot(None, quality_policy=None)
    if snapshot is not None and snapshot.dataset_valid:
        data.update(frames={frame.source.interval: _frame(frame) for frame in snapshot.timeframes},
                    cutoff_ms=snapshot.common_cutoff_ms, analysis_status=snapshot.status,
                    data_state="SIMULATED", market_reason="DATA_READY")
    result = json.loads(json.dumps(result, default=_json_default))
    data["trading_session"] = result
    return result, data


def _json_default(value):
    if isinstance(value, D):
        return str(value)
    return asdict(value)


def main():
    parser = argparse.ArgumentParser(description="Run an accelerated offline trading simulation")
    parser.add_argument("--scenario", choices=("ladder", "stop", "no-trade", "expiry", "unknown"), default="ladder")
    parser.add_argument("--short-grant", action="store_true", help="Use the existing 20-minute grant")
    parser.add_argument("--dashboard", action="store_true", help="Serve the finished report on the existing Dashboard")
    parser.add_argument("--port", type=int, default=8765)
    args = parser.parse_args()
    if not 0 <= args.port <= 65535:
        parser.error("port out of range")
    with TemporaryDirectory(prefix="adaptive-sim-") as folder:
        result, data = run_simulation(Path(folder) / "simulation.sqlite", args.scenario, short_grant=args.short_grant)
        print(json.dumps(result), flush=True)
    if args.dashboard:
        with open_dashboard(data, args.port) as server:
            print(f"Dashboard: http://127.0.0.1:{server.server_port}", flush=True)
            try:
                server.serve_forever()
            except KeyboardInterrupt:
                pass


if __name__ == "__main__":
    main()
