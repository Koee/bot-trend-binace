import json
from dataclasses import FrozenInstanceError, replace
from decimal import Decimal as D, localcontext
from urllib.parse import parse_qs, urlsplit

import pytest

from test_indicators import offline_only
from test_multi_timeframe import BASE, fixture_service, rows
from trading_bot.analysis.indicators import WarmupStatus, input_from_multitimeframe
from trading_bot.analysis.multi_timeframe_analysis import AnalysisStatus, analyze_assembled_history
from trading_bot.market.history_assembly import (
    AssemblyReason as Reason, HistoricalSegment, HistoryAssemblyPolicy, RecentSegment, assemble_history,
)
from trading_bot.market.historical_pagination import (
    HISTORICAL_RUNTIME_CONTRACTS, HistoricalBoundaryContract, HistoricalCutoff, HistoricalPaginationPolicy,
    HistoricalPaginationService, HistoricalRuntimeAuthorization, HistoricalWindow,
)
from trading_bot.market.multi_timeframe import REQUIRED_INTERVALS, MultiTimeframePolicy
from trading_bot.providers import binance_public as api
from trading_bot.providers.binance_klines import INTERVAL_MS

QUALITY = MultiTimeframePolicy().candle_quality
_build_mock_history = HistoricalPaginationService.fetch_history


@pytest.fixture(scope="module")
def recent_dataset():
    return fixture_service()[0].fetch_market_dataset()


def source(dataset, interval="5m"):
    return input_from_multitimeframe(dataset, interval, quality_policy=QUALITY)


def cutoff(dataset, *, offset=0):
    return HistoricalCutoff(dataset.common_analysis_cutoff_ms + offset, dataset.environment, "synthetic coordinator")


def historical(data, *, before=601, overlap=99, varied=False):
    slot = INTERVAL_MS[data.interval]
    recent_start = data.candles[0].open_time_ms
    window = HistoricalWindow(recent_start - before * slot, recent_start + overlap * slot)
    count = before + overlap
    contract = HISTORICAL_RUNTIME_CONTRACTS[data.environment, data.interval]
    auth = HistoricalRuntimeAuthorization(
        contract.identifier, data.environment, contract.origin, data.symbol, data.interval,
        window, contract.max_page_size, (count + contract.max_page_size - 1) // contract.max_page_size, count,
    )

    def transport(**kwargs):
        target = urlsplit(kwargs["url"])
        query = parse_qs(target.query)
        start, limit = int(query["startTime"][0]), int(query["limit"][0])
        payload = rows(start, slot, limit)
        if varied:
            for row in payload:
                if row[0] < recent_start:
                    older = row[0] < window.start_open_time_ms + 200 * slot
                    price = D(15 if older else 12)
                    spread = 2 if older else 1
                    row[1:5] = map(str, (price, price + spread, price - spread, price))
        return api.HTTPResponse(200, {}, json.dumps(payload).encode())

    worker = HistoricalPaginationService(
        api.BinancePublicClient(data.environment, transport=transport),
        HistoricalPaginationPolicy(page_size=contract.max_page_size, max_requests=auth.max_requests),
        environment=data.environment, boundary_contract=HistoricalBoundaryContract.EVIDENCE_BACKED,
    )
    result = _build_mock_history(
        worker,
        interval=data.interval, window=window,
        trusted_cutoff=HistoricalCutoff(data.analysis_cutoff_ms, data.environment, "synthetic public time"),
        runtime_authorization=auth,
    )
    assert result.ready
    return HistoricalSegment(result)


def assemble(batch, data, target, size=800):
    return assemble_history(batch, RecentSegment(data) if data is not None else None, target,
                            quality_policy=QUALITY, policy=HistoryAssemblyPolicy(size))


@pytest.mark.parametrize("overlap", [0, 99])
def test_adjacent_and_identical_overlap_preserve_membership(recent_dataset, overlap):
    data = source(recent_dataset)
    batch = historical(data, overlap=overlap)
    result = assemble(batch, data, cutoff(recent_dataset))
    assert result.reason is Reason.READY and result.retained_count == 800 and not result.dropped_leading
    assert result.candles[0] is batch.result.candles[0] and result.candles[-1] is data.candles[-1]
    assert result.members[0].observations[0].retrieval_pages is batch.result.pages
    assert result.members[0].observations[0].historical_cutoff is batch.result.cutoff
    assert sum(len(member.observations) == 2 for member in result.members) == overlap
    assert result.members[-1].observations[0].recent_quality is data.quality
    assert result.members[-1].observations[0].recent_quality_policy is QUALITY
    assert result == assemble(batch, data, cutoff(recent_dataset))


def test_exact_bootstrap_grace_and_insufficiency(recent_dataset):
    data = source(recent_dataset)
    batch = historical(data, overlap=199)
    end = batch.result.window.end_exclusive_ms
    target = HistoricalCutoff(end + QUALITY.close_grace_ms, data.environment, "synthetic time boundary")
    exact = HistoricalSegment(replace(batch.result, cutoff=target))
    ready = assemble(exact, None, target)
    assert ready.reason is Reason.READY and ready.candles == batch.result.candles
    previous = replace(target, server_time_ms=target.server_time_ms - 1)
    assert assemble(HistoricalSegment(replace(batch.result, cutoff=previous)), None, previous).reason is Reason.CANDLE_NOT_ELIGIBLE
    result = assemble(exact, None, target, 801)
    assert result.valid and result.reason is Reason.INSUFFICIENT_HISTORY and result.retained_count == 800


@pytest.mark.parametrize("mutation", [
    {"open": D("10.2")}, {"base_volume": D(3)}, {"trade_count": 5}, {"taker_buy_quote_volume": D(9)},
])
def test_overlap_conflicts_are_safe(recent_dataset, mutation):
    data = source(recent_dataset)
    batch = historical(data)
    last = batch.result.candles[-1]
    bad = HistoricalSegment(replace(batch.result,
                                    candles=batch.result.candles[:-1] + (replace(last, **mutation),)))
    result = assemble(bad, data, cutoff(recent_dataset))
    assert result.reason is Reason.OVERLAP_CONFLICT
    assert result.interval == "5m" and result.offending_open_ms == last.open_time_ms
    assert not result.valid and not result.candles


@pytest.mark.parametrize(("case", "reason"), [
    ("gap", Reason.GAP), ("duplicate", Reason.DUPLICATE_SLOT), ("reversed", Reason.OUT_OF_ORDER),
    ("future", Reason.CANDLE_NOT_ELIGIBLE), ("mixed_env", Reason.INCOMPATIBLE_SOURCE),
    ("mixed_symbol", Reason.INCOMPATIBLE_SOURCE), ("mixed_interval", Reason.INCOMPATIBLE_SOURCE),
    ("schema", Reason.INVALID_CANDLE), ("missing_contract", Reason.INVALID_PROVENANCE),
    ("missing_evidence", Reason.INVALID_PROVENANCE), ("blocked", Reason.HISTORICAL_REJECTED),
    ("bad_cutoff", Reason.INVALID_CUTOFF), ("recent_blocked", Reason.RECENT_REJECTED),
    ("forming_recent", Reason.CANDLE_NOT_ELIGIBLE),
])
def test_invalid_segments_do_not_publish(recent_dataset, case, reason):
    data = source(recent_dataset)
    batch = historical(data).result
    target = cutoff(recent_dataset)
    first, *tail = batch.candles
    if case == "gap":
        batch = replace(batch, candles=(first, *tail[1:]))
    elif case == "duplicate":
        batch = replace(batch, candles=(first, first, *tail))
    elif case == "reversed":
        batch = replace(batch, candles=(tail[0], first, *tail[1:]))
    elif case == "future":
        slot = INTERVAL_MS[data.interval]
        boundary = (target.server_time_ms // slot + 1) * slot
        batch = replace(batch, candles=(replace(first, open_time_ms=boundary, close_time_ms=boundary + slot - 1),))
    elif case in ("mixed_env", "mixed_symbol", "mixed_interval", "schema"):
        fields = {"mixed_env": {"environment": api.PublicEnvironment.PRODUCTION_PUBLIC}, "mixed_symbol": {"symbol": "ETHUSDT"},
                  "mixed_interval": {"interval": "1h"}, "schema": {"taker_buy_base_volume": D("NaN")}}[case]
        batch = replace(batch, candles=(replace(first, **fields), *tail))
    elif case == "missing_contract":
        batch = replace(batch, runtime_contract=replace(batch.runtime_contract, origin="https://other.invalid"))
    elif case == "missing_evidence":
        batch = replace(batch, pages=())
    elif case == "blocked":
        batch = replace(batch, reason=type(batch.reason).API_ERROR)
    elif case == "bad_cutoff":
        target = replace(target, server_time_ms=True)
    elif case == "recent_blocked":
        data = replace(data, quality=replace(data.quality, selected_count=0))
    else:
        slot = INTERVAL_MS[data.interval]
        last = data.candles[-1]
        data = replace(data, candles=data.candles + (replace(last, open_time_ms=last.open_time_ms + slot,
                                                           close_time_ms=last.close_time_ms + slot),))
    result = assemble(HistoricalSegment(batch), data, target)
    assert result.reason is reason and not result.candles


def test_gap_between_segments(recent_dataset):
    data = source(recent_dataset)
    batch = historical(data, overlap=-1)
    result = assemble(batch, data, cutoff(recent_dataset))
    assert result.reason is Reason.GAP
    assert result.offending_open_ms == batch.result.window.end_exclusive_ms


def test_rolling_new_unchanged_and_failed_assembly_preserve_previous(recent_dataset):
    data = source(recent_dataset)
    first = assemble(historical(data), data, cutoff(recent_dataset))
    assert assemble(first, data, cutoff(recent_dataset)).reason is Reason.UNCHANGED
    later = fixture_service(base=BASE + 2 * INTERVAL_MS["5m"])[0].fetch_market_dataset()
    new = source(later)
    rolled = assemble(first, new, cutoff(later))
    assert rolled.reason is Reason.READY and rolled.dropped_leading == 2
    assert rolled.candles[:798] == first.candles[2:] and rolled.candles[-2:] == new.candles[-2:]
    assert assemble(rolled, new, cutoff(later)).members == rolled.members
    assert assemble(rolled, data, cutoff(recent_dataset)).reason is Reason.HISTORICAL_REJECTED
    assert first.candles[-1] is data.candles[-1] and first.retained_count == 800
    with pytest.raises(FrozenInstanceError):
        first.members = ()
    corrupted = replace(first, members=(replace(first.members[0], observations=()),) + first.members[1:])
    assert assemble(corrupted, data, cutoff(recent_dataset)).reason is Reason.INVALID_PROVENANCE


def test_800_candle_four_timeframe_handover_and_moving_seed(recent_dataset):
    segments = {interval: historical(source(recent_dataset, interval), before=801, overlap=99, varied=True)
                for interval in REQUIRED_INTERVALS}
    result = analyze_assembled_history(segments, recent_dataset, quality_policy=QUALITY)
    assert result.dataset_valid and result.status in (AnalysisStatus.PARTIAL_RESEARCH, AnalysisStatus.RESEARCH_AVAILABLE)
    assert result.common_cutoff_ms == recent_dataset.common_analysis_cutoff_ms
    assert not result.strategy_ready and not result.execution_ready
    longer = analyze_assembled_history(segments, recent_dataset, quality_policy=QUALITY,
                                      assembly_policy=HistoryAssemblyPolicy(1000))
    assert len(result.timeframes) == len(result.assembled_histories) == 4
    for frame, reference, assembled in zip(result.timeframes, longer.timeframes, result.assembled_histories, strict=True):
        interval = frame.source.interval
        assert assembled.candles == frame.candles and len(frame.candles) == 800 and assembled.dropped_leading == 200
        assert frame.source.quality.snapshot_metadata is recent_dataset.per_timeframe[interval].snapshot_metadata
        assert frame.candles == reference.candles[-800:]
        ema, benchmark = frame.ema[-1], reference.ema[-1]
        assert ema.points[198].value is None and ema.points[199].value is not None
        assert ema.points[-1].close_time_ms == benchmark.points[-1].close_time_ms
        assert ema.warmup_status is WarmupStatus.POLICY_UNSET and not ema.ready
        with localcontext() as ctx:
            ctx.prec = 65
            ema_difference = abs(ema.points[-1].value - benchmark.points[-1].value)
            assert abs(ema_difference - 3 * (D(199) / 201) ** 800) < D("1e-44")
            atr_difference = abs(frame.atr.points[-1].value - reference.atr.points[-1].value)
            assert D("3.850E-26") < atr_difference < D("3.851E-26")
    assert result == analyze_assembled_history(segments, recent_dataset, quality_policy=QUALITY)
    bad = dict(segments, **{"5m": segments["4h"]})
    rejected = analyze_assembled_history(bad, recent_dataset, quality_policy=QUALITY)
    assert not rejected.dataset_valid and not rejected.timeframes and not rejected.assembled_histories
