"""Offline history pagination tests using synthetic candle rows."""

import json
import os
import socket
from dataclasses import FrozenInstanceError, replace
from decimal import Decimal
from unittest.mock import Mock, call

import pytest

from trading_bot.market.historical_pagination import (
    HISTORICAL_RUNTIME_CONTRACTS,
    HistoricalBoundaryContract as Contract,
    HistoricalCutoff,
    HistoricalDataReason as Reason,
    HistoricalPaginationPolicy as Policy,
    HistoricalPaginationService,
    HistoricalRuntimeAuthorization,
    HistoricalWindow,
)
from trading_bot.providers import binance_public as api
from trading_bot.providers.binance_klines import INTERVAL_MS, Candle


START = 1_600_041_600_000
DURATION = INTERVAL_MS["5m"]


@pytest.fixture(autouse=True)
def deny_network(monkeypatch):
    def forbidden(*args, **kwargs):
        pytest.fail("Offline history attempted DNS resolution or a socket connection")

    monkeypatch.setattr(socket, "getaddrinfo", forbidden)
    monkeypatch.setattr(socket.socket, "connect", forbidden)
    monkeypatch.setattr(socket.socket, "connect_ex", forbidden)


def candle(slot, interval="5m", *, environment=None, symbol="BTCUSDT"):
    duration = INTERVAL_MS[interval]
    opened = START + slot * duration
    return Candle(
        environment=environment or api.PublicEnvironment.DEMO_PUBLIC, symbol=symbol, interval=interval,
        open_time_ms=opened, close_time_ms=opened + duration - 1,
        open=Decimal("10.10000000000000000000000000001"), high=Decimal("11"), low=Decimal("9"),
        close=Decimal("10.5"), base_volume=Decimal("2"), quote_volume=Decimal("20"),
        trade_count=4, taker_buy_base_volume=Decimal("1"), taker_buy_quote_volume=Decimal("10"),
    )


class FakeClient:
    def __init__(self, environment, pages):
        self.environment = environment
        self.get_klines = Mock(side_effect=pages)


def run(
    pages=(), *, count=3, interval="5m", symbol="BTCUSDT", environment=None,
    policy=Policy(page_size=2), contract=Contract.SYNTHETIC_CANDIDATE,
    window=None, cutoff=None, client_environment=None,
):
    environment = api.PublicEnvironment.DEMO_PUBLIC if environment is None else environment
    client = FakeClient(environment if client_environment is None else client_environment, pages)
    worker = HistoricalPaginationService(client, policy, environment=environment, boundary_contract=contract)
    duration = INTERVAL_MS.get(interval, DURATION)
    window = window if window is not None else HistoricalWindow(START, START + count * duration)
    cutoff = cutoff if cutoff is not None else HistoricalCutoff(
        START + count * duration + 5_000, environment, "synthetic caller reference",
    )
    result = worker.fetch_history(symbol=symbol, interval=interval, window=window, trusted_cutoff=cutoff)
    return result, client


@pytest.mark.parametrize("interval", ["4h", "1h", "15m", "5m"])
@pytest.mark.parametrize("environment_name", ["PRODUCTION_PUBLIC", "DEMO_PUBLIC"])
def test_all_intervals_and_environments(interval, environment_name):
    environment = api.PublicEnvironment(environment_name)
    fixture = candle(0, interval, environment=environment)
    result, client = run([(fixture,)], count=1, interval=interval, environment=environment)
    assert result.ready and result.reason is Reason.HISTORY_READY and result.issues == ()
    assert result.expected_count == result.received_count == result.validated_count == 1
    assert result.candles[0] is fixture
    assert result.environment == result.cutoff.environment == environment
    assert result.cutoff.provenance == "synthetic caller reference"
    assert result.boundary_contract is Contract.SYNTHETIC_CANDIDATE
    assert result.confirmed_http_requests is None
    client.get_klines.assert_called_once_with(
        symbol="BTCUSDT", interval=interval, limit=1,
        start_time_ms=START, end_time_ms=START + INTERVAL_MS[interval] - 1,
    )


@pytest.mark.parametrize(("page_size", "sizes"), [
    (10, (4,)), (2, (2, 2)), (2, (2, 2, 1)), (1, (1, 1, 1, 1)), (1000, (4,)),
])
def test_exact_page_limits_cursors_and_no_final_extra_request(page_size, sizes):
    count = sum(sizes)
    originals = [candle(i) for i in range(count)]
    pages, start = [], 0
    for size in sizes:
        pages.append(originals[start:start + size])
        start += size
    policy = Policy(page_size=page_size, max_requests=len(sizes), max_total_candles=count)
    result, client = run(pages, count=count, policy=policy)
    assert result.ready and result.candles == tuple(originals)
    assert all(left is right for left, right in zip(result.candles, originals))
    assert result.attempts == result.completed_pages == len(sizes)
    assert result.expected_count == result.received_count == result.validated_count == count
    assert result.first_validated_open_time_ms == START
    assert result.last_validated_open_time_ms == START + (count - 1) * DURATION
    assert result.next_cursor_ms == result.window.end_exclusive_ms
    cursor = START
    for call, evidence, size in zip(client.get_klines.call_args_list, result.pages, sizes):
        end = cursor + size * DURATION
        assert call.kwargs == {
            "symbol": "BTCUSDT", "interval": "5m", "limit": size,
            "start_time_ms": cursor, "end_time_ms": end - 1,
        }
        assert evidence.cursor_ms == cursor and evidence.accepted_next_cursor_ms == end
        cursor = end
    assert client.get_klines.call_count == len(sizes)
    with pytest.raises(FrozenInstanceError):
        result.validated_count = 0


def test_old_history_is_not_checked_against_wall_time():
    result, _ = run([(candle(0),)], count=1, cutoff=HistoricalCutoff(
        1_796_342_400_000, api.PublicEnvironment.DEMO_PUBLIC, "older history fixture",
    ))
    assert result.ready


def runtime_setup(
    *, environment_name="PRODUCTION_PUBLIC", interval="5m", count=3,
    policy=Policy(page_size=2), transport=None, state=Contract.EVIDENCE_BACKED,
):
    environment = api.PublicEnvironment(environment_name)
    contract = HISTORICAL_RUNTIME_CONTRACTS[environment, interval]
    window = HistoricalWindow(START, START + count * INTERVAL_MS[interval])
    cutoff = HistoricalCutoff(window.end_exclusive_ms + 5000, environment, "synthetic same-host cutoff")
    authorization = HistoricalRuntimeAuthorization(
        contract.identifier, environment, contract.origin, "BTCUSDT", interval, window,
        contract.max_page_size, 5, 1500,
    )
    transport = Mock() if transport is None else transport
    client = api.BinancePublicClient(environment, transport=transport)
    worker = HistoricalPaginationService(client, policy, environment=environment, boundary_contract=state)
    return worker, transport, {
        "window": window, "trusted_cutoff": cutoff, "interval": interval,
        "runtime_authorization": authorization,
    }


def runtime_page(start, count, interval):
    step = INTERVAL_MS[interval]
    rows = [
        [opened, "10.10000000000000000000000000001", "11", "9", "10.5",
         "2", opened + step - 1, "20", 4, "1", "10", "0"]
        for opened in range(start, start + count * step, step)
    ]
    return api.HTTPResponse(200, {}, json.dumps(rows, separators=(",", ":")).encode())


def test_registry_has_immutable_independent_scopes():
    registry = HISTORICAL_RUNTIME_CONTRACTS
    limits = {"4h":200, "1h":200, "15m":200, "5m":1000}
    expected = {
        api.PublicEnvironment.PRODUCTION_PUBLIC: "https://data-api.binance.vision",
        api.PublicEnvironment.DEMO_PUBLIC: "https://demo-api.binance.com",
    }
    assert set(registry) == {(environment, interval) for environment in expected for interval in limits}
    assert len({c.identifier for c in registry.values()}) == 8
    for (environment, interval), contract in registry.items():
        assert contract.environment == environment and contract.origin == expected[environment]
        assert contract.interval == interval and contract.symbol == "BTCUSDT"
        assert contract.max_page_size == limits[interval]
        assert contract.evidence_classification == "EMPIRICALLY_VERIFIED"
        assert "02.05D.3C" in contract.evidence_references
        assert ("02.05D.3B" in contract.evidence_references) == (interval == "5m")
        assert any("1000 contiguous" in s for s in contract.observation_scope) == (interval == "5m")
        with pytest.raises(FrozenInstanceError):
            contract.max_page_size = 2000
    with pytest.raises(TypeError):
        registry[(api.PublicEnvironment.DEMO_PUBLIC, "2h")] = None


def test_evidence_alone_does_not_authorize_construction_or_fetch():
    worker, transport, args = runtime_setup()
    transport.assert_not_called()
    args.pop("runtime_authorization")
    result = worker.fetch_history(**args)
    assert result.reason is Reason.RUNTIME_AUTHORIZATION_REQUIRED
    assert result.runtime_contract is not None
    assert result.attempts == 0 and result.candles == ()
    transport.assert_not_called()


def test_default_contract_is_locked_for_real_client():
    transport = Mock()
    environment = api.PublicEnvironment.DEMO_PUBLIC
    client = api.BinancePublicClient(environment, transport=transport)
    worker = HistoricalPaginationService(client, environment=environment)
    result = worker.fetch_history(
        interval="5m", window=HistoricalWindow(START, START + DURATION),
        trusted_cutoff=HistoricalCutoff(START + DURATION + 5000, environment, "fixture"),
    )
    assert result.boundary_contract is Contract.UNVERIFIED
    assert result.reason is Reason.CONTRACT_UNVERIFIED and result.attempts == 0
    transport.assert_not_called()


@pytest.mark.parametrize("state", [Contract.UNVERIFIED, Contract.SYNTHETIC_CANDIDATE])
def test_authorization_cannot_unlock_other_states(state):
    worker, transport, args = runtime_setup(state=state)
    result = worker.fetch_history(**args)
    assert result.reason is Reason.CONTRACT_UNVERIFIED
    assert result.attempts == 0
    transport.assert_not_called()


@pytest.mark.parametrize(("field", "value"), [
    ("contract_id", "other-contract"),
    ("environment", api.PublicEnvironment.DEMO_PUBLIC),
    ("origin", "https://demo-api.binance.com"),
    ("origin", "https://data-api.binance.vision:443"),
    ("symbol", "ETHUSDT"),
    ("interval", "1h"),
    ("window", HistoricalWindow(START - DURATION, START + 4*DURATION)),
    ("window", HistoricalWindow(START, START + 2*DURATION)),
    ("max_page_size", True),
    ("max_page_size", 1001),
    ("max_requests", 0),
    ("max_requests", True),
    ("max_total_candles", "10"),
])
def test_authorization_scope_and_malformed_values(field, value):
    worker, transport, args = runtime_setup()
    args["runtime_authorization"] = replace(args["runtime_authorization"], **{field: value})
    result = worker.fetch_history(**args)
    assert result.reason is Reason.AUTHORIZATION_SCOPE_MISMATCH
    assert result.attempts == 0 and not result.ready and result.candles == ()
    transport.assert_not_called()


def test_arbitrary_authorization_rejected():
    worker, transport, args = runtime_setup()
    args["runtime_authorization"] = True
    assert worker.fetch_history(**args).reason is Reason.AUTHORIZATION_SCOPE_MISMATCH
    transport.assert_not_called()


def test_wrong_client_origin_fails_before_requests(monkeypatch):
    worker, transport, args = runtime_setup()
    monkeypatch.setitem(api._ORIGINS, api.PublicEnvironment.PRODUCTION_PUBLIC, "https://other.invalid")
    result = worker.fetch_history(**args)
    assert result.reason is Reason.CONTRACT_SCOPE_MISMATCH
    assert result.attempts == 0
    transport.assert_not_called()


def test_wrong_client_environment_fails_before_requests():
    worker, transport, args = runtime_setup()
    args["trusted_cutoff"] = replace(
        args["trusted_cutoff"], environment=api.PublicEnvironment.DEMO_PUBLIC
    )
    result = worker.fetch_history(**args)
    assert result.reason is Reason.SOURCE_MISMATCH
    transport.assert_not_called()


@pytest.mark.parametrize("provenance", ["", "  ", None])
def test_runtime_cutoff_requires_named_provenance(provenance):
    worker, transport, args = runtime_setup()
    args["trusted_cutoff"] = replace(args["trusted_cutoff"], provenance=provenance)
    result = worker.fetch_history(**args)
    assert result.reason is Reason.INVALID_CUTOFF
    transport.assert_not_called()


@pytest.mark.parametrize("interval", ["4h", "1h", "15m"])
def test_over_registry_page_size_rejected_even_for_small_window(interval):
    worker, transport, args = runtime_setup(interval=interval, policy=Policy(page_size=201))
    result = worker.fetch_history(**args)
    assert result.reason is Reason.PAGE_SIZE_NOT_SUPPORTED
    assert result.requested_page_size == 201 and result.effective_page_cap == 200
    assert result.attempts == 0 and result.candles == ()
    transport.assert_not_called()


@pytest.mark.parametrize(("field", "value", "reason"), [
    ("max_page_size", 1, Reason.PAGE_SIZE_NOT_SUPPORTED),
    ("max_requests", 1, Reason.REQUEST_BUDGET_EXCEEDED),
    ("max_total_candles", 2, Reason.CANDLE_BUDGET_EXCEEDED),
])
def test_authorization_limits_never_clamp_or_trigger_a_request(field, value, reason):
    worker, transport, args = runtime_setup()
    args["runtime_authorization"] = replace(args["runtime_authorization"], **{field: value})
    result = worker.fetch_history(**args)
    assert result.reason is reason
    assert result.attempts == 0 and result.candles == ()
    transport.assert_not_called()


@pytest.mark.parametrize(("interval", "page_size"), [("4h", 200), ("5m", 1000)])
def test_authorized_page_cap_parses_full_page_offline(interval, page_size):
    transport = Mock(return_value=runtime_page(START, page_size, interval))
    worker, _, args = runtime_setup(
        environment_name="DEMO_PUBLIC", interval=interval, count=page_size,
        policy=Policy(page_size=page_size), transport=transport,
    )
    result = worker.fetch_history(**args)
    assert result.ready and result.validated_count == len(result.candles) == page_size
    assert result.attempts == 1 and result.pages[0].request_limit == page_size
    assert result.effective_page_cap == page_size and result.confirmed_http_requests is None
    transport.assert_called_once()
    assert f"limit={page_size}" in transport.call_args.kwargs["url"]


def test_m5_over_1000_is_invalid_policy():
    with pytest.raises(ValueError, match="page_size"):
        Policy(page_size=1001)
    assert Policy().page_size == 200


@pytest.mark.parametrize("environment_name", ["PRODUCTION_PUBLIC", "DEMO_PUBLIC"])
def test_runtime_mock_transport_full_validation_and_exact_budget(environment_name):
    transport = Mock(side_effect=[runtime_page(START,2,"5m"),runtime_page(START+2*DURATION,1,"5m")])
    worker, _, args = runtime_setup(
        environment_name=environment_name, transport=transport,
        policy=Policy(page_size=2,max_requests=2,max_total_candles=3),
    )
    args["runtime_authorization"] = replace(
        args["runtime_authorization"], max_page_size=2, max_requests=2, max_total_candles=3,
    )
    result = worker.fetch_history(**args)
    assert result.ready and len(result.candles) == result.expected_count == 3
    assert result.completed_pages == result.attempts == 2
    assert result.runtime_authorization is args["runtime_authorization"]
    assert result.effective_page_cap == 2 and result.effective_request_budget == 2
    assert result.effective_candle_budget == 3
    assert [c.open_time_ms for c in result.candles] == [START+i*DURATION for i in range(3)]
    assert all(c.environment == result.environment for c in result.candles)
    assert result.candles[0].open == Decimal("10.10000000000000000000000000001")
    origin = result.runtime_contract.origin
    assert transport.call_args_list == [
        call(method="GET", url=origin + "/api/v3/klines?symbol=BTCUSDT&interval=5m"
             + f"&limit={count}&startTime={start}&endTime={start+count*DURATION-1}",
             headers={"Accept":"application/json","Accept-Encoding":"identity"}, timeout=5.0)
        for start, count in [(START,2),(START+2*DURATION,1)]
    ]


def test_request_scope_is_not_reused_on_next_invocation():
    transport = Mock(return_value=runtime_page(START,1,"5m"))
    worker, _, args = runtime_setup(count=1, transport=transport)
    assert worker.fetch_history(**args).ready
    args.pop("runtime_authorization")
    assert worker.fetch_history(**args).reason is Reason.RUNTIME_AUTHORIZATION_REQUIRED
    transport.assert_called_once()


def test_runtime_later_error_discards_validated_history():
    transport = Mock(side_effect=[
        runtime_page(START,2,"5m"),
        api.HTTPResponse(429,{"Retry-After":"30"},b'{"code":-1003,"msg":"test limit"}'),
    ])
    worker, _, args = runtime_setup(transport=transport)
    result = worker.fetch_history(**args)
    assert result.reason is Reason.API_ERROR and result.api_error.reason is api.ErrorReason.RATE_LIMIT
    assert result.api_error.status == 429 and result.api_error.retry_after == "30"
    assert result.attempts == 2 and result.completed_pages == 1 and result.validated_count == 2
    assert not result.ready and result.candles == ()
    assert transport.call_count == 2


def test_origin_change_during_page_blocks_history(monkeypatch):
    def receive(**_request):
        monkeypatch.setitem(api._ORIGINS, api.PublicEnvironment.PRODUCTION_PUBLIC, "https://other.invalid")
        return runtime_page(START, 2, "5m")

    transport = Mock(side_effect=receive)
    worker, _, args = runtime_setup(transport=transport)
    result = worker.fetch_history(**args)
    assert result.reason is Reason.CONTRACT_SCOPE_MISMATCH
    assert result.attempts == 1 and result.completed_pages == 0 and result.candles == ()
    transport.assert_called_once()


@pytest.mark.parametrize("contract", [Contract.UNVERIFIED, "SYNTHETIC_CANDIDATE", "EMPIRICALLY_VERIFIED"])
def test_unverified_or_untyped_contract_is_blocked(contract):
    result, client = run(contract=contract)
    assert result.reason is Reason.CONTRACT_UNVERIFIED
    assert result.attempts == 0 and result.candles == ()
    client.get_klines.assert_not_called()


@pytest.mark.parametrize("contract", [Contract.UNVERIFIED, Contract.SYNTHETIC_CANDIDATE])
def test_real_provider_gets_no_route_to_acquisition(contract):
    transport = Mock()
    environment = api.PublicEnvironment.PRODUCTION_PUBLIC
    client = api.BinancePublicClient(environment, transport=transport)
    worker = HistoricalPaginationService(client, environment=environment, boundary_contract=contract)
    result = worker.fetch_history(
        interval="5m", window=HistoricalWindow(START, START + DURATION),
        trusted_cutoff=HistoricalCutoff(START + DURATION + 5000, environment, "caller"),
    )
    assert result.reason is Reason.CONTRACT_UNVERIFIED
    transport.assert_not_called()


@pytest.mark.parametrize(("kwargs", "reason"), [
    ({"window": HistoricalWindow(START + DURATION, START)}, Reason.INVALID_WINDOW),
    ({"window": HistoricalWindow(START, START)}, Reason.INVALID_WINDOW),
    ({"window": HistoricalWindow(START + 1, START + DURATION)}, Reason.INVALID_WINDOW),
    ({"window": HistoricalWindow(START, START + DURATION + 1)}, Reason.INVALID_WINDOW),
    ({"window": HistoricalWindow(True, START + DURATION)}, Reason.INVALID_WINDOW),
    ({"window": HistoricalWindow(float(START), START + DURATION)}, Reason.INVALID_WINDOW),
    ({"window": HistoricalWindow(START, str(START + DURATION))}, Reason.INVALID_WINDOW),
    ({"window": HistoricalWindow(0, START + DURATION)}, Reason.INVALID_WINDOW),
    ({"window": HistoricalWindow(START // 1_000, START + DURATION)}, Reason.INVALID_WINDOW),
    ({"window": HistoricalWindow(START, START * 1_000)}, Reason.INVALID_WINDOW),
    ({"symbol": "ETHUSDT"}, Reason.SYMBOL_MISMATCH),
    ({"symbol": "BTCUSDT&limit=1000"}, Reason.SYMBOL_MISMATCH),
    ({"interval": "1m"}, Reason.INTERVAL_MISMATCH),
    ({"environment": "testnet"}, Reason.SOURCE_MISMATCH),
    ({"policy": {"page_size": 0}}, Reason.INVALID_POLICY),
    ({"policy": Policy(page_size=2, max_requests=1)}, Reason.REQUEST_BUDGET_EXCEEDED),
    ({"policy": Policy(max_total_candles=2)}, Reason.CANDLE_BUDGET_EXCEEDED),
])
def test_invalid_request_never_invokes_client(kwargs, reason):
    result, client = run(**kwargs)
    assert result.reason is reason
    assert result.attempts == 0 and result.pages == () and result.candles == ()
    client.get_klines.assert_not_called()


@pytest.mark.parametrize("changes", [
    {"page_size": 0}, {"page_size": 1001}, {"page_size": True}, {"page_size": 2.0},
    {"max_requests": False}, {"max_requests": 0}, {"max_requests": float("inf")},
    {"max_total_candles": -1}, {"max_total_candles": 2.0}, {"close_grace_ms": -1},
    {"close_grace_ms": True},
])
def test_invalid_policy_values(changes):
    with pytest.raises(ValueError):
        Policy(**changes)


@pytest.mark.parametrize(("offset", "ready"), [(5000, True), (4999, False), (0, False), (-1, False), (-DURATION - 1, False)])
def test_window_cutoff_grace_forming_and_future(offset, ready):
    cutoff = HistoricalCutoff(START + DURATION + offset, api.PublicEnvironment.DEMO_PUBLIC, "clock fixture")
    result, client = run([(candle(0),)], count=1, cutoff=cutoff)
    assert result.ready is ready
    if ready:
        client.get_klines.assert_called_once()
    else:
        assert result.reason is Reason.CUTOFF_VIOLATION
        client.get_klines.assert_not_called()


@pytest.mark.parametrize(("value", "provenance"), [(True, "test"), ("now", "test"), (-1, "test"), (START, " ")])
def test_invalid_cutoff(value, provenance):
    cutoff = HistoricalCutoff(value, api.PublicEnvironment.DEMO_PUBLIC, provenance)
    result, client = run(cutoff=cutoff)
    assert result.reason is Reason.INVALID_CUTOFF
    client.get_klines.assert_not_called()


def test_cutoff_environment_must_match_bound_environment():
    cutoff = HistoricalCutoff(START + 3 * DURATION + 5000, api.PublicEnvironment.PRODUCTION_PUBLIC, "other origin")
    result, client = run(cutoff=cutoff)
    assert result.reason is Reason.SOURCE_MISMATCH
    client.get_klines.assert_not_called()


@pytest.mark.parametrize(("segments", "count", "reason", "missing"), [
    ([()], 3, Reason.EMPTY_PAGE, [(0, 1)]),
    ([(0, 1), ()], 4, Reason.EMPTY_PAGE, [(2, 3)]),
    ([(0,)], 3, Reason.PAGE_BOUNDARY_MISMATCH, [(1, 1)]),
    ([(1,)], 3, Reason.PAGE_BOUNDARY_MISMATCH, [(0, 0)]),
    ([(0, 0)], 3, Reason.DUPLICATE_CANDLES, [(1, 1)]),
    ([(0, 1), (1, 2)], 4, Reason.DUPLICATE_CANDLES, [(3, 3)]),
    ([(0, 1), (0, 1)], 4, Reason.DUPLICATE_CANDLES, [(2, 3)]),
    ([(0, 1), (2, 3), (0, 1)], 6, Reason.DUPLICATE_CANDLES, [(4, 5)]),
    ([(0, 1), (3,)], 4, Reason.PAGE_BOUNDARY_MISMATCH, [(2, 2)]),
    ([(1, 0)], 3, Reason.OUT_OF_ORDER, []),
    ([(0, 2)], 2, Reason.CUTOFF_VIOLATION, [(1, 1)]),
])
def test_invalid_pages_stop_and_suppress_all_history(segments, count, reason, missing):
    pages = [tuple(candle(slot) for slot in segment) for segment in segments]
    result, client = run(pages, count=count)
    assert not result.ready and result.reason is reason and result.candles == ()
    assert result.attempts == client.get_klines.call_count == len(segments)
    assert result.completed_pages == len(segments) - 1
    assert result.received_count == sum(map(len, segments))
    assert result.validated_count == 2 * result.completed_pages
    assert [(m.first_open_time_ms, m.last_open_time_ms) for m in result.missing_ranges] == [
        (START + a * DURATION, START + b * DURATION) for a, b in missing
    ]
    assert result.pages[-1].accepted_next_cursor_ms is None


def test_collision_and_regression_report_distinct_cursor_evidence():
    pages = [(candle(0), candle(1)), (candle(2), candle(3)), (candle(0), candle(1))]
    result, _ = run(pages, count=6)
    assert result.issues == (
        Reason.DUPLICATE_CANDLES, Reason.CURSOR_REGRESSION, Reason.CURSOR_NOT_ADVANCING,
        Reason.PAGE_BOUNDARY_MISMATCH, Reason.MISSING_CANDLES,
    )
    assert result.duplicate_count == 2
    assert result.pages[-1].candidate_next_cursor_ms == START + 2 * DURATION
    assert result.next_cursor_ms == START + 4 * DURATION
    assert result.first_validated_open_time_ms == START
    assert result.last_validated_open_time_ms == START + 3 * DURATION


def test_repeated_adjacent_page_has_zero_progress():
    result, _ = run([(candle(0), candle(1))] * 2, count=4)
    assert Reason.CURSOR_NOT_ADVANCING in result.issues
    assert Reason.CURSOR_REGRESSION not in result.issues


def test_interior_gap_does_not_get_silently_filled():
    result, _ = run([(candle(0), candle(2))], count=3, policy=Policy(page_size=3))
    assert Reason.MISSING_CANDLES in result.issues
    assert result.missing_ranges[0].first_open_time_ms == START + DURATION
    assert result.missing_ranges[0].count == 1


@pytest.mark.parametrize(("replacement", "reason"), [
    ({"open_time_ms": START + 1}, Reason.INVALID_DATA),
    ({"close_time_ms": START + DURATION}, Reason.INVALID_DATA),
    ({"open_time_ms": True}, Reason.INVALID_DATA),
    ({"symbol": "ETHUSDT"}, Reason.SYMBOL_MISMATCH),
    ({"interval": "4h"}, Reason.INTERVAL_MISMATCH),
])
def test_invalid_candle_cannot_satisfy_page(replacement, reason):
    result, _ = run([(replace(candle(0), **replacement),)], count=1)
    assert reason in result.issues and result.candles == ()


def test_mixed_environment_no_fallback():
    result, client = run([(candle(0), candle(1, environment=api.PublicEnvironment.PRODUCTION_PUBLIC))], count=2)
    assert result.reason is Reason.SOURCE_MISMATCH
    assert result.candles == ()
    client.get_klines.assert_called_once()


def test_returned_candle_beyond_cutoff_and_window():
    result, _ = run([(candle(1),)], count=1)
    assert Reason.OUTSIDE_REQUESTED_WINDOW in result.issues
    assert Reason.CUTOFF_VIOLATION in result.issues
    assert result.validated_count == 0


@pytest.mark.parametrize(("budget", "reason"), [(4, Reason.OVERSIZED_PAGE), (2, Reason.CANDLE_BUDGET_EXCEEDED)])
def test_oversized_page_cannot_expand_budget(budget, reason):
    result, client = run(
        [(candle(0), candle(1), candle(2))], count=2,
        policy=Policy(page_size=2, max_total_candles=budget),
    )
    assert result.reason is reason and Reason.OVERSIZED_PAGE in result.issues
    assert result.received_count == 3 and result.validated_count == 0
    assert result.candles == ()
    client.get_klines.assert_called_once()


@pytest.mark.parametrize(("error_reason", "status", "completed"), [
    ("TIMEOUT", None, 0), ("CONNECTION_FAILURE", None, 1), ("IP_BAN", 418, 0),
    ("RATE_LIMIT", 429, 1), ("INVALID_SCHEMA", 200, 1),
    ("INVALID_HTTP_RESPONSE", 302, 0),
])
def test_api_error_quits_without_retry_and_preserves_metadata(error_reason, status, completed):
    env = api.PublicEnvironment.DEMO_PUBLIC
    error = api.PublicAPIError(
        api.ErrorReason[error_reason], environment=env, endpoint="/api/v3/klines",
        status=status, binance_code=-1003, retry_after="42",
        weight_headers={"x-mbx-used-weight-1m": "9"},
    )
    pages = [(candle(0), candle(1))] * completed + [error]
    result, client = run(pages)
    assert result.reason is Reason.API_ERROR and result.candles == ()
    assert result.attempts == completed + 1 and result.completed_pages == completed
    assert client.get_klines.call_count == result.attempts
    assert result.validated_count == result.received_count == completed * 2
    assert result.pages[-1].received_count is None and result.confirmed_http_requests is None
    assert result.api_error.reason is api.ErrorReason[error_reason]
    assert result.api_error.environment == env and result.api_error.endpoint == "/api/v3/klines"
    assert result.api_error.status == status and result.api_error.retry_after == "42"
    assert result.api_error.binance_code == -1003
    assert result.api_error.weight_headers == (("x-mbx-used-weight-1m", "9"),)


def test_unexpected_programming_exception_propagates():
    with pytest.raises(RuntimeError, match="fixture failure"):
        run([RuntimeError("fixture failure")])


def test_no_credential_or_file_access(monkeypatch):
    def forbidden(*args, **kwargs):
        pytest.fail("History attempted credential or file access")

    with monkeypatch.context() as patch:
        patch.setattr(os.environ.__class__, "__getitem__", forbidden)
        patch.setattr("builtins.open", forbidden)
        result, _ = run([(candle(0),)], count=1)
    assert result.ready
