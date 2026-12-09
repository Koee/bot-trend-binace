import importlib
import json
import os
import socket
import ssl
from unittest.mock import Mock

import pytest

from trading_bot.providers import binance_smoke as smoke


NOW = 1_796_342_400_000
ARGS = ["--environment", "production-public", "--live"]


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    def forbidden(*args, **kwargs):
        pytest.fail("Offline smoke attempted DNS resolution or socket connection")

    monkeypatch.setattr(socket, "getaddrinfo", forbidden)
    monkeypatch.setattr(socket.socket, "connect", forbidden)
    monkeypatch.setattr(socket.socket, "connect_ex", forbidden)


def test_import_and_default_skip(monkeypatch, capsys):
    transport = Mock(side_effect=AssertionError("transport called"))
    monkeypatch.setattr(smoke.api, "_https_transport", transport)
    importlib.reload(smoke)
    assert smoke.main(["--environment", "production-public"]) == 0
    checks = json.loads(capsys.readouterr().out)["checks"]
    assert [item["result"] for item in checks] == ["skipped", "skipped"]
    assert [item["attempt_count"] for item in checks] == [0, 0]
    transport.assert_not_called()


@pytest.mark.parametrize("args", [
    [], ["--environment", "testnet"], ARGS + ["--timeout", "0"],
    ARGS + ["--timeout", "31"], ARGS + ["--timeout", "nan"],
    ARGS + ["--timeout", "inf"], ARGS + ["--timeout", "-1"],
])
def test_invalid_cli(args, monkeypatch):
    transport = Mock()
    monkeypatch.setattr(smoke.api, "_https_transport", transport)
    with pytest.raises(SystemExit) as caught:
        smoke.main(args)
    assert caught.value.code == 2
    transport.assert_not_called()


@pytest.mark.parametrize(("choice", "environment", "host"), [
    ("production-public", "PRODUCTION_PUBLIC", "data-api.binance.vision"),
    ("demo-public", "DEMO_PUBLIC", "demo-api.binance.com"),
])
def test_success(choice, environment, host, monkeypatch, capsys):
    def forbidden(*args, **kwargs):
        pytest.fail("Smoke accessed environment credentials or opened a data file")

    def isolated_environment(_environment, key):
        if key in {"LANGUAGE", "LC_ALL", "LC_MESSAGES", "LANG", "COLUMNS", "LINES"}:
            raise KeyError(key)
        forbidden()

    transport = Mock(side_effect=[
        smoke.api.HTTPResponse(200, {}, b"{}"),
        smoke.api.HTTPResponse(200, {}, b'{"serverTime":1796342400120}'),
    ])
    monkeypatch.setattr(smoke.api, "_https_transport", transport)
    wall = iter(ms * 1_000_000 for ms in (NOW - 100, NOW - 90, NOW, NOW + 40))
    mono = iter(ms * 1_000_000 for ms in (0, 10, 50, 90))
    with monkeypatch.context() as patch:
        patch.setattr(os.environ.__class__, "__getitem__", isolated_environment)
        patch.setattr("builtins.open", forbidden)
        assert smoke.main(
            ["--environment", choice, "--live", "--timeout", "2"],
            wall_ns=lambda: next(wall), monotonic_ns=lambda: next(mono),
        ) == 0

    evidence = json.loads(capsys.readouterr().out)
    assert evidence["environment"] == environment
    assert evidence["hostname"] == host
    ping, clock = evidence["checks"]
    assert [ping["result"], clock["result"]] == ["pass", "pass"]
    assert [ping["attempt_count"], clock["attempt_count"]] == [1, 1]
    assert ping["http_status_source"] == "inferred_client_contract"
    assert clock["server_time_ms_raw"] == NOW + 120
    assert clock["rtt_ms"] == 40
    assert clock["midpoint_ms"] == NOW + 20
    assert clock["estimated_offset_ms"] == 100
    assert clock["timestamp_plausible"]
    requests = [call.kwargs for call in transport.call_args_list]
    assert requests == [
        {"method": "GET", "url": f"https://{host}{path}", "timeout": 2,
         "headers": {"Accept": "application/json", "Accept-Encoding": "identity"}}
        for path in ("/api/v3/ping", "/api/v3/time")
    ]


@pytest.mark.parametrize(("outcome", "reason", "exit_code"), [
    (ConnectionRefusedError("private"), "connection_failure", 1),
    (socket.gaierror("private"), "connection_failure", 1),
    (TimeoutError("private"), "timeout", 1),
    (ssl.SSLCertVerificationError("private"), "tls_failure", 3),
    ((302, b"{}"), "unexpected_destination", 3),
    ((403, b"{}"), "http_403", 1),
    ((451, b"{}"), "http_451", 1),
    ((429, b'{"code":-1003,"msg":"private"}'), "rate_limit", 3),
    ((418, b"{}"), "ip_ban", 3),
    ((503, b"{}"), "http_server_error", 1),
    ((200, b"private"), "invalid_json", 1),
    ((200, b'{"wrong":true}'), "invalid_schema", 1),
])
def test_ping_failure_skips_time(outcome, reason, exit_code, monkeypatch, capsys):
    if isinstance(outcome, tuple):
        status, body = outcome
        headers = {"Retry-After": "60", "X-MBX-Used-Weight-1M": "10"}
        transport = Mock(return_value=smoke.api.HTTPResponse(status, headers, body))
    else:
        transport = Mock(side_effect=outcome)
    monkeypatch.setattr(smoke.api, "_https_transport", transport)
    assert smoke.main(ARGS) == exit_code
    output = capsys.readouterr().out
    assert "private" not in output
    evidence = json.loads(output)
    ping, clock = evidence["checks"]
    assert ping["reason"] == reason
    assert clock["result"] == "skipped"
    assert clock["attempt_count"] == 0
    assert evidence["stop_all"] == (exit_code == 3)
    if reason == "rate_limit":
        assert ping["retry_after"] == "60"
        assert ping["weight_headers"] == {"x-mbx-used-weight-1m": "10"}
        assert ping["binance_code"] == -1003
    transport.assert_called_once()


@pytest.mark.parametrize(("raw", "reason"), [
    ("1796342400", "timestamp_unit_mismatch"),
    ("1796342400000000", "timestamp_unit_mismatch"),
    ("true", "invalid_schema"),
    ('"1796342400000"', "invalid_schema"),
    ("1796342400000.5", "invalid_schema"),
])
def test_invalid_time(raw, reason, monkeypatch, capsys):
    transport = Mock(side_effect=[
        smoke.api.HTTPResponse(200, {}, b"{}"),
        smoke.api.HTTPResponse(200, {}, ('{"serverTime":' + raw + '}').encode()),
    ])
    monkeypatch.setattr(smoke.api, "_https_transport", transport)
    assert smoke.main(ARGS) == 1
    clock = json.loads(capsys.readouterr().out)["checks"][1]
    assert clock["reason"] == reason
    assert clock["result"] == "fail"
    assert transport.call_count == 2


@pytest.mark.parametrize(("offset", "diagnostic"), [
    (1000, "normal"), (-1001, "warning"), (5000, "warning"),
    (5001, "clock_verification_required"),
])
def test_offset_diagnostics_and_clock_discontinuity(offset, diagnostic):
    evidence = smoke._timestamp_evidence(NOW + offset, NOW + 20, NOW - 20, 40)
    assert evidence["estimated_offset_ms"] == offset
    assert evidence["offset_diagnostic"] == diagnostic
    assert evidence["wall_clock_discontinuity"]
