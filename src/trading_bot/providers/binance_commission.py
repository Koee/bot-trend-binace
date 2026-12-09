"""Offline parser for the Binance Spot symbol-level commission response."""

import re
from dataclasses import dataclass
from decimal import Decimal
from enum import StrEnum

_IDENTIFIER = re.compile(r"[A-Z0-9]+")
_DECIMAL = re.compile(r"[0-9]+(?:\.[0-9]+)?")


class CommissionProvenance(StrEnum):
    SYNTHETIC = "SYNTHETIC"
    DOCUMENTED = "DOCUMENTED"
    RETRIEVAL_UNVERIFIED = "RETRIEVAL_UNVERIFIED"
    EMPIRICALLY_VERIFIED = "EMPIRICALLY_VERIFIED"


class CommissionParseReason(StrEnum):
    INVALID_COMMISSION_SCHEMA = "INVALID_COMMISSION_SCHEMA"
    INVALID_COMMISSION_RATE = "INVALID_COMMISSION_RATE"
    INVALID_DISCOUNT = "INVALID_DISCOUNT"
    SYMBOL_MISMATCH = "SYMBOL_MISMATCH"
    UNSUPPORTED_PROVENANCE = "UNSUPPORTED_PROVENANCE"


class CommissionParseError(ValueError):
    def __init__(self, reason: CommissionParseReason) -> None:
        self.reason = reason
        super().__init__(reason.value)


def _identifier(value: object) -> bool:
    return type(value) is str and _IDENTIFIER.fullmatch(value) is not None


def _nonnegative(value: object) -> bool:
    return type(value) is Decimal and value.is_finite() and value >= 0


def _decimal(value: object, reason: CommissionParseReason) -> Decimal:
    if type(value) is not str or not _DECIMAL.fullmatch(value):
        raise CommissionParseError(reason)
    return Decimal(value)


@dataclass(frozen=True, slots=True)
class CommissionRateGroup:
    maker: Decimal
    taker: Decimal
    buyer: Decimal
    seller: Decimal

    def __post_init__(self) -> None:
        if not all(_nonnegative(value) for value in (self.maker, self.taker, self.buyer, self.seller)):
            raise CommissionParseError(CommissionParseReason.INVALID_COMMISSION_RATE)


@dataclass(frozen=True, slots=True)
class CommissionDiscount:
    enabled_for_account: bool
    enabled_for_symbol: bool
    asset: str
    standard_multiplier: Decimal

    def __post_init__(self) -> None:
        if (
            type(self.enabled_for_account) is not bool
            or type(self.enabled_for_symbol) is not bool
            or not _identifier(self.asset)
            or not _nonnegative(self.standard_multiplier)
            or self.standard_multiplier > 1
        ):
            raise CommissionParseError(CommissionParseReason.INVALID_DISCOUNT)

    @property
    def eligible(self) -> bool:
        return self.enabled_for_account and self.enabled_for_symbol


@dataclass(frozen=True, slots=True)
class CommissionSchedule:
    symbol: str
    standard: CommissionRateGroup
    special: CommissionRateGroup
    tax: CommissionRateGroup
    discount: CommissionDiscount
    provenance: CommissionProvenance

    def __post_init__(self) -> None:
        if (
            not _identifier(self.symbol)
            or any(type(group) is not CommissionRateGroup for group in (self.standard, self.special, self.tax))
            or type(self.discount) is not CommissionDiscount
        ):
            raise CommissionParseError(CommissionParseReason.INVALID_COMMISSION_SCHEMA)
        if type(self.provenance) is not CommissionProvenance or self.provenance is CommissionProvenance.EMPIRICALLY_VERIFIED:
            raise CommissionParseError(CommissionParseReason.UNSUPPORTED_PROVENANCE)


def _group(value: object) -> CommissionRateGroup:
    if type(value) is not dict:
        raise CommissionParseError(CommissionParseReason.INVALID_COMMISSION_SCHEMA)
    return CommissionRateGroup(*(
        _decimal(value.get(name), CommissionParseReason.INVALID_COMMISSION_RATE)
        for name in ("maker", "taker", "buyer", "seller")
    ))


def parse_commission_schedule(
    payload: object, *, expected_symbol: str, provenance: CommissionProvenance,
) -> CommissionSchedule:
    """Parse a symbol schedule without attesting to its exchange provenance."""
    if type(payload) is not dict or not _identifier(payload.get("symbol")):
        raise CommissionParseError(CommissionParseReason.INVALID_COMMISSION_SCHEMA)
    if not _identifier(expected_symbol) or payload["symbol"] != expected_symbol:
        raise CommissionParseError(CommissionParseReason.SYMBOL_MISMATCH)
    discount = payload.get("discount")
    if type(discount) is not dict:
        raise CommissionParseError(CommissionParseReason.INVALID_DISCOUNT)
    return CommissionSchedule(
        symbol=expected_symbol,
        standard=_group(payload.get("standardCommission")),
        special=_group(payload.get("specialCommission")),
        tax=_group(payload.get("taxCommission")),
        discount=CommissionDiscount(
            discount.get("enabledForAccount"), discount.get("enabledForSymbol"),
            discount.get("discountAsset"),
            _decimal(discount.get("discount"), CommissionParseReason.INVALID_DISCOUNT),
        ),
        provenance=provenance,
    )
