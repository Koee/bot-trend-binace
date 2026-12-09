import json
from contextlib import closing
from dataclasses import replace
from http.client import HTTPConnection
from threading import Event, Thread
from unittest.mock import Mock

import pytest

from test_demo_uat import no_exchange_transport
from test_multi_timeframe import fixture_service
from trading_bot import demo_uat as uat
from trading_bot.dashboard import open_dashboard
from trading_bot.providers import binance_public as api


class Scheduler:
    def __init__(self):
        self.now = 100
        self.wall = 1_796_300_100_000
        self.calls = []

    def schedule(self, delay, callback):
        handle = Mock()
        self.calls.append((delay, callback, handle))
        return handle

    def fire(self):
        delay, callback, _ = self.calls[-1]
        self.now += delay
        self.wall += round(delay * 1000)
        return callback()


DEFAULT_AUTH = uat.MonitorAuthorization(1000, 3, 24)


def monitor(*, auth=DEFAULT_AUTH, snapshot=None):
    clock = Scheduler()
    snapshot = uat.build_snapshot(None, quality_policy=None) if snapshot is None else snapshot
    return uat.MarketMonitor(snapshot, auth, clock=lambda: clock.now, wall_ms=lambda: clock.wall,
                             schedule=clock.schedule), clock


def status(m):
    return m.view()["monitor"]


@pytest.mark.parametrize("auth", [None, replace(DEFAULT_AUTH, synthetic_only=False),
                                 replace(DEFAULT_AUTH, origin="https://api.binance.com"),
                                 replace(DEFAULT_AUTH, max_attempts=True)])
def test_initial_state_and_authorization_fail_closed(auth, monkeypatch):
    acquire = Mock()
    monkeypatch.setattr(uat, "_synthetic_market", acquire)
    m, clock = monitor(auth=auth)
    assert status(m)["state"] == "STOPPED"
    assert not m.command("refresh") and not m.command("start")
    assert status(m)["error"] == "AUTHORIZATION_REQUIRED"
    assert not clock.calls
    acquire.assert_not_called()


def test_manual_replacement_and_private_observation_preservation():
    initial = uat.build_snapshot(None, quality_policy=None)
    initial["account"]["observed_ms"] = 123
    initial["commission"]["observed_ms"] = 456
    m, _ = monitor(snapshot=initial)
    assert m.command("refresh")
    view = m.view()
    assert view["data_state"] == "SYNTHETIC" and view["frames"]
    assert view["fresh_until_ms"] > view["observed_ms"]
    assert view["account"] == initial["account"] and view["commission"] == initial["commission"]
    assert (view["historical"], view["execution"], view["risk"]) == ("LOCKED", "LOCKED", "PENDING")
    assert not view["strategy_ready"] and not view["execution_ready"]
    assert (status(m)["state"], status(m)["cycle_count"], status(m)["api_attempts"]) == ("STOPPED", 1, 8)
    view["frames"].clear()
    assert m.view()["frames"]


def test_scheduled_start_duplicate_start_boundary_and_stop():
    m, clock = monitor()
    assert m.command("start") and not m.command("start")
    assert len(clock.calls) == 1
    assert status(m)["next_attempt_ms"] % 300_000 == 5000
    assert clock.fire()
    assert status(m)["state"] == "RUNNING" and status(m)["cycle_count"] == 1
    assert len(clock.calls) == 2 and clock.calls[-1][0] == 300
    _, callback, handle = clock.calls[-1]
    assert m.command("stop")
    handle.cancel.assert_called_once()
    assert not callback()
    assert status(m)["cycle_count"] == 1 and status(m)["next_attempt_ms"] is None
    m.close()
    assert not m.command("refresh")


@pytest.mark.parametrize(("auth", "reason", "successes"), [
    (replace(DEFAULT_AUTH, max_attempts=15), "API_BUDGET_EXHAUSTED", 1),
    (replace(DEFAULT_AUTH, max_cycles=1), "CYCLE_LIMIT_REACHED", 1),
    (replace(DEFAULT_AUTH, max_attempts=7), "API_BUDGET_EXHAUSTED", 0),
    (replace(DEFAULT_AUTH, expires_monotonic=100), "AUTHORIZATION_EXPIRED", 0),
])
def test_bounded_attempts_cycles_and_expiry(auth, reason, successes):
    m, _ = monitor(auth=auth)
    for _ in range(successes):
        assert m.command("refresh")
    assert not m.command("refresh")
    assert status(m)["error"] == reason
    assert status(m)["api_attempts"] == successes * 8


def test_scheduled_expiry_preempts_next_boundary():
    m, clock = monitor(auth=replace(DEFAULT_AUTH, expires_monotonic=101))
    assert m.command("start")
    assert status(m)["next_attempt_ms"] is None and clock.calls[0][0] == 1
    assert not clock.fire()
    assert status(m)["error"] == "AUTHORIZATION_EXPIRED" and status(m)["cycle_count"] == 0


def test_clock_backwards_prevents_new_acquisition():
    m, clock = monitor()
    assert m.command("start")
    clock.now -= 1
    assert not m.command("refresh")
    assert status(m)["error"] == "CLOCK_UNCERTAIN"


def test_stop_during_refresh_discards_late_result_and_rejects_competing_refresh(monkeypatch):
    m, clock = monitor()
    acquire = uat._synthetic_market
    entered, release = Event(), Event()

    def blocked():
        entered.set()
        assert release.wait(5)
        return acquire()

    monkeypatch.setattr(uat, "_synthetic_market", blocked)
    worker = Thread(target=m.command, args=("refresh",))
    worker.start()
    try:
        assert entered.wait(5)
        assert status(m)["state"] == "REFRESHING"
        assert not m.command("refresh") and not m.command("start")
        assert m.command("stop")
        assert status(m)["state"] == "STOPPING"
        assert not m.command("refresh")
    finally:
        release.set()
        worker.join(timeout=5)
    assert not worker.is_alive()
    assert status(m)["state"] == "STOPPED"
    assert not m.view()["frames"] and status(m)["api_attempts"] == 8 and not clock.calls


@pytest.mark.parametrize(("case", "reason"), [
    ("rate", "RATE_LIMIT"), ("stale", "STALE_SNAPSHOT"), ("exception", "REFRESH_FAILURE"),
    ("analysis", "INVALID_DATASET"), ("transport", "ACQUISITION_FAILED"),
])
def test_failure_retains_last_snapshot_and_disables_reacquisition(case, reason, monkeypatch):
    m, _ = monitor()
    assert m.command("refresh")
    prior = m.view()
    data, policy, now = uat._synthetic_market()
    if case in ("rate", "transport"):
        error = api.HTTPResponse(429 if case == "rate" else 503, {}, b"{}")
        coordinator, _, _, _, _ = fixture_service(error=error, at=1)
        data = coordinator.fetch_market_dataset()
    elif case == "stale":
        data = replace(data, reason=type(data.reason).STALE_SNAPSHOT)
    elif case == "analysis":
        data = replace(data, common_analysis_cutoff_ms=data.common_analysis_cutoff_ms - 1)
    acquire = Mock(return_value=(data, policy, now))
    if case == "exception":
        acquire.side_effect = RuntimeError("private diagnostic must not be disclosed")
    monkeypatch.setattr(uat, "_synthetic_market", acquire)
    assert not m.command("refresh")
    after = m.view()
    assert after["frames"] == prior["frames"] and after["observed_ms"] == prior["observed_ms"]
    assert after["monitor"]["error"] == reason and after["monitor"]["state"] == "BLOCKED"
    assert m.command("stop") and not m.command("refresh") and not m.command("start")
    acquire.assert_called_once()


@pytest.mark.parametrize("live", [False, True])
def test_loopback_control_rejects_forgery_and_get_is_read_only(live):
    if live:
        m, _, calls = live_monitor()
    else:
        m, _ = monitor()
        calls = None
    with open_dashboard({}, 0, monitor=m) as server:
        worker = Thread(target=server.serve_forever)
        worker.start()
        try:
            with closing(HTTPConnection("127.0.0.1", server.server_port)) as conn:
                def request(method, path, headers=None):
                    conn.request(method, path, headers=headers or {})
                    res = conn.getresponse()
                    return res.status, res.read()

                assert request("GET", "/")[0] == 200
                code, body = request("GET", "/snapshot.json")
                assert code == 200
                token = json.loads(body)["monitor"]["control_token"]
                url = f"http://127.0.0.1:{server.server_port}"
                assert request("GET", "/monitor/refresh")[0] == 404
                assert request("POST", "/monitor/refresh")[0] == 403
                assert request("POST", "/monitor/refresh", {"Origin": "http://invalid", "X-Monitor-Token": token})[0] == 403
                assert request("POST", "/monitor/refresh", {"Host": "invalid", "Origin": url, "X-Monitor-Token": token})[0] == 403
                headers = {"Origin": url, "X-Monitor-Token": token}
                assert request("POST", "/monitor/unknown", headers)[0] == 404
                assert status(m)["cycle_count"] == 0
                if live:
                    assert calls == []
                code, body = request("POST", "/monitor/refresh", headers)
                assert code == 200 and json.loads(body)["monitor"]["api_attempts"] == 8
                assert request("GET", "/snapshot.json")[0] == 200 and status(m)["cycle_count"] == 1
        finally:
            server.shutdown()
            worker.join()
            m.close()

def live_monitor(*, auth=None, transport=None):
    clock = Scheduler()
    _, service, source_clock, requests, _ = fixture_service()
    snapshot = uat.build_snapshot(None, quality_policy=None)
    grant = auth or uat.MonitorAuthorization(1300, 3, 24, synthetic_only=False, activated_monotonic=100)
    adapter = uat.DemoPublicRefresh(transport or service._client._transport,
                                    clock=source_clock.monotonic, wall_ms=source_clock.wall)
    m = uat.MarketMonitor(snapshot, grant, clock=lambda: clock.now, wall_ms=lambda: clock.wall,
                          schedule=clock.schedule, live_adapter=adapter)
    return m, clock, requests


def test_live_adapter_exact_public_scope_and_shared_budget(monkeypatch):
    def forbidden(*args, **kwargs):
        pytest.fail("unexpected private operation or credential access")

    monkeypatch.setattr(uat, "load_demo_credentials_from_file", forbidden)
    monkeypatch.setattr(uat, "BinanceDemoPrivateClient", forbidden)
    m, clock, requests = live_monitor()
    assert status(m)["state"] == "STOPPED" and not requests
    assert not m.command("start")
    assert m.command("refresh") and not m.command("refresh")
    assert m.command("start") and not m.command("start")
    assert clock.fire() and clock.fire()
    state = status(m)
    assert state["state"] == "BLOCKED" and state["error"] == "CYCLE_LIMIT_REACHED"
    assert state["remaining_cycles"] == state["remaining_attempts"] == 0
    assert state["expires_ms"] - state["activation_ms"] == 1_200_000
    assert m.view()["data_state"] == "LIVE_DEMO"
    assert list(m.view()["frames"]) == ["4h", "1h", "15m", "5m"]
    assert [record["trigger"] for record in state["cycles"]] == ["manual", "scheduled", "scheduled"]
    assert all(record["attempts"] == record["confirmed_http"] == 8 and record["published"] for record in state["cycles"])
    assert len({record["observed_ms"] for record in state["cycles"]}) == 3
    assert not m.command("refresh") and not m.command("start")
    assert len(requests) == 24
    paths = [path for interval in ("4h", "1h", "15m", "5m") for path in (
        "/api/v3/time", f"/api/v3/klines?symbol=BTCUSDT&interval={interval}&limit=200",
    )]
    assert [request["url"] for request in requests] == ["https://demo-api.binance.com" + path for path in paths] * 3
    assert all(request["method"] == "GET" and set(request["headers"]) == {"Accept", "Accept-Encoding"}
               for request in requests)


@pytest.mark.parametrize("auth", [
    DEFAULT_AUTH,
    uat.MonitorAuthorization(1301, 3, 24, synthetic_only=False, activated_monotonic=100),
    uat.MonitorAuthorization(1300, 4, 24, synthetic_only=False, activated_monotonic=100),
    uat.MonitorAuthorization(1300, 3, 25, synthetic_only=False, activated_monotonic=100),
])
def test_live_adapter_refuses_synthetic_and_overbroad_grants(auth):
    m, _, requests = live_monitor(auth=auth)
    assert not m.command("refresh")
    assert status(m)["error"] == "AUTHORIZATION_REQUIRED" and not requests


@pytest.mark.parametrize("stop", [False, True])
def test_live_in_flight_stop_or_expiry_prevents_downstream_get_and_publication(stop):
    _, service, _, requests, _ = fixture_service()

    def transport(**kwargs):
        response = service._client._transport(**kwargs)
        if stop:
            assert m.command("stop")
        else:
            clock.now = 1300
        return response

    m, clock, _ = live_monitor(transport=transport)
    assert not m.command("refresh")
    assert len(requests) == 1 and not m.view()["frames"]
    state = status(m)
    assert state["api_attempts"] == 1
    assert state["cycles"][0]["confirmed_http"] == 1 and not state["cycles"][0]["published"]
    assert state["cycles"][0]["error"] == ("STOPPED_IN_FLIGHT" if stop else "AUTHORIZATION_EXPIRED")
    assert not m.command("refresh")


def test_live_adapter_refuses_modified_origin_before_transport(monkeypatch):
    origins = dict(api._ORIGINS)
    origins[api.PublicEnvironment.DEMO_PUBLIC] = "https://api.binance.com"
    monkeypatch.setattr(api, "_ORIGINS", origins)
    m, _, requests = live_monitor()
    assert not m.command("refresh")
    assert status(m)["error"] == "REQUEST_SCOPE_VIOLATION"
    assert status(m)["api_attempts"] == 0 and not requests
