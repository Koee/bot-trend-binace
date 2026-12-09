import builtins
import io
import json
import logging
import os
import runpy
import socket
import ssl
from dataclasses import replace
from decimal import Decimal
from pathlib import Path
from unittest.mock import MagicMock, Mock

import pytest

from trading_bot.market.commission_engine import (
    DiscountAssumptions, DiscountStatus, ExecutedTrade, LiquidityRole, TradeSide, estimate_commission,
)
from trading_bot.providers import binance_demo_private as private
from trading_bot.providers.binance_auth import DEMO_PRIVATE_ORIGIN, HmacSha256Signer
from trading_bot.providers.binance_commission import CommissionParseReason, CommissionProvenance
from trading_bot.providers.binance_demo_credentials import load_demo_credentials
from trading_bot.providers.binance_demo_private import (
    MAX_ACCOUNT_BODY_BYTES,
    AccountHTTPResponse,
    AccountReadAuthorization,
    BinanceDemoPrivateClient,
    CommissionReadAuthorization,
    CredentialStatus,
    PrivateAccountReason as Reason,
)
from trading_bot.providers.binance_public import BinancePublicClient, HTTPResponse, PublicEnvironment

SERVER = 1796342400123
KEY, SECRET = "synthetic-account-api-key", "synthetic-account-api-secret"
VALUES = {
    "BINANCE_DEMO_AUTH_METHOD": "HMAC_SHA256",
    "BINANCE_DEMO_API_KEY": KEY,
    "BINANCE_DEMO_API_SECRET": SECRET,
}
APPROVAL = AccountReadAuthorization()
ACCOUNT = {
    "accountType": "SPOT", "canTrade": True, "canWithdraw": False, "canDeposit": True,
    "updateTime": SERVER, "permissions": ["SPOT"], "uid": "synthetic-account-id",
    "balances": [{"asset": "BTC", "free": "1.0000", "locked": "0.0050"}],
}
ACCOUNT_BODY = json.dumps(ACCOUNT).encode()
COMMISSION_APPROVAL = CommissionReadAuthorization()


def commission_payload():
    return {
        "symbol": "BTCUSDT",
        "standardCommission": {"maker": "0.01", "taker": "0.02", "buyer": "0.03", "seller": "0.04"},
        "specialCommission": {"maker": "0", "taker": "0.001", "buyer": "0.002", "seller": "0.003"},
        "taxCommission": {"maker": "0.0001", "taker": "0.0002", "buyer": "0.0003", "seller": "0.0004"},
        "discount": {
            "enabledForAccount": True, "enabledForSymbol": True, "discountAsset": "BNB", "discount": "0.75",
        },
    }


def commission_response(payload=None):
    return AccountHTTPResponse(200, json.dumps(commission_payload() if payload is None else payload).encode())


@pytest.fixture(autouse=True)
def guard_network_and_credential_sources(monkeypatch):
    def forbidden(*args, **kwargs):
        pytest.fail("unexpected network or credential source access")

    for name in ("socket", "create_connection", "getaddrinfo", "gethostbyname", "gethostbyname_ex"):
        monkeypatch.setattr(socket, name, forbidden)
    original_env = type(os.environ).__getitem__

    def guarded_env(env, name):
        if name.startswith(("BINANCE_DEMO_", "BINANCE_API_")):
            forbidden()
        return original_env(env, name)

    monkeypatch.setattr(type(os.environ), "__getitem__", guarded_env)

    for module in (builtins, io):
        original_open = module.open

        def guarded_open(path, *args, _open=original_open, **kwargs):
            if isinstance(path, (str, os.PathLike)) and Path(path).name.lower().startswith(".env"):
                forbidden()
            return _open(path, *args, **kwargs)

        monkeypatch.setattr(module, "open", guarded_open)


def setup_client(
    *, environment=PublicEnvironment.DEMO_PUBLIC, times=(0, 120, 130, 150, 160),
    wall_times=None, response=AccountHTTPResponse(200, ACCOUNT_BODY), transport=None,
    time_body=None,
):
    load = Mock(side_effect=lambda: load_demo_credentials(VALUES))
    public_transport = Mock(return_value=HTTPResponse(
        200, {}, json.dumps({"serverTime": SERVER}).encode() if time_body is None else time_body,
    ))
    public = BinancePublicClient(environment, transport=public_transport)
    monotonic_ms = Mock(side_effect=times)
    wall_ms = Mock(side_effect=[SERVER + stamp for stamp in (times if wall_times is None else wall_times)])

    def send(request, before_send):
        before_send()
        if isinstance(response, Exception):
            raise response
        return response

    signed_transport = Mock(side_effect=send) if transport is None else transport
    client = BinanceDemoPrivateClient(
        credential_loader=load, public_time_client=public, transport=signed_transport,
        monotonic_ms=monotonic_ms, wall_ms=wall_ms,
    )
    return client, load, public_transport, signed_transport


@pytest.mark.parametrize(("authorization", "reason"), [
    (None, Reason.AUTHORIZATION_MISSING),
    (True, Reason.AUTHORIZATION_SCOPE_MISMATCH),
    (replace(APPROVAL, origin="https://api.binance.com"), Reason.AUTHORIZATION_SCOPE_MISMATCH),
    (replace(APPROVAL, origin="https://testnet.binance.vision"), Reason.AUTHORIZATION_SCOPE_MISMATCH),
    (replace(APPROVAL, origin="https://example.invalid"), Reason.AUTHORIZATION_SCOPE_MISMATCH),
    (replace(APPROVAL, endpoint="/api/v3/order"), Reason.AUTHORIZATION_SCOPE_MISMATCH),
    (replace(APPROVAL, operation="TRADE"), Reason.AUTHORIZATION_SCOPE_MISMATCH),
    (replace(APPROVAL, max_public_time_attempts=True), Reason.AUTHORIZATION_SCOPE_MISMATCH),
    (replace(APPROVAL, max_private_attempts=2), Reason.AUTHORIZATION_SCOPE_MISMATCH),
    (replace(APPROVAL, max_total_attempts=1), Reason.AUTHORIZATION_SCOPE_MISMATCH),
    *((replace(APPROVAL, method=method), Reason.AUTHORIZATION_SCOPE_MISMATCH)
      for method in ("POST", "PUT", "PATCH", "DELETE")),
])
def test_locked_and_scope_rejections(authorization, reason):
    client, loader, public, signed = setup_client()
    result = client.get_account(authorization=authorization)
    assert result.reason is reason
    assert not result.ready and result.account is None
    assert result.credential_status is CredentialStatus.NOT_ATTEMPTED
    assert result.total_attempts == 0
    for mock in (loader, public, signed):
        mock.assert_not_called()


def test_no_import_or_construction_load():
    runpy.run_path(private.__file__, run_name="trading_bot.providers.private_probe")
    _, loader, public, signed = setup_client()
    for mock in (loader, public, signed):
        mock.assert_not_called()


def test_production_time_rejected_before_loading():
    client, loader, public, signed = setup_client(environment=PublicEnvironment.PRODUCTION_PUBLIC)
    assert client.get_account(authorization=APPROVAL).reason is Reason.INVALID_ENVIRONMENT
    for mock in (loader, public, signed):
        mock.assert_not_called()


def test_success_uses_existing_loader_signer_and_parser(caplog):
    client, loader, public, transport = setup_client()
    result = client.get_account(authorization=APPROVAL)
    assert result.ready and result.reason is Reason.READY and result.issues == ()
    assert result.credential_status is CredentialStatus.LOADED
    assert (result.public_time_attempts, result.private_attempts, result.total_attempts) == (1, 1, 2)
    assert result.http_status == 200
    assert result.account.balance("BTC").total.as_tuple().exponent == -4
    assert result.account.balance("USDT") is None
    assert result.account.can_trade is True
    assert result.timing == private.AccountTiming(0, 120, SERVER, 120, 10, 40, SERVER + 38, SERVER + 162)
    loader.assert_called_once_with()
    public.assert_called_once()
    assert public.call_args.kwargs["url"] == DEMO_PRIVATE_ORIGIN + "/api/v3/time"
    assert not any(name.lower() == "x-mbx-apikey" for name in public.call_args.kwargs["headers"])
    transport.assert_called_once()
    request = transport.call_args.args[0]
    expected = HmacSha256Signer(load_demo_credentials(VALUES)).sign((), timestamp_ms=SERVER + 8)
    assert request.signed_query.encode("ascii") == expected.query_string.encode("ascii")
    assert request.signed_query.startswith(f"recvWindow=5000&timestamp={SERVER + 8}&signature=")
    assert (request.method, request.origin, request.path) == ("GET", DEMO_PRIVATE_ORIGIN, "/api/v3/account")
    assert request.api_key == KEY and SECRET not in request.signed_query
    assert not hasattr(result.account, "uid")
    assert not caplog.records
    with caplog.at_level(logging.INFO):
        logging.getLogger(__name__).info("%s %r %s %r", request, request, result, result)
    for sensitive in (KEY, SECRET, expected.signature, request.signed_query, ACCOUNT["uid"], "1.0000"):
        assert sensitive not in caplog.text, "sensitive value in diagnostics"
    assert client.get_account().reason is Reason.AUTHORIZATION_MISSING
    assert loader.call_count == 1


@pytest.mark.parametrize(("values", "reason"), [
    ({}, Reason.INVALID_CREDENTIALS),
    (VALUES | {"BINANCE_DEMO_AUTH_METHOD": "ED25519"}, Reason.UNSUPPORTED_METHOD),
    (VALUES | {"BINANCE_DEMO_API_KEY": "synthetic-❌"}, Reason.INVALID_CREDENTIALS),
])
def test_bad_credentials_stop_before_time(values, reason):
    client, loader, public, signed = setup_client()
    loader.side_effect = lambda: load_demo_credentials(values)
    result = client.get_account(authorization=APPROVAL)
    assert result.reason is reason and result.credential_status is CredentialStatus.FAILED
    loader.assert_called_once()
    public.assert_not_called()
    signed.assert_not_called()


@pytest.mark.parametrize(("times", "walls", "reason"), [
    ((0, 2001), None, Reason.CLOCK_UNCERTAIN),
    ((10, 9), (10, 11), Reason.CLOCK_UNCERTAIN),
    ((0, 120), (0, 500), Reason.CLOCK_UNCERTAIN),
    ((0, 120, 119), (0, 120, 121), Reason.CLOCK_UNCERTAIN),
    ((0, 120, 2121), None, Reason.TIMESTAMP_STALE),
    ((0, 120, 130, 2121), None, Reason.TIMESTAMP_STALE),
    ((0, 2000, 2000, 3000), None, Reason.INSUFFICIENT_TIMING_BUDGET),
])
def test_timing_rejections_never_call_signed_transport(times, walls, reason):
    client, loader, public, signed = setup_client(times=times, wall_times=walls)
    result = client.get_account(authorization=APPROVAL)
    assert result.reason is reason and result.account is None
    assert result.total_attempts == 1
    loader.assert_called_once()
    public.assert_called_once()
    signed.assert_not_called()


@pytest.mark.parametrize("body", [b'{"serverTime":true}', b'{"serverTime":1}', b'{"serverTime":1796342400123000}'])
def test_invalid_time_reference(body):
    client, _, public, signed = setup_client(time_body=body)
    assert client.get_account(authorization=APPROVAL).reason is Reason.INVALID_TIME_REFERENCE
    public.assert_called_once()
    signed.assert_not_called()


def test_time_transport_failure_has_no_fallback():
    client, _, public, signed = setup_client()
    public.side_effect = TimeoutError()
    assert client.get_account(authorization=APPROVAL).reason is Reason.TIME_ACQUISITION_FAILURE
    public.assert_called_once()
    signed.assert_not_called()


@pytest.mark.parametrize(("response", "reason"), [
    (AccountHTTPResponse(418, b""), Reason.RATE_LIMIT),
    (AccountHTTPResponse(429, b""), Reason.RATE_LIMIT),
    (AccountHTTPResponse(401, b"{}"), Reason.HTTP_ERROR),
    (AccountHTTPResponse(403, b""), Reason.HTTP_ERROR),
    (AccountHTTPResponse(503, b"{}"), Reason.HTTP_ERROR),
    (AccountHTTPResponse(302, b""), Reason.REDIRECT_PROHIBITED),
    (AccountHTTPResponse(200, b"x" * (MAX_ACCOUNT_BODY_BYTES + 1)), Reason.BODY_TOO_LARGE),
    (AccountHTTPResponse(200, b"\xff"), Reason.INVALID_ENCODING),
    (AccountHTTPResponse(200, b"{"), Reason.INVALID_JSON),
    (AccountHTTPResponse(200, b'{"foo": NaN}'), Reason.INVALID_JSON),
    (AccountHTTPResponse(200, b'{"foo": 1, "foo": 2}'), Reason.INVALID_JSON),
    (AccountHTTPResponse(200, b"{}"), Reason.INVALID_SCHEMA),
    (None, Reason.INVALID_SCHEMA),
    (AccountHTTPResponse(200, json.dumps(ACCOUNT | {"balances": [{}]}).encode()), Reason.INVALID_BALANCE),
    (ConnectionError("synthetic private context"), Reason.CONNECTION_FAILURE),
    (ssl.SSLError("synthetic private context"), Reason.TLS_FAILURE),
    (TimeoutError("synthetic private context"), Reason.TIMEOUT),
    (RuntimeError("synthetic private context"), Reason.INTERNAL_ERROR),
])
def test_transport_and_response_errors_do_not_retry_or_leak(response, reason, caplog):
    client, loader, public, signed = setup_client(response=response)
    result = client.get_account(authorization=APPROVAL)
    assert result.reason is reason and result.issues == (reason,)
    assert result.account is None and not result.ready
    assert result.total_attempts == 2
    for mock in (loader, public, signed):
        mock.assert_called_once()
    assert "synthetic private context" not in repr(result)
    assert not caplog.records


@pytest.mark.parametrize("code", [-1021, -1022, -2014, -2015])
def test_binance_auth_error_retains_only_numeric_code(code):
    client, _, _, signed = setup_client(response=AccountHTTPResponse(
        401, json.dumps({"code": code, "msg": "synthetic private signed URL " + SECRET}).encode(),
    ))
    result = client.get_account(authorization=APPROVAL)
    assert result.reason is Reason.BINANCE_AUTH_ERROR
    assert result.binance_code == code and result.http_status == 401
    assert result.account is None
    assert SECRET not in repr(result)
    signed.assert_called_once()


def test_rate_limit_preserves_numeric_binance_code():
    client, _, _, signed = setup_client(response=AccountHTTPResponse(
        429, b'{"code":-1003,"msg":"synthetic rate limit"}',
    ))
    result = client.get_account(authorization=APPROVAL)
    assert result.reason is Reason.RATE_LIMIT
    assert result.binance_code == -1003 and result.http_status == 429
    signed.assert_called_once()


@pytest.mark.parametrize(("balance_payload", "reason", "field", "rule"), [
    (None, Reason.INVALID_SCHEMA, "balances", "missing_field"),
    ({}, Reason.INVALID_SCHEMA, "balances", "invalid_container"),
    ([{"asset": "OTHER", "free": "0", "locked": "NaN"}],
     Reason.INVALID_BALANCE, "locked", "non_finite"),
    ([{"asset": "malicious\nasset-injection", "free": "42.112233", "locked": "0"}],
     Reason.INVALID_BALANCE, "asset", "unsafe_asset_character"),
    ([{"asset": "surrogate-asset-injection\ud800", "free": "42.112233", "locked": "0"}],
     Reason.INVALID_BALANCE, "asset", "invalid_unicode_asset"),
])
def test_balance_diagnostic_propagates_safely(balance_payload, reason, field, rule, caplog):
    payload = ACCOUNT.copy()
    if balance_payload is None:
        del payload["balances"]
    elif isinstance(balance_payload, list):
        payload["balances"] = ACCOUNT["balances"] + balance_payload
    else:
        payload["balances"] = balance_payload
    body = json.dumps(payload).encode()
    client, loader, public, signed = setup_client(response=AccountHTTPResponse(200, body))
    result = client.get_account(authorization=APPROVAL)
    assert result.reason is reason and result.http_status == 200
    assert result.balance_diagnostic.field.value == field
    assert result.balance_diagnostic.rule.value == rule
    assert result.binance_code is None and result.account is None and not result.ready
    assert result.total_attempts == 2
    for invoke in (loader, public, signed):
        invoke.assert_called_once()
    assert not caplog.records
    request = signed.call_args.args[0]
    with caplog.at_level(logging.INFO):
        logging.getLogger(__name__).info("%r %s", result, result.balance_diagnostic)
    for sensitive in (KEY, SECRET, request.signed_query, body.decode(), ACCOUNT["uid"],
                      "asset-injection", "OTHER", "42.112233", "ud800"):
        assert sensitive not in caplog.text


def test_utf8_account_response_preserves_identifiers():
    asset = "SYN\u6d4b\u8bd5"
    rows = ACCOUNT["balances"] + [
        {"asset": "USDT", "free": "0", "locked": "0"},
        {"asset": asset, "free": "1", "locked": "0"},
    ]
    body = json.dumps(ACCOUNT | {"balances": rows}, ensure_ascii=False).encode("utf-8")
    assert asset.encode("utf-8") in body
    client, loader, public, signed = setup_client(response=AccountHTTPResponse(200, body))
    result = client.get_account(authorization=APPROVAL)
    assert result.ready and result.http_status == 200 and result.balance_diagnostic is None
    assert result.account.balance(asset).asset == asset
    assert result.account.balance("BTC") is not None and result.account.balance("USDT") is not None
    assert result.total_attempts == 2
    for invoke in (loader, public, signed):
        invoke.assert_called_once()


@pytest.fixture
def https_connection(monkeypatch):
    connection = Mock()
    connection_factory = Mock(return_value=connection)
    monkeypatch.setattr(private.http.client, "HTTPSConnection", connection_factory)
    response_context = MagicMock()
    connection.getresponse.return_value = response_context
    response = response_context.__enter__.return_value
    response.status = 302
    response.length = 0
    response.read.return_value = b""
    return connection, connection_factory, response


def test_default_https_transport_uses_tls_and_exact_wire_target(https_connection):
    connection, factory, response = https_connection
    client, _, _, _ = setup_client(transport=private._https_transport)
    result = client.get_account(authorization=APPROVAL)
    assert result.reason is Reason.REDIRECT_PROHIBITED
    assert result.private_attempts == 1
    assert factory.call_args.args == ("demo-api.binance.com",)
    assert factory.call_args.kwargs["timeout"] == 5.0
    context = factory.call_args.kwargs["context"]
    assert context.check_hostname is True and context.verify_mode == ssl.CERT_REQUIRED
    connection.set_debuglevel.assert_called_once_with(0)
    expected = HmacSha256Signer(load_demo_credentials(VALUES)).sign((), timestamp_ms=SERVER + 8)
    connection.connect.assert_called_once_with()
    connection.request.assert_called_once_with(
        "GET", "/api/v3/account?" + expected.query_string, headers={"X-MBX-APIKEY": KEY},
    )
    response.read.assert_called_once_with(MAX_ACCOUNT_BODY_BYTES + 1)
    connection.close.assert_called_once_with()


def test_staleness_after_tls_connect_prevents_http_dispatch(https_connection):
    connection, _, _ = https_connection
    client, _, _, _ = setup_client(
        transport=private._https_transport, times=(0, 120, 130, 150, 2500),
    )
    result = client.get_account(authorization=APPROVAL)
    assert result.reason is Reason.TIMESTAMP_STALE
    assert result.private_attempts == 1 and result.http_status is None
    connection.connect.assert_called_once_with()
    connection.request.assert_not_called()
    connection.close.assert_called_once_with()


@pytest.mark.parametrize(("authorization", "symbol", "reason"), [
    (None, "BTCUSDT", Reason.AUTHORIZATION_MISSING),
    (APPROVAL, "BTCUSDT", Reason.AUTHORIZATION_SCOPE_MISMATCH),
    (object(), "BTCUSDT", Reason.AUTHORIZATION_SCOPE_MISMATCH),
    (COMMISSION_APPROVAL, "ETHUSDT", Reason.AUTHORIZATION_SCOPE_MISMATCH),
    (replace(COMMISSION_APPROVAL, symbol="ETHUSDT"), "BTCUSDT", Reason.AUTHORIZATION_SCOPE_MISMATCH),
    (replace(COMMISSION_APPROVAL, origin="https://api.binance.com"), "BTCUSDT", Reason.AUTHORIZATION_SCOPE_MISMATCH),
    (replace(COMMISSION_APPROVAL, endpoint="/api/v3/account"), "BTCUSDT", Reason.AUTHORIZATION_SCOPE_MISMATCH),
    (replace(COMMISSION_APPROVAL, method="POST"), "BTCUSDT", Reason.AUTHORIZATION_SCOPE_MISMATCH),
    (replace(COMMISSION_APPROVAL, max_credential_loads=True), "BTCUSDT", Reason.AUTHORIZATION_SCOPE_MISMATCH),
    (replace(COMMISSION_APPROVAL, max_public_time_attempts=0), "BTCUSDT", Reason.AUTHORIZATION_SCOPE_MISMATCH),
    (replace(COMMISSION_APPROVAL, max_private_attempts=2), "BTCUSDT", Reason.AUTHORIZATION_SCOPE_MISMATCH),
    (replace(COMMISSION_APPROVAL, max_total_attempts=3), "BTCUSDT", Reason.AUTHORIZATION_SCOPE_MISMATCH),
])
def test_commission_scope_default_and_rejections(authorization, symbol, reason):
    client, load, public, signed = setup_client()
    result = client.get_commission(symbol=symbol, authorization=authorization)
    assert result.reason is reason and not result.ready and result.schedule is None
    assert result.credential_load_attempts == result.total_attempts == result.confirmed_http_responses == 0
    for mock in (load, public, signed):
        mock.assert_not_called()


def test_commission_authorization_cannot_read_account():
    client, load, public, signed = setup_client()
    result = client.get_account(authorization=COMMISSION_APPROVAL)
    assert result.reason is Reason.AUTHORIZATION_SCOPE_MISMATCH
    for mock in (load, public, signed):
        mock.assert_not_called()


def test_commission_signing_and_unverified_provenance(caplog):
    client, load, public, signed = setup_client(response=commission_response())
    result = client.get_commission(authorization=COMMISSION_APPROVAL)
    assert result.ready and result.http_status == 200 and result.parse_reason is None
    assert result.symbol == "BTCUSDT" and result.origin == DEMO_PRIVATE_ORIGIN
    assert result.environment is PublicEnvironment.DEMO_PUBLIC
    assert result.endpoint == "/api/v3/account/commission"
    assert result.credential_load_attempts == 1
    assert result.total_attempts == result.confirmed_http_responses == 2
    assert result.verification_status == "COMMISSION_UNVERIFIED"
    assert result.provenance is result.schedule.provenance is CommissionProvenance.RETRIEVAL_UNVERIFIED
    assert result.schedule.special.maker == Decimal(0)
    assert result.schedule.standard.taker == Decimal("0.02")
    assert result.schedule.tax.seller == Decimal("0.0004")
    assert result.timing.rtt_ms == 120 and result.timing.dispatch_sample_age_ms == 40
    load.assert_called_once()
    public.assert_called_once()
    assert public.call_args.kwargs["url"] == DEMO_PRIVATE_ORIGIN + "/api/v3/time"
    assert all(name.lower() != "x-mbx-apikey" for name in public.call_args.kwargs["headers"])
    signed.assert_called_once()
    request = signed.call_args.args[0]
    expected = HmacSha256Signer(load_demo_credentials(VALUES)).sign((("symbol", "BTCUSDT"),), timestamp_ms=SERVER + 8)
    assert request.signed_query == expected.query_string
    assert request.signed_query.startswith(f"symbol=BTCUSDT&recvWindow=5000&timestamp={SERVER + 8}&signature=")
    assert (request.method, request.origin, request.path) == ("GET", DEMO_PRIVATE_ORIGIN, result.endpoint)
    assert request.api_key == KEY and SECRET not in request.signed_query
    assert not caplog.records
    with caplog.at_level(logging.INFO):
        logging.getLogger(__name__).info("%r %s %r", request, request, result)
    for sensitive in (KEY, SECRET, expected.signature, request.signed_query, commission_response().body.decode()):
        assert sensitive not in caplog.text


def test_commission_default_transport_builds_only_exact_route(https_connection):
    connection, factory, response = https_connection
    response.status = 200
    response.read.return_value = commission_response().body
    client, _, _, _ = setup_client(transport=private._https_transport)
    result = client.get_commission(authorization=COMMISSION_APPROVAL)
    assert result.ready
    assert factory.call_args.args == ("demo-api.binance.com",)
    context = factory.call_args.kwargs["context"]
    assert context.check_hostname and context.verify_mode == ssl.CERT_REQUIRED
    expected = HmacSha256Signer(load_demo_credentials(VALUES)).sign((("symbol", "BTCUSDT"),), timestamp_ms=SERVER + 8)
    connection.request.assert_called_once_with(
        "GET", "/api/v3/account/commission?" + expected.query_string, headers={"X-MBX-APIKEY": KEY},
    )
    response.read.assert_called_once_with(MAX_ACCOUNT_BODY_BYTES + 1)


def test_commission_bad_credentials_and_production_stop_before_time():
    for environment, expected in (
        (PublicEnvironment.DEMO_PUBLIC, Reason.INVALID_CREDENTIALS),
        (PublicEnvironment.PRODUCTION_PUBLIC, Reason.INVALID_ENVIRONMENT),
    ):
        client, load, public, signed = setup_client(environment=environment)
        load.side_effect = lambda: load_demo_credentials({})
        result = client.get_commission(authorization=COMMISSION_APPROVAL)
        assert result.reason is expected and result.total_attempts == 0
        assert load.call_count == int(environment is PublicEnvironment.DEMO_PUBLIC)
        public.assert_not_called()
        signed.assert_not_called()


@pytest.mark.parametrize(("times", "walls", "reason"), [
    ((0, 2001), None, Reason.CLOCK_UNCERTAIN),
    ((0, 120), (0, 500), Reason.CLOCK_UNCERTAIN),
    ((0, 120, 2121), None, Reason.TIMESTAMP_STALE),
])
def test_commission_time_gates_block_signing(times, walls, reason):
    client, _, public, signed = setup_client(times=times, wall_times=walls)
    result = client.get_commission(authorization=COMMISSION_APPROVAL)
    assert result.reason is reason and result.total_attempts == 1
    assert result.schedule is None
    public.assert_called_once()
    signed.assert_not_called()


def test_commission_time_request_failure():
    client, _, public, signed = setup_client()
    public.side_effect = TimeoutError()
    result = client.get_commission(authorization=COMMISSION_APPROVAL)
    assert result.reason is Reason.TIME_ACQUISITION_FAILURE
    assert result.total_attempts == 1 and result.confirmed_http_responses == 0
    public.assert_called_once()
    signed.assert_not_called()


@pytest.mark.parametrize(("response", "reason", "parse_reason"), [
    (ssl.SSLError("synthetic context"), Reason.TLS_FAILURE, None),
    (AccountHTTPResponse(302, b""), Reason.REDIRECT_PROHIBITED, None),
    (AccountHTTPResponse(418, b""), Reason.RATE_LIMIT, None),
    (AccountHTTPResponse(429, b""), Reason.RATE_LIMIT, None),
    (AccountHTTPResponse(401, b'{"code":-2015,"msg":"synthetic reject"}'), Reason.BINANCE_AUTH_ERROR, None),
    (AccountHTTPResponse(200, b"{"), Reason.INVALID_JSON, None),
    (commission_response([]), Reason.INVALID_SCHEMA, CommissionParseReason.INVALID_COMMISSION_SCHEMA),
    (commission_response(ACCOUNT), Reason.INVALID_SCHEMA, CommissionParseReason.INVALID_COMMISSION_SCHEMA),
    (commission_response(commission_payload() | {"symbol": "ETHUSDT"}),
     Reason.INVALID_SCHEMA, CommissionParseReason.SYMBOL_MISMATCH),
    (commission_response(commission_payload() | {"standardCommission": {}}),
     Reason.INVALID_SCHEMA, CommissionParseReason.INVALID_COMMISSION_RATE),
    (commission_response(commission_payload() | {"discount": {}}),
     Reason.INVALID_SCHEMA, CommissionParseReason.INVALID_DISCOUNT),
    (commission_response(commission_payload() | {"taxCommission": {
        "maker": "NaN", "taker": "0", "buyer": "0", "seller": "0",
    }}), Reason.INVALID_SCHEMA, CommissionParseReason.INVALID_COMMISSION_RATE),
])
def test_commission_failures_have_no_schedule_retry_or_leak(response, reason, parse_reason, caplog):
    client, load, public, signed = setup_client(response=response)
    result = client.get_commission(authorization=COMMISSION_APPROVAL)
    assert result.reason is reason and result.parse_reason is parse_reason
    assert not result.ready and result.schedule is None and result.total_attempts == 2
    if reason is Reason.BINANCE_AUTH_ERROR:
        assert result.binance_code == -2015 and result.http_status == 401
    for mock in (load, public, signed):
        mock.assert_called_once()
    assert not caplog.records and "synthetic context" not in repr(result) and "synthetic reject" not in repr(result)


@pytest.mark.parametrize(("side", "role", "standard", "special", "tax"), [
    (TradeSide.BUY, LiquidityRole.MAKER, "0.04", "0.002", "0.0004"),
    (TradeSide.BUY, LiquidityRole.TAKER, "0.05", "0.003", "0.0005"),
    (TradeSide.SELL, LiquidityRole.MAKER, "5", "0.3", "0.05"),
    (TradeSide.SELL, LiquidityRole.TAKER, "6", "0.4", "0.06"),
])
def test_retrieved_schedule_feeds_unchanged_engine(side, role, standard, special, tax):
    client, _, _, _ = setup_client(response=commission_response())
    schedule = client.get_commission(authorization=COMMISSION_APPROVAL).schedule
    fill = ExecutedTrade("BTCUSDT", "BTC", "USDT", side, Decimal(1), Decimal(100))
    unresolved = estimate_commission(fill, role, schedule)
    assert not unresolved.execution_ready and unresolved.discount_status is DiscountStatus.UNRESOLVED
    fees = unresolved.undiscounted
    assert (fees.standard, fees.special, fees.tax) == tuple(map(Decimal, (standard, special, tax)))
    estimate = estimate_commission(fill, role, schedule, discount=DiscountAssumptions("BNB", Decimal(100), Decimal(2)))
    assert estimate.discount_status is DiscountStatus.CONDITIONAL_ESTIMATE
    assert estimate.discounted.standard == fees.standard * Decimal("0.75") / 2
    assert estimate.discounted.special == fees.special / 2 and estimate.discounted.tax == fees.tax / 2
