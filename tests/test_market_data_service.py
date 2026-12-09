"""Offline service integration tests using the actual quality engine."""

import importlib
import os
import socket
import ssl
from dataclasses import replace
from decimal import Decimal
from unittest.mock import Mock, call

import pytest

from trading_bot.market import market_data_service as service
from trading_bot.market.candle_quality import CandleQualityPolicy, CandleQualityReason
from trading_bot.providers import binance_public as api
from trading_bot.providers.binance_klines import Candle, INTERVAL_MS


BOUNDARY = 1_796_342_400_000
POLICY = CandleQualityPolicy(minimum_closed_candles=1)
CLOCK = (100, 200, 210, 230, 240)


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    def forbidden(*args, **kwargs):
        pytest.fail("Offline service test attempted DNS or a socket connection")

    monkeypatch.setattr(socket, "getaddrinfo", forbidden)
    monkeypatch.setattr(socket.socket, "connect", forbidden)
    monkeypatch.setattr(socket.socket, "connect_ex", forbidden)


def bar(slot, interval="5m", *, environment=None, symbol="BTCUSDT"):
    duration = INTERVAL_MS[interval]
    opened = BOUNDARY + slot * duration
    return Candle(
        environment=api.PublicEnvironment.DEMO_PUBLIC if environment is None else environment,
        symbol=symbol, interval=interval,
        open_time_ms=opened, close_time_ms=opened + duration - 1,
        open=Decimal("10"), high=Decimal("11"), low=Decimal("9"), close=Decimal("10.5"),
        base_volume=Decimal("2"), quote_volume=Decimal("20"), trade_count=4,
        taker_buy_base_volume=Decimal("1"), taker_buy_quote_volume=Decimal("10"),
    )


def setup(
    candles=None, *, environment=None, policy=POLICY, server_ms=BOUNDARY + 5_000,
    clock=CLOCK, wall=(1_000, 1_100, 1_110, 1_130),
):
    client = Mock(spec=api.BinancePublicClient)
    client.environment = api.PublicEnvironment.DEMO_PUBLIC if environment is None else environment
    client.get_server_time.return_value = server_ms
    client.get_klines.return_value = (bar(-1),) if candles is None else candles
    worker = service.MarketDataService(
        client, policy, monotonic_ms=Mock(side_effect=clock), wall_ms=Mock(side_effect=wall)
    )
    return worker, client


@pytest.mark.parametrize("environment_name", ["PRODUCTION_PUBLIC", "DEMO_PUBLIC"])
@pytest.mark.parametrize("interval", ["4h", "1h", "15m", "5m"])
def test_ready_metadata_and_operation_order(environment_name, interval):
    environment = api.PublicEnvironment(environment_name)
    closed = bar(-1, interval, environment=environment)
    worker, client = setup((closed, bar(0, interval, environment=environment)), environment=environment)
    client.get_server_time.assert_not_called()
    client.get_klines.assert_not_called()
    result = worker.fetch_validated_candles(interval=interval, limit=150)
    assert client.method_calls == [
        call.get_server_time(), call.get_klines(symbol="BTCUSDT", interval=interval, limit=150),
    ]
    assert result.status is service.MarketDataStatus.DATA_READY
    assert result.reason is CandleQualityReason.DATA_READY
    assert result.ready and result.acquisition_succeeded
    assert result.attempts == 2 and result.selected_candles == (closed,)
    assert result.selected_candles[0] is closed
    assert result.environment == environment and result.requested_limit == 150
    reference = result.time_reference
    assert reference.environment == environment
    assert reference.server_time_ms == BOUNDARY + 5_000
    assert (reference.request_start_monotonic_ms, reference.request_end_monotonic_ms) == (100, 200)
    assert reference.rtt_ms == 100 and reference.wall_clock_discontinuity is False
    meta = result.snapshot_metadata
    assert meta.time_reference is reference
    assert (meta.acquisition_start_monotonic_ms, meta.acquisition_end_monotonic_ms) == (210, 230)
    assert (meta.environment, meta.symbol, meta.interval) == (environment, "BTCUSDT", interval)
    assert (result.quality.server_time_sample_age_ms, result.quality.snapshot_age_ms) == (40, 10)
    assert result.quality.forming_or_uncertain_count == 1


def test_default_request():
    worker, client = setup((bar(-1, "4h"),))
    assert worker.fetch_validated_candles().ready
    client.get_klines.assert_called_once_with(symbol="BTCUSDT", interval="4h", limit=200)


@pytest.mark.parametrize(("kwargs", "reason"), [
    ({"symbol": "ETHUSDT"}, "INVALID_SYMBOL"),
    ({"symbol": "BTCUSDT&limit=10"}, "INVALID_SYMBOL"),
    ({"interval": "1d"}, "INVALID_INTERVAL"),
    ({"interval": "4h&limit=10"}, "INVALID_INTERVAL"),
    ({"limit": True}, "INVALID_PARAMETER"),
    ({"limit": 0}, "INVALID_PARAMETER"),
    ({"limit": 1001}, "INVALID_PARAMETER"),
    ({"limit": 200.0}, "INVALID_PARAMETER"),
])
def test_invalid_input_blocks_before_clock_or_client(kwargs, reason):
    worker, client = setup(clock=(), wall=())
    result = worker.fetch_validated_candles(**kwargs)
    assert result.status is service.MarketDataStatus.INVALID_REQUEST
    assert result.reason is api.ErrorReason[reason]
    assert result.attempts == 0 and result.quality is None and result.selected_candles == ()
    assert client.method_calls == []


def test_invalid_policy_blocks_calls():
    worker, client = setup(policy={"minimum_closed_candles": 0}, clock=(), wall=())
    result = worker.fetch_validated_candles()
    assert result.status is service.MarketDataStatus.INVALID_REQUEST
    assert result.attempts == 0 and not result.ready
    assert client.method_calls == []


@pytest.mark.parametrize(("reason", "status"), [
    ("CONNECTION_FAILURE", None), ("TIMEOUT", None), ("IP_BAN", 418), ("RATE_LIMIT", 429),
    ("INVALID_SCHEMA", 200),
])
def test_server_api_error_stops_before_candles(reason, status):
    worker, client = setup()
    client.get_server_time.side_effect = api.PublicAPIError(
        api.ErrorReason[reason], status=status, binance_code=-1003, retry_after="60",
        weight_headers={"x-mbx-used-weight-1m": "3"},
    )
    result = worker.fetch_validated_candles(interval="5m")
    assert result.status is service.MarketDataStatus.API_FAILURE
    assert result.reason is api.ErrorReason[reason]
    assert result.attempts == 1 and result.time_reference is None
    assert result.quality is None and result.selected_candles == ()
    assert client.method_calls == [call.get_server_time()]
    error = result.api_error
    assert error.endpoint == "/api/v3/time" and error.environment == client.environment
    assert error.status == status and error.binance_code == -1003 and error.retry_after == "60"
    assert error.weight_headers == (("x-mbx-used-weight-1m", "3"),)


@pytest.mark.parametrize(("options", "reason"), [
    ({"server_ms": True}, CandleQualityReason.CLOCK_UNCERTAIN),
    ({"server_ms": BOUNDARY // 1000}, CandleQualityReason.CLOCK_UNCERTAIN),
    ({"server_ms": "1796342400000"}, CandleQualityReason.CLOCK_UNCERTAIN),
    ({"clock": (100, 5_101, 5_102), "wall": (1_000, 6_001, 6_002)}, CandleQualityReason.CLOCK_UNCERTAIN),
    ({"clock": (100, 90, 210)}, CandleQualityReason.CLOCK_UNCERTAIN),
    ({"clock": (100, 200, 199)}, CandleQualityReason.CLOCK_UNCERTAIN),
    ({"clock": (100, 200, 30_201)}, CandleQualityReason.STALE_SERVER_TIME),
    ({"wall": (1_000, 999, 1_110)}, CandleQualityReason.CLOCK_UNCERTAIN),
    ({"wall": (1_000, 1_201, 1_211)}, CandleQualityReason.CLOCK_UNCERTAIN),
])
def test_bad_reference_never_fetches_klines(options, reason):
    worker, client = setup(**options)
    result = worker.fetch_validated_candles(interval="5m")
    assert result.status is service.MarketDataStatus.INVALID_TIME_REFERENCE
    assert result.reason is reason
    assert result.attempts == 1 and result.time_reference is not None
    assert result.snapshot_metadata is None and result.quality is None
    assert client.method_calls == [call.get_server_time()]


@pytest.mark.parametrize(("reason", "status"), [
    ("CONNECTION_FAILURE", None), ("TIMEOUT", None), ("HTTP_SERVER_ERROR", 503),
    ("INVALID_SCHEMA", 200), ("INVALID_JSON", 200), ("INVALID_HTTP_RESPONSE", 302),
    ("RATE_LIMIT", 429), ("IP_BAN", 418),
])
def test_kline_api_error_stops_without_fallback(reason, status):
    worker, client = setup()
    endpoint = "/api/v3/klines?symbol=BTCUSDT&interval=5m&limit=200"
    client.get_klines.side_effect = api.PublicAPIError(
        api.ErrorReason[reason], environment=client.environment, endpoint=endpoint, status=status
    )
    result = worker.fetch_validated_candles(interval="5m")
    assert result.status is service.MarketDataStatus.API_FAILURE
    assert result.api_error.endpoint == endpoint and result.api_error.status == status
    assert result.attempts == 2 and result.time_reference is not None
    assert result.snapshot_metadata is None and result.quality is None and not result.acquisition_succeeded
    assert result.selected_candles == ()
    assert client.method_calls == [
        call.get_server_time(), call.get_klines(symbol="BTCUSDT", interval="5m", limit=200),
    ]


@pytest.mark.parametrize(("case", "reason"), [
    ("empty", CandleQualityReason.EMPTY_DATA), ("wrong-env", CandleQualityReason.SOURCE_MISMATCH),
    ("mixed", CandleQualityReason.SOURCE_MISMATCH), ("symbol", CandleQualityReason.SYMBOL_MISMATCH),
    ("interval", CandleQualityReason.INTERVAL_MISMATCH), ("gap", CandleQualityReason.MISSING_CANDLES),
    ("duplicate", CandleQualityReason.DUPLICATE_CANDLES), ("order", CandleQualityReason.OUT_OF_ORDER),
    ("missing-latest", CandleQualityReason.STALE_CANDLES),
    ("insufficient", CandleQualityReason.INSUFFICIENT_CLOSED_CANDLES),
])
def test_real_quality_failures_expose_no_analysis_rows(case, reason):
    wrong_env = bar(-2, environment=api.PublicEnvironment.PRODUCTION_PUBLIC)
    candles = {
        "empty": (), "wrong-env": (wrong_env,), "mixed": (wrong_env, bar(-1)),
        "symbol": (bar(-1, symbol="ETHUSDT"),), "interval": (bar(-1, "1h"),),
        "gap": (bar(-3), bar(-1)), "duplicate": (bar(-1), bar(-1)),
        "order": (bar(-1), bar(-2)), "missing-latest": (bar(-2),),
        "insufficient": (bar(-1), bar(0)),
    }
    policy = replace(POLICY, minimum_closed_candles=2) if case == "insufficient" else POLICY
    worker, client = setup(candles[case], policy=policy)
    result = worker.fetch_validated_candles(interval="5m", limit=2)
    assert result.status is service.MarketDataStatus.QUALITY_FAILURE
    assert result.reason is reason and result.reason is result.quality.reason
    assert result.attempts == 2 and result.acquisition_succeeded
    assert not result.ready and result.selected_candles == ()
    client.get_klines.assert_called_once()


@pytest.mark.parametrize(("server_delta", "ready"), [(4_950, True), (4_970, False)])
def test_candle_inside_grace_is_excluded(server_delta, ready):
    worker, _ = setup((bar(-2), bar(-1)), server_ms=BOUNDARY + server_delta)
    result = worker.fetch_validated_candles(interval="5m")
    assert result.ready is ready
    assert result.selected_candles == ((bar(-2),) if ready else ())
    assert result.quality.forming_or_uncertain_count == 1
    assert result.reason is (
        CandleQualityReason.DATA_READY if ready else CandleQualityReason.STALE_CANDLES
    )


def test_later_evaluation_does_not_promote_old_snapshot_candle():
    worker, _ = setup((bar(-2), bar(-1)), server_ms=BOUNDARY - 100, clock=(100, 200, 210, 230, 5_400))
    result = worker.fetch_validated_candles(interval="5m")
    assert result.reason is CandleQualityReason.STALE_CANDLES
    assert result.quality.forming_or_uncertain_count == 1
    assert result.selected_candles == ()


@pytest.mark.parametrize(("clock", "policy", "reason"), [
    ((100, 200, 210, 230, 30_201), POLICY, CandleQualityReason.STALE_SERVER_TIME),
    ((100, 200, 210, 230, 281), replace(POLICY, max_snapshot_age_ms=50), CandleQualityReason.STALE_SNAPSHOT),
    ((100, 200, 210, 230, 229), POLICY, CandleQualityReason.SNAPSHOT_TIMING_UNCERTAIN),
    ((100, 200, 210, 209, 240), POLICY, CandleQualityReason.SNAPSHOT_TIMING_UNCERTAIN),
])
def test_timing_fails_closed_after_kline_call(clock, policy, reason):
    worker, _ = setup(clock=clock, policy=policy)
    result = worker.fetch_validated_candles(interval="5m")
    assert result.attempts == 2 and result.quality is not None
    assert result.reason is reason and result.selected_candles == ()


def test_snapshot_wall_discontinuity_blocks_without_fabricated_quality():
    worker, _ = setup(wall=(1_000, 1_100, 1_110, 1_109))
    result = worker.fetch_validated_candles(interval="5m")
    assert result.status is service.MarketDataStatus.QUALITY_FAILURE
    assert result.reason is CandleQualityReason.SNAPSHOT_TIMING_UNCERTAIN
    assert result.attempts == 2 and result.acquisition_succeeded
    assert result.quality is None and result.selected_candles == ()


@pytest.mark.parametrize("stage", ["before", "after-time", "after-klines"])
def test_client_environment_changes_fail_closed(stage):
    worker, client = setup()

    def change(value):
        client.environment = api.PublicEnvironment.PRODUCTION_PUBLIC
        return value

    if stage == "before":
        change(None)
    elif stage == "after-time":
        client.get_server_time.side_effect = lambda: change(BOUNDARY + 5_000)
    else:
        client.get_klines.side_effect = lambda **_: change((bar(-1),))
    result = worker.fetch_validated_candles(interval="5m")
    assert not result.ready and result.selected_candles == ()
    assert result.attempts == {"before": 0, "after-time": 1, "after-klines": 2}[stage]


def test_existing_client_classifies_tls_transport_error_without_retry():
    transport = Mock(side_effect=ssl.SSLCertVerificationError("local certificate details"))
    client = api.BinancePublicClient(transport=transport)
    worker = service.MarketDataService(client, POLICY, monotonic_ms=lambda: 100, wall_ms=lambda: 100)
    result = worker.fetch_validated_candles()
    assert result.status is service.MarketDataStatus.API_FAILURE
    assert result.reason is api.ErrorReason.CONNECTION_FAILURE
    assert result.api_error.status is None
    assert "certificate details" not in repr(result)
    transport.assert_called_once()


def test_unexpected_programming_exception_propagates():
    worker, client = setup()
    client.get_klines.side_effect = RuntimeError("unexpected bug")
    with pytest.raises(RuntimeError, match="unexpected bug"):
        worker.fetch_validated_candles(interval="5m")


def test_import_and_construction_do_not_fetch_or_read_credentials(monkeypatch):
    importlib.reload(service)
    worker, client = setup()
    assert client.method_calls == []

    def forbidden(*args, **kwargs):
        pytest.fail("Market service attempted credential or filesystem access")

    with monkeypatch.context() as patch:
        patch.setattr(os.environ.__class__, "__getitem__", forbidden)
        patch.setattr("builtins.open", forbidden)
        result = worker.fetch_validated_candles(interval="5m")
    assert result.ready
