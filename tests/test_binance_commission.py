from dataclasses import FrozenInstanceError
from decimal import Decimal

import pytest

from trading_bot.providers.binance_commission import (
    CommissionParseError,
    CommissionParseReason as Reason,
    CommissionProvenance as Source,
    parse_commission_schedule,
)


@pytest.fixture
def payload():
    rates = {"maker": "0.0010", "taker": "0.0020", "buyer": "0.0030", "seller": "0.0040"}
    return {
        "symbol": "BTCUSDT",
        "standardCommission": rates,
        "specialCommission": rates | {"maker": "0.0000"},
        "taxCommission": rates | {"seller": "0.005"},
        "discount": {
            "enabledForAccount": True, "enabledForSymbol": True, "discountAsset": "BNB", "discount": "0.75000000",
        },
    }


def parse(payload, *, source=Source.SYNTHETIC):
    return parse_commission_schedule(payload, expected_symbol="BTCUSDT", provenance=source)


def test_complete_immutable_symbol_schedule(payload):
    schedule = parse(payload | {"unrecognized": "ignored"}, source=Source.DOCUMENTED)
    assert schedule.symbol == "BTCUSDT"
    assert schedule.provenance is Source.DOCUMENTED
    assert schedule.standard.maker.as_tuple() == Decimal("0.0010").as_tuple()
    assert schedule.special.maker == Decimal(0)
    assert schedule.tax.seller == Decimal("0.005")
    assert schedule.discount.asset == "BNB" and schedule.discount.eligible
    assert schedule.discount.standard_multiplier == Decimal("0.75")
    with pytest.raises(FrozenInstanceError):
        schedule.symbol = "OTHER"


@pytest.mark.parametrize(("name", "reason"), [
    ("symbol", Reason.INVALID_COMMISSION_SCHEMA),
    ("standardCommission", Reason.INVALID_COMMISSION_SCHEMA),
    ("specialCommission", Reason.INVALID_COMMISSION_SCHEMA),
    ("taxCommission", Reason.INVALID_COMMISSION_SCHEMA),
    ("discount", Reason.INVALID_DISCOUNT),
])
def test_top_level_required_fields(payload, name, reason):
    del payload[name]
    with pytest.raises(CommissionParseError) as error:
        parse(payload)
    assert error.value.reason is reason


@pytest.mark.parametrize("name", ["maker", "taker", "buyer", "seller"])
def test_rates_cannot_be_inferred_from_order_adjusted_payload(payload, name):
    del payload["standardCommission"][name]
    with pytest.raises(CommissionParseError) as error:
        parse(payload)
    assert error.value.reason is Reason.INVALID_COMMISSION_RATE


@pytest.mark.parametrize("value", [1, 0.1, Decimal("0.1"), True, "", "-0.01", "NaN", "Infinity", "1e-4", " 0.1 "])
def test_bad_rate(payload, value):
    payload["taxCommission"]["taker"] = value
    with pytest.raises(CommissionParseError) as error:
        parse(payload)
    assert error.value.reason is Reason.INVALID_COMMISSION_RATE


@pytest.mark.parametrize(("name", "value"), [
    ("enabledForAccount", 1), ("enabledForSymbol", "true"), ("discountAsset", ""),
    ("discountAsset", "bnb"), ("discount", "1.01"), ("discount", "-0.5"),
    ("discount", "NaN"), ("discount", None),
])
def test_bad_discount(payload, name, value):
    payload["discount"][name] = value
    with pytest.raises(CommissionParseError) as error:
        parse(payload)
    assert error.value.reason is Reason.INVALID_DISCOUNT


def test_independent_discount_flags(payload):
    payload["discount"]["enabledForAccount"] = False
    assert not parse(payload).discount.eligible


def test_retrieval_provenance_does_not_attest_to_exchange(payload):
    result = parse(payload, source=Source.RETRIEVAL_UNVERIFIED)
    assert result.provenance is Source.RETRIEVAL_UNVERIFIED
    with pytest.raises(CommissionParseError) as error:
        parse(payload, source=Source.EMPIRICALLY_VERIFIED)
    assert error.value.reason is Reason.UNSUPPORTED_PROVENANCE


def test_symbol_and_provenance_checks(payload):
    with pytest.raises(CommissionParseError) as error:
        parse(payload | {"symbol": "ETHUSDT"})
    assert error.value.reason is Reason.SYMBOL_MISMATCH
    with pytest.raises(CommissionParseError) as error:
        parse(payload, source=Source.EMPIRICALLY_VERIFIED)
    assert error.value.reason is Reason.UNSUPPORTED_PROVENANCE
