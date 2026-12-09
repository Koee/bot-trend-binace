import http.client
import importlib
import json
import socket
from contextlib import nullcontext
from unittest.mock import Mock

import pytest

from trading_bot.providers import binance_public as api


@pytest.fixture(autouse=True)
def block_network(monkeypatch):
    def forbidden(*args, **kwargs):
        pytest.fail("Offline test attempted network access")

    monkeypatch.setattr(socket, "getaddrinfo", forbidden)
    monkeypatch.setattr(socket.socket, "connect", forbidden)
    monkeypatch.setattr(socket.socket, "connect_ex", forbidden)


@pytest.mark.parametrize(
    ("environment", "origin"),
    [
        ("PRODUCTION_PUBLIC", "https://data-api.binance.vision"),
        ("DEMO_PUBLIC", "https://demo-api.binance.com"),
    ],
)
def test_ping(environment, origin):
    transport = Mock(return_value=api.HTTPResponse(200, {}, b"{}"))
    client = api.BinancePublicClient(environment, timeout=1.25, transport=transport)
    transport.assert_not_called()
    assert client.environment == environment
    assert client.ping() is None
    transport.assert_called_once_with(
        method="GET",
        url=origin + "/api/v3/ping",
        headers={"Accept": "application/json", "Accept-Encoding": "identity"},
        timeout=1.25,
    )


def test_server_time_and_default_environment():
    transport = Mock(return_value=api.HTTPResponse(200, {}, b'{"serverTime":1796342400123}'))
    client = api.BinancePublicClient(transport=transport)
    assert client.environment is api.PublicEnvironment.PRODUCTION_PUBLIC
    assert client.get_server_time() == 1796342400123
    transport.assert_called_once_with(
        method="GET",
        url="https://data-api.binance.vision/api/v3/time",
        headers={"Accept": "application/json", "Accept-Encoding": "identity"},
        timeout=5.0,
    )


@pytest.mark.parametrize(
    "environment",
    [
        "https://other.example",
        "http://data-api.binance.vision",
        "https://user:pass@data-api.binance.vision",
        "https://data-api.binance.vision:443",
        "https://data-api.binance.vision?x=1",
        "https://data-api.binance.vision#frag",
        "https://data-api.binance.vision/api",
        "https://api.binance.com",
        "https://testnet.binance.vision",
        None,
    ],
)
def test_reject_environment(environment):
    transport = Mock()
    with pytest.raises(api.PublicAPIError) as caught:
        api.BinancePublicClient(environment, transport=transport)
    assert caught.value.reason is api.ErrorReason.INVALID_ENVIRONMENT
    assert str(caught.value) == "invalid_environment"
    transport.assert_not_called()


@pytest.mark.parametrize("timeout", [0, -1, True, "5", float("inf"), float("nan")])
def test_invalid_timeout(timeout):
    with pytest.raises(api.PublicAPIError) as caught:
        api.BinancePublicClient(timeout=timeout)
    assert caught.value.reason is api.ErrorReason.INVALID_TIMEOUT


@pytest.mark.parametrize(
    "endpoint", ["/api/v3/account", "/api/v3/ping?x=1", "/api/api/v3/ping", "//evil.test"]
)
def test_reject_endpoint(endpoint):
    transport = Mock()
    client = api.BinancePublicClient(transport=transport)
    with pytest.raises(api.PublicAPIError) as caught:
        client._get(endpoint)
    assert caught.value.reason is api.ErrorReason.INVALID_ENDPOINT
    transport.assert_not_called()


@pytest.mark.parametrize("body", [b"{}", b'{"serverTime":null}', b'{"serverTime":"123"}',
                                 b'{"serverTime":true}', b'{"serverTime":123.0}',
                                 b'{"serverTime":0}', b'{"serverTime":-1}', b"[]"])
def test_invalid_time_schema(body):
    transport = Mock(return_value=api.HTTPResponse(200, {}, body))
    with pytest.raises(api.PublicAPIError) as caught:
        api.BinancePublicClient(transport=transport).get_server_time()
    assert caught.value.reason is api.ErrorReason.INVALID_SCHEMA
    transport.assert_called_once()


@pytest.mark.parametrize(
    ("body", "reason"),
    [
        (b"not JSON", "INVALID_JSON"),
        (b"\xff", "INVALID_JSON"),
        (b'{"x":NaN}', "INVALID_JSON"),
        (b"[]", "INVALID_SCHEMA"),
        (b'{"ok":true}', "INVALID_SCHEMA"),
        (b" " * (64 * 1024 + 1), "INVALID_HTTP_RESPONSE"),
        (b'{"code":-1000,"msg":"private payload"}', "BINANCE_ERROR"),
    ],
)
def test_invalid_ping(body, reason):
    transport = Mock(return_value=api.HTTPResponse(200, {}, body))
    with pytest.raises(api.PublicAPIError) as caught:
        api.BinancePublicClient(transport=transport).ping()
    assert caught.value.reason is api.ErrorReason[reason]
    assert caught.value.binance_code == (-1000 if reason == "BINANCE_ERROR" else None)
    assert "private payload" not in str(caught.value)
    transport.assert_called_once()


@pytest.mark.parametrize(
    ("status", "reason"),
    [
        (302, "INVALID_HTTP_RESPONSE"),
        (400, "HTTP_CLIENT_ERROR"),
        (403, "HTTP_CLIENT_ERROR"),
        (418, "IP_BAN"),
        (429, "RATE_LIMIT"),
        (503, "HTTP_SERVER_ERROR"),
    ],
)
def test_http_errors_preserve_safe_metadata_without_retry(status, reason):
    transport = Mock(
        return_value=api.HTTPResponse(
            status,
            {
                "rEtRy-AfTeR": "42",
                "X-MBX-USED-WEIGHT-1M": "17",
                "x-mbx-used-weight-1S": "3",
                "Location": "https://other.example/private",
            },
            b'{"code":-1003,"msg":"private payload"}',
        )
    )
    client = api.BinancePublicClient("DEMO_PUBLIC", transport=transport)
    with pytest.raises(api.PublicAPIError) as caught:
        client.ping()
    error = caught.value
    assert error.reason is api.ErrorReason[reason]
    assert error.environment is api.PublicEnvironment.DEMO_PUBLIC
    assert error.endpoint == "/api/v3/ping"
    assert error.status == status
    assert error.binance_code == -1003
    assert error.retry_after == "42"
    assert error.weight_headers == {"x-mbx-used-weight-1m": "17", "x-mbx-used-weight-1s": "3"}
    assert str(error) == error.reason.value
    transport.assert_called_once()
    assert transport.call_args.kwargs["url"] == "https://demo-api.binance.com/api/v3/ping"


@pytest.mark.parametrize(
    ("failure", "reason"),
    [
        (ConnectionRefusedError("private detail"), "CONNECTION_FAILURE"),
        (TimeoutError("private detail"), "TIMEOUT"),
        (http.client.BadStatusLine("private detail"), "INVALID_HTTP_RESPONSE"),
    ],
)
def test_transport_failure(failure, reason):
    transport = Mock(side_effect=failure)
    with pytest.raises(api.PublicAPIError) as caught:
        api.BinancePublicClient(transport=transport).ping()
    assert str(caught.value) == api.ErrorReason[reason].value
    assert caught.value.__context__ is None
    transport.assert_called_once()


def test_import_and_construction_do_not_open_transport():
    # The autouse fixture blocks DNS and sockets during both operations.
    importlib.reload(api)
    assert api.BinancePublicClient().environment == "PRODUCTION_PUBLIC"


def test_default_transport_uses_verified_tls_bounded_read_and_no_redirect(monkeypatch):
    response = Mock(status=302, length=0)
    response.read.return_value = b"{}"
    response.getheaders.return_value = [("Location", "https://other.example")]
    connection = Mock()
    connection.getresponse.return_value = nullcontext(response)
    create_connection = Mock(return_value=connection)
    monkeypatch.setattr(http.client, "HTTPSConnection", create_connection)

    with pytest.raises(api.PublicAPIError) as caught:
        api.BinancePublicClient(timeout=2).ping()

    assert caught.value.reason is api.ErrorReason.INVALID_HTTP_RESPONSE
    create_connection.assert_called_once()
    assert create_connection.call_args.args == ("data-api.binance.vision",)
    assert create_connection.call_args.kwargs["timeout"] == 2
    context = create_connection.call_args.kwargs["context"]
    assert context.check_hostname
    assert context.verify_mode == api.ssl.CERT_REQUIRED
    connection.request.assert_called_once_with(
        "GET", "/api/v3/ping", headers={"Accept": "application/json", "Accept-Encoding": "identity"}
    )
    response.read.assert_called_once_with(64 * 1024 + 1)
    connection.close.assert_called_once()


def synthetic_klines(count, duration=14_400_000):
    # Synthetic fixed-width values, independent of any observed market response.
    first_open = 1_796_342_400_000
    return [
        [
            opened, "90123.00000000", "91000.00000000", "90000.00000000",
            "90500.00000000", "1234.56000000", opened + duration - 1,
            "111720000.00000000", 123456, "617.28000000", "55860000.00000000", "0",
        ]
        for opened in range(first_open, first_open + count * duration, duration)
    ]


@pytest.mark.parametrize(("environment", "host", "interval", "duration"), [
    ("PRODUCTION_PUBLIC", "data-api.binance.vision", "4h", 14_400_000),
    ("DEMO_PUBLIC", "demo-api.binance.com", "1h", 3_600_000),
    ("PRODUCTION_PUBLIC", "data-api.binance.vision", "15m", 900_000),
    ("DEMO_PUBLIC", "demo-api.binance.com", "5m", 300_000),
])
def test_klines_request_and_provenance(environment, host, interval, duration):
    body = json.dumps(synthetic_klines(1, duration)).encode()
    transport = Mock(return_value=api.HTTPResponse(200, {}, body))
    client = api.BinancePublicClient(environment, transport=transport)
    transport.assert_not_called()
    candle, = client.get_klines(interval=interval)
    assert candle.environment is client.environment
    assert (candle.symbol, candle.interval) == ("BTCUSDT", interval)
    transport.assert_called_once_with(
        method="GET",
        url=f"https://{host}/api/v3/klines?symbol=BTCUSDT&interval={interval}&limit=200",
        headers={"Accept": "application/json", "Accept-Encoding": "identity"},
        timeout=5.0,
    )


@pytest.mark.parametrize(("kwargs", "query_tail"), [
    ({}, "limit=200"),
    ({"limit": 1, "start_time_ms": 0}, "limit=1&startTime=0"),
    ({"end_time_ms": 1796356800000}, "limit=200&endTime=1796356800000"),
    ({"limit": 1000, "start_time_ms": 1796342400000, "end_time_ms": 1796356800000},
     "limit=1000&startTime=1796342400000&endTime=1796356800000"),
])
def test_kline_bounds_and_default(kwargs, query_tail):
    transport = Mock(return_value=api.HTTPResponse(200, {}, b"[]"))
    assert api.BinancePublicClient(transport=transport).get_klines(**kwargs) == ()
    transport.assert_called_once()
    assert transport.call_args.kwargs["url"] == (
        "https://data-api.binance.vision/api/v3/klines?symbol=BTCUSDT&interval=4h&" + query_tail
    )


@pytest.mark.parametrize(("kwargs", "reason"), [
    ({"symbol": "ETHUSDT"}, "INVALID_SYMBOL"),
    ({"symbol": "BTCUSDT&limit=1000"}, "INVALID_SYMBOL"),
    ({"interval": "1d"}, "INVALID_INTERVAL"),
    ({"interval": "4h&timeZone=8"}, "INVALID_INTERVAL"),
    ({"interval": []}, "INVALID_INTERVAL"),
    ({"limit": 0}, "INVALID_PARAMETER"),
    ({"limit": 1001}, "INVALID_PARAMETER"),
    ({"limit": True}, "INVALID_PARAMETER"),
    ({"limit": 1.0}, "INVALID_PARAMETER"),
    ({"limit": "200"}, "INVALID_PARAMETER"),
    ({"start_time_ms": -1}, "INVALID_PARAMETER"),
    ({"end_time_ms": True}, "INVALID_PARAMETER"),
    ({"start_time_ms": 1.0}, "INVALID_PARAMETER"),
    ({"start_time_ms": "0&symbol=ETHUSDT"}, "INVALID_PARAMETER"),
    ({"start_time_ms": 1796342400000000}, "INVALID_PARAMETER"),
    ({"start_time_ms": 1796356800000, "end_time_ms": 1796342400000}, "INVALID_PARAMETER"),
])
def test_invalid_kline_arguments_never_invoke_transport(kwargs, reason):
    transport = Mock()
    with pytest.raises(api.PublicAPIError) as caught:
        api.BinancePublicClient(transport=transport).get_klines(**kwargs)
    assert caught.value.reason is api.ErrorReason[reason]
    transport.assert_not_called()


@pytest.mark.parametrize("endpoint", [
    "/api/v3/klines",
    "/api/v3/klines?symbol=BTCUSDT&interval=4h&limit=2&timeZone=8",
    "/api/v3/klines?symbol=BTCUSDT&interval=4h&limit=2&symbol=ETHUSDT",
    "/api/v3/klines?symbol=BTCUSDT&interval=4h&limit=2#fragment",
    "/api/v3/klines?symbol=BTCUSDT&interval=4h&limit=2&startTime=2&endTime=1",
])
def test_kline_target_allowlist_before_transport(endpoint):
    transport = Mock()
    with pytest.raises(api.PublicAPIError) as caught:
        api.BinancePublicClient(transport=transport)._get(endpoint)
    assert caught.value.reason is api.ErrorReason.INVALID_ENDPOINT
    transport.assert_not_called()


@pytest.mark.parametrize(("status", "body", "reason"), [
    (200, b"{}", "INVALID_SCHEMA"),
    (200, b"not json", "INVALID_JSON"),
    (302, b"{}", "INVALID_HTTP_RESPONSE"),
    (429, b'{"code":-1003,"msg":"rate limit"}', "RATE_LIMIT"),
    (503, b"{}", "HTTP_SERVER_ERROR"),
])
def test_klines_failure_never_retries_or_falls_back(status, body, reason):
    transport = Mock(return_value=api.HTTPResponse(status, {}, body))
    client = api.BinancePublicClient("DEMO_PUBLIC", transport=transport)
    with pytest.raises(api.PublicAPIError) as caught:
        client.get_klines()
    assert caught.value.reason is api.ErrorReason[reason]
    assert caught.value.status == status
    transport.assert_called_once()
    assert transport.call_args.kwargs["url"].startswith("https://demo-api.binance.com/")


@pytest.mark.parametrize("count", [200, 1000])
def test_synthetic_kline_pages_fit_endpoint_cap(count):
    body = json.dumps(synthetic_klines(count), separators=(",", ":")).encode()
    assert len(body) == 181 * count + 1
    transport = Mock(return_value=api.HTTPResponse(200, {}, body))
    assert len(api.BinancePublicClient(transport=transport).get_klines(limit=count)) == count
    transport.assert_called_once()


@pytest.mark.parametrize("delta", [-1, 0, 1])
def test_kline_body_size_boundaries(delta):
    size = 256 * 1024 + delta
    transport = Mock(return_value=api.HTTPResponse(200, {}, b"[]" + b" " * (size - 2)))
    client = api.BinancePublicClient(transport=transport)
    if delta <= 0:
        assert client.get_klines() == ()
    else:
        with pytest.raises(api.PublicAPIError) as caught:
            client.get_klines()
        assert caught.value.reason is api.ErrorReason.INVALID_HTTP_RESPONSE
    transport.assert_called_once()


def test_kline_default_transport_uses_bounded_read_and_exact_query(monkeypatch):
    response = Mock(status=200, length=0)
    response.read.return_value = b"[]"
    response.getheaders.return_value = []
    connection = Mock()
    connection.getresponse.return_value = nullcontext(response)
    connect = Mock(return_value=connection)
    monkeypatch.setattr(http.client, "HTTPSConnection", connect)

    client = api.BinancePublicClient()
    assert client.get_klines(limit=1, start_time_ms=0) == ()
    connect.assert_called_once()
    assert connect.call_args.args == ("data-api.binance.vision",)
    context = connect.call_args.kwargs["context"]
    assert context.check_hostname and context.verify_mode == api.ssl.CERT_REQUIRED
    connection.request.assert_called_once_with(
        "GET", "/api/v3/klines?symbol=BTCUSDT&interval=4h&limit=1&startTime=0",
        headers={"Accept": "application/json", "Accept-Encoding": "identity"},
    )
    response.read.assert_called_once_with(256 * 1024 + 1)
    connection.close.assert_called_once()


@pytest.mark.parametrize("url", [
    "http://data-api.binance.vision/api/v3/klines?symbol=BTCUSDT&interval=4h&limit=2",
    "https://data-api.binance.vision:443/api/v3/klines?symbol=BTCUSDT&interval=4h&limit=2",
    "https://someone@data-api.binance.vision/api/v3/klines?symbol=BTCUSDT&interval=4h&limit=2",
    "https://invalid.example/api/v3/klines?symbol=BTCUSDT&interval=4h&limit=2",
    "https://data-api.binance.vision/api/v3/klines?symbol=BTCUSDT&interval=4h&limit=2#",
])
def test_default_transport_rechecks_kline_origin(url):
    with pytest.raises(api.PublicAPIError) as caught:
        api._https_transport(method="GET", url=url, headers={}, timeout=1)
    assert caught.value.reason is api.ErrorReason.INVALID_ENDPOINT


@pytest.fixture
def synthetic_exchange_info():
    return b"""{
        "symbols": [{
            "symbol": "BTCUSDT", "baseAsset": "BTC", "quoteAsset": "USDT",
            "baseAssetPrecision": 7, "quoteAssetPrecision": 6,
            "status": "TRADING", "isSpotTradingAllowed": true,
            "orderTypes": ["LIMIT"], "filters": []
        }]
    }"""


@pytest.mark.parametrize(("environment", "host"), [
    ("PRODUCTION_PUBLIC", "data-api.binance.vision"),
    ("DEMO_PUBLIC", "demo-api.binance.com"),
])
def test_exchange_info_request(environment, host, synthetic_exchange_info):
    transport = Mock(return_value=api.HTTPResponse(200, {}, synthetic_exchange_info))
    client = api.BinancePublicClient(environment, timeout=2.5, transport=transport)
    result = client.get_exchange_info()
    assert result.symbol == "BTCUSDT"
    assert result.environment is client.environment
    transport.assert_called_once_with(
        method="GET",
        url=f"https://{host}/api/v3/exchangeInfo?symbol=BTCUSDT",
        headers={"Accept": "application/json", "Accept-Encoding": "identity"},
        timeout=2.5,
    )


@pytest.mark.parametrize("symbol", ["ETHUSDT", "btcusdt", "BTCUSDT&symbol=ETHUSDT", "BTCUSDT#x", None])
def test_exchange_info_rejects_symbol_before_transport(symbol):
    transport = Mock()
    with pytest.raises(api.PublicAPIError) as caught:
        api.BinancePublicClient(transport=transport).get_exchange_info(symbol)
    assert caught.value.reason is api.ErrorReason.INVALID_SYMBOL
    transport.assert_not_called()


@pytest.mark.parametrize("endpoint", [
    "/api/v3/exchangeInfo", "/api/v3/exchangeInfo?symbols=BTCUSDT",
    "/api/v3/exchangeInfo?symbol=BTCUSDT&permissions=SPOT",
    "/api/v3/exchangeInfo?symbol=BTCUSDT&symbol=BTCUSDT",
    "/api/v3/exchangeInfo?symbol=BTCUSDT#fragment",
])
def test_exchange_info_rejects_arbitrary_query(endpoint):
    transport = Mock()
    with pytest.raises(api.PublicAPIError) as caught:
        api.BinancePublicClient(transport=transport)._get(endpoint)
    assert caught.value.reason is api.ErrorReason.INVALID_ENDPOINT
    transport.assert_not_called()


@pytest.mark.parametrize(("status", "body", "reason"), [
    (200, b'{"symbols":[]}', "INVALID_SCHEMA"),
    (200, b'{"code":-1121,"msg":"invalid symbol"}', "BINANCE_ERROR"),
    (200, b" " * (64 * 1024 + 1), "INVALID_HTTP_RESPONSE"),
    (302, b'{}', "INVALID_HTTP_RESPONSE"),
    (503, b'{}', "HTTP_SERVER_ERROR"),
])
def test_exchange_info_failure_has_no_retry_or_fallback(status, body, reason):
    transport = Mock(return_value=api.HTTPResponse(
        status, {"X-MBX-USED-WEIGHT-1M": "20"}, body
    ))
    client = api.BinancePublicClient("DEMO_PUBLIC", transport=transport)
    with pytest.raises(api.PublicAPIError) as caught:
        client.get_exchange_info("BTCUSDT")
    assert caught.value.reason is api.ErrorReason[reason]
    assert caught.value.status == status
    assert caught.value.weight_headers == {"x-mbx-used-weight-1m": "20"}
    transport.assert_called_once()
    assert transport.call_args.kwargs["url"] == (
        "https://demo-api.binance.com/api/v3/exchangeInfo?symbol=BTCUSDT"
    )


def test_exchange_info_transport_sends_query(monkeypatch, synthetic_exchange_info):
    response = Mock(status=200, length=0)
    response.read.return_value = synthetic_exchange_info
    response.getheaders.return_value = []
    connection = Mock()
    connection.getresponse.return_value = nullcontext(response)
    monkeypatch.setattr(http.client, "HTTPSConnection", Mock(return_value=connection))
    assert api.BinancePublicClient().get_exchange_info().symbol == "BTCUSDT"
    connection.request.assert_called_once_with(
        "GET", "/api/v3/exchangeInfo?symbol=BTCUSDT",
        headers={"Accept": "application/json", "Accept-Encoding": "identity"},
    )
    response.read.assert_called_once_with(64 * 1024 + 1)
