"""Anonymous Binance Spot reads with a fixed environment and endpoint allowlist."""

import http.client
import json
import re
import ssl
import sys
from collections.abc import Mapping
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol, cast
from urllib.parse import urlencode, urlsplit

from .binance_klines import INTERVAL_MS, Candle, CandleSchemaError, parse_klines
from .binance_symbols import SymbolInfo, SymbolSchemaError, parse_exchange_info


class PublicEnvironment(StrEnum):
    PRODUCTION_PUBLIC = "PRODUCTION_PUBLIC"
    DEMO_PUBLIC = "DEMO_PUBLIC"


_ORIGINS = {
    PublicEnvironment.PRODUCTION_PUBLIC: "https://data-api.binance.vision",
    PublicEnvironment.DEMO_PUBLIC: "https://demo-api.binance.com",
}
_PING = "/api/v3/ping"
_TIME = "/api/v3/time"
_EXCHANGE_INFO = "/api/v3/exchangeInfo?symbol=BTCUSDT"
_KLINES = "/api/v3/klines"
_ENDPOINTS = frozenset({_PING, _TIME, _EXCHANGE_INFO})
_ALLOWED_URLS = frozenset(
    origin + path for origin in _ORIGINS.values() for path in _ENDPOINTS
)
_MAX_BODY_BYTES = 64 * 1024
_MAX_KLINE_BODY_BYTES = 256 * 1024
_MAX_REQUEST_TIME_MS = 9_999_999_999_999
_KLINE_TARGET = re.compile(
    re.escape(_KLINES) + r"\?symbol=BTCUSDT&interval=(?P<interval>"
    + "|".join(INTERVAL_MS)
    + r")&limit=(?P<limit>[1-9][0-9]{0,2}|1000)"
    + r"(?:&startTime=(?P<start>0|[1-9][0-9]{0,12}))?"
    + r"(?:&endTime=(?P<end>0|[1-9][0-9]{0,12}))?"
)


def _kline_target(endpoint: str) -> re.Match[str] | None:
    match = _KLINE_TARGET.fullmatch(endpoint)
    if match and match["start"] is not None and match["end"] is not None:
        if int(match["start"]) > int(match["end"]):
            return None
    return match


class ErrorReason(StrEnum):
    INVALID_ENVIRONMENT = "invalid_environment"
    INVALID_ENDPOINT = "invalid_endpoint"
    INVALID_SYMBOL = "invalid_symbol"
    INVALID_INTERVAL = "invalid_interval"
    INVALID_PARAMETER = "invalid_parameter"
    INVALID_TIMEOUT = "invalid_timeout"
    CONNECTION_FAILURE = "connection_failure"
    TIMEOUT = "timeout"
    INVALID_HTTP_RESPONSE = "invalid_http_response"
    INVALID_JSON = "invalid_json"
    INVALID_SCHEMA = "invalid_schema"
    HTTP_CLIENT_ERROR = "http_client_error"
    HTTP_SERVER_ERROR = "http_server_error"
    BINANCE_ERROR = "binance_error"
    RATE_LIMIT = "rate_limit"
    IP_BAN = "ip_ban"


class PublicAPIError(Exception):
    def __init__(
        self,
        reason: ErrorReason,
        *,
        environment: PublicEnvironment | None = None,
        endpoint: str | None = None,
        status: int | None = None,
        binance_code: int | None = None,
        weight_headers: Mapping[str, str] | None = None,
        retry_after: str | None = None,
    ) -> None:
        super().__init__(reason.value)
        self.reason = reason
        self.environment = environment
        self.endpoint = endpoint
        self.status = status
        self.binance_code = binance_code
        self.weight_headers = dict(weight_headers or {})
        self.retry_after = retry_after


@dataclass(frozen=True)
class HTTPResponse:
    status: int
    headers: Mapping[str, str]
    body: bytes


class HTTPTransport(Protocol):
    def __call__(
        self, *, method: str, url: str, headers: Mapping[str, str], timeout: float
    ) -> HTTPResponse: ...


def _https_transport(
    *, method: str, url: str, headers: Mapping[str, str], timeout: float
) -> HTTPResponse:
    """Perform one direct HTTPS request without proxy or redirect handling."""
    try:
        target = urlsplit(url)
    except ValueError:
        raise PublicAPIError(ErrorReason.INVALID_ENDPOINT) from None
    request_target = target.path + ("?" + target.query if target.query else "")
    kline_target = _kline_target(request_target)
    is_allowed_kline = kline_target is not None and any(
        url == origin + request_target for origin in _ORIGINS.values()
    )
    if method != "GET" or (url not in _ALLOWED_URLS and not is_allowed_kline):
        raise PublicAPIError(ErrorReason.INVALID_ENDPOINT)

    body_limit = _MAX_KLINE_BODY_BYTES if is_allowed_kline else _MAX_BODY_BYTES
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    context.load_default_certs()
    connection = http.client.HTTPSConnection(
        target.hostname, timeout=timeout, context=context
    )
    try:
        connection.request(method, request_target, headers=dict(headers))
        with connection.getresponse() as response:
            body = response.read(body_limit + 1)
            if len(body) <= body_limit and response.length:
                raise http.client.IncompleteRead(b"")
            return HTTPResponse(response.status, dict(response.getheaders()), body)
    finally:
        connection.close()


def _parse_json(body: bytes) -> object:
    def reject_constant(value: str) -> None:
        raise ValueError("Non-JSON numeric constant")

    return json.loads(body.decode("utf-8"), parse_constant=reject_constant)


def _http_error(status: int) -> ErrorReason | None:
    if status == 200:
        return None
    if status == 429:
        return ErrorReason.RATE_LIMIT
    if status == 418:
        return ErrorReason.IP_BAN
    if 400 <= status < 500:
        return ErrorReason.HTTP_CLIENT_ERROR
    if 500 <= status < 600:
        return ErrorReason.HTTP_SERVER_ERROR
    return ErrorReason.INVALID_HTTP_RESPONSE


def _validate_response(
    response: HTTPResponse, environment: PublicEnvironment, endpoint: str
) -> int | SymbolInfo | tuple[Candle, ...] | None:
    status = response.status
    status = status if type(status) is int and 100 <= status <= 599 else None
    headers = {name.lower(): value.strip() for name, value in response.headers.items()}
    weights = {
        name: value
        for name, value in headers.items()
        if re.fullmatch(r"x-mbx-used-weight(?:-[0-9]{1,8}[smhd])?", name)
        and re.fullmatch(r"[0-9]{1,20}", value)
    }
    retry_after = headers.get("retry-after", "")
    metadata = {
        "environment": environment,
        "endpoint": endpoint,
        "status": status,
        "weight_headers": weights,
        "retry_after": retry_after if re.fullmatch(r"[0-9]{1,20}", retry_after) else None,
    }

    reason = _http_error(status) if status is not None else ErrorReason.INVALID_HTTP_RESPONSE
    kline_target = _kline_target(endpoint)
    body_limit = _MAX_KLINE_BODY_BYTES if kline_target else _MAX_BODY_BYTES
    if len(response.body) > body_limit:
        raise PublicAPIError(reason or ErrorReason.INVALID_HTTP_RESPONSE, **metadata)

    try:
        payload = _parse_json(response.body)
    except (ValueError, RecursionError):
        raise PublicAPIError(reason or ErrorReason.INVALID_JSON, **metadata) from None

    binance_code = None
    if isinstance(payload, dict) and isinstance(payload.get("msg"), str):
        code = payload.get("code")
        if type(code) is int:
            binance_code = code

    if reason is not None or binance_code is not None:
        raise PublicAPIError(
            reason or ErrorReason.BINANCE_ERROR, binance_code=binance_code, **metadata
        )

    if endpoint == _PING and payload == {}:
        return None
    if endpoint == _TIME and isinstance(payload, dict):
        server_time = payload.get("serverTime")
        if type(server_time) is int and server_time > 0:
            return server_time
    if endpoint == _EXCHANGE_INFO:
        try:
            return parse_exchange_info(payload, environment)
        except SymbolSchemaError:
            raise PublicAPIError(ErrorReason.INVALID_SCHEMA, **metadata) from None
    if kline_target:
        try:
            return parse_klines(
                payload, environment, kline_target["interval"], int(kline_target["limit"])
            )
        except CandleSchemaError:
            raise PublicAPIError(ErrorReason.INVALID_SCHEMA, **metadata) from None
    raise PublicAPIError(ErrorReason.INVALID_SCHEMA, **metadata)


class BinancePublicClient:
    """Read public Spot data. Defaults to PRODUCTION_PUBLIC with a 5 s timeout."""

    def __init__(
        self,
        environment: PublicEnvironment | str = PublicEnvironment.PRODUCTION_PUBLIC,
        *,
        timeout: float = 5.0,
        transport: HTTPTransport = _https_transport,
    ) -> None:
        try:
            self._environment = PublicEnvironment(environment)
        except (ValueError, TypeError):
            raise PublicAPIError(ErrorReason.INVALID_ENVIRONMENT) from None
        if type(timeout) not in (int, float) or not 0 < timeout <= sys.float_info.max:
            raise PublicAPIError(ErrorReason.INVALID_TIMEOUT, environment=self.environment)
        self._timeout = float(timeout)
        self._transport = transport

    @property
    def environment(self) -> PublicEnvironment:
        return self._environment

    def ping(self) -> None:
        """Return None after validating the documented empty JSON object."""
        self._get(_PING)

    def get_server_time(self) -> int:
        """Return the serverTime integer as supplied by the ms REST contract."""
        return cast(int, self._get(_TIME))

    def get_exchange_info(self, symbol: str = "BTCUSDT") -> SymbolInfo:
        """Retrieve the single BTCUSDT symbol from this client's environment."""
        if type(symbol) is not str or symbol != "BTCUSDT":
            raise PublicAPIError(
                ErrorReason.INVALID_SYMBOL,
                environment=self.environment,
                endpoint=_EXCHANGE_INFO,
            )
        return cast(SymbolInfo, self._get(_EXCHANGE_INFO))

    def get_klines(
        self,
        symbol: str = "BTCUSDT",
        interval: str = "4h",
        limit: int = 200,
        start_time_ms: int | None = None,
        end_time_ms: int | None = None,
    ) -> tuple[Candle, ...]:
        """Retrieve one UTC page of BTCUSDT candles, defaulting to 200 H4 bars."""
        metadata = {"environment": self.environment, "endpoint": _KLINES}
        if type(symbol) is not str or symbol != "BTCUSDT":
            raise PublicAPIError(ErrorReason.INVALID_SYMBOL, **metadata)
        if type(interval) is not str or interval not in INTERVAL_MS:
            raise PublicAPIError(ErrorReason.INVALID_INTERVAL, **metadata)
        if type(limit) is not int or not 1 <= limit <= 1000:
            raise PublicAPIError(ErrorReason.INVALID_PARAMETER, **metadata)

        query: dict[str, str | int] = {"symbol": symbol, "interval": interval, "limit": limit}
        for name, value in (("startTime", start_time_ms), ("endTime", end_time_ms)):
            if value is None:
                continue
            if type(value) is not int or not 0 <= value <= _MAX_REQUEST_TIME_MS:
                raise PublicAPIError(ErrorReason.INVALID_PARAMETER, **metadata)
            query[name] = value
        if start_time_ms is not None and end_time_ms is not None and start_time_ms > end_time_ms:
            raise PublicAPIError(ErrorReason.INVALID_PARAMETER, **metadata)
        return cast(tuple[Candle, ...], self._get(_KLINES + "?" + urlencode(query)))

    def _get(self, endpoint: str) -> int | SymbolInfo | tuple[Candle, ...] | None:
        if endpoint not in _ENDPOINTS and _kline_target(endpoint) is None:
            raise PublicAPIError(ErrorReason.INVALID_ENDPOINT, environment=self.environment)

        try:
            response = self._transport(
                method="GET",
                url=_ORIGINS[self.environment] + endpoint,
                headers={"Accept": "application/json", "Accept-Encoding": "identity"},
                timeout=self._timeout,
            )
        except TimeoutError:
            reason = ErrorReason.TIMEOUT
        except http.client.HTTPException:
            reason = ErrorReason.INVALID_HTTP_RESPONSE
        except OSError:
            reason = ErrorReason.CONNECTION_FAILURE
        else:
            return _validate_response(response, self.environment, endpoint)

        raise PublicAPIError(reason, environment=self.environment, endpoint=endpoint)
