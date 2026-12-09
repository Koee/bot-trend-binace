"""Invocation-scoped account and commission reads for Binance Spot Demo."""

import http.client
import json
import ssl
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from decimal import Decimal
from enum import StrEnum
from time import monotonic_ns, time_ns

from .binance_account import AccountParseError, AccountParseReason, AccountSnapshot, BalanceDiagnostic, parse_account
from .binance_auth import (
    DEMO_PRIVATE_ORIGIN,
    MAX_RECV_WINDOW_MS,
    AuthenticationError,
    AuthenticationMethod,
    DemoCredentials,
    HmacSha256Signer,
)
from .binance_commission import (
    CommissionParseError, CommissionParseReason, CommissionProvenance, CommissionSchedule, parse_commission_schedule,
)
from .binance_demo_credentials import CredentialLoadError, CredentialLoadReason
from .binance_public import BinancePublicClient, ErrorReason, PublicAPIError, PublicEnvironment

_HOST = "demo-api.binance.com"
_PATH = "/api/v3/account"
_OPERATION = "READ_ACCOUNT"
_COMMISSION_PATH = "/api/v3/account/commission"
_COMMISSION_OPERATION = "READ_COMMISSION"
_COMMISSION_SYMBOL = "BTCUSDT"
_MAX_RTT_MS = 2000
_MAX_AGE_MS = 2000
_RESERVE_MS = 2000
_CLOCK_TOLERANCE_MS = 100
_PROJECTION_MARGIN_MS = 2
_TIMEOUT_SECONDS = 5.0
_AUTH_CODES = frozenset({-1021, -1022, -2014, -2015})
MAX_ACCOUNT_BODY_BYTES = 256 * 1024


class PrivateAccountReason(StrEnum):
    READY = "ready"
    AUTHORIZATION_MISSING = "authorization_missing"
    AUTHORIZATION_SCOPE_MISMATCH = "authorization_scope_mismatch"
    INVALID_ENVIRONMENT = "invalid_environment"
    INVALID_CREDENTIALS = "invalid_credentials"
    UNSUPPORTED_METHOD = "unsupported_authentication_method"
    TIME_ACQUISITION_FAILURE = "time_acquisition_failure"
    INVALID_TIME_REFERENCE = "invalid_time_reference"
    CLOCK_UNCERTAIN = "clock_uncertain"
    TIMESTAMP_STALE = "timestamp_stale"
    INSUFFICIENT_TIMING_BUDGET = "insufficient_timing_budget"
    SIGNING_FAILURE = "signing_failure"
    CONNECTION_FAILURE = "connection_failure"
    TLS_FAILURE = "tls_failure"
    TIMEOUT = "timeout"
    REDIRECT_PROHIBITED = "redirect_prohibited"
    RATE_LIMIT = "rate_limit"
    HTTP_ERROR = "http_error"
    BINANCE_AUTH_ERROR = "binance_auth_error"
    BINANCE_ERROR = "binance_error"
    INVALID_ENCODING = "invalid_response_encoding"
    INVALID_JSON = "invalid_json"
    INVALID_SCHEMA = "invalid_response_schema"
    BODY_TOO_LARGE = "response_body_too_large"
    INVALID_BALANCE = "invalid_account_balance"
    INTERNAL_ERROR = "internal_error"


@dataclass(frozen=True, slots=True)
class AccountReadAuthorization:
    """Explicit scope for one invocation, with no authority outside this client."""

    origin: str = DEMO_PRIVATE_ORIGIN
    method: str = "GET"
    endpoint: str = _PATH
    operation: str = _OPERATION
    max_public_time_attempts: int = 1
    max_private_attempts: int = 1
    max_total_attempts: int = 2


_APPROVED_SCOPE = AccountReadAuthorization()


@dataclass(frozen=True, slots=True)
class CommissionReadAuthorization:
    """Independent, invocation-scoped permission for the BTCUSDT commission read."""

    origin: str = DEMO_PRIVATE_ORIGIN
    method: str = "GET"
    endpoint: str = _COMMISSION_PATH
    operation: str = _COMMISSION_OPERATION
    symbol: str = _COMMISSION_SYMBOL
    max_credential_loads: int = 1
    max_public_time_attempts: int = 1
    max_private_attempts: int = 1
    max_total_attempts: int = 2


_APPROVED_COMMISSION_SCOPE = CommissionReadAuthorization()


@dataclass(frozen=True, slots=True)
class AccountTiming:
    request_start_ms: int
    request_end_ms: int
    server_time_ms: int
    rtt_ms: int
    sign_sample_age_ms: int | None = None
    dispatch_sample_age_ms: int | None = None
    projected_lower_ms: int | None = None
    projected_upper_ms: int | None = None


class CredentialStatus(StrEnum):
    NOT_ATTEMPTED = "not_attempted"
    FAILED = "failed"
    LOADED = "loaded"


@dataclass(frozen=True, slots=True)
class _PrivateReadResult:
    reason: PrivateAccountReason
    credential_status: CredentialStatus = CredentialStatus.NOT_ATTEMPTED
    public_time_attempts: int = 0
    private_attempts: int = 0
    timing: AccountTiming | None = None
    http_status: int | None = None
    binance_code: int | None = None
    environment: PublicEnvironment = field(default=PublicEnvironment.DEMO_PUBLIC, init=False)

    @property
    def issues(self) -> tuple[PrivateAccountReason, ...]:
        return () if self.reason is PrivateAccountReason.READY else (self.reason,)

    @property
    def total_attempts(self) -> int:
        return self.public_time_attempts + self.private_attempts


@dataclass(frozen=True, slots=True)
class AccountReadResult(_PrivateReadResult):
    account: AccountSnapshot | None = field(default=None, repr=False)
    balance_diagnostic: BalanceDiagnostic | None = None
    operation: str = field(default=_OPERATION, init=False)

    @property
    def ready(self) -> bool:
        return self.reason is PrivateAccountReason.READY and self.account is not None


@dataclass(frozen=True, slots=True)
class CommissionReadResult(_PrivateReadResult):
    schedule: CommissionSchedule | None = field(default=None, repr=False)
    parse_reason: CommissionParseReason | None = None
    public_time_validated: bool = False
    symbol: str = field(default=_COMMISSION_SYMBOL, init=False)
    origin: str = field(default=DEMO_PRIVATE_ORIGIN, init=False)
    endpoint: str = field(default=_COMMISSION_PATH, init=False)
    operation: str = field(default=_COMMISSION_OPERATION, init=False)
    verification_status: str = field(default="COMMISSION_UNVERIFIED", init=False)

    @property
    def ready(self) -> bool:
        """A schema-valid retrieval, with exchange provenance still unverified."""
        return self.reason is PrivateAccountReason.READY and self.schedule is not None

    @property
    def provenance(self) -> CommissionProvenance | None:
        return self.schedule.provenance if self.schedule is not None else None

    @property
    def credential_load_attempts(self) -> int:
        return int(self.credential_status is not CredentialStatus.NOT_ATTEMPTED)

    @property
    def confirmed_http_responses(self) -> int:
        """Lower bound observed here; public HTTP failures can be opaque."""
        return int(self.public_time_validated) + int(self.http_status is not None)


@dataclass(frozen=True, slots=True)
class AccountRequest:
    signed_query: str = field(repr=False)
    api_key: str = field(repr=False)
    method: str = field(default="GET", init=False)
    origin: str = field(default=DEMO_PRIVATE_ORIGIN, init=False)
    path: str = field(default=_PATH, init=False)


@dataclass(frozen=True, slots=True)
class CommissionRequest(AccountRequest):
    path: str = field(default=_COMMISSION_PATH, init=False)


@dataclass(frozen=True, slots=True)
class AccountHTTPResponse:
    status: int
    body: bytes = field(repr=False)


type AccountTransport = Callable[[AccountRequest, Callable[[], None]], AccountHTTPResponse]


class _OperationFailure(Exception):
    def __init__(self, reason: PrivateAccountReason) -> None:
        self.reason = reason
        super().__init__(reason.value)


def _https_transport(request: AccountRequest, before_send: Callable[[], None]) -> AccountHTTPResponse:
    """Connect directly and recheck timing after TLS, before writing the GET."""
    if type(request) is AccountRequest:
        path = _PATH
    elif type(request) is CommissionRequest:
        path = _COMMISSION_PATH
    else:
        raise _OperationFailure(PrivateAccountReason.AUTHORIZATION_SCOPE_MISMATCH)
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    context.load_default_certs()
    connection = http.client.HTTPSConnection(_HOST, timeout=_TIMEOUT_SECONDS, context=context)
    try:
        connection.set_debuglevel(0)
        connection.connect()
        connection.auto_open = 0
        before_send()
        connection.request("GET", f"{path}?{request.signed_query}", headers={"X-MBX-APIKEY": request.api_key})
        with connection.getresponse() as response:
            body = response.read(MAX_ACCOUNT_BODY_BYTES + 1)
            if len(body) <= MAX_ACCOUNT_BODY_BYTES and response.length:
                raise http.client.IncompleteRead(b"")
            return AccountHTTPResponse(response.status, body)
    finally:
        connection.close()


def _monotonic_ms() -> int:
    return monotonic_ns() // 1_000_000


def _wall_ms() -> int:
    return time_ns() // 1_000_000


@dataclass(frozen=True, slots=True)
class _ClockReading:
    monotonic: int
    wall: int

    def elapsed_since(self, earlier: "_ClockReading") -> int:
        elapsed = self.monotonic - earlier.monotonic
        wall_elapsed = self.wall - earlier.wall
        if elapsed < 0 or wall_elapsed < 0 or abs(wall_elapsed - elapsed) > _CLOCK_TOLERANCE_MS:
            raise _OperationFailure(PrivateAccountReason.CLOCK_UNCERTAIN)
        return elapsed


def _unique_object(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result: dict[str, object] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate JSON member")
        result[key] = value
    return result


def _invalid_constant(_: str) -> None:
    raise ValueError("invalid JSON constant")


def _parse_response[Result: (AccountReadResult, CommissionReadResult)](
    result: Result, response: AccountHTTPResponse,
) -> Result:
    reason = PrivateAccountReason
    if type(response) is not AccountHTTPResponse:
        return replace(result, reason=reason.INVALID_SCHEMA)
    status = response.status
    if type(status) is not int or not 100 <= status <= 599:
        return replace(result, reason=reason.HTTP_ERROR)
    result = replace(result, http_status=status)
    if 300 <= status < 400:
        return replace(result, reason=reason.REDIRECT_PROHIBITED)
    http_failure = reason.RATE_LIMIT if status in (418, 429) else reason.HTTP_ERROR
    if type(response.body) is not bytes:
        return replace(result, reason=reason.INVALID_SCHEMA)
    if len(response.body) > MAX_ACCOUNT_BODY_BYTES:
        return replace(result, reason=reason.BODY_TOO_LARGE)
    try:
        payload = json.loads(
            response.body.decode("utf-8"), object_pairs_hook=_unique_object,
            parse_constant=_invalid_constant, parse_float=Decimal,
        )
    except UnicodeDecodeError:
        return replace(result, reason=reason.INVALID_ENCODING if status == 200 else http_failure)
    except (ValueError, ArithmeticError, RecursionError):
        return replace(result, reason=reason.INVALID_JSON if status == 200 else http_failure)

    if type(payload) is dict and "code" in payload:
        code = payload["code"]
        if type(code) is not int or not -(2**31) <= code < 0 or type(payload.get("msg")) is not str:
            return replace(result, reason=reason.INVALID_SCHEMA if status == 200 else http_failure)
        if http_failure is reason.RATE_LIMIT:
            return replace(result, reason=http_failure, binance_code=code)
        return replace(result, binance_code=code, reason=(
            reason.BINANCE_AUTH_ERROR if code in _AUTH_CODES else reason.BINANCE_ERROR
        ))
    if status != 200:
        return replace(result, reason=http_failure)
    if isinstance(result, CommissionReadResult):
        try:
            schedule = parse_commission_schedule(
                payload, expected_symbol=_COMMISSION_SYMBOL, provenance=CommissionProvenance.RETRIEVAL_UNVERIFIED,
            )
        except CommissionParseError as error:
            return replace(result, reason=reason.INVALID_SCHEMA, parse_reason=error.reason)
        return replace(result, reason=reason.READY, schedule=schedule)
    try:
        account = parse_account(payload)
    except AccountParseError as error:
        return replace(
            result,
            reason=reason.INVALID_BALANCE if error.reason is AccountParseReason.INVALID_BALANCE else reason.INVALID_SCHEMA,
            balance_diagnostic=error.balance_diagnostic,
        )
    return replace(result, reason=reason.READY, account=account)


def _valid_scope(authorization: object, scope: AccountReadAuthorization | CommissionReadAuthorization) -> bool:
    if type(authorization) is not type(scope):
        return False
    for name in scope.__dataclass_fields__:
        expected = getattr(scope, name)
        actual = getattr(authorization, name)
        if type(actual) is not type(expected) or actual != expected:
            return False
    return True


class BinanceDemoPrivateClient:
    """Authorize a single Demo read without retaining credentials."""

    def __init__(
        self, *, credential_loader: Callable[[], DemoCredentials],
        public_time_client: BinancePublicClient, transport: AccountTransport = _https_transport,
        monotonic_ms: Callable[[], int] = _monotonic_ms, wall_ms: Callable[[], int] = _wall_ms,
    ) -> None:
        self._load_credentials = credential_loader
        self._public_time = public_time_client
        self._transport = transport
        self._monotonic_ms = monotonic_ms
        self._wall_ms = wall_ms

    def _read_clock(self) -> _ClockReading:
        monotonic, wall = self._monotonic_ms(), self._wall_ms()
        if type(monotonic) is not int or monotonic < 0 or type(wall) is not int or wall <= 0:
            raise _OperationFailure(PrivateAccountReason.CLOCK_UNCERTAIN)
        return _ClockReading(monotonic, wall)

    def _validate_environment(self) -> None:
        if (
            type(self._public_time) is not BinancePublicClient
            or self._public_time.environment is not PublicEnvironment.DEMO_PUBLIC
        ):
            raise _OperationFailure(PrivateAccountReason.INVALID_ENVIRONMENT)

    def get_account(self, *, authorization: AccountReadAuthorization | None = None) -> AccountReadResult:
        reason = PrivateAccountReason
        if authorization is None:
            return AccountReadResult(reason.AUTHORIZATION_MISSING)
        if not _valid_scope(authorization, _APPROVED_SCOPE):
            return AccountReadResult(reason.AUTHORIZATION_SCOPE_MISMATCH)
        return self._read(AccountReadResult(reason.INTERNAL_ERROR))

    def get_commission(
        self, *, symbol: str = _COMMISSION_SYMBOL, authorization: CommissionReadAuthorization | None = None,
    ) -> CommissionReadResult:
        reason = PrivateAccountReason
        if authorization is None:
            return CommissionReadResult(reason.AUTHORIZATION_MISSING)
        if type(symbol) is not str or symbol != _COMMISSION_SYMBOL or not _valid_scope(
            authorization, _APPROVED_COMMISSION_SCOPE,
        ):
            return CommissionReadResult(reason.AUTHORIZATION_SCOPE_MISMATCH)
        return self._read(CommissionReadResult(reason.INTERNAL_ERROR))

    def _read[Result: (AccountReadResult, CommissionReadResult)](self, result: Result) -> Result:
        reason = PrivateAccountReason
        commission = isinstance(result, CommissionReadResult)
        try:
            self._validate_environment()
            result = replace(result, credential_status=CredentialStatus.FAILED)
            try:
                credentials = self._load_credentials()
            except CredentialLoadError as error:
                return replace(result, reason=(
                    reason.UNSUPPORTED_METHOD if error.reason is CredentialLoadReason.UNSUPPORTED_METHOD
                    else reason.INVALID_CREDENTIALS
                ))
            if type(credentials) is not DemoCredentials or credentials.origin != DEMO_PRIVATE_ORIGIN:
                return replace(result, reason=reason.INVALID_CREDENTIALS)
            if credentials.method is not AuthenticationMethod.HMAC_SHA256:
                return replace(result, reason=reason.UNSUPPORTED_METHOD)
            if not credentials.api_key.isascii() or not credentials.api_key.isprintable():
                return replace(result, reason=reason.INVALID_CREDENTIALS)
            result = replace(result, credential_status=CredentialStatus.LOADED)
            self._validate_environment()
            start = self._read_clock()
            result = replace(result, public_time_attempts=1)
            try:
                server_time = self._public_time.get_server_time()
            except PublicAPIError as error:
                return replace(result, reason=(
                    reason.INVALID_TIME_REFERENCE if error.reason is ErrorReason.INVALID_SCHEMA
                    else reason.TIME_ACQUISITION_FAILURE
                ))
            end = self._read_clock()
            if isinstance(result, CommissionReadResult):
                result = replace(result, public_time_validated=True)
            self._validate_environment()
            if type(server_time) is not int or not 1_483_228_800_000 <= server_time < 4_102_444_800_000:
                return replace(result, reason=reason.INVALID_TIME_REFERENCE)
            timing = AccountTiming(start.monotonic, end.monotonic, server_time, end.monotonic - start.monotonic)
            result = replace(result, timing=timing)
            if end.elapsed_since(start) > _MAX_RTT_MS:
                return replace(result, reason=reason.CLOCK_UNCERTAIN)

            signing = self._read_clock()
            age = signing.elapsed_since(end)
            timestamp = server_time + age - _PROJECTION_MARGIN_MS
            result = replace(result, timing=replace(timing, sign_sample_age_ms=age))
            if age > _MAX_AGE_MS:
                return replace(result, reason=reason.TIMESTAMP_STALE)
            try:
                parameters = (("symbol", _COMMISSION_SYMBOL),) if commission else ()
                signed = HmacSha256Signer(credentials).sign(parameters, timestamp_ms=timestamp)
            except AuthenticationError:
                return replace(result, reason=reason.SIGNING_FAILURE)

            last_reading = signing

            def before_send() -> None:
                nonlocal result, last_reading
                now = self._read_clock()
                now.elapsed_since(last_reading)
                last_reading = now
                age_at_send = now.elapsed_since(end)
                lower = server_time + age_at_send - _PROJECTION_MARGIN_MS
                upper = server_time + now.elapsed_since(start) + _PROJECTION_MARGIN_MS
                result = replace(result, timing=replace(
                    result.timing, dispatch_sample_age_ms=age_at_send,
                    projected_lower_ms=lower, projected_upper_ms=upper,
                ))
                if age_at_send > _MAX_AGE_MS:
                    raise _OperationFailure(reason.TIMESTAMP_STALE)
                if timestamp >= lower + 1000 or upper - timestamp + _RESERVE_MS > MAX_RECV_WINDOW_MS:
                    raise _OperationFailure(reason.INSUFFICIENT_TIMING_BUDGET)

            request_type = CommissionRequest if commission else AccountRequest
            request = request_type(signed.query_string, credentials.api_key)
            before_send()
            result = replace(result, private_attempts=1)
            response = self._transport(request, before_send)
            return _parse_response(result, response)
        except _OperationFailure as error:
            return replace(result, reason=error.reason)
        except ssl.SSLError:
            return replace(result, reason=reason.TLS_FAILURE)
        except TimeoutError:
            return replace(result, reason=reason.TIMEOUT)
        except (OSError, http.client.HTTPException):
            return replace(result, reason=reason.CONNECTION_FAILURE)
        except Exception:
            return replace(result, reason=reason.INTERNAL_ERROR)
