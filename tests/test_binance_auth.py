import logging
import os
import runpy
import socket
import time

import pytest

from trading_bot.providers import binance_auth
from trading_bot.providers.binance_auth import (
    AuthenticationError,
    AuthenticationMethod,
    AuthenticationReason,
    DemoCredentials,
    HmacSha256Signer,
)


TIMESTAMP = 1499827319559
API_KEY = "synthetic-demo-key"
SECRET = "synthetic-demo-secret"


def credentials(**overrides):
    fields = dict(method=AuthenticationMethod.HMAC_SHA256, api_key=API_KEY, secret=SECRET)
    return DemoCredentials(**(fields | overrides))


def check_reason(error, reason):
    assert error.value.reason is reason
    assert str(error.value) == reason.value


@pytest.mark.parametrize(
    ("symbol", "encoded_symbol", "expected"),
    [
        ("LTCBTC", "LTCBTC", "c8db56825ae71d6d79447849e617115f4a920fa2acdcab2b053c4b2838bd6b71"),
        (
            "１２３４５６",
            "%EF%BC%91%EF%BC%92%EF%BC%93%EF%BC%94%EF%BC%95%EF%BC%96",
            "e1353ec6b14d888f1164ae9af8228a3dbd508bc82eb867db8ab6046442f33ef3",
        ),
    ],
)
def test_binance_published_hmac_vectors(symbol, encoded_symbol, expected):
    # This signing key is Binance's published illustrative test value.
    example = credentials(secret="NhqPtmdSJYdKjVHjA7PZj4Mge3R5YNiP1e3UZjInClVN65XAbvqqM6A7H5fATj0j")
    parameters = (
        ("symbol", symbol), ("side", "BUY"), ("type", "LIMIT"),
        ("timeInForce", "GTC"), ("quantity", 1), ("price", "0.1"),
    )
    result = HmacSha256Signer(example).sign(parameters, timestamp_ms=TIMESTAMP)
    payload = (
        f"symbol={encoded_symbol}&side=BUY&type=LIMIT&timeInForce=GTC"
        "&quantity=1&price=0.1&recvWindow=5000&timestamp=1499827319559"
    )
    assert result.payload == payload
    assert result.signature == expected
    assert result.query_string == f"{payload}&signature={expected}"


def test_encoding_order_and_signature_changes():
    signer = HmacSha256Signer(credentials())
    parameters = [("note", "x y+&=/%%?"), ("count", 7)]
    result = signer.sign(parameters, timestamp_ms=TIMESTAMP, recv_window_ms=1)
    assert result.payload == "note=x%20y%2B%26%3D%2F%25%25%3F&count=7&recvWindow=1&timestamp=1499827319559"
    assert result == signer.sign(parameters, timestamp_ms=TIMESTAMP, recv_window_ms=1)
    assert parameters == [("note", "x y+&=/%%?"), ("count", 7)]
    for changed in (
        signer.sign(parameters[::-1], timestamp_ms=TIMESTAMP, recv_window_ms=1),
        signer.sign(parameters, timestamp_ms=TIMESTAMP + 1, recv_window_ms=1),
        HmacSha256Signer(credentials(secret=SECRET + " ")).sign(
            parameters, timestamp_ms=TIMESTAMP, recv_window_ms=1
        ),
    ):
        assert changed.signature != result.signature


@pytest.mark.parametrize("provided", [{"api_key": API_KEY}, {"secret": SECRET}])
def test_missing_credential(provided):
    with pytest.raises(AuthenticationError) as error:
        DemoCredentials(method=AuthenticationMethod.HMAC_SHA256, **provided)
    check_reason(error, AuthenticationReason.INVALID_CREDENTIALS)


@pytest.mark.parametrize(
    ("fields", "reason"),
    [
        ({"api_key": ""}, AuthenticationReason.INVALID_CREDENTIALS),
        ({"secret": " "}, AuthenticationReason.INVALID_CREDENTIALS),
        ({"api_key": b"key"}, AuthenticationReason.INVALID_CREDENTIALS),
        ({"secret": None}, AuthenticationReason.INVALID_CREDENTIALS),
        ({"api_key": "key\r\n"}, AuthenticationReason.INVALID_CREDENTIALS),
        ({"secret": "secret\x00"}, AuthenticationReason.INVALID_CREDENTIALS),
        ({"secret": "\ud800"}, AuthenticationReason.INVALID_CREDENTIALS),
        ({"method": AuthenticationMethod.ED25519}, AuthenticationReason.UNSUPPORTED_METHOD),
        ({"method": AuthenticationMethod.RSA}, AuthenticationReason.UNSUPPORTED_METHOD),
        ({"method": "HMAC_SHA256"}, AuthenticationReason.UNSUPPORTED_METHOD),
        ({"origin": "https://api.binance.com"}, AuthenticationReason.INVALID_ENVIRONMENT),
        ({"origin": "https://demo-api.binance.com/api"}, AuthenticationReason.INVALID_ENVIRONMENT),
        ({"origin": None}, AuthenticationReason.INVALID_ENVIRONMENT),
    ],
)
def test_credential_validation(fields, reason):
    with pytest.raises(AuthenticationError) as error:
        credentials(**fields)
    check_reason(error, reason)


@pytest.mark.parametrize(
    "parameters",
    [
        {"symbol": "BTCUSDT"}, "symbol=BTCUSDT", [("missing",)], [("x", "1"), ("x", "2")],
        [("x", "1"), ("X", "2")], [("signature", "abc")], [("timestamp", 1)],
        [("recvWindow", 5000)], [("apiKey", "key")], [("x&y", 1)], [(1, "x")],
        [("x", False)], [("x", 1.2)], [("x", None)], [("x", ["y"])],
        [("x", "")], [("x", "value\n")], [("x", "\ud800")],
    ],
)
def test_invalid_signing_parameters(parameters):
    with pytest.raises(AuthenticationError) as error:
        HmacSha256Signer(credentials()).sign(parameters, timestamp_ms=TIMESTAMP)
    check_reason(error, AuthenticationReason.INVALID_PARAMETERS)


@pytest.mark.parametrize("value", [True, -1, 0, 1.5, "1499827319559", None, 2**63])
def test_invalid_timestamp(value):
    with pytest.raises(AuthenticationError) as error:
        HmacSha256Signer(credentials()).sign((), timestamp_ms=value)
    check_reason(error, AuthenticationReason.INVALID_TIMESTAMP)


@pytest.mark.parametrize("value", [True, -1, 0, 1.5, "5000", None, 5001, 60000])
def test_invalid_recv_window(value):
    with pytest.raises(AuthenticationError) as error:
        HmacSha256Signer(credentials()).sign((), timestamp_ms=TIMESTAMP, recv_window_ms=value)
    check_reason(error, AuthenticationReason.INVALID_RECV_WINDOW)


def test_safe_diagnostics(caplog):
    demo = credentials()
    signer = HmacSha256Signer(demo)
    result = signer.sign((), timestamp_ms=TIMESTAMP)
    with pytest.raises(AuthenticationError) as error:
        credentials(origin=SECRET)
    with caplog.at_level(logging.INFO):
        logging.getLogger(__name__).info("%r %s %r %s", demo, signer, result, error.value)
    diagnostics = (repr(demo), str(demo), repr(signer), str(result), repr(error.value), caplog.text)
    for sensitive in (API_KEY, SECRET, result.payload, result.signature, result.query_string):
        assert all(sensitive not in message for message in diagnostics), "sensitive data in diagnostics"
    assert API_KEY not in result.query_string and SECRET not in result.query_string


def test_import_construction_and_signing_are_offline(monkeypatch):
    def forbidden(*args, **kwargs):
        pytest.fail("unexpected network, environment or clock access")

    with monkeypatch.context() as guard:
        for target, name in (
            (socket, "socket"), (socket, "getaddrinfo"), (socket, "create_connection"),
            (os, "getenv"), (type(os.environ), "__getitem__"), (time, "time"),
        ):
            guard.setattr(target, name, forbidden)
        namespace = runpy.run_path(binance_auth.__file__)
        demo = namespace["DemoCredentials"](
            method=namespace["AuthenticationMethod"].HMAC_SHA256, api_key=API_KEY, secret=SECRET
        )
        signed = namespace["HmacSha256Signer"](demo).sign((), timestamp_ms=TIMESTAMP)
    assert len(signed.signature) == 64
