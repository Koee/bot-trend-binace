"""Synthetic BTCUSDT fixtures for parser unit tests."""

from decimal import Decimal

import pytest

from trading_bot.providers import binance_public as api
from trading_bot.providers.binance_symbols import SymbolSchemaError, parse_exchange_info


@pytest.fixture
def payload():
    return {
        "symbols": [{
            "symbol": "BTCUSDT", "status": "TRADING",
            "baseAsset": "BTC", "quoteAsset": "USDT",
            "baseAssetPrecision": 7, "quoteAssetPrecision": 6,
            "isSpotTradingAllowed": True, "orderTypes": ["LIMIT", "MARKET"],
            "permissions": [], "permissionSets": [["SPOT", "SYNTHETIC"]],
            "filters": [
                {"filterType": "PRICE_FILTER", "minPrice": "0.00", "maxPrice": "0",
                 "tickSize": "0.123456789012345678901234567890"},
                {"filterType": "LOT_SIZE", "minQty": "0.07", "maxQty": "2", "stepSize": "0.07"},
                {"filterType": "MARKET_LOT_SIZE", "minQty": "0", "maxQty": "2.3", "stepSize": "0"},
                {"filterType": "MIN_NOTIONAL", "minNotional": "7.1", "applyToMarket": True,
                 "avgPriceMins": 0},
                {"filterType": "NOTIONAL", "minNotional": "7.2", "maxNotional": "83",
                 "applyMinToMarket": False, "applyMaxToMarket": False, "avgPriceMins": 4},
                {"filterType": "PERCENT_PRICE", "multiplierDown": "0.44", "multiplierUp": "2.1",
                 "avgPriceMins": 0},
                {"filterType": "PERCENT_PRICE_BY_SIDE", "bidMultiplierDown": "0.31",
                 "bidMultiplierUp": "2.2", "askMultiplierDown": "0.43", "askMultiplierUp": "2.7",
                 "avgPriceMins": 3},
                {"filterType": "MAX_NUM_ORDERS", "maxNumOrders": 64},
                {"filterType": "MAX_NUM_ALGO_ORDERS", "maxNumAlgoOrders": 9},
                {"filterType": "MAX_POSITION", "maxPosition": "11"},
                {"filterType": "SYNTHETIC_FUTURE", "data": {"version": 8}},
            ],
        }],
        "exchangeFilters": [{"filterType": "EXCHANGE_MAX_NUM_ORDERS", "maxNumOrders": 81}],
        "assetFilters": [
            {"filterType": "MAX_ASSET", "asset": "BTC", "limit": "13"},
            {"filterType": "MAX_ASSET", "asset": "USDT", "limit": "94"},
        ],
        "rateLimits": [{"rateLimitType": "REQUEST_WEIGHT", "interval": "MINUTE",
                        "intervalNum": 2, "limit": 342}],
    }


def parse(payload):
    return parse_exchange_info(payload, api.PublicEnvironment.DEMO_PUBLIC)


def test_symbol_and_optional_metadata(payload):
    result = parse(payload)
    assert result.environment is api.PublicEnvironment.DEMO_PUBLIC
    assert (result.symbol, result.base_asset, result.quote_asset) == ("BTCUSDT", "BTC", "USDT")
    assert (result.base_asset_precision, result.quote_asset_precision) == (7, 6)
    assert result.order_types == ("LIMIT", "MARKET")
    assert result.permissions == ()
    assert result.permission_sets == (("SPOT", "SYNTHETIC"),)
    assert result.rate_limits[0].limit == 342
    assert result.symbol_eligible and result.baseline_filters_present
    assert not result.order_validation_ready
    assert [rule.filter_type for rule in result.unsupported_filters] == [
        "MAX_POSITION", "SYNTHETIC_FUTURE", "EXCHANGE_MAX_NUM_ORDERS", "MAX_ASSET", "MAX_ASSET"
    ]
    assert result.unsupported_filters[0].runtime_requirements == ("account_balances", "open_buy_orders")
    assert result.unsupported_filters[1].values["data"] == {"version": 8}
    assert [rule.values["asset"] for rule in result.asset_filters] == ["BTC", "USDT"]


@pytest.mark.parametrize(("index", "field", "expected"), [
    (0, "tickSize", Decimal("0.123456789012345678901234567890")),
    (1, "stepSize", Decimal("0.07")), (2, "stepSize", Decimal("0")),
    (3, "minNotional", Decimal("7.1")), (4, "maxNotional", Decimal("83")),
    (5, "multiplierUp", Decimal("2.1")), (6, "askMultiplierDown", Decimal("0.43")),
    (7, "maxNumOrders", 64), (8, "maxNumAlgoOrders", 9),
])
def test_filter_values(payload, index, field, expected):
    rule = parse(payload).symbol_filters[index]
    assert rule.supported
    assert type(rule.values[field]) is type(expected)
    assert rule.values[field] == expected


def test_dynamic_requirements_and_zero_rules(payload):
    rules = parse(payload).symbol_filters
    assert rules[0].values["minPrice"].as_tuple() == Decimal("0.00").as_tuple()
    assert rules[0].values["maxPrice"] == 0
    assert rules[2].runtime_requirements == ("market_quantity_step_semantics",)
    assert rules[3].values["avgPriceMins"] == 0
    assert rules[3].runtime_requirements == ("reference_or_average_price",)
    assert rules[4].runtime_requirements == ()
    assert rules[5].runtime_requirements == rules[6].runtime_requirements == ("reference_or_average_price",)
    assert rules[7].runtime_requirements == rules[8].runtime_requirements == ("open_order_counts",)


@pytest.mark.parametrize("remove_index", [3, 4])
def test_either_notional_filter_satisfies_baseline(payload, remove_index):
    payload["symbols"][0]["filters"].pop(remove_index)
    assert parse(payload).baseline_filters_present


def test_absent_optional_fields_and_filters(payload):
    raw = payload["symbols"][0]
    for key in ("permissions", "permissionSets", "filters"):
        raw.pop(key)
    for key in ("rateLimits", "assetFilters", "exchangeFilters"):
        payload.pop(key)
    result = parse(payload)
    assert result.permissions is result.permission_sets is None
    assert result.rate_limits is result.asset_filters is result.exchange_filters is None
    assert result.missing_baseline_filters == (
        "PRICE_FILTER", "LOT_SIZE", "MARKET_LOT_SIZE", "MIN_NOTIONAL or NOTIONAL"
    )
    assert result.symbol_eligible and not result.baseline_filters_present
    assert not result.order_validation_ready


@pytest.mark.parametrize(("field", "value"), [("status", "HALT"), ("isSpotTradingAllowed", False)])
def test_ineligible_symbol_is_preserved(payload, field, value):
    payload["symbols"][0][field] = value
    result = parse(payload)
    assert not result.symbol_eligible
    assert result.status == payload["symbols"][0]["status"]
    assert result.spot_trading_allowed == payload["symbols"][0]["isSpotTradingAllowed"]


@pytest.mark.parametrize("case", ["missing", "empty", "duplicate"])
def test_requires_one_symbol(payload, case):
    if case == "missing":
        payload.pop("symbols")
    elif case == "empty":
        payload["symbols"].clear()
    else:
        payload["symbols"] *= 2
    with pytest.raises(SymbolSchemaError):
        parse(payload)


@pytest.mark.parametrize(("field", "value"), [
    ("symbol", "ETHUSDT"), ("baseAsset", "ETH"), ("quoteAsset", "BTC"),
    ("status", 1), ("isSpotTradingAllowed", 1), ("baseAssetPrecision", True),
    ("quoteAssetPrecision", "8"), ("orderTypes", "LIMIT"), ("permissions", None),
    ("permissionSets", ["SPOT"]), ("filters", {}),
])
def test_invalid_symbol_fields(payload, field, value):
    payload["symbols"][0][field] = value
    with pytest.raises(SymbolSchemaError):
        parse(payload)


@pytest.mark.parametrize(("index", "field", "value"), [
    (0, "tickSize", "bad"), (0, "tickSize", "NaN"), (0, "tickSize", "Infinity"),
    (0, "tickSize", "-0.01"), (0, "tickSize", True), (0, "tickSize", 0.01),
    (1, "stepSize", "0"), (1, "minQty", "9"), (2, "maxQty", "0"),
    (3, "minNotional", "0"), (3, "avgPriceMins", False), (3, "applyToMarket", "true"),
    (4, "maxNotional", "6"), (5, "multiplierDown", "8"), (6, "askMultiplierUp", "0"),
    (7, "maxNumOrders", True), (8, "maxNumAlgoOrders", -1),
])
def test_invalid_filter_values(payload, index, field, value):
    payload["symbols"][0]["filters"][index][field] = value
    with pytest.raises(SymbolSchemaError):
        parse(payload)


def test_price_bounds_checked_when_enabled(payload):
    rule = payload["symbols"][0]["filters"][0]
    rule.update(minPrice="7", maxPrice="6")
    with pytest.raises(SymbolSchemaError):
        parse(payload)
    rule.update(maxPrice="0", tickSize="0")
    assert parse(payload).symbol_filters[0].values["tickSize"] == 0


@pytest.mark.parametrize("scope", ["filters", "exchangeFilters", "assetFilters"])
def test_duplicate_filter(payload, scope):
    root = payload["symbols"][0] if scope == "filters" else payload
    root[scope].append(root[scope][0])
    with pytest.raises(SymbolSchemaError, match="duplicate"):
        parse(payload)
