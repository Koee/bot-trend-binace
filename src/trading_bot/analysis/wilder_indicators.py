"""Offline Wilder indicators with explicit candle and transition seeds."""

from collections.abc import Callable
from dataclasses import dataclass, replace
from decimal import Decimal, DecimalException, DivisionByZero, InvalidOperation, Overflow, Underflow, localcontext

from ..providers.binance_klines import Candle
from .indicators import (
    IndicatorInput,
    IndicatorPolicy,
    IndicatorReason,
    IndicatorResult,
    _EMA_CONTEXT,
    _finish_indicator,
    _integer,
    _prepare_indicator,
)

RESEARCH_WILDER_PERIOD = 14
_ZERO = Decimal(0)
_HUNDRED = Decimal(100)
_WILDER_CONTEXT = _EMA_CONTEXT.copy()
for _signal in (DivisionByZero, InvalidOperation, Overflow, Underflow):
    _WILDER_CONTEXT.traps[_signal] = True


@dataclass(frozen=True, slots=True)
class DmiResult:
    plus_dm: IndicatorResult
    minus_dm: IndicatorResult
    plus_di: IndicatorResult
    minus_di: IndicatorResult
    dx: IndicatorResult


def _wilder(values: tuple[Decimal, ...], period: int, *, summed: bool = False) -> tuple[Decimal, ...]:
    """Smooth a valid series under the caller's Decimal context."""
    if len(values) < period:
        return ()
    seed = sum(values[:period], _ZERO)
    previous = seed if summed else seed / period
    smoothed = [previous]
    for value in values[period:]:
        if summed:
            previous = previous - previous / period + value
        else:
            previous = (previous * (period - 1) + value) / period
        smoothed.append(previous)
    return tuple(smoothed)


def _true_range(candle: Candle, previous_close: Decimal | None = None) -> Decimal:
    spread = candle.high - candle.low
    if previous_close is None:
        return spread
    return max(spread, abs(candle.high - previous_close), abs(candle.low - previous_close))


def _true_ranges(candles: tuple[Candle, ...]) -> tuple[Decimal, ...]:
    return (_true_range(candles[0]),) + tuple(
        _true_range(current, previous.close) for previous, current in zip(candles, candles[1:])
    )


def _average_rsi(candles: tuple[Candle, ...], period: int) -> tuple[Decimal, ...]:
    changes = tuple(current.close - previous.close for previous, current in zip(candles, candles[1:]))
    gains = _wilder(tuple(max(_ZERO, change) for change in changes), period)
    losses = _wilder(tuple(max(_ZERO, -change) for change in changes), period)
    values = []
    for gain, loss in zip(gains, losses, strict=True):
        if not loss:
            values.append(_HUNDRED if gain else Decimal(50))
        else:
            values.append(_HUNDRED - _HUNDRED / (1 + gain / loss))
    return tuple(values)


def _directional_movements(candles: tuple[Candle, ...]) -> tuple[tuple[Decimal, ...], tuple[Decimal, ...]]:
    plus, minus = [], []
    for previous, current in zip(candles, candles[1:]):
        up = current.high - previous.high
        down = previous.low - current.low
        plus.append(up if up > down and up > 0 else _ZERO)
        minus.append(down if down > up and down > 0 else _ZERO)
    return tuple(plus), tuple(minus)


def _directional_indices(
    candles: tuple[Candle, ...], movements: tuple[tuple[Decimal, ...], tuple[Decimal, ...]], period: int,
) -> tuple[tuple[Decimal, ...], tuple[Decimal, ...], tuple[Decimal, ...]]:
    # Transition index zero belongs to candle index one. Exclude the standalone ATR TR seed.
    ranges = tuple(_true_range(current, previous.close) for previous, current in zip(candles, candles[1:]))
    smoothed_range = _wilder(ranges, period, summed=True)
    smoothed_plus = _wilder(movements[0], period, summed=True)
    smoothed_minus = _wilder(movements[1], period, summed=True)
    plus_di, minus_di, dx = [], [], []
    for true_range, plus, minus in zip(smoothed_range, smoothed_plus, smoothed_minus, strict=True):
        positive = _HUNDRED * plus / true_range if true_range else _ZERO
        negative = _HUNDRED * minus / true_range if true_range else _ZERO
        total = positive + negative
        plus_di.append(positive)
        minus_di.append(negative)
        dx.append(_HUNDRED * abs(positive - negative) / total if total else _ZERO)
    return tuple(plus_di), tuple(minus_di), tuple(dx)


def _adx(candles: tuple[Candle, ...], period: int) -> tuple[Decimal, ...]:
    _, _, dx = _directional_indices(candles, _directional_movements(candles), period)
    return _wilder(dx, period)


def _calculate(
    data: IndicatorInput, name: str, period: int, policy: IndicatorPolicy,
    minimum: int | None, compute: Callable[[tuple[Candle, ...], int], tuple[Decimal, ...]],
) -> IndicatorResult:
    result = _prepare_indicator(data, name, period, policy, minimum_count=minimum, require_ohlc=True)
    if result.issues:
        return result
    if len(data.candles) < result.minimum_required_count:
        return _finish_indicator(result, data.candles, ())
    with localcontext(_WILDER_CONTEXT):
        try:
            values = compute(data.candles, period)
        except DecimalException:
            values = ()
    return _finish_indicator(result, data.candles, values)


def calculate_true_range(validated_input: IndicatorInput) -> IndicatorResult:
    """Calculate TR in quote-price units, using high minus low on candle index zero."""
    return _calculate(validated_input, "TR", 1, IndicatorPolicy(0), 1, lambda candles, _: _true_ranges(candles))


def calculate_atr(
    validated_input: IndicatorInput, *, period: int = RESEARCH_WILDER_PERIOD,
    policy: IndicatorPolicy = IndicatorPolicy(),
) -> IndicatorResult:
    """Average TR using Wilder smoothing; the seed is at candle index period - 1."""
    return _calculate(
        validated_input, "ATR", period, policy, None,
        lambda candles, length: _wilder(_true_ranges(candles), length),
    )


def calculate_rsi(
    validated_input: IndicatorInput, *, period: int = RESEARCH_WILDER_PERIOD,
    policy: IndicatorPolicy = IndicatorPolicy(),
) -> IndicatorResult:
    """Smooth gain and loss across transitions; the seed is at candle index period."""
    minimum = period + 1 if _integer(period, 1) else None
    return _calculate(validated_input, "RSI", period, policy, minimum, _average_rsi)


def calculate_dmi(
    validated_input: IndicatorInput, *, period: int = RESEARCH_WILDER_PERIOD,
    policy: IndicatorPolicy = IndicatorPolicy(),
) -> DmiResult:
    """Return raw ±DM from candle index 1, and ±DI and DX from index period."""
    minimum = period + 1 if _integer(period, 1) else None
    base = _prepare_indicator(validated_input, "+DI", period, policy, minimum_count=minimum, require_ohlc=True)
    plus_dm = replace(base, name="+DM", minimum_required_count=2 if minimum is not None else None)
    minus_dm = replace(plus_dm, name="-DM")
    minus_di, dx = replace(base, name="-DI"), replace(base, name="DX")
    results = (plus_dm, minus_dm, base, minus_di, dx)
    if base.issues:
        return DmiResult(*results)
    candles = validated_input.candles
    with localcontext(_WILDER_CONTEXT):
        try:
            moves = _directional_movements(candles)
            values = (*moves, *_directional_indices(candles, moves, period))
        except DecimalException:
            reason = IndicatorReason.DECIMAL_CALCULATION_FAILED
            return DmiResult(*(replace(result, reason=reason, issues=(reason,)) for result in results))
    return DmiResult(*(
        _finish_indicator(result, candles, series) for result, series in zip(results, values, strict=True)
    ))


def calculate_adx(
    validated_input: IndicatorInput, *, period: int = RESEARCH_WILDER_PERIOD,
    policy: IndicatorPolicy = IndicatorPolicy(),
) -> IndicatorResult:
    """Average transition-aligned DX; the first ADX is at candle index 2 * period - 1."""
    minimum = 2 * period if _integer(period, 1) else None
    return _calculate(validated_input, "ADX", period, policy, minimum, _adx)
