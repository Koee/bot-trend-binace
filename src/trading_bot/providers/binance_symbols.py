"""Validated BTCUSDT exchange metadata and filter coverage for offline research."""

from __future__ import annotations

import re
from collections.abc import Mapping
from copy import deepcopy
from dataclasses import dataclass
from decimal import Decimal
from types import MappingProxyType
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .binance_public import PublicEnvironment


class SymbolSchemaError(ValueError):
    """The exchangeInfo response did not match the supported schema."""


@dataclass(frozen=True)
class TradingFilter:
    filter_type: str
    values: Mapping[str, object]
    supported: bool
    runtime_requirements: tuple[str, ...] = ()


@dataclass(frozen=True)
class RateLimit:
    rate_limit_type: str
    interval: str
    interval_num: int
    limit: int


@dataclass(frozen=True)
class SymbolInfo:
    environment: PublicEnvironment
    symbol: str
    status: str
    base_asset: str
    quote_asset: str
    base_asset_precision: int
    quote_asset_precision: int
    spot_trading_allowed: bool
    order_types: tuple[str, ...]
    permissions: tuple[str, ...] | None
    permission_sets: tuple[tuple[str, ...], ...] | None
    symbol_filters: tuple[TradingFilter, ...]
    exchange_filters: tuple[TradingFilter, ...] | None
    asset_filters: tuple[TradingFilter, ...] | None
    rate_limits: tuple[RateLimit, ...] | None

    @property
    def symbol_eligible(self) -> bool:
        """Eligibility from public symbol status and Spot flag only."""
        return self.status == "TRADING" and self.spot_trading_allowed

    @property
    def missing_baseline_filters(self) -> tuple[str, ...]:
        """Project coverage for limit orders and market exits."""
        present = {rule.filter_type for rule in self.symbol_filters}
        required = ["PRICE_FILTER", "LOT_SIZE"]
        if "MARKET" in self.order_types:
            required.append("MARKET_LOT_SIZE")
        missing = [name for name in required if name not in present]
        if present.isdisjoint({"MIN_NOTIONAL", "NOTIONAL"}):
            missing.append("MIN_NOTIONAL or NOTIONAL")
        return tuple(missing)

    @property
    def baseline_filters_present(self) -> bool:
        return not self.missing_baseline_filters

    @property
    def unsupported_filters(self) -> tuple[TradingFilter, ...]:
        rules = self.symbol_filters + (self.exchange_filters or ()) + (self.asset_filters or ())
        return tuple(rule for rule in rules if not rule.supported)

    @property
    def order_validation_ready(self) -> bool:
        """This public snapshot cannot establish order validation readiness."""
        return False


@dataclass(frozen=True)
class _FilterSpec:
    decimals: tuple[str, ...] = ()
    flags: tuple[str, ...] = ()
    count: str | None = None
    zero_allowed: tuple[str, ...] = ()
    bounds: tuple[tuple[str, str], ...] = ()
    price_input: bool = False


_FILTERS = {
    "PRICE_FILTER": _FilterSpec(
        decimals=("minPrice", "maxPrice", "tickSize"),
        zero_allowed=("minPrice", "maxPrice", "tickSize"),
        bounds=(("minPrice", "maxPrice"),),
    ),
    "LOT_SIZE": _FilterSpec(
        decimals=("minQty", "maxQty", "stepSize"),
        bounds=(("minQty", "maxQty"),),
    ),
    "MARKET_LOT_SIZE": _FilterSpec(
        decimals=("minQty", "maxQty", "stepSize"),
        zero_allowed=("minQty", "stepSize"),
        bounds=(("minQty", "maxQty"),),
    ),
    "MIN_NOTIONAL": _FilterSpec(
        decimals=("minNotional",), flags=("applyToMarket",)
    ),
    "NOTIONAL": _FilterSpec(
        decimals=("minNotional", "maxNotional"),
        flags=("applyMinToMarket", "applyMaxToMarket"),
        bounds=(("minNotional", "maxNotional"),),
    ),
    "PERCENT_PRICE": _FilterSpec(
        decimals=("multiplierDown", "multiplierUp"),
        bounds=(("multiplierDown", "multiplierUp"),),
        price_input=True,
    ),
    "PERCENT_PRICE_BY_SIDE": _FilterSpec(
        decimals=("bidMultiplierDown", "bidMultiplierUp", "askMultiplierDown", "askMultiplierUp"),
        bounds=(("bidMultiplierDown", "bidMultiplierUp"), ("askMultiplierDown", "askMultiplierUp")),
        price_input=True,
    ),
    "MAX_NUM_ORDERS": _FilterSpec(count="maxNumOrders"),
    "MAX_NUM_ALGO_ORDERS": _FilterSpec(count="maxNumAlgoOrders"),
}
_DECIMAL_TEXT = re.compile(r"[0-9]+(?:\.[0-9]+)?")


def _object(value: object, field: str) -> dict:
    if not isinstance(value, dict):
        raise SymbolSchemaError(field)
    return value


def _array(value: object, field: str) -> list:
    if not isinstance(value, list):
        raise SymbolSchemaError(field)
    return value


def _string(value: object, field: str) -> str:
    if not isinstance(value, str) or not value or value.strip() != value:
        raise SymbolSchemaError(field)
    return value


def _strings(value: object, field: str) -> tuple[str, ...]:
    return tuple(_string(item, field) for item in _array(value, field))


def _integer(value: object, field: str, minimum: int = 0) -> int:
    if type(value) is not int or value < minimum:
        raise SymbolSchemaError(field)
    return value


def _flag(value: object, field: str) -> bool:
    if type(value) is not bool:
        raise SymbolSchemaError(field)
    return value


def _decimal(value: object, field: str, *, allow_zero: bool) -> Decimal:
    if not isinstance(value, str) or not _DECIMAL_TEXT.fullmatch(value):
        raise SymbolSchemaError(field)
    number = Decimal(value)
    if not allow_zero and number == 0:
        raise SymbolSchemaError(field)
    return number


def _known_filter(name: str, raw: dict) -> TradingFilter:
    spec = _FILTERS[name]
    numbers = {
        key: _decimal(raw.get(key), key, allow_zero=key in spec.zero_allowed)
        for key in spec.decimals
    }
    for low, high in spec.bounds:
        upper_disabled = name == "PRICE_FILTER" and numbers[high] == 0
        if not upper_disabled and numbers[low] > numbers[high]:
            raise SymbolSchemaError("filter bounds")

    flags = {key: _flag(raw.get(key), key) for key in spec.flags}
    values = deepcopy(raw)
    values.update(numbers)
    values.update(flags)
    requirements = []
    if spec.price_input or spec.flags:
        values["avgPriceMins"] = _integer(raw.get("avgPriceMins"), "avgPriceMins")
        if spec.price_input or any(flags.values()):
            requirements.append("reference_or_average_price")
    if spec.count:
        values[spec.count] = _integer(raw.get(spec.count), spec.count, 1)
        requirements.append("open_order_counts")
    if name == "MARKET_LOT_SIZE" and numbers["stepSize"] == 0:
        requirements.append("market_quantity_step_semantics")
    return TradingFilter(name, MappingProxyType(values), True, tuple(requirements))


def _parse_filters(value: object, scope: str) -> tuple[TradingFilter, ...]:
    rules = []
    seen = set()
    for item in _array(value, scope):
        raw = _object(item, scope)
        name = _string(raw.get("filterType"), "filterType")
        # Asset limits may repeat by type for different assets.
        asset = _string(raw.get("asset"), "asset") if scope == "assetFilters" and "asset" in raw else None
        key = (name, asset)
        if key in seen:
            raise SymbolSchemaError("duplicate filter")
        seen.add(key)
        if scope == "filters" and name in _FILTERS:
            rules.append(_known_filter(name, raw))
        else:
            requirements = {
                "MAX_POSITION": ("account_balances", "open_buy_orders"),
                "EXCHANGE_MAX_NUM_ORDERS": ("open_order_counts",),
                "EXCHANGE_MAX_NUM_ALGO_ORDERS": ("open_order_counts",),
                "EXCHANGE_MAX_NUM_ICEBERG_ORDERS": ("open_order_counts",),
                "EXCHANGE_MAX_NUM_ORDER_LISTS": ("open_order_lists",),
            }.get(name, ())
            rules.append(TradingFilter(name, MappingProxyType(deepcopy(raw)), False, requirements))
    return tuple(rules)


def _rate_limits(value: object) -> tuple[RateLimit, ...]:
    limits = []
    for item in _array(value, "rateLimits"):
        raw = _object(item, "rateLimits")
        limits.append(RateLimit(
            _string(raw.get("rateLimitType"), "rateLimitType"),
            _string(raw.get("interval"), "interval"),
            _integer(raw.get("intervalNum"), "intervalNum", 1),
            _integer(raw.get("limit"), "limit", 1),
        ))
    return tuple(limits)


def parse_exchange_info(payload: object, environment: PublicEnvironment) -> SymbolInfo:
    """Validate one symbol and retain public metadata with its source environment."""
    root = _object(payload, "exchangeInfo")
    symbols = _array(root.get("symbols"), "symbols")
    if len(symbols) != 1:
        raise SymbolSchemaError("expected one symbol")

    raw = _object(symbols[0], "symbol")
    if (raw.get("symbol"), raw.get("baseAsset"), raw.get("quoteAsset")) != ("BTCUSDT", "BTC", "USDT"):
        raise SymbolSchemaError("unexpected symbol or assets")

    return SymbolInfo(
        environment=environment,
        symbol="BTCUSDT",
        status=_string(raw.get("status"), "status"),
        base_asset="BTC",
        quote_asset="USDT",
        base_asset_precision=_integer(raw.get("baseAssetPrecision"), "baseAssetPrecision"),
        quote_asset_precision=_integer(raw.get("quoteAssetPrecision"), "quoteAssetPrecision"),
        spot_trading_allowed=_flag(raw.get("isSpotTradingAllowed"), "isSpotTradingAllowed"),
        order_types=_strings(raw.get("orderTypes"), "orderTypes"),
        permissions=_strings(raw["permissions"], "permissions") if "permissions" in raw else None,
        permission_sets=(
            tuple(_strings(group, "permissionSets") for group in _array(raw["permissionSets"], "permissionSets"))
            if "permissionSets" in raw else None
        ),
        symbol_filters=_parse_filters(raw.get("filters", []), "filters"),
        exchange_filters=_parse_filters(root["exchangeFilters"], "exchangeFilters") if "exchangeFilters" in root else None,
        asset_filters=_parse_filters(root["assetFilters"], "assetFilters") if "assetFilters" in root else None,
        rate_limits=_rate_limits(root["rateLimits"]) if "rateLimits" in root else None,
    )
