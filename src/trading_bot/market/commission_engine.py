"""Decimal-only Spot commission estimates and accounting for reported fill fees."""

from dataclasses import dataclass, field, replace
from decimal import MAX_EMAX, MIN_EMIN, Context, Decimal, DivisionByZero, InvalidOperation, Overflow, ROUND_HALF_EVEN
from enum import StrEnum

from ..providers.binance_commission import (
    CommissionProvenance,
    CommissionRateGroup,
    CommissionSchedule,
    _identifier,
    _nonnegative,
)

_ZERO = Decimal(0)
_ONE = Decimal(1)


class TradeSide(StrEnum):
    BUY = "BUY"
    SELL = "SELL"


class LiquidityRole(StrEnum):
    MAKER = "MAKER"
    TAKER = "TAKER"


class CommissionReason(StrEnum):
    COMMISSION_UNVERIFIED = "COMMISSION_UNVERIFIED"
    INVALID_COMMISSION_SCHEMA = "INVALID_COMMISSION_SCHEMA"
    SYMBOL_MISMATCH = "SYMBOL_MISMATCH"
    INVALID_TRADE_SIDE = "INVALID_TRADE_SIDE"
    INVALID_LIQUIDITY_ROLE = "INVALID_LIQUIDITY_ROLE"
    INVALID_EXECUTED_QUANTITY = "INVALID_EXECUTED_QUANTITY"
    INVALID_DISCOUNT = "INVALID_DISCOUNT"
    DISCOUNT_CONDITIONS_UNRESOLVED = "DISCOUNT_CONDITIONS_UNRESOLVED"
    FEE_ASSET_MISMATCH = "FEE_ASSET_MISMATCH"
    INVALID_FEE_AMOUNT = "INVALID_FEE_AMOUNT"
    INVALID_VALUATION_RATE = "INVALID_VALUATION_RATE"
    FEE_VALUATION_UNRESOLVED = "FEE_VALUATION_UNRESOLVED"
    UNSUPPORTED_PROVENANCE = "UNSUPPORTED_PROVENANCE"


class CommissionCalculationError(ValueError):
    def __init__(self, reason: CommissionReason) -> None:
        self.reason = reason
        super().__init__(reason.value)


class DiscountStatus(StrEnum):
    NOT_ELIGIBLE = "NOT_ELIGIBLE"
    UNRESOLVED = "UNRESOLVED"
    INSUFFICIENT_BALANCE = "INSUFFICIENT_BALANCE"
    CONDITIONAL_ESTIMATE = "CONDITIONAL_ESTIMATE"


class ValuationStatus(StrEnum):
    AVAILABLE = "AVAILABLE"
    UNRESOLVED = "UNRESOLVED"


def _context(precision: int) -> Context:
    return Context(
        prec=precision, rounding=ROUND_HALF_EVEN, Emin=MIN_EMIN, Emax=MAX_EMAX, clamp=0,
        traps=[InvalidOperation, DivisionByZero, Overflow],
    )


def _add(left: Decimal, right: Decimal) -> Decimal:
    scale = min(left.as_tuple().exponent, right.as_tuple().exponent)
    precision = max(left.adjusted(), right.adjusted()) - scale + 2
    return _context(precision).add(left, right)


def _multiply(left: Decimal, right: Decimal) -> Decimal:
    precision = len(left.as_tuple().digits) + len(right.as_tuple().digits)
    return _context(precision).multiply(left, right)


def _divide(numerator: Decimal, denominator: Decimal) -> Decimal:
    return _context(max(50, len(numerator.as_tuple().digits))).divide(numerator, denominator)


def _positive(number: object) -> bool:
    return _nonnegative(number) and number > 0


@dataclass(frozen=True, slots=True)
class ExecutedTrade:
    symbol: str
    base_asset: str
    quote_asset: str
    side: TradeSide
    base_quantity: Decimal
    quote_quantity: Decimal

    def __post_init__(self) -> None:
        if (
            not _identifier(self.base_asset) or self.base_asset == "USDT"
            or not _identifier(self.quote_asset) or self.quote_asset != "USDT"
            or not _identifier(self.symbol) or self.symbol != self.base_asset + self.quote_asset
        ):
            raise CommissionCalculationError(CommissionReason.SYMBOL_MISMATCH)
        if type(self.side) is not TradeSide:
            raise CommissionCalculationError(CommissionReason.INVALID_TRADE_SIDE)
        if not _positive(self.base_quantity) or not _positive(self.quote_quantity):
            raise CommissionCalculationError(CommissionReason.INVALID_EXECUTED_QUANTITY)


@dataclass(frozen=True, slots=True)
class DiscountAssumptions:
    asset: str
    available_balance: Decimal | None = None
    received_per_discount_asset: Decimal | None = None

    def __post_init__(self) -> None:
        if not _identifier(self.asset) or (
            self.available_balance is not None and not _nonnegative(self.available_balance)
        ) or (
            self.received_per_discount_asset is not None and not _positive(self.received_per_discount_asset)
        ):
            raise CommissionCalculationError(CommissionReason.INVALID_DISCOUNT)


@dataclass(frozen=True, slots=True)
class CommissionComponents:
    asset: str
    standard: Decimal
    special: Decimal
    tax: Decimal

    @property
    def total(self) -> Decimal:
        return _add(_add(self.standard, self.special), self.tax)


@dataclass(frozen=True, slots=True)
class FeeValuation:
    status: ValuationStatus
    usdt_equivalent: Decimal | None
    reason: CommissionReason | None = None


@dataclass(frozen=True, slots=True)
class CommissionEstimate:
    provenance: CommissionProvenance | None
    undiscounted: CommissionComponents | None = None
    discounted: CommissionComponents | None = None
    undiscounted_valuation: FeeValuation | None = None
    discounted_valuation: FeeValuation | None = None
    discount_status: DiscountStatus | None = None
    discount_assumptions: DiscountAssumptions | None = None
    discount_reason: CommissionReason | None = None
    reason: CommissionReason = field(default=CommissionReason.COMMISSION_UNVERIFIED, init=False)
    execution_ready: bool = field(default=False, init=False)


def _value_fee(
    trade: ExecutedTrade, asset: str, amount: Decimal, third_asset_rate: Decimal | None = None,
) -> FeeValuation:
    if asset == trade.quote_asset:
        value = amount
    elif asset == trade.base_asset:
        value = _divide(_multiply(amount, trade.quote_quantity), trade.base_quantity)
    elif third_asset_rate is not None:
        value = _multiply(amount, third_asset_rate)
    else:
        return FeeValuation(ValuationStatus.UNRESOLVED, None, CommissionReason.FEE_VALUATION_UNRESOLVED)
    return FeeValuation(ValuationStatus.AVAILABLE, value)


def _component(group: CommissionRateGroup, side: TradeSide, role: LiquidityRole, basis: Decimal) -> Decimal:
    liquidity = group.maker if role is LiquidityRole.MAKER else group.taker
    side_rate = group.buyer if side is TradeSide.BUY else group.seller
    return _multiply(basis, _add(liquidity, side_rate))


def estimate_commission(
    trade: ExecutedTrade, role: LiquidityRole, schedule: CommissionSchedule | None,
    *, discount: DiscountAssumptions | None = None,
) -> CommissionEstimate:
    """Calculate offline hypotheses using raw symbol rates and the received asset."""
    if type(role) is not LiquidityRole:
        raise CommissionCalculationError(CommissionReason.INVALID_LIQUIDITY_ROLE)
    if schedule is None:
        return CommissionEstimate(provenance=None)
    if type(schedule) is not CommissionSchedule:
        raise CommissionCalculationError(CommissionReason.INVALID_COMMISSION_SCHEMA)
    if schedule.symbol != trade.symbol:
        raise CommissionCalculationError(CommissionReason.SYMBOL_MISMATCH)
    buy = trade.side is TradeSide.BUY
    received_asset = trade.base_asset if buy else trade.quote_asset
    basis = trade.base_quantity if buy else trade.quote_quantity
    fees = CommissionComponents(received_asset, *(
        _component(group, trade.side, role, basis) for group in (schedule.standard, schedule.special, schedule.tax)
    ))
    estimate = CommissionEstimate(
        provenance=schedule.provenance, undiscounted=fees,
        undiscounted_valuation=_value_fee(trade, fees.asset, fees.total),
        discount_status=DiscountStatus.NOT_ELIGIBLE, discount_assumptions=discount,
    )
    if not schedule.discount.eligible:
        return estimate
    return _estimate_discount(trade, schedule, fees, estimate, discount)


def _estimate_discount(
    trade: ExecutedTrade, schedule: CommissionSchedule, fees: CommissionComponents,
    estimate: CommissionEstimate, assumptions: DiscountAssumptions | None,
) -> CommissionEstimate:
    asset = schedule.discount.asset
    if assumptions is not None and assumptions.asset != asset:
        raise CommissionCalculationError(CommissionReason.FEE_ASSET_MISMATCH)
    price = assumptions.received_per_discount_asset if assumptions else None
    if asset == fees.asset:
        if price is not None and price != _ONE:
            raise CommissionCalculationError(CommissionReason.INVALID_DISCOUNT)
        price = _ONE
    if assumptions is None or assumptions.available_balance is None or price is None:
        return replace(
            estimate, discount_status=DiscountStatus.UNRESOLVED,
            discount_reason=CommissionReason.DISCOUNT_CONDITIONS_UNRESOLVED,
        )
    standard = _multiply(fees.standard, schedule.discount.standard_multiplier)
    received_total = _add(_add(standard, fees.special), fees.tax)
    # Compare in received units before rounding any division.
    if _multiply(assumptions.available_balance, price) < received_total:
        return replace(estimate, discount_status=DiscountStatus.INSUFFICIENT_BALANCE)
    discounted = CommissionComponents(asset, *(
        _divide(component, price) for component in (standard, fees.special, fees.tax)
    ))
    return replace(
        estimate, discounted=discounted, discount_status=DiscountStatus.CONDITIONAL_ESTIMATE,
        discounted_valuation=_value_fee(trade, fees.asset, received_total),
    )


@dataclass(frozen=True, slots=True)
class FillCommission:
    trade: ExecutedTrade
    amount: Decimal
    asset: str
    provenance: CommissionProvenance

    def __post_init__(self) -> None:
        if not _nonnegative(self.amount):
            raise CommissionCalculationError(CommissionReason.INVALID_FEE_AMOUNT)
        if not _identifier(self.asset):
            raise CommissionCalculationError(CommissionReason.FEE_ASSET_MISMATCH)
        if self.provenance is not CommissionProvenance.SYNTHETIC and self.provenance is not CommissionProvenance.DOCUMENTED:
            raise CommissionCalculationError(CommissionReason.UNSUPPORTED_PROVENANCE)


@dataclass(frozen=True, slots=True)
class AccountedFillCommission:
    reported: FillCommission
    gross_base: Decimal
    gross_quote: Decimal
    net_base: Decimal
    net_quote: Decimal
    valuation: FeeValuation
    reason: CommissionReason = field(default=CommissionReason.COMMISSION_UNVERIFIED, init=False)


def account_fill_commission(
    fill: FillCommission, *, usdt_per_fee_asset: Decimal | None = None,
) -> AccountedFillCommission:
    """Keep the original fill fee and apply it once to the matching trade leg."""
    trade = fill.trade
    base, quote = trade.base_quantity, trade.quote_quantity
    if usdt_per_fee_asset is not None:
        if not _positive(usdt_per_fee_asset):
            raise CommissionCalculationError(CommissionReason.INVALID_VALUATION_RATE)
        if fill.asset in (trade.base_asset, trade.quote_asset):
            raise CommissionCalculationError(CommissionReason.FEE_ASSET_MISMATCH)
    buy = trade.side is TradeSide.BUY
    net_base = _add(base, fill.amount.copy_negate() if buy else fill.amount) if fill.asset == trade.base_asset else base
    net_quote = _add(quote, fill.amount if buy else fill.amount.copy_negate()) if fill.asset == trade.quote_asset else quote
    if net_base < _ZERO or net_quote < _ZERO:
        raise CommissionCalculationError(CommissionReason.INVALID_FEE_AMOUNT)
    return AccountedFillCommission(
        fill, base, quote, net_base, net_quote, _value_fee(trade, fill.asset, fill.amount, usdt_per_fee_asset),
    )
