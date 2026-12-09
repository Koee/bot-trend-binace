"""Offline-only signed Demo order workflow with a durable intent journal."""

import json
import http.client
import os
import sqlite3
import ssl
from threading import Lock
from contextlib import closing, contextmanager, nullcontext
from dataclasses import asdict, dataclass, field, replace
from pathlib import Path
from uuid import uuid4
from decimal import Decimal, ROUND_DOWN, localcontext
from urllib.parse import parse_qs, parse_qsl
import re

from .binance_auth import DEMO_PRIVATE_ORIGIN, DemoCredentials, HmacSha256Signer, MAX_RECV_WINDOW_MS
from .binance_demo_private import (
    _ClockReading, _MAX_AGE_MS, _MAX_RTT_MS, _PROJECTION_MARGIN_MS, _RESERVE_MS,
    _invalid_constant, _monotonic_ms, _unique_object, _wall_ms,
)
from .demo_automated_grant import AutomatedAdmission, AutomatedGrant
from ..market.demo_orders import (
    CampaignCommitment, CampaignPolicy, CampaignState, Fill, Order, OrderPurpose, TradeSide,
    campaign_ledger, campaign_report, decimal, parse_order, reconcile_fills, validate_market_order,
)


_ENDPOINTS = {
    "test": ("POST", "/api/v3/order/test", 1),
    "submit": ("POST", "/api/v3/order", 2),
    "order": ("GET", "/api/v3/order", 4),
    "fills": ("GET", "/api/v3/myTrades", 4),
    "open": ("GET", "/api/v3/openOrders", 3),
}
_DEFINITE_REJECTION = frozenset({-1013, -1021, -1022, -1100, -1102, -1111, -1121, -2014, -2015})

# Explicit opt-in fixture policy. Existing campaign policies are never rewritten.
OFFLINE_RESEARCH_CAMPAIGN_POLICY = CampaignPolicy(
    "research-six-entry-v1", Decimal("100"), Decimal("80"), Decimal("20"),
    tuple(map(Decimal, ("10", "10", "12", "14", "16", "18"))),
    max_sell_orders=6, max_tp_orders=5,
)


@dataclass(frozen=True, slots=True)
class OfflineExecutionApproval:
    campaign_id: str
    activated_ms: int
    expires_ms: int
    budget: Decimal = Decimal("10")
    origin: str = DEMO_PRIVATE_ORIGIN
    symbol: str = "BTCUSDT"
    max_operations: int = 24
    allowed_operations: tuple[str, ...] = tuple(_ENDPOINTS)


@dataclass(frozen=True, slots=True)
class CampaignExecutionApproval(OfflineExecutionApproval):
    max_buy_submissions: int = 1
    max_sell_submissions: int = 1
    max_reconciliation_reads: int = 4


@dataclass(frozen=True, slots=True)
class SyntheticSessionApproval(CampaignExecutionApproval):
    synthetic_mode: str = "SIMULATED"


@dataclass(frozen=True, slots=True)
class NativeRoundTripApproval(CampaignExecutionApproval):
    """The separately approved single BUY and SELL technical UAT."""


@dataclass(frozen=True, slots=True)
class NativeAutomatedApproval(CampaignExecutionApproval):
    approval_id: str = ""


def is_campaign_approval(approval):
    return type(approval) in (CampaignExecutionApproval, SyntheticSessionApproval, NativeRoundTripApproval,
                              NativeAutomatedApproval)


@dataclass(frozen=True, slots=True)
class OfflineRecoveryApproval:
    grant_id: str
    campaign_id: str
    client_order_ids: tuple[str, ...]
    activated_ms: int
    expires_ms: int
    max_operations: int = 8
    origin: str = DEMO_PRIVATE_ORIGIN
    symbol: str = "BTCUSDT"


@dataclass(frozen=True, slots=True)
class NativeRecoveryApproval(OfflineRecoveryApproval):
    """Separate native grant for existing order IDs only."""


@dataclass(frozen=True, slots=True)
class SignedDemoRequest:
    method: str
    origin: str
    endpoint: str
    query: str = field(repr=False)
    api_key: str = field(repr=False)


_PUBLIC_DEMO = {
    "/api/v3/time": 1, "/api/v3/exchangeInfo": 20, "/api/v3/executionRules": 2,
    "/api/v3/ticker/bookTicker": 2, "/api/v3/depth": 5, "/api/v3/referencePrice": 2,
}
_PRIVATE_DEMO = {
    ("GET", "/api/v3/account"): ("PRIVATE_READ", 20),
    ("GET", "/api/v3/account/commission"): ("PRIVATE_READ", 20),
    ("GET", "/api/v3/myFilters"): ("PRIVATE_READ", 40),
    ("GET", "/api/v3/openOrders"): ("PRIVATE_READ", 6),
    ("POST", "/api/v3/order/test"): ("ORDER_TEST", 1),
    ("POST", "/api/v3/order"): ("SUBMISSION", 1),
    ("GET", "/api/v3/order"): ("RECOVERY", 4),
    ("GET", "/api/v3/myTrades"): ("RECOVERY", 5),
}
ROUND_TRIP_SCOPES = frozenset({"PUBLIC", "PRIVATE_READ", "SUBMISSION", "RECOVERY"})
_UNBOUND_ORDER_ID = "ROUND_TRIP_ORDER_ID"
OBSERVED_HEADER_NAMES = ("X-MBX-USED-WEIGHT", "X-MBX-USED-WEIGHT-1M", "X-MBX-ORDER-COUNT-10S",
                         "X-MBX-ORDER-COUNT-1M", "X-MBX-ORDER-COUNT-1D", "Retry-After")


@dataclass(frozen=True, slots=True)
class DemoHTTPSLeg:
    method: str
    path: str
    params: tuple[tuple[str, str], ...] = ()

    @property
    def scope(self):
        if self.method == "GET" and self.path in _PUBLIC_DEMO:
            return "PUBLIC"
        return _PRIVATE_DEMO.get((self.method, self.path), (None, 0))[0]

    @property
    def weight(self):
        return (_PUBLIC_DEMO[self.path] if self.scope == "PUBLIC"
                else _PRIVATE_DEMO.get((self.method, self.path), (None, 0))[1])


@dataclass(frozen=True, slots=True)
class DemoHTTPSGrant:
    approval_id: str
    expires_ms: int
    scopes: frozenset[str]
    plan: tuple[DemoHTTPSLeg, ...]
    max_requests: int
    max_weight: int
    origin: str = DEMO_PRIVATE_ORIGIN
    symbol: str = "BTCUSDT"
    activated_ms: int = 0


class DemoHTTPSFailure(ValueError):
    """Safe error identifiers only. Request and response details stay private."""


def _round_trip_client_id(campaign, side):
    return "asb" + campaign + ("b" if side is TradeSide.BUY else "s")


def round_trip_plan(campaign):
    from ..demo_preflight import PLAN, SYMBOL, TIME

    def leg(side, key, amount):
        client_id = _round_trip_client_id(campaign, side)
        return (
            TIME, DemoHTTPSLeg("POST", "/api/v3/order", SYMBOL + (
                ("side", side.value), ("type", "MARKET"), (key, amount),
                ("newClientOrderId", client_id), ("newOrderRespType", "FULL"),
            )),
            TIME, DemoHTTPSLeg("GET", "/api/v3/order", SYMBOL + (("origClientOrderId", client_id),)),
            TIME, DemoHTTPSLeg("GET", "/api/v3/myTrades", SYMBOL + (
                ("orderId", _UNBOUND_ORDER_ID), ("limit", "1000"),
            )),
        )

    return (PLAN[:13] + leg(TradeSide.BUY, "quoteOrderQty", "9")
            + PLAN[:13] + leg(TradeSide.SELL, "quantity", "0")
            + (TIME, PLAN[3], TIME, PLAN[7]))


def _native_leg_allowed(leg, *, round_trip=False):
    if type(leg) is not DemoHTTPSLeg or type(leg.params) is not tuple or any(
        type(pair) is not tuple or len(pair) != 2 or any(type(part) is not str for part in pair)
        for pair in leg.params
    ):
        return False
    params = dict(leg.params)
    if len(params) != len(leg.params):
        return False
    if leg.path in ("/api/v3/time", "/api/v3/account"):
        return not params
    if params.get("symbol") != "BTCUSDT":
        return False
    if leg.path == "/api/v3/depth":
        return params == {"symbol": "BTCUSDT", "limit": "100"}
    if leg.scope in ("SUBMISSION", "ORDER_TEST"):
        if params.get("type") != "MARKET" or params.get("side") not in ("BUY", "SELL"):
            return False
        if leg.scope == "ORDER_TEST" and params["side"] != "BUY":
            return False
        field = "quoteOrderQty" if params["side"] == "BUY" else "quantity"
        try:
            amount = decimal(params.get(field), positive=not (round_trip and field == "quantity"))
        except ValueError:
            return False
        return (
            set(params) == {"symbol", "type", "side", field, "newClientOrderId", "newOrderRespType"}
            and _valid_id(params.get("newClientOrderId")) and params.get("newOrderRespType") in ("RESULT", "FULL")
            and (leg.scope != "ORDER_TEST" or amount <= 10)
        )
    if leg.scope == "RECOVERY":
        if leg.path == "/api/v3/order":
            return set(params) == {"symbol", "origClientOrderId"} and _valid_id(params.get("origClientOrderId"))
        return (set(params) == {"symbol", "orderId", "limit"} and params["limit"] == "1000"
                and (re.fullmatch(r"[0-9]{1,19}", params["orderId"]) is not None
                     or (round_trip and params["orderId"] == _UNBOUND_ORDER_ID)))
    return params == {"symbol": "BTCUSDT"}


class DemoHTTPSTransport:
    """One ordered, explicitly scoped HTTPS invocation. No default authorization."""

    def __init__(self, grant=None, *, monotonic_ms=_monotonic_ms):
        self._clock = monotonic_ms
        self._grant = grant
        self._lock = Lock()
        self.attempts = self.weight = 0
        self.confirmed_responses = 0
        self.endpoint_counts = {}
        self.observed_headers = {}
        self._failed = False
        self._bound = {}

    def check(self):
        grant = self._grant
        now = self._clock()
        if (
            type(grant) is not DemoHTTPSGrant or not _valid_id(grant.approval_id)
            or (grant.origin, grant.symbol) != (DEMO_PRIVATE_ORIGIN, "BTCUSDT")
            or type(now) is not int or type(grant.expires_ms) is not int or type(grant.activated_ms) is not int
            or not 0 <= grant.activated_ms <= now < grant.expires_ms <= grant.activated_ms + 1_200_000
            or type(grant.plan) is not tuple or type(grant.scopes) is not frozenset
            or grant.scopes not in (
                frozenset({"PUBLIC"}), frozenset({"PUBLIC", "PRIVATE_READ"}),
                frozenset({"PUBLIC", "PRIVATE_READ", "ORDER_TEST"}),
                frozenset({"PUBLIC", "SUBMISSION"}), frozenset({"PUBLIC", "RECOVERY"}),
                ROUND_TRIP_SCOPES,
            )
            or type(grant.max_requests) is not int or type(grant.max_weight) is not int
            or not 1 <= len(grant.plan) <= grant.max_requests <= 200 or not 1 <= grant.max_weight <= 2000
            or (grant.scopes == ROUND_TRIP_SCOPES and (
                re.fullmatch(r"[a-f0-9]{32}", grant.approval_id) is None
                or (grant.max_requests, grant.max_weight) != (42, 296)
                or grant.plan != round_trip_plan(grant.approval_id)
                or grant.expires_ms - grant.activated_ms > 300_000
            ))
            or any(not _native_leg_allowed(leg, round_trip=grant.scopes == ROUND_TRIP_SCOPES)
                   or leg.scope is None or leg.scope not in grant.scopes
                   for leg in grant.plan)
            or sum(leg.weight for leg in grant.plan) > grant.max_weight
            or any(leg.scope != "PUBLIC" and (index == 0 or grant.plan[index - 1].path != "/api/v3/time")
                   for index, leg in enumerate(grant.plan))
            or self._failed
        ):
            raise DemoHTTPSFailure("DEMO_HTTPS_LOCKED")

    def bind_round_trip(self, path, key, placeholder, value):
        """Bind the next signed leg from a journaled reservation or reconciled order."""
        with self._lock:
            self.check()
            index = self.attempts + 1  # The time request comes immediately before this leg.
            if ((path, key, placeholder) not in (
                    ("/api/v3/order", "quantity", "0"), ("/api/v3/myTrades", "orderId", _UNBOUND_ORDER_ID)
                ) or self._grant.scopes != ROUND_TRIP_SCOPES or index >= len(self._grant.plan)
                    or index in self._bound or self._grant.plan[self.attempts].path != "/api/v3/time"):
                raise DemoHTTPSFailure("DEMO_ROUTE_SCOPE")
            leg = self._grant.plan[index]
            if leg.path != path or (key, placeholder) not in leg.params:
                raise DemoHTTPSFailure("DEMO_ROUTE_SCOPE")
            bound = replace(leg, params=tuple((name, value if name == key else current)
                                              for name, current in leg.params))
            if not _native_leg_allowed(bound):
                raise DemoHTTPSFailure("DEMO_PARAMETER_SCOPE")
            self._bound[index] = bound

    def public(self, path, params=()):
        from urllib.parse import urlencode
        return self(SignedDemoRequest("GET", DEMO_PRIVATE_ORIGIN, path, urlencode(params), ""))

    def __call__(self, request):
        with self._lock:
            self.check()
            if self.attempts >= len(self._grant.plan):
                raise DemoHTTPSFailure("REQUEST_BUDGET_EXHAUSTED")
            leg = self._bound.get(self.attempts, self._grant.plan[self.attempts])
            if not _native_leg_allowed(leg):
                raise DemoHTTPSFailure("DEMO_PARAMETER_SCOPE")
            self._validate_request(request, leg)
            self.attempts += 1
            self.weight += leg.weight
            endpoint = f"{leg.method} {leg.path}"
            entry = self.endpoint_counts.setdefault(endpoint, {"attempts": 0, "responses": 0})
            entry["attempts"] += 1
            try:
                return self._send(request, entry)
            except DemoHTTPSFailure:
                self._failed = True
                raise

    @staticmethod
    def _validate_request(request, leg):
        if type(request) is not SignedDemoRequest or (
            request.origin, request.method, request.endpoint
        ) != (DEMO_PRIVATE_ORIGIN, leg.method, leg.path):
            raise DemoHTTPSFailure("DEMO_ROUTE_SCOPE")
        try:
            if type(request.query) is not str or len(request.query) > 2048 or any(
                char.isspace() or not char.isascii() or char == "#" for char in request.query
            ):
                raise ValueError
            pairs = parse_qsl(request.query, strict_parsing=True, keep_blank_values=True, max_num_fields=16)
            params = dict(pairs)
            if len(pairs) != len(params):
                raise ValueError
            if leg.scope != "PUBLIC":
                signature = params.pop("signature", "")
                timestamp = params.pop("timestamp", "")
                window = params.pop("recvWindow", "")
                if (
                    not re.fullmatch(r"[a-fA-F0-9]{64}", signature)
                    or not re.fullmatch(r"[0-9]{13}", timestamp) or window != str(MAX_RECV_WINDOW_MS)
                    or type(request.api_key) is not str
                    or re.fullmatch(r"[\x21-\x7e]{1,256}", request.api_key) is None
                ):
                    raise ValueError
            elif request.api_key:
                raise ValueError
            if params != dict(leg.params):
                raise ValueError
        except ValueError:
            raise DemoHTTPSFailure("DEMO_PARAMETER_SCOPE") from None

    def _send(self, request, entry):
        context = ssl.create_default_context()
        timeout = min(2.0, (self._grant.expires_ms - self._clock()) / 1000)
        if timeout <= 0:
            raise DemoHTTPSFailure("DEMO_HTTPS_LOCKED")
        connection = http.client.HTTPSConnection("demo-api.binance.com", 443, timeout=timeout, context=context)
        try:
            headers = {"Accept": "application/json", "Accept-Encoding": "identity"}
            if request.api_key:
                headers["X-MBX-APIKEY"] = request.api_key
            target = request.endpoint + ("?" + request.query if request.query else "")
            connection.request(request.method, target, headers=headers)
            response = connection.getresponse()
            status = response.status
            self.confirmed_responses += 1
            entry["responses"] += 1
            observed = {}
            for label in OBSERVED_HEADER_NAMES:
                value = response.getheader(label, "")
                if type(value) is str and re.fullmatch(r"[0-9]{1,10}", value):
                    observed[label] = int(value)
            self.observed_headers.update(observed)
            self._last_response_metadata = (status, observed)
            if status in (418, 429):
                raise DemoHTTPSFailure("DEMO_RATE_LIMIT")
            if 300 <= status < 400:
                raise DemoHTTPSFailure("DEMO_REDIRECT_BLOCKED")
            if response.getheader("Content-Encoding", "identity") != "identity":
                raise DemoHTTPSFailure("INVALID_EXECUTION_RESPONSE")
            body = response.read(256 * 1024 + 1)
            if len(body) > 256 * 1024:
                raise DemoHTTPSFailure("INVALID_EXECUTION_RESPONSE")
            if self._clock() >= self._grant.expires_ms:
                raise DemoHTTPSFailure("DEMO_HTTPS_LOCKED")
            return status, body
        except ssl.SSLError:
            raise DemoHTTPSFailure("DEMO_TLS_FAILURE") from None
        except (OSError, http.client.HTTPException):
            raise DemoHTTPSFailure("DEMO_TRANSPORT_UNAVAILABLE") from None
        finally:
            connection.close()


@dataclass(frozen=True, slots=True)
class _AutomatedMarketLeg(DemoHTTPSLeg):
    @property
    def scope(self):
        return "PUBLIC"


class AutomatedDemoHTTPSTransport(DemoHTTPSTransport):
    """Use the existing HTTPS sender with durable per-category accounting."""

    def __init__(self, grant, admission, credentials, *, wall_ms, monotonic_ms):
        if type(grant) is not AutomatedGrant or type(admission) is not AutomatedAdmission or type(credentials) is not DemoCredentials:
            raise DemoHTTPSFailure("DEMO_HTTPS_LOCKED")
        now, mono = wall_ms(), monotonic_ms()
        grant.validate(now)
        super().__init__(DemoHTTPSGrant(grant.approval_id, mono + grant.final_ms - now,
                                       frozenset(), (), 0, 0, activated_ms=mono),
                         monotonic_ms=monotonic_ms)
        self.authorization = grant
        self._admission, self._wall = admission, wall_ms
        self.credentials = credentials
        self._pending = None
        self._preflight = None
        self.telemetry = None

    def check(self):
        if (self._failed or not self.authorization.start_ms <= self._wall() < self.authorization.final_ms
                or not self._grant.activated_ms <= self._clock() < self._grant.expires_ms):
            raise DemoHTTPSFailure("DEMO_HTTPS_LOCKED")

    @contextmanager
    def scope(self, *legs):
        self.check()
        if self._pending is not None:
            raise DemoHTTPSFailure("DEMO_ROUTE_SCOPE")
        self._pending = iter(legs)
        try:
            yield
        finally:
            self._pending = None

    def __call__(self, request):
        with self._lock:
            self.check()
            expected = next(self._pending, None) if self._pending is not None else None
            if expected is None:
                raise DemoHTTPSFailure("DEMO_ROUTE_SCOPE")
            category, leg = expected
            if leg.path == "/api/v3/klines":
                params = dict(leg.params)
                if (leg.method != "GET" or set(params) != {"symbol", "interval", "limit"}
                        or params["symbol"] != "BTCUSDT" or params["limit"] != "200"
                        or params["interval"] not in ("4h", "1h", "15m", "5m")):
                    raise DemoHTTPSFailure("DEMO_PARAMETER_SCOPE")
                leg = _AutomatedMarketLeg(leg.method, leg.path, leg.params)
            elif not _native_leg_allowed(leg) or leg.scope is None:
                raise DemoHTTPSFailure("DEMO_PARAMETER_SCOPE")
            if leg.scope == "SUBMISSION" and category != dict(leg.params)["side"].lower() + "_order":
                raise DemoHTTPSFailure("DEMO_ROUTE_SCOPE")
            self._validate_request(request, leg)
            if leg.scope != "PUBLIC" and request.api_key != self.credentials.api_key:
                raise DemoHTTPSFailure("DEMO_PARAMETER_SCOPE")
            endpoint = f"{leg.method} {leg.path}"
            self._admission.reserve(self.authorization, category, endpoint, self._wall())
            self.attempts += 1
            weight = 2 if leg.path == "/api/v3/klines" else leg.weight
            self.weight += weight
            entry = self.endpoint_counts.setdefault(endpoint, {"attempts": 0, "responses": 0})
            entry["attempts"] += 1
            attempt = self.attempts
            request_fields = dict(attempt=attempt, endpoint=endpoint, category=category, planned_weight=weight)
            if self.telemetry is not None:
                self.telemetry("http_attempt", **request_fields, required=request.method == "POST")
            started = self._clock()
            self._last_response_metadata = (None, {})
            status = None
            failure = None
            try:
                status, body = self._send(request, entry)
                return status, body
            except DemoHTTPSFailure as error:
                failure = str(error)
                self._failed = True
                raise
            except Exception:
                failure = "RESPONSE_UNAVAILABLE"
                raise
            finally:
                if self.telemetry is not None:
                    observed_status, headers = self._last_response_metadata
                    self.telemetry("http_result", **request_fields, status=observed_status or status,
                                   latency_ms=self._clock() - started, headers=headers, failure=failure)

    def record_preflight(self, purpose, amount, evidence):
        self._preflight = (purpose, amount, evidence)

    def consume_preflight(self, purpose, amount, evidence):
        prior, self._preflight = self._preflight, None
        if prior is None or prior[:2] != (purpose, amount) or prior[2] is not evidence:
            raise DemoHTTPSFailure("AUTOMATED_PREFLIGHT_REQUIRED")


class SyntheticVenue:
    """In-memory order and trade responses. This venue has no external sender."""

    def __init__(self):
        self.price = Decimal(10000)
        self.fee_rate = Decimal(".001")
        self.lose_next_response = False
        self.orders = {}
        self.attempts = {}

    def __call__(self, request):
        route = request.method, request.endpoint
        self.attempts[route] = self.attempts.get(route, 0) + 1
        params = {key: values[0] for key, values in parse_qs(request.query).items()}
        if request.origin != DEMO_PRIVATE_ORIGIN or params.get("symbol") != "BTCUSDT":
            raise ValueError("SYNTHETIC_SCOPE")
        if route == ("POST", "/api/v3/order"):
            client = params["newClientOrderId"]
            if client in self.orders:
                raise ValueError("DUPLICATE_INTENT")
            order_id = len(self.orders) + 1
            with localcontext() as ctx:
                ctx.prec, ctx.rounding = 60, ROUND_DOWN
                base = (Decimal(params["quoteOrderQty"]) / self.price).quantize(Decimal(".000001")) if (
                    params["side"] == "BUY"
                ) else Decimal(params["quantity"])
                quote = base * self.price
                fee = quote * self.fee_rate
            order = dict(symbol="BTCUSDT", clientOrderId=client, orderId=order_id, type="MARKET",
                         side=params["side"], origQty=str(base), executedQty=str(base),
                         cummulativeQuoteQty=str(quote), status="FILLED")
            fill = dict(symbol="BTCUSDT", orderId=order_id, id=order_id, price=str(self.price),
                        qty=str(base), quoteQty=str(quote), commission=str(fee), commissionAsset="USDT",
                        isBuyer=params["side"] == "BUY", isMaker=False)
            self.orders[client] = order, fill
            if self.lose_next_response:
                self.lose_next_response = False
                raise TimeoutError("SYNTHETIC_RESPONSE_LOST")
            payload = order
        elif route == ("GET", "/api/v3/order"):
            payload = self.orders[params["origClientOrderId"]][0]
        elif route == ("GET", "/api/v3/myTrades"):
            payload = [fill for order, fill in self.orders.values() if order["orderId"] == int(params["orderId"])]
        else:
            raise ValueError("SYNTHETIC_ROUTE_UNSUPPORTED")
        return 200, json.dumps(payload).encode()


def _encode(order):
    return json.dumps(asdict(order), default=str, separators=(",", ":"))


def _decode(payload):
    data = json.loads(payload)
    data["side"] = TradeSide(data["side"])
    for key in ("amount", "executed", "quote"):
        data[key] = Decimal(data[key])
    data["fills"] = tuple(Fill(
        row["trade_id"], row["order_id"], TradeSide(row["side"]),
        *(Decimal(row[key]) for key in ("price", "base", "quote", "fee")),
        row["fee_asset"], row["maker"], row.get("time_ms"),
    ) for row in data["fills"])
    return Order(**data)


class ExecutionJournal:
    """Single campaign per local database; transactions serialize intent and budgets."""

    def __init__(self, path: Path):
        if not isinstance(path, Path):
            raise ValueError("LOCAL_JOURNAL_REQUIRED")
        if not path.is_absolute() or path.drive.startswith("\\\\"):
            raise ValueError("LOCAL_JOURNAL_REQUIRED")
        self._path = path
        with self.transaction() as db:
            db.execute("CREATE TABLE IF NOT EXISTS campaign (singleton INTEGER PRIMARY KEY CHECK(singleton=1), scope TEXT)")
            # Legacy installs keyed orders by side. Preserve payloads and the bound approval verbatim.
            columns = tuple(db.execute("PRAGMA table_info(orders)"))
            if any(column[1] == "side" and column[5] for column in columns):
                db.execute("ALTER TABLE orders RENAME TO legacy_orders")
                db.execute("CREATE TABLE orders (side TEXT NOT NULL, client_id TEXT PRIMARY KEY, payload TEXT NOT NULL)")
                db.execute("INSERT INTO orders SELECT side,client_id,payload FROM legacy_orders ORDER BY rowid")
                db.execute("DROP TABLE legacy_orders")
            else:
                db.execute("CREATE TABLE IF NOT EXISTS orders (side TEXT NOT NULL, client_id TEXT PRIMARY KEY, payload TEXT NOT NULL)")
            db.execute("CREATE TABLE IF NOT EXISTS attempts (operation TEXT PRIMARY KEY, count INTEGER NOT NULL)")
            db.execute("""CREATE TABLE IF NOT EXISTS campaign_policy (
                singleton INTEGER PRIMARY KEY CHECK(singleton=1), campaign_id TEXT NOT NULL,
                origin TEXT NOT NULL, symbol TEXT NOT NULL, policy TEXT NOT NULL,
                lifecycle TEXT NOT NULL, paused INTEGER NOT NULL DEFAULT 0,
                execution_wall_deadline INTEGER)""")
            db.execute("""CREATE TABLE IF NOT EXISTS commitments (
                client_id TEXT PRIMARY KEY REFERENCES orders(client_id), intent_id TEXT NOT NULL UNIQUE,
                purpose TEXT NOT NULL, maximum TEXT NOT NULL, buy_slot INTEGER)""")
            if not any(column[1] == "buy_slot" for column in db.execute("PRAGMA table_info(commitments)")):
                db.execute("ALTER TABLE commitments ADD COLUMN buy_slot INTEGER")
                buy_ids = db.execute("""SELECT o.client_id FROM orders o JOIN commitments c USING(client_id)
                                        WHERE o.side='BUY' ORDER BY o.rowid""").fetchall()
                db.executemany("UPDATE commitments SET buy_slot=? WHERE client_id=?",
                               ((slot, client_id) for slot, (client_id,) in enumerate(buy_ids, 1)))
            db.execute("""CREATE TABLE IF NOT EXISTS trade_identity (
                trade_id INTEGER PRIMARY KEY, client_id TEXT NOT NULL REFERENCES orders(client_id))""")
            db.execute("""CREATE TABLE IF NOT EXISTS recovery_grants (
                grant_id TEXT PRIMARY KEY, scope TEXT NOT NULL, count INTEGER NOT NULL,
                wall_deadline INTEGER NOT NULL)""")
            db.execute("""CREATE TABLE IF NOT EXISTS trading_session (
                singleton INTEGER PRIMARY KEY CHECK(singleton=1), payload TEXT NOT NULL,
                operating INTEGER NOT NULL DEFAULT 0)""")
            for order in _orders(db):
                _index_fills(db, order)

    @contextmanager
    def transaction(self):
        with closing(sqlite3.connect(self._path)) as db, db:
            db.execute("PRAGMA synchronous=FULL")
            db.execute("PRAGMA foreign_keys=ON")
            db.execute("BEGIN IMMEDIATE")
            yield db

    def orders(self):
        with self.transaction() as db:
            return _orders(db)

    def enable_session_telemetry(self):
        with self.transaction() as db:
            db.execute("""CREATE TABLE IF NOT EXISTS session_events (
                sequence INTEGER PRIMARY KEY, event_key TEXT UNIQUE, session_id TEXT NOT NULL,
                campaign_id TEXT NOT NULL, time_ms INTEGER NOT NULL, kind TEXT NOT NULL, payload TEXT NOT NULL
            )""")

    def append_session_event(self, event_key, session_id, campaign_id, time_ms, kind, payload):
        self.append_session_events(((event_key, session_id, campaign_id, time_ms, kind, payload),))

    def append_session_events(self, events):
        with self.transaction() as db:
            db.executemany("INSERT INTO session_events VALUES (NULL,?,?,?,?,?,?) ON CONFLICT(event_key) DO NOTHING",
                           ((*fields, json.dumps(payload, default=str)) for *fields, payload in events))

    def create_campaign(self, campaign_id: str, policy: CampaignPolicy, *, require_new=False):
        if not _valid_id(campaign_id) or type(policy) is not CampaignPolicy:
            raise ValueError("INVALID_CAMPAIGN")
        encoded = _scope_json(policy)
        with self.transaction() as db:
            current = db.execute("SELECT campaign_id,policy FROM campaign_policy WHERE singleton=1").fetchone()
            if current is not None:
                if require_new:
                    raise ValueError("CAMPAIGN_ALREADY_EXISTS")
                if current != (campaign_id, encoded):
                    raise ValueError("CAMPAIGN_SCOPE_MISMATCH")
                return
            if _orders(db) or db.execute("SELECT 1 FROM campaign").fetchone():
                raise ValueError("LEGACY_CAMPAIGN_ALREADY_BOUND")
            db.execute("""INSERT INTO campaign_policy
                (singleton,campaign_id,origin,symbol,policy,lifecycle)
                VALUES (1,?,?,?,?,?)""", (campaign_id, DEMO_PRIVATE_ORIGIN, "BTCUSDT", encoded, "PLANNED"))

    def campaign_report(self):
        with self.transaction() as db:
            return _ledger(db)

    def start_trading_session(self, payload, approval):
        with self.transaction() as db:
            if db.execute("SELECT 1 FROM trading_session").fetchone():
                raise ValueError("SESSION_ALREADY_STARTED")
            report = _ledger(db)
            bound = db.execute("SELECT scope FROM campaign WHERE singleton=1").fetchone()
            if report["campaign_id"] != payload["campaign_id"] or report["commitments"] or (
                bound is not None and bound[0] != _scope_json(approval)
            ):
                raise ValueError("SESSION_CAMPAIGN_MISMATCH")
            db.execute("INSERT INTO trading_session VALUES (1,?,0)", (json.dumps(payload),))
            if bound is None:
                db.execute("INSERT INTO campaign VALUES (1,?)", (_scope_json(approval),))
            db.execute("UPDATE campaign_policy SET execution_wall_deadline=? WHERE singleton=1 "
                       "AND execution_wall_deadline IS NULL", (payload["execution_deadline"],))

    def trading_session_snapshot(self):
        with self.transaction() as db:
            row = db.execute("SELECT payload, operating FROM trading_session WHERE singleton=1").fetchone()
            if row is None:
                raise ValueError("SESSION_NOT_STARTED")
            return json.loads(row[0]), _ledger(db), dict(db.execute("SELECT operation,count FROM attempts")), bool(row[1])

    @contextmanager
    def trading_session_operation(self):
        # Keep an OS-owned lock across I/O while SQLite remains available to reserve
        # intents and reconcile fills. Process exit releases the lock, even on a crash.
        path = self._path.resolve()
        with path.with_name(path.name + ".session.lock").open("a+b") as handle:
            try:
                if os.name == "nt":
                    import msvcrt
                    msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl
                    fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError:
                raise ValueError("SESSION_OPERATION_BUSY") from None
            with self.transaction() as db:
                row = db.execute("SELECT payload FROM trading_session WHERE singleton=1").fetchone()
                if row is None:
                    raise ValueError("SESSION_NOT_STARTED")
                db.execute("UPDATE trading_session SET operating=1 WHERE singleton=1")
            try:
                yield json.loads(row[0])
            finally:
                with self.transaction() as db:
                    db.execute("UPDATE trading_session SET operating=0 WHERE singleton=1")

    def save_trading_session(self, payload):
        with self.transaction() as db:
            if db.execute("UPDATE trading_session SET payload=? WHERE singleton=1 AND operating=1",
                          (json.dumps(payload),)).rowcount != 1:
                raise ValueError("SESSION_OPERATION_REQUIRED")

    def pause_campaign(self, paused: bool = True):
        if type(paused) is not bool:
            raise ValueError("INVALID_CAMPAIGN_TRANSITION")
        with self.transaction() as db:
            report = _ledger(db)
            if report["state"] is CampaignState.CLOSED or (not paused and report["unresolved_orders"]):
                raise ValueError("INVALID_CAMPAIGN_TRANSITION")
            db.execute("UPDATE campaign_policy SET paused=? WHERE singleton=1", (paused,))
            return _persist_state(db)


def _orders(db):
    return tuple(_decode(row[0]) for row in db.execute("SELECT payload FROM orders ORDER BY rowid"))


def _valid_id(value):
    return type(value) is str and re.fullmatch(r"[A-Za-z0-9_-]{1,64}", value) is not None


def _scope_json(scope):
    return json.dumps(asdict(scope), default=str, sort_keys=True)


def _campaign_row(db):
    return db.execute("""SELECT campaign_id,origin,symbol,policy,paused,execution_wall_deadline
                         FROM campaign_policy WHERE singleton=1""").fetchone()


def _index_fills(db, order):
    for fill in order.fills:
        recorded = db.execute("SELECT client_id FROM trade_identity WHERE trade_id=?", (fill.trade_id,)).fetchone()
        if recorded is None:
            db.execute("INSERT INTO trade_identity VALUES (?,?)", (fill.trade_id, order.client_id))
        elif recorded[0] != order.client_id:
            raise ValueError("CONFLICTING_TRADE_ID")


def _ledger(db):
    row = _campaign_row(db)
    if row is None:
        raise ValueError("CAMPAIGN_NOT_FOUND")
    campaign_id, origin, symbol, encoded, paused, _ = row
    values = json.loads(encoded)
    for field_name in ("capital", "exposure_limit", "capital_reserve"):
        values[field_name] = Decimal(values[field_name])
    values["buy_allocations"] = tuple(Decimal(value) for value in values["buy_allocations"])
    policy = CampaignPolicy(**values)
    rows = db.execute("""SELECT o.payload,c.intent_id,c.purpose,c.maximum,c.buy_slot FROM orders o
                         JOIN commitments c ON c.client_id=o.client_id ORDER BY o.rowid""").fetchall()
    commitments = tuple(CampaignCommitment(_decode(payload), intent_id, OrderPurpose(purpose), Decimal(maximum))
                        for payload, intent_id, purpose, maximum, _ in rows)
    report = campaign_ledger(commitments, policy, paused=bool(paused))
    occupied = {}
    buy_attempts = 0
    for item, row in zip(commitments, rows, strict=True):
        if item.order.side is TradeSide.BUY:
            buy_attempts += 1
            if item.order.fills or not item.order.reconciled:
                slot = row[-1]
                if type(slot) is not int or not 1 <= slot <= len(policy.buy_allocations) or slot in occupied:
                    raise ValueError("INVALID_BUY_SLOT")
                occupied[slot] = item.order.client_id
    report.update(buy_entry_count=len(occupied), buy_submission_attempts=buy_attempts,
                  sell_submission_attempts=len(commitments) - buy_attempts, occupied_buy_slots=occupied)
    report.update(campaign_id=campaign_id, origin=origin, symbol=symbol, policy=policy, commitments=commitments)
    return report


def _persist_state(db):
    report = _ledger(db)
    db.execute("UPDATE campaign_policy SET lifecycle=? WHERE singleton=1", (report["state"].value,))
    return report


class DemoExecutionSession:
    """Injected transports only. No native network sender or credential loader."""

    def __init__(self, journal: ExecutionJournal, *, approval=None, credentials=None, server_time=None,
                 transport=None, monotonic_ms=_monotonic_ms, wall_ms=_wall_ms, recovery_approval=None):
        self._journal = journal
        self._approval = approval
        self._credentials = credentials
        self._server_time = server_time
        self._transport = transport
        self._monotonic = monotonic_ms
        self._wall = wall_ms
        self._recovery = recovery_approval

    def _transport_ready(self, *, native=False):
        return (
            type(self._credentials) is DemoCredentials and self._credentials.api_key.isascii()
            and self._credentials.api_key.isprintable()
            and callable(self._server_time) and callable(self._transport)
            and (type(self._transport) in (DemoHTTPSTransport, AutomatedDemoHTTPSTransport)) is native
        )

    def _check(self, operation):
        a = self._approval
        now = self._monotonic()
        synthetic = type(a) is SyntheticSessionApproval
        round_trip = type(a) is NativeRoundTripApproval
        automated = type(a) is NativeAutomatedApproval
        native = round_trip or automated
        grant_limit = 4_500_000 if automated else 3_600_000 if synthetic else 1_200_000
        if (
            self._recovery is not None or (type(a) is not OfflineExecutionApproval and not is_campaign_approval(a))
            or (synthetic and (
                a.synthetic_mode != "SIMULATED" or type(self._transport) is not SyntheticVenue
                or type(self._credentials) is not DemoCredentials or self._credentials.api_key != "synthetic-session-key"
                or type(a.allowed_operations) is not tuple
                or any(op not in ("submit", "order", "fills") for op in a.allowed_operations)
            ))
            or a.origin != DEMO_PRIVATE_ORIGIN or a.symbol != "BTCUSDT"
            or type(a.campaign_id) is not str or not a.campaign_id.strip()
            or type(now) is not int or type(a.activated_ms) is not int or type(a.expires_ms) is not int
            or not 0 <= a.activated_ms <= now < a.expires_ms <= a.activated_ms + grant_limit
            or type(a.max_operations) is not int or not 2 <= a.max_operations <= (
                200 if is_campaign_approval(a) else 24
            )
            or type(a.allowed_operations) is not tuple or not all(type(item) is str and item in _ENDPOINTS for item in a.allowed_operations)
            or operation not in a.allowed_operations or not self._transport_ready(native=native)
            or (round_trip and (
                (a.budget, a.max_operations, a.max_buy_submissions, a.max_sell_submissions, a.max_reconciliation_reads)
                != (Decimal(10), 12, 1, 1, 4)
                or a.allowed_operations != ("submit", "order", "fills")
                or type(self._transport._grant) is not DemoHTTPSGrant or (
                    self._transport._grant.scopes, self._transport._grant.approval_id,
                    self._transport._grant.activated_ms, self._transport._grant.expires_ms,
                ) != (ROUND_TRIP_SCOPES, a.campaign_id, a.activated_ms, a.expires_ms)
            ))
            or (automated and (
                type(self._transport) is not AutomatedDemoHTTPSTransport
                or a.approval_id != self._transport.authorization.approval_id
                or a.campaign_id != self._transport.authorization.campaign_id
                or (a.activated_ms, a.expires_ms) != (
                    self._transport._grant.activated_ms, self._transport._grant.expires_ms)
                or self._credentials is not self._transport.credentials
                or (a.budget, a.max_operations, a.max_buy_submissions, a.max_sell_submissions,
                    a.max_reconciliation_reads, a.allowed_operations) != (
                    (Decimal(100), 72, 6, 6, 24, ("submit", "order", "fills"))
                    if self._transport.authorization.uat is None
                    else (Decimal(100), 12, 1, 1, 4, ("submit", "order", "fills"))
                )
            ))
            or (type(a) is OfflineExecutionApproval and decimal(a.budget, positive=True) > 10)
            or (is_campaign_approval(a) and (
                not _valid_id(a.campaign_id) or type(a.budget) is not Decimal
                or not all(type(n) is int and 1 <= n <= 100 for n in (
                    a.max_buy_submissions, a.max_sell_submissions, a.max_reconciliation_reads,
                ))
            ))
        ):
            raise ValueError("EXECUTION_LOCKED")
        if native:
            self._transport.check()
        return a

    def _reserve(self, db, operation):
        auth = self._check(operation)
        config = _campaign_row(db)
        if (config is not None) != is_campaign_approval(auth):
            raise ValueError("JOURNAL_SCOPE_MISMATCH")
        scope = _scope_json(auth)
        existing = db.execute("SELECT scope FROM campaign WHERE singleton=1").fetchone()
        if existing is None:
            db.execute("INSERT INTO campaign VALUES (1,?)", (scope,))
        elif existing[0] != scope:
            raise ValueError("JOURNAL_SCOPE_MISMATCH")
        if config is not None:
            if config[0] != auth.campaign_id or _ledger(db)["capital_limit"] != auth.budget:
                raise ValueError("CAMPAIGN_SCOPE_MISMATCH")
            deadline = config[-1]
            if deadline is None:
                deadline = self._wall() + auth.expires_ms - self._monotonic()
                db.execute("UPDATE campaign_policy SET execution_wall_deadline=? WHERE singleton=1", (deadline,))
            if self._wall() >= deadline:
                raise ValueError("EXECUTION_LOCKED")
        counts = dict(db.execute("SELECT operation,count FROM attempts"))
        count = counts.get(operation, 0)
        cap = _ENDPOINTS[operation][2]
        if config is not None and operation == "submit":
            cap = auth.max_buy_submissions + auth.max_sell_submissions
        if config is not None and operation in ("order", "fills"):
            count = counts.get("order", 0) + counts.get("fills", 0)
            cap = auth.max_reconciliation_reads
        if count >= cap or 2 * (sum(counts.values()) + 1) > auth.max_operations:
            raise ValueError("REQUEST_BUDGET_EXHAUSTED")
        db.execute("INSERT INTO attempts VALUES (?,1) ON CONFLICT(operation) DO UPDATE SET count=count+1", (operation,))

    def _clock(self):
        mono, wall = self._monotonic(), self._wall()
        if type(mono) is not int or type(wall) is not int or mono < 0 or wall <= 0:
            raise ValueError("CLOCK_UNCERTAIN")
        return _ClockReading(mono, wall)

    def _dispatch_guard(self, operation):
        auth = self._check(operation)
        if is_campaign_approval(auth):
            with self._journal.transaction() as db:
                row = _campaign_row(db)
                if row is None or row[-1] is None or self._wall() >= row[-1]:
                    raise ValueError("EXECUTION_LOCKED")

    def _wire(self, operation, parameters, *, pre_dispatch=None, recovery_guard=None, scoped_route=None):
        def guard():
            if recovery_guard is None:
                self._dispatch_guard(operation)
            else:
                recovery_guard()

        guard()
        start = self._clock()
        server = start.wall if type(self._approval) is SyntheticSessionApproval else self._server_time(DEMO_PRIVATE_ORIGIN)
        end = self._clock()
        if (type(server) is not int or not 1_483_228_800_000 <= server < 4_102_444_800_000
                or end.elapsed_since(start) > _MAX_RTT_MS):
            raise ValueError("INVALID_TIME_REFERENCE")
        signing = self._clock()
        age = signing.elapsed_since(end)
        if age > _MAX_AGE_MS:
            raise ValueError("STALE_TIME_REFERENCE")
        timestamp = server + age - _PROJECTION_MARGIN_MS
        symbol = () if scoped_route == ("GET", "/api/v3/account") else (("symbol", "BTCUSDT"),)
        signed = HmacSha256Signer(self._credentials).sign((*symbol, *parameters), timestamp_ms=timestamp)
        method, route = scoped_route if scoped_route is not None else _ENDPOINTS[operation][:2]
        if pre_dispatch is not None:
            pre_dispatch()
        guard()
        dispatch = self._clock()
        dispatch.elapsed_since(signing)
        if (
            dispatch.elapsed_since(end) > _MAX_AGE_MS
            or server + dispatch.elapsed_since(start) + _PROJECTION_MARGIN_MS - timestamp + _RESERVE_MS
            > MAX_RECV_WINDOW_MS
        ):
            raise ValueError("INSUFFICIENT_TIMING_BUDGET")
        status, body = self._transport(SignedDemoRequest(
            method, DEMO_PRIVATE_ORIGIN, route, signed.query_string, self._credentials.api_key,
        ))
        if type(body) is not bytes or len(body) > 256 * 1024 or type(status) is not int:
            raise ValueError("INVALID_EXECUTION_RESPONSE")
        payload = json.loads(body.decode("utf-8"), object_pairs_hook=_unique_object, parse_constant=_invalid_constant)
        return status, payload

    def preflight_request(self, leg, *, guard, pre_dispatch=None):
        """Reuse signing and time gates for the isolated read/order-test plan."""
        if type(leg) is not DemoHTTPSLeg or leg.scope not in ("PRIVATE_READ", "ORDER_TEST"):
            raise ValueError("PREFLIGHT_ROUTE_LOCKED")
        return self._wire(None, tuple((key, value) for key, value in leg.params if key != "symbol"),
                          recovery_guard=guard, pre_dispatch=pre_dispatch,
                          scoped_route=(leg.method, leg.path))

    def _read(self, operation, params=(), *, recovery_order=None):
        recovery_guard = None
        with self._journal.transaction() as db:
            if recovery_order is None:
                self._reserve(db, operation)
            else:
                deadline = self._reserve_recovery(db, operation, recovery_order)
                recovery_guard = lambda: self._check_recovery(operation, recovery_order, deadline)
        try:
            scope = nullcontext()
            if type(self._approval) is NativeAutomatedApproval:
                key, value = params[0]
                prior = next((order for order in self._journal.orders()
                              if (key == "origClientOrderId" and order.client_id == value)
                              or (key == "orderId" and order.order_id == value)), None)
                if prior is None or prior.reconciled or prior.status == "UNKNOWN":
                    raise ValueError("RECONCILIATION_UNAVAILABLE")
                method, path = _ENDPOINTS[operation][:2]
                category = prior.side.value.lower() + "_reconciliation"
                scope = self._transport.scope(
                    (category, DemoHTTPSLeg("GET", "/api/v3/time")),
                    (category, DemoHTTPSLeg(method, path, (("symbol", "BTCUSDT"),)
                                            + tuple((name, str(item)) for name, item in params))),
                )
            with scope:
                status, payload = self._wire(operation, params, recovery_guard=recovery_guard)
        except Exception:
            raise ValueError("RECONCILIATION_UNAVAILABLE") from None
        if status != 200:
            raise ValueError("RECONCILIATION_UNAVAILABLE")
        return payload

    def _check_recovery(self, operation, client_id, deadline=None):
        grant = self._recovery
        now = self._monotonic()
        native = type(grant) is NativeRecoveryApproval
        if (
            type(grant) not in (OfflineRecoveryApproval, NativeRecoveryApproval) or operation not in ("order", "fills")
            or grant.origin != DEMO_PRIVATE_ORIGIN or grant.symbol != "BTCUSDT"
            or not _valid_id(grant.grant_id) or not _valid_id(grant.campaign_id)
            or type(grant.client_order_ids) is not tuple or not grant.client_order_ids
            or not all(_valid_id(value) for value in grant.client_order_ids)
            or len(set(grant.client_order_ids)) != len(grant.client_order_ids)
            or client_id not in grant.client_order_ids
            or type(now) is not int or type(grant.activated_ms) is not int or type(grant.expires_ms) is not int
            or not 0 <= grant.activated_ms <= now < grant.expires_ms <= grant.activated_ms + 1_200_000
            or type(grant.max_operations) is not int or not 2 <= grant.max_operations <= 24
            or not self._transport_ready(native=native)
            or (deadline is not None and self._wall() >= deadline)
        ):
            raise ValueError("RECOVERY_LOCKED")
        if native:
            self._transport.check()
            native_grant = self._transport._grant
            if (native_grant.approval_id != grant.grant_id or native_grant.expires_ms != grant.expires_ms
                    or native_grant.activated_ms != grant.activated_ms
                    or native_grant.scopes != frozenset({"PUBLIC", "RECOVERY"})
                    or native_grant.max_requests > grant.max_operations):
                raise ValueError("RECOVERY_LOCKED")
        return grant

    def _reserve_recovery(self, db, operation, client_id):
        grant = self._check_recovery(operation, client_id)
        self._verify_recovery_target(db, grant)
        scope = _scope_json(grant)
        row = db.execute("SELECT scope,count,wall_deadline FROM recovery_grants WHERE grant_id=?",
                         (grant.grant_id,)).fetchone()
        if row is None:
            deadline = self._wall() + grant.expires_ms - self._monotonic()
            db.execute("INSERT INTO recovery_grants VALUES (?,?,1,?)", (grant.grant_id, scope, deadline))
            return deadline
        scope_saved, count, deadline = row
        if scope_saved != scope:
            raise ValueError("RECOVERY_SCOPE_MISMATCH")
        self._check_recovery(operation, client_id, deadline)
        if 2 * (count + 1) > grant.max_operations:
            raise ValueError("RECOVERY_BUDGET_EXHAUSTED")
        db.execute("UPDATE recovery_grants SET count=count+1 WHERE grant_id=?", (grant.grant_id,))
        return deadline

    @staticmethod
    def _verify_recovery_target(db, grant):
        stored_campaign = _campaign_row(db)
        original = db.execute("SELECT scope FROM campaign WHERE singleton=1").fetchone()
        original_id = stored_campaign[0] if stored_campaign else json.loads(original[0])["campaign_id"] if original else None
        existing_ids = {order.client_id for order in _orders(db)}
        if original_id != grant.campaign_id or not set(grant.client_order_ids).issubset(existing_ids):
            raise ValueError("RECOVERY_SCOPE_MISMATCH")

    def _intent(self, db, side, amount, evidence, auth, purpose, intent_id):
        if is_campaign_approval(auth):
            return self._campaign_intent(db, side, amount, evidence, auth, purpose, intent_id)
        if purpose is not None or intent_id is not None:
            raise ValueError("CAMPAIGN_APPROVAL_REQUIRED")
        orders = _orders(db)
        report = campaign_report(orders, auth.budget)
        if report["unresolved_orders"] or report["inconsistent"]:
            raise ValueError("UNRESOLVED_EXECUTION")
        if type(side) is not TradeSide or any(order.side is side for order in orders):
            raise ValueError("ORDER_SLOT_UNAVAILABLE")
        if side is TradeSide.SELL and report["residual_btc"] <= 0:
            raise ValueError("INSUFFICIENT_CAMPAIGN_INVENTORY")
        validated = validate_market_order(side, amount, evidence, now_ms=self._wall(), budget=auth.budget,
                                          owned_btc=report["residual_btc"])
        return Order("asb" + uuid4().hex, side, validated), auth.budget, report["residual_btc"], None, None

    def _campaign_intent(self, db, side, amount, evidence, auth, purpose, intent_id):
        if type(side) is not TradeSide or type(purpose) is not OrderPurpose or purpose.side is not side or not _valid_id(intent_id):
            raise ValueError("INVALID_CAMPAIGN_INTENT")
        report = _ledger(db)
        if report["campaign_id"] != auth.campaign_id or report["capital_limit"] != auth.budget:
            raise ValueError("CAMPAIGN_SCOPE_MISMATCH")
        if report["state"] in (CampaignState.RECONCILIATION_REQUIRED, CampaignState.PAUSED, CampaignState.CLOSED):
            raise ValueError("CAMPAIGN_STATE_BLOCKED")
        commitments = report["commitments"]
        native = type(auth) is NativeRoundTripApproval
        if type(auth) is NativeAutomatedApproval and (
            side is TradeSide.BUY and self._wall() >= self._transport.authorization.entry_ms
            or purpose is OrderPurpose.RISK_EXIT
            and any(item.purpose is OrderPurpose.RISK_EXIT for item in commitments)
        ):
            raise ValueError("AUTOMATED_INTENT_BLOCKED")
        if type(auth) is NativeAutomatedApproval and self._transport.authorization.uat is not None:
            if (side is TradeSide.BUY and (commitments or purpose is not OrderPurpose.INITIAL_BUY)
                    or side is TradeSide.SELL and (
                        purpose not in (OrderPurpose.FINAL_TP_SELL, OrderPurpose.RISK_EXIT)
                        or len(commitments) != 1 or commitments[0].purpose is not OrderPurpose.INITIAL_BUY
                        or not commitments[0].order.reconciled or commitments[0].order.status != "FILLED"
                    )):
                raise ValueError("FUNCTIONAL_UAT_INTENT_BLOCKED")
        if native and (
            (side is TradeSide.BUY and (purpose is not OrderPurpose.INITIAL_BUY or amount != Decimal(9)))
            or (side is TradeSide.SELL and (purpose is not OrderPurpose.FINAL_TP_SELL or len(commitments) != 1
                or commitments[0].order.status != "FILLED" or not commitments[0].order.reconciled))
        ):
            raise ValueError("ROUND_TRIP_SCOPE")
        if any(item.intent_id == intent_id for item in commitments):
            raise ValueError("DUPLICATE_INTENT")
        count = sum(item.order.side is side for item in commitments)
        policy = report["policy"]
        owned = report["available_campaign_btc"]
        budget = Decimal(0)
        buy_slot = None
        if side is TradeSide.BUY:
            sells = tuple(item for item in commitments if item.order.side is TradeSide.SELL)
            if any(item.order.fills or item.purpose is not OrderPurpose.PARTIAL_TP_SELL for item in sells):
                raise ValueError("BUY_AFTER_EXIT")
            if any(not item.order.reconciled for item in sells):
                raise ValueError("UNRESOLVED_SELL")
            occupied = report["occupied_buy_slots"]
            if (purpose is OrderPurpose.INITIAL_BUY) != (1 not in occupied) or (
                purpose is OrderPurpose.DCA_BUY and not report["filled_buy_entries"]
            ):
                raise ValueError("INVALID_BUY_SEQUENCE")
            if count >= auth.max_buy_submissions:
                raise ValueError("BUY_ENTRY_LIMIT")
            slots = (1,) if purpose is OrderPurpose.INITIAL_BUY else range(2, len(policy.buy_allocations) + 1)
            buy_slot = next((slot for slot in slots if slot not in occupied), None)
            if buy_slot is None:
                raise ValueError("BUY_ENTRY_LIMIT")
            budget = min(policy.buy_allocations[buy_slot - 1], report["available_buy_quote"])
        else:
            if any(item.order.side is TradeSide.BUY and not item.order.reconciled for item in commitments):
                raise ValueError("UNRESOLVED_BUY")
            if count >= min(auth.max_sell_submissions, policy.max_sell_orders):
                raise ValueError("SELL_ORDER_LIMIT")
            if purpose in (OrderPurpose.PARTIAL_TP_SELL, OrderPurpose.FINAL_TP_SELL) and (
                report["tp_order_count"] >= policy.max_tp_orders
                or any(item.purpose in (OrderPurpose.FINAL_TP_SELL, OrderPurpose.RISK_EXIT) for item in commitments)
            ):
                raise ValueError("TP_ORDER_LIMIT")
            if purpose is not OrderPurpose.PARTIAL_TP_SELL and report["unresolved_orders"]:
                raise ValueError("UNRESOLVED_SELL")
            if any(item.purpose in (OrderPurpose.FINAL_TP_SELL, OrderPurpose.RISK_EXIT)
                   and not item.order.reconciled for item in commitments):
                raise ValueError("UNRESOLVED_SELL")
        validated = validate_market_order(side, amount, evidence, now_ms=self._wall(), budget=budget, owned_btc=owned)
        client_id = _round_trip_client_id(auth.campaign_id, side) if native else "asb" + uuid4().hex
        order = Order(client_id, side, validated)
        with localcontext() as ctx:
            ctx.prec = 100
            fee_rate = evidence.buy_quote_fee_rate_cap if side is TradeSide.BUY else evidence.sell_base_fee_rate_cap
            maximum = validated * (1 + decimal(fee_rate))
        return order, budget, owned, CampaignCommitment(order, intent_id, purpose, maximum), buy_slot

    def _recheck_intent(self, order, evidence, budget, owned_btc):
        refreshed = validate_market_order(order.side, order.amount, evidence, now_ms=self._wall(),
                                           budget=budget, owned_btc=owned_btc)
        if refreshed != order.amount:
            raise ValueError("ORDER_PREFLIGHT_CHANGED")

    @staticmethod
    def _parameters(order):
        name = "quoteOrderQty" if order.side is TradeSide.BUY else "quantity"
        return (("side", order.side.value), ("type", "MARKET"), (name, format(order.amount, "f")),
                ("newClientOrderId", order.client_id), ("newOrderRespType", "FULL"))

    def test_order(self, side, amount, evidence, *, purpose=None, intent_id=None):
        auth = self._check("test")
        with self._journal.transaction() as db:
            order, budget, owned, _, _ = self._intent(db, side, amount, evidence, auth, purpose, intent_id)
            self._reserve(db, "test")
        try:
            status, payload = self._wire("test", self._parameters(order),
                                         pre_dispatch=lambda: self._recheck_intent(order, evidence, budget, owned))
        except Exception:
            raise ValueError("ORDER_TEST_UNAVAILABLE") from None
        if status != 200 or payload != {}:
            raise ValueError("ORDER_TEST_REJECTED")
        return order.client_id

    def submit(self, side, amount, evidence, *, purpose=None, intent_id=None, handover_guard=None):
        auth = self._check("submit")
        if type(auth) is NativeAutomatedApproval:
            self._transport.consume_preflight(purpose, amount, evidence)
        with self._journal.transaction() as db:
            intent, budget, owned, commitment, buy_slot = self._intent(db, side, amount, evidence, auth, purpose, intent_id)
            self._reserve(db, "submit")
            db.execute("INSERT INTO orders VALUES (?,?,?)", (side.value, intent.client_id, _encode(intent)))
            if commitment is not None:
                db.execute("INSERT INTO commitments VALUES (?,?,?,?,?)",
                           (intent.client_id, commitment.intent_id, commitment.purpose.value,
                            str(commitment.maximum), buy_slot))
                _persist_state(db)

        def pre_dispatch():
            if handover_guard is not None:
                handover_guard()
            self._recheck_intent(intent, evidence, budget, owned)

        try:
            if type(auth) is NativeRoundTripApproval and side is TradeSide.SELL:
                self._transport.bind_round_trip("/api/v3/order", "quantity", "0", format(intent.amount, "f"))
            params = self._parameters(intent)
            scope = nullcontext()
            if type(auth) is NativeAutomatedApproval:
                category = side.value.lower() + "_order"
                scope = self._transport.scope(
                    (category + "_time", DemoHTTPSLeg("GET", "/api/v3/time")),
                    (category, DemoHTTPSLeg("POST", "/api/v3/order", (("symbol", "BTCUSDT"),) + params)),
                )
            with scope:
                status, payload = self._wire("submit", params, pre_dispatch=pre_dispatch)
            if status == 200:
                observed = parse_order(payload, intent)
            elif (status == 400 and type(payload) is dict and type(payload.get("code")) is int
                  and payload["code"] in _DEFINITE_REJECTION):
                observed = replace(intent, status="REJECTED", reconciled=True)
            else:
                return intent
        except Exception:
            return intent
        return self._save(intent, observed)

    def _save(self, prior, observed):
        with self._journal.transaction() as db:
            current = _decode(db.execute("SELECT payload FROM orders WHERE client_id=?", (prior.client_id,)).fetchone()[0])
            if current != prior:
                if current.order_id is not None and observed.order_id != current.order_id:
                    return current
                current_fills = {fill.trade_id: fill for fill in current.fills}
                if any(fill.trade_id in current_fills and not _fill_matches(current_fills[fill.trade_id], fill)
                       for fill in observed.fills):
                    raise ValueError("CONFIRMED_FILL_CHANGED")
                if (
                    current.reconciled or not _covers_fills(current.fills, observed.fills)
                    or observed.executed < current.executed or observed.quote < current.quote
                    or (observed.executed, observed.quote) == (current.executed, current.quote)
                    and not observed.reconciled
                ):
                    return current
            db.execute("UPDATE orders SET payload=? WHERE client_id=?", (_encode(observed), prior.client_id))
            _index_fills(db, observed)
            if _campaign_row(db) is not None:
                _persist_state(db)
            return observed

    def reconcile(self, client_id):
        self._check("order")
        return self._reconcile(client_id)

    def recover(self, client_id):
        self._check_recovery("order", client_id)
        return self._reconcile(client_id, recovery_order=client_id)

    def _reconcile(self, client_id, *, recovery_order=None):
        prior = next((order for order in self._journal.orders() if order.client_id == client_id), None)
        if prior is None:
            raise ValueError("UNKNOWN_CLIENT_ORDER_ID")
        if prior.reconciled:
            if recovery_order is not None:
                with self._journal.transaction() as db:
                    self._verify_recovery_target(db, self._recovery)
            return prior
        try:
            return self._reconcile_observation(prior, recovery_order)
        except ValueError as error:
            if str(error) in ("CONFLICTING_TRADE_ID", "CONFIRMED_FILL_CHANGED", "FILL_IDENTITY_MISMATCH",
                              "ORDER_IDENTITY_MISMATCH", "TERMINAL_ORDER_CHANGED"):
                with self._journal.transaction() as db:
                    if _campaign_row(db) is not None:
                        db.execute("UPDATE campaign_policy SET paused=1 WHERE singleton=1")
                        _persist_state(db)
            raise

    def _reconcile_observation(self, prior, recovery_order):
        payload = self._read("order", (("origClientOrderId", prior.client_id),), recovery_order=recovery_order)
        observed = parse_order(payload, prior)
        if observed.executed:
            # Reconstruct all fills from one bounded order-scoped page; totals must agree.
            if type(self._approval) is NativeRoundTripApproval:
                self._transport.bind_round_trip("/api/v3/myTrades", "orderId", _UNBOUND_ORDER_ID, str(observed.order_id))
            fills = self._read("fills", (("orderId", observed.order_id), ("limit", 1000)), recovery_order=recovery_order)
            native = type(self._transport) in (DemoHTTPSTransport, AutomatedDemoHTTPSTransport)
            observed = reconcile_fills(observed, fills, require_time=native)
            if native and any(fill.time_ms > self._wall() + MAX_RECV_WINDOW_MS for fill in observed.fills):
                raise ValueError("INVALID_FILL_TIME")
            if not _covers_fills(prior.fills, observed.fills):
                raise ValueError("CONFIRMED_FILL_CHANGED")
        return self._save(prior, observed)

    def open_orders(self):
        payload = self._read("open")
        if type(payload) is not list or any(
            type(item) is not dict or item.get("symbol") != "BTCUSDT"
            or type(item.get("orderId")) is not int or item["orderId"] < 0
            for item in payload
        ):
            raise ValueError("INVALID_OPEN_ORDERS")
        return tuple(item["orderId"] for item in payload)

    def report(self):
        with self._journal.transaction() as db:
            if _campaign_row(db) is not None:
                return _ledger(db)
        approval = self._approval
        if type(approval) is not OfflineExecutionApproval:
            raise ValueError("EXECUTION_LOCKED")
        return campaign_report(self._journal.orders(), decimal(approval.budget, positive=True))


def _fill_matches(old, new):
    return old == new or (old.time_ms is None and old == replace(new, time_ms=None))


def _covers_fills(prior, observed):
    indexed = {fill.trade_id: fill for fill in observed}
    return all(fill.trade_id in indexed and _fill_matches(fill, indexed[fill.trade_id]) for fill in prior)
