import builtins
import io
import json
import os
from contextlib import closing
from dataclasses import replace
from http.client import HTTPConnection
from pathlib import Path
from threading import Thread
from unittest.mock import Mock

import pytest

from test_binance_demo_private import (
    ACCOUNT, APPROVAL, COMMISSION_APPROVAL, KEY, SECRET, SERVER, commission_response, setup_client,
)
from test_multi_timeframe import fixture_service
from trading_bot import demo_uat
from trading_bot.dashboard import open_dashboard
from trading_bot.demo_uat import build_snapshot, collect_demo_snapshot, synthetic_snapshot
from trading_bot.market.multi_timeframe import MultiTimeframePolicy
from trading_bot.providers import binance_demo_private as private
from trading_bot.providers import binance_public as api

POLICY = MultiTimeframePolicy()
INTERVALS = ("4h", "1h", "15m", "5m")


@pytest.fixture(autouse=True)
def no_exchange_transport(monkeypatch):
    def forbidden(*args, **kwargs):
        pytest.fail("Dashboard attempted a real exchange transport or credential load")

    monkeypatch.setattr(api, "_https_transport", forbidden)
    monkeypatch.setattr(private, "_https_transport", forbidden)
    original_env = type(os.environ).__getitem__

    def guarded_env(env, name):
        if name.startswith(("BINANCE_", "TELEGRAM_")):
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


def test_synthetic_coordinator_aligns_all_indicators_and_swings():
    view = synthetic_snapshot()
    assert view["market_reason"] == "MULTI_TIMEFRAME_READY"
    assert tuple(view["frames"]) == INTERVALS
    assert (view["historical"], view["execution"], view["risk"]) == ("LOCKED", "LOCKED", "PENDING")
    for frame in view["frames"].values():
        assert len(frame["candles"]) == 199
        assert frame["last_close_ms"] + 1 + POLICY.candle_quality.close_grace_ms <= view["cutoff_ms"]
        assert frame["candles"][-1][1] == frame["last_close_ms"]
        values = frame["indicators"]
        assert set(values) == {"EMA 20", "EMA 50", "EMA 200", "ATR 14", "RSI 14", "+DI", "-DI",
                               "DX 14", "ADX 14", "RVOL 20"}
        assert values["EMA 200"]["value"] is None
        assert values["EMA 200"]["reason"] == "INSUFFICIENT_CANDLES"
        for name, result in values.items():
            assert result["close_ms"] == frame["last_close_ms"]
            if name != "EMA 200":
                assert result["value"] is not None and result["warmup"] == "POLICY_UNSET"
        assert frame["confirmed"] and frame["candidates"]
        assert all(pivot < confirmed < available <= view["cutoff_ms"]
                   for _, _, _, pivot, confirmed, available in frame["confirmed"])
        assert all(confirmation + 1 + POLICY.candle_quality.close_grace_ms == availability
                   for _, _, _, _, confirmation, availability in frame["confirmed"])


def test_fixture_transport_uses_exact_coordinator_budget():
    worker, _, _, calls, _ = fixture_service()
    data = worker.fetch_market_dataset()
    view = build_snapshot(data, quality_policy=POLICY.candle_quality)
    assert data.api_operation_attempts == len(calls) == 8
    assert data.requested_candles == 800
    assert len(view["frames"]) == 4


@pytest.mark.parametrize("case", ["foreign", "blocked", "future"])
def test_invalid_market_inputs_expose_no_candles_or_indicators(case):
    worker, _, _, _, _ = fixture_service(environment_name=(
        "PRODUCTION_PUBLIC" if case == "foreign" else "DEMO_PUBLIC"
    ))
    result = worker.fetch_market_dataset()
    if case == "blocked":
        result = replace(result, reason=type(result.reason).SOURCE_MISMATCH)
    elif case == "future":
        result = replace(result, common_analysis_cutoff_ms=result.dataset["5m"][-1].close_time_ms)
    view = build_snapshot(result, quality_policy=POLICY.candle_quality)
    assert view["cutoff_ms"] is None and view["frames"] == {}
    assert view["market_reason"] != "MULTI_TIMEFRAME_READY"


def test_private_mocked_integration_redacts_credentials_and_unrelated_assets(monkeypatch, caplog, capsys):
    # The public transport suite reloads its module, replacing the environment enum.
    monkeypatch.setattr(private, "PublicEnvironment", api.PublicEnvironment)
    payload = ACCOUNT | {"balances": ACCOUNT["balances"] + [
        {"asset": "USDT", "free": "17.20", "locked": "0"},
        {"asset": "SYNTHETICOTHER", "free": "28763129", "locked": "0"},
    ]}
    env = api.PublicEnvironment.DEMO_PUBLIC
    account_client, load_account, *_ = setup_client(
        environment=env, response=private.AccountHTTPResponse(200, json.dumps(payload).encode()),
    )
    commission_client, load_commission, *_ = setup_client(environment=env, response=commission_response())
    account = account_client.get_account(authorization=APPROVAL)
    commission = commission_client.get_commission(authorization=COMMISSION_APPROVAL)
    assert account.ready and commission.ready
    assert account.total_attempts == commission.total_attempts == 2
    load_account.assert_called_once()
    load_commission.assert_called_once()
    arguments = dict(quality_policy=None, account=account, commission=commission, account_observed_ms=SERVER)
    redacted = build_snapshot(None, **arguments)
    assert "balances" not in redacted["account"]
    assert redacted["account"]["account_type"] == "SPOT"
    assert redacted["account"]["observed_ms"] == SERVER
    assert redacted["commission"]["verification"] == "COMMISSION_UNVERIFIED"
    assert redacted["commission"]["provenance"] == commission.provenance
    assert "rates" not in redacted["commission"]
    display = build_snapshot(None, **arguments, show_balances=True, show_fees=True)
    assert display["commission"]["rates"]["Standard"]["maker"] == "0.01"
    assert display["account"]["balances"] == {
        "BTC": {"free": "1.0000", "locked": "0.0050"}, "USDT": {"free": "17.20", "locked": "0"},
    }
    output = capsys.readouterr()
    serialized = json.dumps(display) + caplog.text + output.out + output.err
    for raw in (KEY, SECRET, ACCOUNT["uid"], "SYNTHETICOTHER", "28763129", "standardCommission", "signature"):
        assert raw not in serialized

    worker, _, _, calls, _ = fixture_service()
    client = Mock()
    client.get_account.return_value = account
    client.get_commission.return_value = commission
    timestamps = iter((SERVER, SERVER + 200, SERVER + 400))
    monkeypatch.setattr(demo_uat, "time_ns", lambda: next(timestamps) * 1_000_000)
    view, evidence = collect_demo_snapshot(worker, client, POLICY, show_private=True)
    client.get_account.assert_called_once_with(authorization=APPROVAL)
    client.get_commission.assert_called_once_with(symbol="BTCUSDT", authorization=COMMISSION_APPROVAL)
    assert len(calls) == evidence["market_attempts"] == 8
    assert evidence["account"]["attempts"] == evidence["commission"]["attempts"] == 2
    assert evidence["credential_loads"] == 2
    assert "rates" in view["commission"] and "rates" not in evidence["commission"]
    assert "balances" in view["account"] and "balances" not in evidence["account"]
    assert [view["observed_ms"], view["account"]["observed_ms"], view["commission"]["observed_ms"]] == [
        SERVER, SERVER + 200, SERVER + 400,
    ]
    for name in ("account", "commission"):
        assert evidence[name]["confirmed_http"] == 2
        card = view[name]
        assert card["fresh_until_ms"] - card["observed_ms"] == POLICY.candle_quality.max_snapshot_age_ms


def test_live_workflow_stops_before_next_operation_on_failure():
    worker, _, _, calls, _ = fixture_service()
    client = Mock()
    client.get_account.return_value = private.AccountReadResult(private.PrivateAccountReason.INVALID_CREDENTIALS)
    _, evidence = collect_demo_snapshot(worker, client, POLICY)
    assert len(calls) == 8 and evidence["commission"]["reason"] == "NOT_RUN"
    client.get_commission.assert_not_called()

    worker, _, _, calls, _ = fixture_service(environment_name="PRODUCTION_PUBLIC")
    blocked = Mock()
    _, evidence = collect_demo_snapshot(worker, blocked, POLICY)
    assert evidence["market_reason"] == "SOURCE_MISMATCH"
    blocked.get_account.assert_not_called()


def test_private_failure_does_not_publish_amounts():
    env = api.PublicEnvironment.DEMO_PUBLIC
    client, loader, *_ = setup_client(environment=env)
    account = client.get_account()
    commission = client.get_commission()
    view = build_snapshot(None, quality_policy=None, account=account, commission=commission, show_balances=True)
    loader.assert_not_called()
    for card in ("account", "commission"):
        assert not view[card]["ready"] and view[card]["attempts"] == 0
    assert "balances" not in view["account"]


def test_loopback_only_read_only_static_routes_and_port_fallback():
    snapshot = build_snapshot(None, quality_policy=None)
    with open_dashboard(snapshot, 0) as first, open_dashboard(snapshot, first.server_port) as server:
        assert server.server_address[0] == "127.0.0.1"
        assert server.server_port != first.server_port
        thread = Thread(target=server.serve_forever)
        thread.start()
        try:
            with closing(HTTPConnection("127.0.0.1", server.server_port)) as connection:
                def request(method, path, headers=None):
                    connection.request(method, path, headers=headers or {})
                    response = connection.getresponse()
                    return response.status, response.getheader("Cache-Control"), response.read()

                status, headers, page = request("GET", "/")
                assert status == 200 and headers == "no-store"
                assert b"Closed candlestick chart" in page and page.count(b"data-frame=") == 4
                status, headers, raw = request("GET", "/snapshot.json")
                assert status == 200 and headers == "no-store"
                assert json.loads(raw) == snapshot
                assert request("GET", "/snapshot.json")[2] == raw
                assert request("GET", "/snapshot.json", {"Host": "invalid.local"})[0] == 403
                assert request("GET", "/api/v3/account")[0] == 404
                assert request("POST", "/snapshot.json")[0] == 501
        finally:
            server.shutdown()
            thread.join()
