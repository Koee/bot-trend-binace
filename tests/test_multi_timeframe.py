"""Offline integration tests for coordinated BTCUSDT snapshots."""

import json
import os
import socket
from dataclasses import replace
from datetime import UTC, datetime
from urllib.parse import parse_qs, urlsplit
from unittest.mock import Mock

import pytest

from trading_bot.market.candle_quality import CandleQualityPolicy, CandleQualityReason
from trading_bot.market import market_data_service as market
from trading_bot.market.multi_timeframe import (
    REQUIRED_INTERVALS, MultiTimeframeCoordinator, MultiTimeframePolicy,
    MultiTimeframeReason as Reason,
)
from trading_bot.providers import binance_public as api
from trading_bot.providers.binance_klines import INTERVAL_MS


BASE = int(datetime(2026, 12, 3, 12, 17, tzinfo=UTC).timestamp() * 1000)
HOUR = int(datetime(2026, 12, 3, 12, tzinfo=UTC).timestamp() * 1000)


@pytest.fixture(autouse=True)
def offline_only(monkeypatch):
    def forbidden(*args, **kwargs):
        pytest.fail("Multi-timeframe tests attempted a network connection")

    monkeypatch.setattr(socket, "getaddrinfo", forbidden)
    monkeypatch.setattr(socket.socket, "connect", forbidden)
    monkeypatch.setattr(socket.socket, "connect_ex", forbidden)


class Clock:
    def __init__(self, base):
        self.base = base
        self.tick = 100

    def monotonic(self):
        return self.tick

    def wall(self):
        return self.base + self.tick - 100


def rows(first, step, count):
    return [
        [t, "10.10000000", "11", "9", "10.5", "2", t + step - 1, "20", 4, "1", "10", "0"]
        for t in range(first, first + count * step, step)
    ]


def fixture_service(*, environment_name="DEMO_PUBLIC", base=BASE,
                    policy=MultiTimeframePolicy(), advance=10, error=None, at=0):
    env = api.PublicEnvironment(environment_name)
    clock = Clock(base)
    clock_read = clock.monotonic
    calls = []

    def transport(**request):
        calls.append(request)
        clock.tick += advance
        if error is not None and len(calls) == at:
            if isinstance(error, BaseException):
                raise error
            return error
        target = urlsplit(request["url"])
        if target.path == "/api/v3/time":
            body = {"serverTime": clock.wall()}
        else:
            query = parse_qs(target.query)
            step = INTERVAL_MS[query["interval"][0]]
            count = int(query["limit"][0])
            current = clock.wall() // step * step
            body = rows(current - (count - 1) * step, step, count)
        return api.HTTPResponse(200, {}, json.dumps(body, separators=(",", ":")).encode())

    service = market.MarketDataService(
        api.BinancePublicClient(env, transport=transport), policy.candle_quality,
        monotonic_ms=clock_read, wall_ms=clock.wall,
    )
    worker = MultiTimeframeCoordinator(service, policy, environment=env, monotonic_ms=clock_read)
    return worker, service, clock, calls, env


@pytest.mark.parametrize(("name", "host"), [
    ("PRODUCTION_PUBLIC", "data-api.binance.vision"), ("DEMO_PUBLIC", "demo-api.binance.com"),
])
def test_real_service_quality_and_twelve_seventeen_cutoff(name, host):
    worker, _, _, calls, env = fixture_service(environment_name=name)
    assert calls == []
    result = worker.fetch_market_dataset()
    assert result.ready and result.issues == ()
    assert result.reason is Reason.MULTI_TIMEFRAME_READY
    assert result.completed_intervals == REQUIRED_INTERVALS and not result.skipped_intervals
    assert result.service_invocations == 4 and result.api_operation_attempts == 8
    assert result.requested_candles == 800 and result.coordination_duration_ms == 80
    assert result.common_analysis_cutoff_ms == BASE + 80
    assert dict(result.selected_count_by_interval) == dict.fromkeys(REQUIRED_INTERVALS, 199)
    offsets = {"4h":-4*3600000, "1h":-3600000, "15m":0, "5m":600000}
    for index, interval in enumerate(REQUIRED_INTERVALS):
        entry = result.alignment[interval]
        assert entry.latest_expected_open_time_ms == entry.latest_selected_open_time_ms == HOUR + offsets[interval]
        assert result.dataset[interval] == result.per_timeframe[interval].selected_candles
        assert all((c.environment, c.symbol, c.interval) == (env, "BTCUSDT", interval)
                   for c in result.dataset[interval])
        for request, endpoint in zip(calls[2*index:2*index+2], (
            "/api/v3/time", f"/api/v3/klines?symbol=BTCUSDT&interval={interval}&limit=200"
        )):
            assert request["method"] == "GET"
            assert request["url"] == f"https://{host}{endpoint}"
            assert request["headers"] == {"Accept":"application/json","Accept-Encoding":"identity"}
    with pytest.raises(TypeError):
        result.dataset["5m"] = ()


def fake_results(policy=MultiTimeframePolicy()):
    _, service, _, _, _ = fixture_service(policy=policy)
    return [service.fetch_validated_candles(interval=i,limit=policy.candle_limit)
            for i in REQUIRED_INTERVALS]


def fake_run(results, *, policy=MultiTimeframePolicy(), timestamps=(100,120,140,160,180),
             symbol="BTCUSDT", environment_name="DEMO_PUBLIC"):
    fake = Mock()
    fake.fetch_validated_candles.side_effect = results
    worker = MultiTimeframeCoordinator(
        fake, policy, environment=api.PublicEnvironment(environment_name),
        monotonic_ms=Mock(side_effect=timestamps),
    )
    return worker.fetch_market_dataset(symbol), fake


@pytest.mark.parametrize(("case", "reason"), [
    ("other_env", Reason.SOURCE_MISMATCH), ("symbol", Reason.SYMBOL_MISMATCH),
    ("wrong_interval", Reason.INTERVAL_MISMATCH), ("duplicate", Reason.DUPLICATE_TIMEFRAME),
    ("unexpected", Reason.INTERVAL_MISMATCH), ("candle_source", Reason.SOURCE_MISMATCH),
    ("absent", Reason.REQUEST_ACCOUNTING_INVALID), ("incorrect_ready", Reason.TIMEFRAME_NOT_READY),
    ("missing_timing", Reason.TIME_REFERENCE_MISMATCH), ("attempts", Reason.REQUEST_ACCOUNTING_INVALID),
    ("raw_over_budget", Reason.CANDLE_BUDGET_EXCEEDED),
])
def test_integrity_fail_fast_retains_only_diagnostics(case, reason):
    data = fake_results()
    original = data[1]
    env = api.PublicEnvironment.PRODUCTION_PUBLIC
    changed = {
        "other_env": replace(original, environment=env),
        "symbol": replace(original, symbol="ETHUSDT"),
        "wrong_interval": replace(original, interval="15m"),
        "duplicate": replace(original, interval="4h"),
        "unexpected": replace(original, interval="1d"),
        "candle_source": replace(original, quality=replace(
            original.quality, selected_candles=(replace(original.selected_candles[0],environment=env),)
            + original.selected_candles[1:]
        )),
        "absent": None,
        "incorrect_ready": replace(original, quality=None),
        "missing_timing": replace(original, time_reference=None),
        "attempts": replace(original, attempts=3),
        "raw_over_budget": replace(original, quality=replace(original.quality, raw_count=201)),
    }
    data[1] = changed[case]
    result, fake = fake_run(data)
    assert result.reason is reason and not result.ready and not result.dataset
    assert result.completed_intervals == ("4h",)
    assert tuple(result.skipped_intervals) == ("15m","5m")
    assert all(r is reason for r in result.skipped_intervals.values())
    assert fake.fetch_validated_candles.call_count == 2
    assert Reason.MISSING_TIMEFRAME in result.issues


@pytest.mark.parametrize(("policy","symbol","reason"), [
    (MultiTimeframePolicy(), "ETHUSDT", Reason.INVALID_SYMBOL),
    (MultiTimeframePolicy(required_intervals=("4h","1h","1h","5m")), "BTCUSDT", Reason.INVALID_POLICY),
    (MultiTimeframePolicy(max_service_invocations=3), "BTCUSDT", Reason.REQUEST_BUDGET_EXCEEDED),
    (MultiTimeframePolicy(max_api_operation_attempts=9), "BTCUSDT", Reason.REQUEST_BUDGET_EXCEEDED),
    (MultiTimeframePolicy(max_requested_candles=799), "BTCUSDT", Reason.CANDLE_BUDGET_EXCEEDED),
    (MultiTimeframePolicy(candle_limit=201), "BTCUSDT", Reason.CANDLE_BUDGET_EXCEEDED),
    (MultiTimeframePolicy(candle_limit=True), "BTCUSDT", Reason.INVALID_POLICY),
])
def test_invalid_preflight_uses_zero_calls(policy, symbol, reason):
    result, fake = fake_run([],policy=policy,timestamps=(),symbol=symbol)
    assert result.reason is reason and result.service_invocations == result.api_operation_attempts == 0
    fake.fetch_validated_candles.assert_not_called()


def test_real_service_rejects_different_environment_or_clock():
    _, service, clock, calls, _ = fixture_service()
    wrong_env = MultiTimeframeCoordinator(service, environment=api.PublicEnvironment.PRODUCTION_PUBLIC,
                                          monotonic_ms=service._monotonic_ms)
    assert wrong_env.fetch_market_dataset().reason is Reason.SOURCE_MISMATCH
    wrong_clock = MultiTimeframeCoordinator(service, environment=api.PublicEnvironment.DEMO_PUBLIC,
                                            monotonic_ms=clock.monotonic)
    assert wrong_clock.fetch_market_dataset().reason is Reason.CLOCK_UNCERTAIN
    assert calls == []


@pytest.mark.parametrize(("error","at","reason"), [
    (api.HTTPResponse(418,{"Retry-After":"32"},b'{"code":-1003,"msg":"test"}'),1,"IP_BAN"),
    (api.HTTPResponse(429,{"Retry-After":"32"},b'{"code":-1003,"msg":"test"}'),4,"RATE_LIMIT"),
    (ConnectionRefusedError("test"),3,"CONNECTION_FAILURE"),
    (TimeoutError("test"),2,"TIMEOUT"),
    (api.HTTPResponse(200,{},b"{}"),4,"INVALID_SCHEMA"),
])
def test_real_api_failure_stops_preserves_error_and_budget(error, at, reason):
    worker, _, _, calls, _ = fixture_service(error=error,at=at)
    result = worker.fetch_market_dataset()
    assert result.reason is Reason.ACQUISITION_FAILED and not result.dataset
    assert len(calls) == result.api_operation_attempts == at
    last = tuple(result.per_timeframe.values())[-1]
    assert last.api_error.reason is api.ErrorReason[reason]
    if reason in ("IP_BAN","RATE_LIMIT"):
        assert last.api_error.retry_after == "32"
    assert len(result.skipped_intervals) == 4-result.service_invocations


def test_programming_exception_stops_with_unknown_attempt_count():
    result, fake = fake_run([RuntimeError("private details")])
    assert result.reason is Reason.UNEXPECTED_SERVICE_ERROR and not result.dataset
    assert result.api_operation_attempts is None and result.unexpected_error_type == "RuntimeError"
    assert "private details" not in repr(result)
    fake.fetch_validated_candles.assert_called_once()


def retime(data, *, server_delta=0, start_delta=0, wall_jump=False):
    ref = replace(
        data.time_reference, server_time_ms=data.time_reference.server_time_ms+server_delta,
        request_start_monotonic_ms=data.time_reference.request_start_monotonic_ms+start_delta,
        rtt_ms=data.time_reference.rtt_ms-start_delta, wall_clock_discontinuity=wall_jump,
    )
    snapshot = replace(data.snapshot_metadata,time_reference=ref)
    return replace(data,time_reference=ref,snapshot_metadata=snapshot,
                   quality=replace(data.quality,snapshot_metadata=snapshot))


@pytest.mark.parametrize(("kwargs","reason","calls"), [
    ({"server_delta":11},Reason.TIME_REFERENCE_MISMATCH,4),
    ({"start_delta":-1},Reason.CLOCK_UNCERTAIN,2),
    ({"wall_jump":True},Reason.CLOCK_UNCERTAIN,2),
])
def test_inconsistent_reference_bounds_or_clocks(kwargs, reason, calls):
    results = fake_results()
    results[1] = retime(results[1],**kwargs)
    result, fake = fake_run(results)
    assert result.reason is reason and not result.dataset
    assert fake.fetch_validated_candles.call_count == calls


def test_reversed_monotonic_time_fails_stops():
    result, fake = fake_run(fake_results(),timestamps=(100,99))
    assert result.reason is Reason.CLOCK_UNCERTAIN and not result.dataset
    fake.fetch_validated_candles.assert_called_once()


@pytest.mark.parametrize(("candle_policy","end","expected"), [
    (CandleQualityPolicy(),180,Reason.MULTI_TIMEFRAME_READY),
    (CandleQualityPolicy(max_server_time_age_ms=69),180,Reason.STALE_SERVER_TIME),
    (CandleQualityPolicy(max_snapshot_age_ms=59),180,Reason.STALE_SNAPSHOT),
])
def test_final_freshness_rechecks_earlier_timeframes(candle_policy,end,expected):
    policy = MultiTimeframePolicy(candle_quality=candle_policy)
    result, _ = fake_run(fake_results(policy),policy=policy,timestamps=(100,120,140,160,end))
    assert result.reason is expected
    assert bool(result.dataset) is (expected is Reason.MULTI_TIMEFRAME_READY)


@pytest.mark.parametrize(("elapsed","expected"), [(30000,Reason.MULTI_TIMEFRAME_READY),(30001,Reason.COORDINATION_TIMEOUT)])
def test_coordination_duration_boundary(elapsed,expected):
    result,_ = fake_run(fake_results(),timestamps=(100,120,140,160,100+elapsed))
    assert result.reason is expected and result.coordination_duration_ms == elapsed


@pytest.mark.parametrize("interval", REQUIRED_INTERVALS)
@pytest.mark.parametrize(("delta","includes"), [(-1,False),(0,True),(1,True)])
def test_exact_utc_grace_threshold_for_each_timeframe(interval,delta,includes):
    # Use the real pipeline at 12:00; 12:00 is aligned for all four intervals.
    small = MultiTimeframePolicy(candle_quality=CandleQualityPolicy(minimum_closed_candles=2))
    worker, _, clock, _, _ = fixture_service(policy=small, base=HOUR+5000+delta,advance=0)
    assert clock.tick == 100
    result = worker.fetch_market_dataset()
    assert result.ready
    assert result.alignment[interval].latest_expected_open_time_ms == (
        HOUR-INTERVAL_MS[interval]*(1 if includes else 2)
    )


@pytest.mark.parametrize("interval", REQUIRED_INTERVALS)
def test_timeframe_stales_when_new_candle_becomes_due_after_capture(interval):
    small = MultiTimeframePolicy(candle_quality=CandleQualityPolicy(minimum_closed_candles=2))
    # Fetch just before grace elapses, then defer the final decision until it has elapsed.
    worker, service, clock, _, env = fixture_service(policy=small,base=HOUR+4900,advance=10)
    assert clock.tick == 100
    data = [service.fetch_validated_candles(interval=i) for i in REQUIRED_INTERVALS]
    result,_ = fake_run(data,policy=small,timestamps=(100,120,140,160,240))
    assert result.reason is Reason.STALE_TIMEFRAME
    assert result.alignment[interval].latest_selected_open_time_ms == HOUR-2*INTERVAL_MS[interval]
    assert result.alignment[interval].latest_expected_open_time_ms == HOUR-INTERVAL_MS[interval]
    assert not result.dataset and result.environment == env


def test_common_cutoff_can_remove_additional_eligible_candle_and_block_sufficiency():
    base = HOUR+5000
    policy = MultiTimeframePolicy()
    _, service, _, _, _ = fixture_service(policy=policy,base=base,advance=10)
    results = [service.fetch_validated_candles(interval=i) for i in REQUIRED_INTERVALS]
    # Move one reference's lower bound back by one tick, while keeping overlapping reference ranges.
    # A final timestamp equal to the first reference's beginning is not needed here; the 70 ms
    # wider RTT gives overlapping uncertainty while the lower cutoff precedes the grace boundary.
    original = results[0]
    ref = replace(original.time_reference,server_time_ms=HOUR+4920,
                  request_start_monotonic_ms=20,rtt_ms=90)
    snapshot = replace(original.snapshot_metadata,time_reference=ref)
    results[0] = replace(original,time_reference=ref,snapshot_metadata=snapshot,
                         quality=replace(original.quality,snapshot_metadata=snapshot))
    # Replace its old H4 selected series with valid earlier candles as if acquired before grace.
    early = BASE - (BASE-HOUR) + 4900
    _, early_service, _, _, _ = fixture_service(policy=MultiTimeframePolicy(
        candle_quality=CandleQualityPolicy(minimum_closed_candles=198)
    ),base=early,advance=0)
    early_data = early_service.fetch_validated_candles(interval="4h")
    # Add an earlier closed slot to maintain the initial minimum.
    first = early_data.selected_candles[0]
    extra = replace(first,open_time_ms=first.open_time_ms-INTERVAL_MS["4h"],
                    close_time_ms=first.close_time_ms-INTERVAL_MS["4h"])
    selected = (extra,)+early_data.selected_candles
    results[0] = replace(results[0],quality=replace(results[0].quality,selected_candles=selected))
    result,_ = fake_run(results,policy=policy,timestamps=(20,120,140,160,180))
    assert Reason.INSUFFICIENT_ALIGNED_CANDLES in result.issues
    assert result.alignment["1h"].aligned_count == 198
    assert not result.dataset


def test_gap_in_aligned_series_blocks_all_timeframes():
    data = fake_results(policy=MultiTimeframePolicy(candle_quality=CandleQualityPolicy(minimum_closed_candles=2)))
    first = data[0]
    candles = first.selected_candles[:1] + first.selected_candles[2:]
    quality = replace(first.quality,selected_candles=candles,
                      selected_count=len(candles),eligible_closed_count=len(candles))
    data[0] = replace(first,quality=quality)
    policy = MultiTimeframePolicy(candle_quality=CandleQualityPolicy(minimum_closed_candles=2))
    result,_ = fake_run(data,policy=policy)
    assert result.reason is Reason.MISSING_CANDLES and not result.dataset


def test_real_quality_insufficiency_stops_without_replacement_request():
    worker,_,_,calls,_ = fixture_service(
        base=HOUR+10,policy=MultiTimeframePolicy(),advance=0
    )
    result = worker.fetch_market_dataset()
    assert result.reason is Reason.TIMEFRAME_NOT_READY
    assert result.per_timeframe["4h"].reason is CandleQualityReason.INSUFFICIENT_CLOSED_CANDLES
    assert len(calls)==2 and not result.dataset


def test_no_credential_or_file_access(monkeypatch):
    worker,_,_,calls,_ = fixture_service()
    assert calls == []

    def forbidden(*args, **kwargs):
        pytest.fail("Coordinator attempted file or credential access")

    with monkeypatch.context() as patch:
        patch.setattr(os.environ.__class__,"__getitem__",forbidden)
        patch.setattr("builtins.open",forbidden)
        result = worker.fetch_market_dataset()
    assert result.ready
