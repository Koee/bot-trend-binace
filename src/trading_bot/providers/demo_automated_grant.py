"""Durable admission and request accounting for the automated Demo runner."""

from contextlib import contextmanager
from dataclasses import asdict, dataclass
from decimal import Decimal, localcontext
import json
from pathlib import Path
import re
import sqlite3

from .binance_auth import DEMO_PRIVATE_ORIGIN


@dataclass(frozen=True, slots=True)
class FunctionalUATGrant:
    approval_id: str
    fund_id: str
    session_id: str
    campaign_a: str
    campaign_b: str
    start_ms: int
    predecessor_campaign_ids: tuple[str, ...] = ()

    def validate(self):
        if type(self.predecessor_campaign_ids) not in (tuple, list):
            raise ValueError("FUNCTIONAL_UAT_GRANT_INVALID")
        ids = (self.approval_id, self.fund_id, self.session_id, self.campaign_a, self.campaign_b,
               *self.predecessor_campaign_ids)
        if (any(type(value) is not str or re.fullmatch(r"[a-f0-9]{32}", value) is None for value in ids)
                or len(set(ids)) != len(ids) or type(self.start_ms) is not int or self.start_ms <= 0):
            raise ValueError("FUNCTIONAL_UAT_GRANT_INVALID")

    def slot(self, index):
        self.validate()
        if type(index) is not int or index not in (0, 1):
            raise ValueError("FUNCTIONAL_UAT_GRANT_INVALID")
        start = self.start_ms + index * 900_000
        return AutomatedGrant(
            self.approval_id, self.session_id, (self.campaign_a, self.campaign_b)[index],
            start, start + 300_000, start + 900_000,
            "conservative-research-v1", "conservative-exit-research-v1", "demo-risk-research-v1",
            residual_coexistence=True, predecessor_campaign_ids=self.predecessor_campaign_ids, uat=self,
        )


@dataclass(frozen=True, slots=True)
class AutomatedGrant:
    approval_id: str
    session_id: str
    campaign_id: str
    start_ms: int
    entry_ms: int
    final_ms: int
    strategy_version: str
    exit_version: str
    risk_version: str
    residual_coexistence: bool = False
    origin: str = DEMO_PRIVATE_ORIGIN
    symbol: str = "BTCUSDT"
    predecessor_campaign_ids: tuple[str, ...] = ()
    uat: FunctionalUATGrant | None = None

    def validate(self, now):
        if (
            any(type(value) is not str or re.fullmatch(r"[a-f0-9]{32}", value) is None
                for value in (self.approval_id, self.session_id, self.campaign_id))
            or len({self.approval_id, self.session_id, self.campaign_id}) != 3
            or any(type(value) is not int for value in (now, self.start_ms, self.entry_ms, self.final_ms))
            or not 0 < self.start_ms <= now < self.entry_ms <= self.start_ms + 3_600_000
            or not self.entry_ms <= self.final_ms <= self.entry_ms + 900_000
            or (self.strategy_version, self.exit_version, self.risk_version) != (
                "conservative-research-v1", "conservative-exit-research-v1", "demo-risk-research-v1",
            )
            or type(self.residual_coexistence) is not bool
            or (self.origin, self.symbol) != (DEMO_PRIVATE_ORIGIN, "BTCUSDT")
            or type(self.predecessor_campaign_ids) not in (tuple, list)
            or any(type(value) is not str or re.fullmatch(r"[A-Za-z0-9_-]{1,36}", value) is None
                   for value in self.predecessor_campaign_ids)
            or len(set(self.predecessor_campaign_ids)) != len(self.predecessor_campaign_ids)
            or self.campaign_id in self.predecessor_campaign_ids
        ):
            raise ValueError("AUTOMATED_GRANT_INVALID")
        if self.uat is not None and (
            type(self.uat) is not FunctionalUATGrant
            or not any(self == self.uat.slot(index) for index in (0, 1))
        ):
            raise ValueError("FUNCTIONAL_UAT_GRANT_INVALID")


# Each category is independent. Monitoring and BUY cannot borrow exit capacity.
_BUDGETS = {
    "analysis": (96, 144), "price": (720, 1440),
    "buy_preflight": (78, 726), "sell_preflight": (78, 726),
    "buy_order": (6, 6), "sell_order": (6, 6),
    "buy_reconciliation": (24, 72), "sell_reconciliation": (24, 72),
    "buy_order_time": (6, 6), "sell_order_time": (6, 6),
    "final": (4, 28), "coexistence": (2, 22),
}

_PREFLIGHT_ROUTES = {
    "GET /api/v3/time": (24, 1), "GET /api/v3/exchangeInfo": (6, 20),
    "GET /api/v3/executionRules": (6, 2), "GET /api/v3/account": (6, 20),
    "GET /api/v3/account/commission": (6, 20), "GET /api/v3/openOrders": (6, 6),
    "GET /api/v3/myFilters": (6, 40), "GET /api/v3/referencePrice": (6, 2),
    "GET /api/v3/ticker/bookTicker": (6, 2), "GET /api/v3/depth": (6, 5),
}
_RECONCILIATION_ROUTES = {
    "GET /api/v3/time": (12, 1), "GET /api/v3/order": (6, 4), "GET /api/v3/myTrades": (6, 5),
}
_ROLLING_WEIGHT = 340
_FINAL_WEIGHT = _BUDGETS["final"][1]
_ORDER_UNIT_WEIGHT = 134
_BUY_ROLLING_WEIGHT = _ROLLING_WEIGHT - _FINAL_WEIGHT - _ORDER_UNIT_WEIGHT
_ROUTES = {
    "analysis": {"GET /api/v3/time": (48, 1), "GET /api/v3/klines": (48, 2)},
    "price": {"GET /api/v3/ticker/bookTicker": (720, 2)},
    **{f"{side}_preflight": _PREFLIGHT_ROUTES for side in ("buy", "sell")},
    **{f"{side}_reconciliation": _RECONCILIATION_ROUTES for side in ("buy", "sell")},
    **{f"{side}_order": {"POST /api/v3/order": (6, 1)} for side in ("buy", "sell")},
    **{f"{side}_order_time": {"GET /api/v3/time": (6, 1)} for side in ("buy", "sell")},
    "final": {"GET /api/v3/time": (2, 1), "GET /api/v3/account": (1, 20), "GET /api/v3/openOrders": (1, 6)},
    "coexistence": {"GET /api/v3/exchangeInfo": (1, 20), "GET /api/v3/ticker/bookTicker": (1, 2)},
}

_UAT_BUDGETS = {
    **_BUDGETS, "analysis": (0, 0), "price": (180, 360),
    **{f"{side}_{kind}": limit for side in ("buy", "sell") for kind, limit in (
        ("preflight", (13, 121)), ("order", (1, 1)), ("order_time", (1, 1)), ("reconciliation", (4, 11)),
    )},
}


def functional_uat_budget():
    routes = {}
    for category, budget in _UAT_BUDGETS.items():
        for route, (count, weight) in _ROUTES[category].items():
            if category.endswith("preflight") or category.endswith("reconciliation"):
                count //= 6
            count = min(count, budget[0]) * 2
            prior, _ = routes.get(route, (0, weight))
            routes[route] = (prior + count, weight)
    return {
        "per_slot": _UAT_BUDGETS, "endpoints": routes,
        "attempts": sum(count for count, _ in routes.values()),
        "weight": sum(count * weight for count, weight in routes.values()), "rolling_weight": _ROLLING_WEIGHT,
    }


class AutomatedAdmission:
    """One governed account scope per canonical workspace coordination database.

    All automated entry points must share this database. This does not coordinate
    independent workspaces, hosts, or exchange clients outside this application.
    """

    def __init__(self, root: Path):
        self.path = root.resolve() / "data" / "demo-automated-admission.sqlite"
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._transaction() as db:
            db.execute("""CREATE TABLE IF NOT EXISTS admission (
                approval TEXT PRIMARY KEY, campaign TEXT UNIQUE, session TEXT UNIQUE,
                active INTEGER NOT NULL, credential_load INTEGER NOT NULL DEFAULT 0,
                last_clock INTEGER NOT NULL, scope TEXT NOT NULL, residual_exposure TEXT
            )""")
            db.execute("CREATE UNIQUE INDEX IF NOT EXISTS one_live_account ON admission((1)) WHERE active IN (1,2)")
            db.execute("""CREATE TABLE IF NOT EXISTS requests (
                approval TEXT NOT NULL, category TEXT NOT NULL, route TEXT NOT NULL,
                time_ms INTEGER NOT NULL, weight INTEGER NOT NULL
            )""")
            db.execute("""CREATE TABLE IF NOT EXISTS quote_allocations (
                approval TEXT PRIMARY KEY REFERENCES admission(approval),
                capital TEXT NOT NULL, settled_spend TEXT NOT NULL,
                protected_proceeds TEXT NOT NULL, observed_ms INTEGER NOT NULL
            )""")
            db.execute("""CREATE TABLE IF NOT EXISTS functional_uat_funds (
                fund TEXT PRIMARY KEY, approval TEXT UNIQUE NOT NULL REFERENCES admission(approval),
                campaign_a TEXT UNIQUE NOT NULL, campaign_b TEXT UNIQUE NOT NULL,
                capital TEXT NOT NULL, slot_a TEXT NOT NULL, slot_b TEXT NOT NULL,
                reserve TEXT NOT NULL, unallocated TEXT NOT NULL, slot INTEGER NOT NULL,
                settled_a TEXT NOT NULL DEFAULT '0', funded INTEGER NOT NULL DEFAULT 0
            )""")

    @contextmanager
    def _transaction(self):
        db = sqlite3.connect(self.path, isolation_level=None)
        try:
            db.execute("BEGIN IMMEDIATE")
            yield db
            db.commit()
        finally:
            db.close()

    def activate(self, grant, now, *, predecessors=(), verify_residual=False):
        grant.validate(now)
        if grant.uat is not None and grant != grant.uat.slot(0):
            raise ValueError("FUNCTIONAL_UAT_TRANSITION_REQUIRED")
        if verify_residual and not grant.residual_coexistence:
            raise ValueError("AUTOMATED_PREDECESSOR_BLOCKED")
        if any(not closed and (not grant.residual_coexistence or residual is None)
               for closed, residual in predecessors):
            raise ValueError("AUTOMATED_PREDECESSOR_BLOCKED")
        try:
            with self._transaction() as db:
                ids = ((grant.campaign_id,) if grant.uat is None else (grant.uat.campaign_a, grant.uat.campaign_b))
                for campaign in ids:
                    if (db.execute("SELECT 1 FROM admission WHERE campaign=?", (campaign,)).fetchone()
                            or db.execute("SELECT 1 FROM functional_uat_funds WHERE campaign_a=? OR campaign_b=?",
                                          (campaign, campaign)).fetchone()):
                        raise ValueError("AUTOMATED_ADMISSION_BLOCKED")
                db.execute("INSERT INTO admission VALUES (?,?,?,?,0,?,?,NULL)",
                           (grant.approval_id, grant.campaign_id, grant.session_id,
                            2 if verify_residual else 1, now, self._scope(grant)))
                if grant.uat is not None:
                    db.execute("""INSERT INTO functional_uat_funds
                        (fund,approval,campaign_a,campaign_b,capital,slot_a,slot_b,reserve,unallocated,slot)
                        VALUES (?,?,?,?,'100','10','10','20','60',0)""",
                               (grant.uat.fund_id, grant.approval_id, grant.uat.campaign_a, grant.uat.campaign_b))
        except sqlite3.IntegrityError:
            raise ValueError("AUTOMATED_ADMISSION_BLOCKED") from None

    def advance_uat(self, grant, now, report, final_verification):
        grant.validate(now)
        if (grant.uat is None or grant != grant.uat.slot(1) or final_verification != "VERIFIED"
                or report["campaign_id"] != grant.uat.campaign_a or report["inconsistent"]
                or report["unresolved_orders"] or report["unvalued_fees"]
                or report["pending_buy_quote"] or report["reserved_sell_btc"]
                or tuple((order.side.value, order.status, order.reconciled, bool(order.fills))
                         for order in report["orders"]) != (("BUY", "FILLED", True, True), ("SELL", "FILLED", True, True))
                or not 0 < report["quote_spent"] <= Decimal(10)):
            raise ValueError("FUNCTIONAL_UAT_TRANSITION_BLOCKED")
        with self._transaction() as db:
            changed = db.execute("""UPDATE functional_uat_funds SET slot=1,settled_a=?
                WHERE approval=? AND slot=0 AND funded=1""",
                                 (str(report["quote_spent"]), grant.approval_id)).rowcount
            advanced = db.execute("""UPDATE admission SET campaign=?,active=2,last_clock=?,residual_exposure=NULL
                WHERE approval=? AND campaign=? AND active=1 AND credential_load=1 AND scope=? AND last_clock<=?""",
                                  (grant.campaign_id, now, grant.approval_id, grant.uat.campaign_a,
                                   self._scope(grant), now)).rowcount
            if changed != 1 or advanced != 1:
                raise ValueError("FUNCTIONAL_UAT_TRANSITION_BLOCKED")

    def fund_status(self, grant):
        with self._transaction() as db:
            row = db.execute("""SELECT fund,capital,slot_a,slot_b,reserve,unallocated,slot,settled_a,funded
                FROM functional_uat_funds WHERE approval=?""", (grant.approval_id,)).fetchone()
        return None if row is None else dict(zip(
            ("fund_id", "capital", "slot_a", "slot_b", "reserve", "unallocated", "slot", "settled_a", "funded"), row,
        ))

    def claim_credential_load(self, grant):
        with self._transaction() as db:
            changed = db.execute("""UPDATE admission SET credential_load=1
                WHERE approval=? AND active IN (1,2) AND credential_load=0 AND scope=?""",
                                 (grant.approval_id, self._scope(grant))).rowcount
            if changed != 1:
                raise ValueError("AUTOMATED_CREDENTIAL_BUDGET")

    def verify_quote_funding(self, grant, free_quote, budget, report, predecessors, *, observed_ms, now):
        """Verify free funds and persist the allocation under the active admission lock."""
        from ..market.demo_orders import decimal

        def verified_amounts(ledger):
            if (ledger["inconsistent"] or ledger["unresolved_orders"] or ledger["unvalued_fees"]
                    or decimal(ledger["pending_buy_quote"]) or decimal(ledger["reserved_sell_btc"])):
                raise ValueError("AUTOMATED_FUNDING_EVIDENCE")
            locked = decimal(ledger["locked_proceeds"])
            if locked != (Decimal(0) if ledger["closed"] else decimal(ledger["quote_received"])):
                raise ValueError("AUTOMATED_FUNDING_EVIDENCE")
            return locked

        if (type(observed_ms) is not int or type(now) is not int
                or not 0 <= now - observed_ms < 5000 or not grant.start_ms <= observed_ms <= now < grant.entry_ms):
            raise ValueError("AUTOMATED_FUNDING_EVIDENCE")
        try:
            with localcontext() as ctx:
                ctx.prec = 100
                capital = decimal(report["capital_limit"], positive=True)
                exposure = decimal(report["exposure_limit"], positive=True)
                reserve = decimal(report["capital_reserve"], positive=True)
                spent = decimal(report["quote_spent"])
                budget = decimal(budget, positive=True)
                identities = {old["campaign_id"] for old in predecessors}
                if (report["campaign_id"] != grant.campaign_id or grant.campaign_id in identities
                        or len(identities) != len(predecessors)
                        or (capital, exposure, reserve) != (Decimal(100), Decimal(80), Decimal(20))):
                    raise ValueError("AUTOMATED_FUNDING_EVIDENCE")
                protected = verified_amounts(report) + sum((verified_amounts(old) for old in predecessors), Decimal(0))
                if budget > min(exposure - spent, decimal(report["available_buy_quote"])):
                    raise ValueError("CAMPAIGN_BUDGET")
                if grant.uat is None and decimal(free_quote) - protected < max(capital - spent, reserve + budget):
                    raise ValueError("INSUFFICIENT_BALANCE")
        except (KeyError, TypeError):
            raise ValueError("AUTOMATED_FUNDING_EVIDENCE") from None
        with self._transaction() as db:
            active = db.execute("""SELECT 1 FROM admission WHERE approval=? AND campaign=? AND scope=? AND active=1
                AND credential_load=1 AND last_clock<=?""",
                                (grant.approval_id, grant.campaign_id, self._scope(grant), now)).fetchone()
            if grant.uat is not None:
                grant.validate(now)
                fund = db.execute("SELECT slot,settled_a,funded FROM functional_uat_funds WHERE approval=?",
                                  (grant.approval_id,)).fetchone()
                index = int(grant.campaign_id == grant.uat.campaign_b)
                if (active is None or fund is None or fund[0] != index or bool(fund[2]) != bool(index)
                        or budget != 10 or spent or identities != set(grant.predecessor_campaign_ids) | (
                            {grant.uat.campaign_a} if index else set()
                        )):
                    raise ValueError("AUTOMATED_FUNDING_EVIDENCE")
                with localcontext() as ctx:
                    ctx.prec = 100
                    settled = Decimal(fund[1])
                    if index:
                        old = next(item for item in predecessors if item["campaign_id"] == grant.uat.campaign_a)
                        if old["quote_spent"] != settled:
                            raise ValueError("AUTOMATED_FUNDING_EVIDENCE")
                        protected += old["quote_received"] - old["locked_proceeds"]
                    if decimal(free_quote) - protected < capital - settled:
                        raise ValueError("INSUFFICIENT_BALANCE")
                if not index:
                    db.execute("UPDATE functional_uat_funds SET funded=1 WHERE approval=?", (grant.approval_id,))
                db.execute("""INSERT INTO quote_allocations VALUES (?,?,?,?,?)
                    ON CONFLICT(approval) DO UPDATE SET settled_spend=excluded.settled_spend,
                    protected_proceeds=excluded.protected_proceeds, observed_ms=excluded.observed_ms""",
                           (grant.approval_id, str(capital), str(settled), str(protected), observed_ms))
                return
            prior = db.execute("SELECT capital,settled_spend,observed_ms FROM quote_allocations WHERE approval=?",
                               (grant.approval_id,)).fetchone()
            if active is None or (prior is None and spent) or (prior is not None and (
                Decimal(prior[0]) != capital or Decimal(prior[1]) > spent or prior[2] > observed_ms
            )):
                raise ValueError("AUTOMATED_FUNDING_EVIDENCE")
            db.execute("""INSERT INTO quote_allocations VALUES (?,?,?,?,?)
                ON CONFLICT(approval) DO UPDATE SET settled_spend=excluded.settled_spend,
                protected_proceeds=excluded.protected_proceeds, observed_ms=excluded.observed_ms""",
                       (grant.approval_id, str(capital), str(spent), str(protected), observed_ms))

    def reserve(self, grant, category, route, now):
        if category not in _ROUTES or route not in _ROUTES[category]:
            raise ValueError("AUTOMATED_ROUTE_SCOPE")
        if (category == "coexistence" and not grant.residual_coexistence
                or not grant.start_ms <= now < grant.final_ms) or (
            category.startswith("buy_") and not category.endswith("reconciliation") and now >= grant.entry_ms
        ):
            raise ValueError("AUTOMATED_DEADLINE")
        endpoint_cap, weight = _ROUTES[category][route]
        count_cap, weight_cap = self._budgets(grant)[category]
        if grant.uat is not None:
            grant.validate(grant.start_ms)
            if category.startswith("sell_") and not category.endswith("reconciliation") and now >= grant.start_ms + 780_000:
                raise ValueError("AUTOMATED_DEADLINE")
            if category.endswith("preflight") or category.endswith("reconciliation"):
                endpoint_cap //= 6
            endpoint_cap = min(endpoint_cap, count_cap)
        elif grant.final_ms > grant.entry_ms and category in ("analysis", "price"):
            extra_count, extra_weight = (24, 36) if category == "analysis" else (180, 360)
            count_cap += extra_count
            weight_cap += extra_weight
            endpoint_cap += 12 if category == "analysis" else 180
        with self._transaction() as db:
            row = db.execute("""SELECT last_clock FROM admission
                WHERE approval=? AND campaign=? AND session=? AND active=? AND credential_load=1 AND scope=?""",
                             (grant.approval_id, grant.campaign_id, grant.session_id,
                              2 if category == "coexistence" else 1, self._scope(grant))).fetchone()
            if row is None or now < row[0]:
                raise ValueError("AUTOMATED_ADMISSION_BLOCKED")
            if grant.uat is not None and category == "buy_order":
                funding = db.execute("SELECT observed_ms FROM quote_allocations WHERE approval=?",
                                     (grant.approval_id,)).fetchone()
                if funding is None or not grant.start_ms <= funding[0] <= now < funding[0] + 5000:
                    raise ValueError("AUTOMATED_FUNDING_EVIDENCE")
            stored = self._category(grant, category)
            count, used, endpoint_count = db.execute("""SELECT COUNT(*), COALESCE(SUM(weight),0),
                COALESCE(SUM(route=?),0) FROM requests WHERE approval=? AND category=?""",
                (route, grant.approval_id, stored)).fetchone()
            if count >= count_cap or used + weight > weight_cap or endpoint_count >= endpoint_cap:
                raise ValueError("AUTOMATED_REQUEST_BUDGET")
            rolling, recent_orders = db.execute("""SELECT COALESCE(SUM(weight),0),
                COALESCE(SUM(route='POST /api/v3/order' AND time_ms>?),0)
                FROM requests WHERE time_ms>?""", (now - 10_000, now - 60_000)).fetchone()
            if category in ("analysis", "price") or category.startswith("buy_"):
                maximum = _BUY_ROLLING_WEIGHT
            else:
                maximum = _ROLLING_WEIGHT if category == "final" else _ROLLING_WEIGHT - _FINAL_WEIGHT
            if rolling + weight > maximum or (route == "POST /api/v3/order" and recent_orders):
                raise ValueError("AUTOMATED_ROLLING_LIMIT")
            db.execute("INSERT INTO requests VALUES (?,?,?,?,?)", (grant.approval_id, stored, route, now, weight))
            db.execute("UPDATE admission SET last_clock=? WHERE approval=?", (now, grant.approval_id))

    def totals(self, grant):
        with self._transaction() as db:
            return self._totals(db, grant)

    def quote_funding(self, grant):
        with self._transaction() as db:
            row = db.execute("""SELECT capital, settled_spend, protected_proceeds, observed_ms
                FROM quote_allocations WHERE approval=?""", (grant.approval_id,)).fetchone()
        return None if row is None else dict(zip(
            ("capital", "settled_spend_at_check", "protected_proceeds_at_check", "observed_ms"), row,
        ))

    def order_ready(self, grant, side, now):
        categories = tuple(f"{side}_{suffix}" for suffix in ("preflight", "order_time", "order", "reconciliation"))
        with self._transaction() as db:
            used = dict((category, count) for category, (count, _) in self._totals(db, grant).items())
            if any(used.get(category, 0) + quantity > self._budgets(grant)[category][0]
                   for category, quantity in zip(categories, (13, 1, 1, 4))):
                raise ValueError("AUTOMATED_REQUEST_BUDGET")
            rolling, recent = db.execute("""SELECT COALESCE(SUM(weight),0),
                COALESCE(SUM(route='POST /api/v3/order' AND time_ms>?),0)
                FROM requests WHERE time_ms>?""", (now - 10_000, now - 60_000)).fetchone()
            maximum = _BUY_ROLLING_WEIGHT if side == "buy" else _ROLLING_WEIGHT - _FINAL_WEIGHT
            if rolling + _ORDER_UNIT_WEIGHT > maximum or recent:
                raise ValueError("AUTOMATED_ROLLING_LIMIT")

    def confirm_residual_admission(self, grant, exposures):
        from ..market.demo_orders import ResidualExposure

        if (not grant.residual_coexistence or (not exposures and grant.uat is None)
                or any(type(exposure) is not ResidualExposure for exposure in exposures)):
            raise ValueError("AUTOMATED_PREDECESSOR_BLOCKED")
        with self._transaction() as db:
            changed = db.execute("""UPDATE admission SET active=1,residual_exposure=?
                WHERE scope=? AND campaign=? AND active=2""",
                                 (json.dumps([asdict(exposure) for exposure in exposures], default=str),
                                  self._scope(grant), grant.campaign_id)).rowcount
            if changed != 1:
                raise ValueError("AUTOMATED_ADMISSION_BLOCKED")

    def release_flat(self, grant):
        if grant.uat is not None and grant != grant.uat.slot(1):
            return
        with self._transaction() as db:
            db.execute("UPDATE admission SET active=0 WHERE scope=? AND active=1", (self._scope(grant),))

    def retire_unstarted(self, grant):
        """Revoke a pending public-only admission without freeing any funded campaign."""
        with self._transaction() as db:
            changed = db.execute("""UPDATE admission SET active=-1
                WHERE scope=? AND active=2 AND residual_exposure IS NULL
                AND NOT EXISTS (SELECT 1 FROM quote_allocations WHERE approval=admission.approval)
                AND NOT EXISTS (SELECT 1 FROM requests WHERE approval=admission.approval AND
                    (category!='coexistence' OR route NOT IN ('GET /api/v3/exchangeInfo',
                                                             'GET /api/v3/ticker/bookTicker')))""",
                                 (self._scope(grant),)).rowcount
            if changed != 1:
                raise ValueError("AUTOMATED_RETIREMENT_BLOCKED")

    def retire_flat_functional_uat(self, grant):
        """Release the account lock for a verified, stopped slot A with zero submissions."""
        if grant.uat is None or grant != grant.uat.slot(0):
            raise ValueError("AUTOMATED_RETIREMENT_BLOCKED")
        with self._transaction() as db:
            changed = db.execute("""UPDATE admission SET active=-1
                WHERE approval=? AND campaign=? AND session=? AND scope=? AND active=1
                AND EXISTS (SELECT 1 FROM functional_uat_funds f WHERE f.approval=admission.approval
                            AND f.slot=0 AND f.funded=0 AND f.settled_a='0')
                AND NOT EXISTS (SELECT 1 FROM quote_allocations WHERE approval=admission.approval)
                AND NOT EXISTS (SELECT 1 FROM requests WHERE approval=admission.approval AND route LIKE 'POST %')""",
                                 (grant.approval_id, grant.campaign_id, grant.session_id, self._scope(grant))).rowcount
            if changed != 1:
                raise ValueError("AUTOMATED_RETIREMENT_BLOCKED")

    @staticmethod
    def _totals(db, grant):
        prefix = "" if grant.uat is None else grant.campaign_id + "/"
        return {category[len(prefix):]: (count, weight) for category, count, weight in db.execute(
            "SELECT category,COUNT(*),SUM(weight) FROM requests WHERE approval=? GROUP BY category",
            (grant.approval_id,),
        ) if category.startswith(prefix)}

    @staticmethod
    def _budgets(grant):
        return _BUDGETS if grant.uat is None else _UAT_BUDGETS

    @staticmethod
    def _category(grant, category):
        return category if grant.uat is None else grant.campaign_id + "/" + category

    @staticmethod
    def _scope(grant):
        if grant.uat is not None:
            return json.dumps({"functional_uat": asdict(grant.uat)}, sort_keys=True)
        scope = asdict(grant)
        del scope["uat"]
        return json.dumps(scope, sort_keys=True)
