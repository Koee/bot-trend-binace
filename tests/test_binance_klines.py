"""Offline OHLCV parser tests using synthetic data."""

from dataclasses import FrozenInstanceError
from decimal import Decimal

import pytest

from trading_bot.providers import binance_public as api
from trading_bot.providers.binance_klines import CandleSchemaError, parse_klines


START = 1_796_342_400_000


def row(duration=14_400_000, start=START):
    return [
        start, "90123.00000000000000000000000000001", "91000.00", "90000.00",
        "90500.00", "12.34000000", start + duration - 1, "1116770.00000000",
        314, "6.17000000", "558385.00000000", "0",
    ]


def parse(payload, interval="4h", limit=200):
    return parse_klines(payload, api.PublicEnvironment.DEMO_PUBLIC, interval, limit)


@pytest.mark.parametrize(("interval", "duration"), [
    ("4h", 14_400_000), ("1h", 3_600_000), ("15m", 900_000), ("5m", 300_000),
])
def test_mapping_and_utc_intervals(interval, duration):
    candle, = parse([row(duration)], interval)
    assert candle.environment is api.PublicEnvironment.DEMO_PUBLIC
    assert (candle.symbol, candle.interval) == ("BTCUSDT", interval)
    assert (candle.open_time_ms, candle.close_time_ms) == (START, START + duration - 1)
    assert candle.open == Decimal("90123.00000000000000000000000000001")
    assert (candle.high, candle.low, candle.close) == tuple(map(Decimal, ["91000", "90000", "90500"]))
    assert (candle.base_volume, candle.quote_volume) == (Decimal("12.34000000"), Decimal("1116770"))
    assert candle.trade_count == 314
    assert (candle.taker_buy_base_volume, candle.taker_buy_quote_volume) == (
        Decimal("6.17000000"), Decimal("558385"),
    )
    assert not hasattr(candle, "is_closed")
    with pytest.raises(FrozenInstanceError):
        candle.trade_count = 99


def test_empty_and_gapped_rows_preserved():
    assert parse([]) == ()
    bars = parse([row(), row(start=START + 2 * 14_400_000)])
    assert [bar.open_time_ms for bar in bars] == [START, START + 2 * 14_400_000]


def test_reserved_field_and_zero_activity():
    bar = row()
    bar[5], bar[7], bar[8], bar[9], bar[10], bar[11] = "0", "0", 0, "0", "0", {"unused": True}
    candle, = parse([bar])
    assert (candle.base_volume, candle.quote_volume, candle.trade_count) == (0, 0, 0)


@pytest.mark.parametrize("payload", [{}, None, "[]", [None], [row()[:-1]], [row() + ["extra"]]])
def test_invalid_structure(payload):
    with pytest.raises(CandleSchemaError):
        parse(payload)


def test_count_exceeds_limit():
    with pytest.raises(CandleSchemaError, match="count"):
        parse([row(), row(start=START + 14_400_000)], limit=1)


@pytest.mark.parametrize(("values", "reason"), [
    ([row(), row()], "duplicate"),
    ([row(start=START + 14_400_000), row()], "out-of-order"),
])
def test_rejects_collection_order_violations(values, reason):
    with pytest.raises(CandleSchemaError, match=reason):
        parse(values)


@pytest.mark.parametrize(("index", "value"), [
    (1, "bad"), (1, "1_000"), (1, " 91000"), (2, "NaN"), (3, "Infinity"),
    (4, True), (4, 90500.0), (3, "0"), (3, "-1"), (5, "-0.1"),
    (8, -1), (8, True), (8, 1.0), (9, "12.35"), (10, "1116771"),
    (2, "90100"), (2, "89999"), (3, "90400"), (4, "92000"),
    (0, START + 1), (6, START + 14_400_000), (6, START),
    (0, START // 1000), (0, START * 1000), (0, str(START)),
    (0, False), (0, float(START)), (0, 0), (6, None),
])
def test_rejects_invalid_numbers_and_boundaries(index, value):
    bar = row()
    bar[index] = value
    with pytest.raises(CandleSchemaError):
        parse([bar])
