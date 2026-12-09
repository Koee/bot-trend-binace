"""Parse Binance BTCUSDT REST klines with UTC boundaries and source provenance."""

from __future__ import annotations

import re
from dataclasses import dataclass
from decimal import Decimal
from types import MappingProxyType
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .binance_public import PublicEnvironment


INTERVAL_MS = MappingProxyType({"4h": 14_400_000, "1h": 3_600_000, "15m": 900_000, "5m": 300_000})
_MIN_CANDLE_MS = 1_483_228_800_000  # 2017-01-01 UTC
_MAX_CANDLE_MS = 4_102_444_800_000  # 2100-01-01 UTC, exclusive
_DECIMAL_TEXT = re.compile(r"[0-9]+(?:\.[0-9]+)?")


class CandleSchemaError(ValueError):
    """The response did not match the supported kline schema."""


@dataclass(frozen=True, slots=True)
class Candle:
    environment: PublicEnvironment
    symbol: str
    interval: str
    open_time_ms: int
    open: Decimal
    high: Decimal
    low: Decimal
    close: Decimal
    base_volume: Decimal
    close_time_ms: int
    quote_volume: Decimal
    trade_count: int
    taker_buy_base_volume: Decimal
    taker_buy_quote_volume: Decimal


def _decimal(value: object, field: str, *, price: bool = False) -> Decimal:
    if not isinstance(value, str) or not _DECIMAL_TEXT.fullmatch(value):
        raise CandleSchemaError(field)
    number = Decimal(value)
    if price and number == 0:
        raise CandleSchemaError(field)
    return number


def _timestamp(value: object, field: str) -> int:
    if type(value) is not int or not _MIN_CANDLE_MS <= value < _MAX_CANDLE_MS:
        raise CandleSchemaError(field)
    return value


def _parse_row(
    row: object, environment: PublicEnvironment, interval: str, duration: int
) -> Candle:
    if not isinstance(row, list) or len(row) != 12:
        raise CandleSchemaError("expected twelve kline fields")
    (
        raw_open_time, raw_open, raw_high, raw_low, raw_close, raw_base_volume,
        raw_close_time, raw_quote_volume, trade_count, raw_taker_base, raw_taker_quote,
        _reserved,
    ) = row

    open_time = _timestamp(raw_open_time, "open time")
    close_time = _timestamp(raw_close_time, "close time")
    if open_time % duration or close_time != open_time + duration - 1:
        raise CandleSchemaError("UTC kline boundaries")

    open_price = _decimal(raw_open, "open", price=True)
    high = _decimal(raw_high, "high", price=True)
    low = _decimal(raw_low, "low", price=True)
    close = _decimal(raw_close, "close", price=True)
    if not low <= open_price <= high or not low <= close <= high:
        raise CandleSchemaError("inconsistent OHLC")

    base_volume = _decimal(raw_base_volume, "base volume")
    quote_volume = _decimal(raw_quote_volume, "quote volume")
    taker_base = _decimal(raw_taker_base, "taker-buy base volume")
    taker_quote = _decimal(raw_taker_quote, "taker-buy quote volume")
    if taker_base > base_volume or taker_quote > quote_volume:
        raise CandleSchemaError("taker-buy volume exceeds total")
    if type(trade_count) is not int or trade_count < 0:
        raise CandleSchemaError("trade count")

    return Candle(
        environment=environment, symbol="BTCUSDT", interval=interval,
        open_time_ms=open_time, open=open_price, high=high, low=low, close=close,
        base_volume=base_volume, close_time_ms=close_time, quote_volume=quote_volume,
        trade_count=trade_count, taker_buy_base_volume=taker_base, taker_buy_quote_volume=taker_quote,
    )


def parse_klines(
    payload: object, environment: PublicEnvironment, interval: str, limit: int
) -> tuple[Candle, ...]:
    """Return candles in response order, without assigning closed status."""
    if type(interval) is not str or interval not in INTERVAL_MS:
        raise CandleSchemaError("unsupported interval")
    if type(limit) is not int or not 1 <= limit <= 1000:
        raise CandleSchemaError("invalid limit")
    if not isinstance(payload, list) or len(payload) > limit:
        raise CandleSchemaError("kline array or count")
    candles = []
    seen = set()
    for row in payload:
        candle = _parse_row(row, environment, interval, INTERVAL_MS[interval])
        if candle.open_time_ms in seen:
            raise CandleSchemaError("duplicate open time")
        if candles and candle.open_time_ms < candles[-1].open_time_ms:
            raise CandleSchemaError("out-of-order open time")
        seen.add(candle.open_time_ms)
        candles.append(candle)
    return tuple(candles)
