"""Pure parser for the Binance Spot account response."""

import re
from dataclasses import dataclass, field
from decimal import Context, Decimal, DecimalException
from enum import StrEnum
from unicodedata import category

_PERMISSION = re.compile(r"[A-Z0-9_]+")
_DECIMAL = re.compile(r"[0-9]+(?:\.[0-9]+)?")
_NON_FINITE = re.compile(r"[+-]?(?:inf(?:inity)?|s?nan[0-9]*)", re.IGNORECASE | re.ASCII)


class AccountParseReason(StrEnum):
    INVALID_SCHEMA = "invalid_response_schema"
    INVALID_BALANCE = "invalid_account_balance"


class BalanceField(StrEnum):
    BALANCES = "balances"
    ASSET = "asset"
    FREE = "free"
    LOCKED = "locked"


class BalanceValidationReason(StrEnum):
    MISSING_FIELD = "missing_field"
    INVALID_CONTAINER = "invalid_container"
    INVALID_ITEM = "invalid_item"
    INVALID_TYPE = "invalid_type"
    INVALID_ASSET_FORMAT = "invalid_asset_format"
    EMPTY_ASSET = "empty_asset"
    WHITESPACE_ONLY_ASSET = "whitespace_only_asset"
    INVALID_UNICODE_ASSET = "invalid_unicode_asset"
    UNSAFE_ASSET_CHARACTER = "unsafe_asset_character"
    DUPLICATE_ASSET = "duplicate_asset"
    INVALID_DECIMAL_FORMAT = "invalid_decimal_format"
    NON_FINITE = "non_finite"
    NEGATIVE_SIGN = "negative_sign"
    DECIMAL_CONVERSION_FAILED = "decimal_conversion_failed"


@dataclass(frozen=True, slots=True)
class BalanceDiagnostic:
    field: BalanceField
    rule: BalanceValidationReason


class AccountParseError(ValueError):
    def __init__(self, reason: AccountParseReason, *, balance_diagnostic: BalanceDiagnostic | None = None) -> None:
        self.reason = reason
        self.balance_diagnostic = balance_diagnostic
        super().__init__(reason.value)


@dataclass(frozen=True, slots=True)
class AccountBalance:
    asset: str = field(repr=False)
    free: Decimal = field(repr=False)
    locked: Decimal = field(repr=False)

    @property
    def total(self) -> Decimal:
        # Fit both coefficients at their common scale, plus a possible carry.
        free, locked = self.free.as_tuple(), self.locked.as_tuple()
        scale = min(free.exponent, locked.exponent)
        precision = max(
            len(free.digits) + free.exponent - scale,
            len(locked.digits) + locked.exponent - scale,
        ) + 1
        return Context(prec=precision).add(self.free, self.locked)


@dataclass(frozen=True, slots=True, repr=False)
class AccountCommissionMetadata:
    maker: Decimal
    taker: Decimal
    buyer: Decimal
    seller: Decimal


@dataclass(frozen=True, slots=True, repr=False)
class AccountSnapshot:
    account_type: str
    can_trade: bool
    can_withdraw: bool
    can_deposit: bool
    update_time_ms: int
    permissions: tuple[str, ...]
    balances: tuple[AccountBalance, ...]
    commission_rates: AccountCommissionMetadata | None

    def balance(self, asset: str) -> AccountBalance | None:
        return next((balance for balance in self.balances if balance.asset == asset), None)


def _decimal(value: object, reason: AccountParseReason) -> Decimal:
    if type(value) is not str or not _DECIMAL.fullmatch(value):
        raise AccountParseError(reason)
    return Decimal(value)


def _balance_error(
    field: BalanceField, rule: BalanceValidationReason, *, reason: AccountParseReason = AccountParseReason.INVALID_BALANCE,
) -> AccountParseError:
    return AccountParseError(reason, balance_diagnostic=BalanceDiagnostic(field, rule))


def _balance_string(row: dict, field: BalanceField) -> str:
    if field.value not in row:
        raise _balance_error(field, BalanceValidationReason.MISSING_FIELD)
    value = row[field.value]
    if type(value) is not str:
        raise _balance_error(field, BalanceValidationReason.INVALID_TYPE)
    return value


def _balance_amount(row: dict, field: BalanceField) -> Decimal:
    value = _balance_string(row, field)
    if _DECIMAL.fullmatch(value):
        try:
            amount = Decimal(value)
        except DecimalException:
            pass
        else:
            if not amount.is_finite():
                raise _balance_error(field, BalanceValidationReason.NON_FINITE)
            return amount
        raise _balance_error(field, BalanceValidationReason.DECIMAL_CONVERSION_FAILED)
    if _NON_FINITE.fullmatch(value):
        raise _balance_error(field, BalanceValidationReason.NON_FINITE)
    if value.startswith("-") and _DECIMAL.fullmatch(value[1:]):
        raise _balance_error(field, BalanceValidationReason.NEGATIVE_SIGN)
    raise _balance_error(field, BalanceValidationReason.INVALID_DECIMAL_FORMAT)


def _balance_asset(row: dict) -> str:
    asset = _balance_string(row, BalanceField.ASSET)
    if not asset:
        raise _balance_error(BalanceField.ASSET, BalanceValidationReason.EMPTY_ASSET)
    for character in asset:
        kind = category(character)
        if kind == "Cs":
            raise _balance_error(BalanceField.ASSET, BalanceValidationReason.INVALID_UNICODE_ASSET)
        if kind in {"Cc", "Cf", "Zl", "Zp"}:
            raise _balance_error(BalanceField.ASSET, BalanceValidationReason.UNSAFE_ASSET_CHARACTER)
    if asset.isspace():
        raise _balance_error(BalanceField.ASSET, BalanceValidationReason.WHITESPACE_ONLY_ASSET)
    return asset


def _balance(row: object) -> AccountBalance:
    if type(row) is not dict:
        raise _balance_error(BalanceField.BALANCES, BalanceValidationReason.INVALID_ITEM)
    asset = _balance_asset(row)
    return AccountBalance(asset, _balance_amount(row, BalanceField.FREE), _balance_amount(row, BalanceField.LOCKED))


def _commission_rates(value: object) -> AccountCommissionMetadata:
    reason = AccountParseReason.INVALID_SCHEMA
    if type(value) is not dict:
        raise AccountParseError(reason)
    return AccountCommissionMetadata(
        maker=_decimal(value.get("maker"), reason),
        taker=_decimal(value.get("taker"), reason),
        buyer=_decimal(value.get("buyer"), reason),
        seller=_decimal(value.get("seller"), reason),
    )


def parse_account(payload: object) -> AccountSnapshot:
    """Validate the Spot subset consumed by the project and discard identifiers."""
    reason = AccountParseReason.INVALID_SCHEMA
    if type(payload) is not dict or type(payload.get("accountType")) is not str:
        raise AccountParseError(reason)
    if payload["accountType"] != "SPOT":
        raise AccountParseError(reason)
    can_trade, can_withdraw, can_deposit = (
        payload.get(name) for name in ("canTrade", "canWithdraw", "canDeposit")
    )
    if any(type(flag) is not bool for flag in (can_trade, can_withdraw, can_deposit)):
        raise AccountParseError(reason)
    update_time = payload.get("updateTime")
    if type(update_time) is not int or not 0 <= update_time <= 2**63 - 1:
        raise AccountParseError(reason)
    permissions = payload.get("permissions")
    if type(permissions) is not list or any(
        type(item) is not str or not _PERMISSION.fullmatch(item) for item in permissions
    ):
        raise AccountParseError(reason)
    if len(set(permissions)) != len(permissions):
        raise AccountParseError(reason)
    if "balances" not in payload:
        raise _balance_error(BalanceField.BALANCES, BalanceValidationReason.MISSING_FIELD, reason=reason)
    rows = payload["balances"]
    if type(rows) is not list:
        raise _balance_error(BalanceField.BALANCES, BalanceValidationReason.INVALID_CONTAINER, reason=reason)
    balances = tuple(_balance(row) for row in rows)
    if len({balance.asset for balance in balances}) != len(balances):
        raise _balance_error(BalanceField.ASSET, BalanceValidationReason.DUPLICATE_ASSET)
    rates = _commission_rates(payload["commissionRates"]) if "commissionRates" in payload else None
    return AccountSnapshot(
        "SPOT", can_trade, can_withdraw, can_deposit, update_time, tuple(permissions), balances, rates,
    )
