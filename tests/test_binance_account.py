from decimal import Decimal, InvalidOperation, localcontext

import pytest

from trading_bot.providers import binance_account
from trading_bot.providers.binance_account import (
    AccountParseError, AccountParseReason, BalanceDiagnostic, BalanceField as Field,
    BalanceValidationReason as Rule, parse_account,
)


@pytest.fixture
def payload():
    return {
        "accountType": "SPOT", "canTrade": True, "canWithdraw": False, "canDeposit": True,
        "updateTime": 1796342400000, "permissions": ["SPOT"],
        "balances": [
            {"asset": "BTC", "free": "1.00000000000000000000000000001", "locked": "0.009"},
            {"asset": "USDT", "free": "0.0000", "locked": "0.00"},
        ],
        "commissionRates": {"maker": "0.00150000", "taker": "0.002", "buyer": "0", "seller": "0"},
        "uid": "synthetic-private-account-id", "unknown": {"private": "synthetic"},
    }


def test_account_balances_metadata_and_privacy(payload):
    account = parse_account(payload)
    assert account.account_type == "SPOT"
    assert (account.can_trade, account.can_withdraw, account.can_deposit) == (True, False, True)
    assert account.permissions == ("SPOT",)
    assert account.update_time_ms == 1796342400000
    assert account.commission_rates.maker.as_tuple() == Decimal("0.00150000").as_tuple()
    btc, usdt = account.balance("BTC"), account.balance("USDT")
    assert btc.free == Decimal("1.00000000000000000000000000001")
    assert btc.locked == Decimal("0.009")
    with localcontext() as context:
        context.prec = 3
        assert btc.total == Decimal("1.00900000000000000000000000001")
    assert usdt.total.as_tuple() == Decimal("0.0000").as_tuple()
    assert account.balance("ETH") is None
    assert not hasattr(account, "uid")
    assert not hasattr(account, "unknown")
    for diagnostic in (repr(account), str(account), repr(btc), repr(account.commission_rates)):
        assert "synthetic-private-account-id" not in diagnostic
        assert "1.00000000000000000000000000001" not in diagnostic
        assert "0.00150000" not in diagnostic


def test_optional_commission_and_missing_assets(payload):
    del payload["commissionRates"]
    payload["balances"] = []
    result = parse_account(payload)
    assert result.commission_rates is None
    assert result.balance("BTC") is None and result.balance("USDT") is None


@pytest.mark.parametrize("name", [
    "accountType", "canTrade", "canWithdraw", "canDeposit", "updateTime", "permissions", "balances",
])
def test_required_account_fields(payload, name):
    del payload[name]
    with pytest.raises(AccountParseError) as error:
        parse_account(payload)
    assert error.value.reason is AccountParseReason.INVALID_SCHEMA


@pytest.mark.parametrize(("name", "value"), [
    ("accountType", "MARGIN"), ("canTrade", 1), ("canWithdraw", "false"),
    ("updateTime", -1), ("updateTime", True), ("permissions", "SPOT"),
    ("permissions", [None]), ("permissions", ["SPOT", "SPOT"]),
    ("permissions", ["\x00"]), ("balances", {}),
    ("commissionRates", None), ("commissionRates", {"maker": "0"}),
    ("commissionRates", {"maker": 1, "taker": "0", "buyer": "0", "seller": "0"}),
])
def test_malformed_account_metadata(payload, name, value):
    payload[name] = value
    with pytest.raises(AccountParseError) as error:
        parse_account(payload)
    assert error.value.reason is AccountParseReason.INVALID_SCHEMA


@pytest.mark.parametrize("row", [
    None, {}, {"asset": "", "free": "0", "locked": "0"},
    {"asset": "BTC", "free": "0"},
    *({"asset": "BTC", "free": value, "locked": "0"} for value in (
        "-1", "NaN", "Infinity", float("inf"), 1, 0.1, True, None, "1e-6", " 0 ",
    )),
])
def test_invalid_balances(payload, row):
    payload["balances"] = [row]
    with pytest.raises(AccountParseError) as error:
        parse_account(payload)
    assert error.value.reason is AccountParseReason.INVALID_BALANCE


def test_duplicate_balance(payload):
    payload["balances"].append(payload["balances"][0])
    with pytest.raises(AccountParseError) as error:
        parse_account(payload)
    assert error.value.reason is AccountParseReason.INVALID_BALANCE


def assert_diagnostic(payload, reason, field, rule):
    with pytest.raises(AccountParseError) as error:
        parse_account(payload)
    assert error.value.reason is reason
    assert error.value.balance_diagnostic == BalanceDiagnostic(field, rule)
    assert error.value.__context__ is None
    assert str(error.value) == reason.value
    return error.value


@pytest.mark.parametrize("rows", [None, {}, "synthetic-invalid-container"])
def test_balance_container_diagnostic(payload, rows):
    payload["balances"] = rows
    assert_diagnostic(payload, AccountParseReason.INVALID_SCHEMA, Field.BALANCES, Rule.INVALID_CONTAINER)


def test_missing_balance_container_diagnostic(payload):
    del payload["balances"]
    assert_diagnostic(payload, AccountParseReason.INVALID_SCHEMA, Field.BALANCES, Rule.MISSING_FIELD)


@pytest.mark.parametrize(("item", "field", "rule"), [
    (None, Field.BALANCES, Rule.INVALID_ITEM),
    ([], Field.BALANCES, Rule.INVALID_ITEM),
    ({}, Field.ASSET, Rule.MISSING_FIELD),
    ({"asset": None}, Field.ASSET, Rule.INVALID_TYPE),
    ({"asset": ""}, Field.ASSET, Rule.EMPTY_ASSET),
    ({"asset": "BTC", "locked": "0"}, Field.FREE, Rule.MISSING_FIELD),
    ({"asset": "BTC", "free": "0"}, Field.LOCKED, Rule.MISSING_FIELD),
])
def test_balance_row_diagnostic(payload, item, field, rule):
    payload["balances"].append(item)
    assert_diagnostic(payload, AccountParseReason.INVALID_BALANCE, field, rule)


@pytest.mark.parametrize("field", [Field.FREE, Field.LOCKED])
@pytest.mark.parametrize(("value", "rule"), [
    (None, Rule.INVALID_TYPE), (True, Rule.INVALID_TYPE), (0.1, Rule.INVALID_TYPE), (1, Rule.INVALID_TYPE),
    ("not_numeric", Rule.INVALID_DECIMAL_FORMAT), ("1e-6", Rule.INVALID_DECIMAL_FORMAT),
    (" 0 ", Rule.INVALID_DECIMAL_FORMAT), ("NaN", Rule.NON_FINITE), ("+Infinity", Rule.NON_FINITE),
    ("-sNaN12", Rule.NON_FINITE), ("-1", Rule.NEGATIVE_SIGN), ("-0.0", Rule.NEGATIVE_SIGN),
])
def test_amount_diagnostics_distinguish_free_and_locked(payload, field, value, rule):
    payload["balances"][0][field.value] = value
    assert_diagnostic(payload, AccountParseReason.INVALID_BALANCE, field, rule)


def test_duplicate_asset_diagnostic(payload):
    payload["balances"].append(payload["balances"][0].copy())
    assert_diagnostic(payload, AccountParseReason.INVALID_BALANCE, Field.ASSET, Rule.DUPLICATE_ASSET)


@pytest.mark.parametrize("malfunction", [Rule.DECIMAL_CONVERSION_FAILED, Rule.NON_FINITE])
def test_defensive_decimal_conversion_diagnostic(payload, malfunction, monkeypatch):
    def convert(value):
        if malfunction is Rule.DECIMAL_CONVERSION_FAILED:
            raise InvalidOperation("synthetic hidden conversion input")
        return Decimal("NaN")

    monkeypatch.setattr(binance_account, "Decimal", convert)
    error = assert_diagnostic(payload, AccountParseReason.INVALID_BALANCE, Field.FREE, malfunction)
    assert "synthetic hidden conversion input" not in repr(error)


def test_accepted_digit_assets_small_amounts_and_unknown_fields(payload):
    asset = "SYNTHETIC123"
    tiny = "0." + "0" * 100 + "1"
    payload["balances"].append({"asset": asset, "free": tiny, "locked": "0", "unknown": "ignored"})
    row = parse_account(payload).balance(asset)
    assert row.free == row.total == Decimal(tiny)
    assert asset not in repr(row) and tiny not in repr(row)
    assert not hasattr(row, "unknown")


def test_account_preserves_synthetic_utf8_asset(payload):
    asset = "SYN\u6d4b\u8bd5"
    payload["balances"].append({"asset": asset, "free": "1", "locked": "0"})
    snapshot = parse_account(payload)
    assert snapshot.balance(asset).asset == asset
    assert snapshot.balance("BTC") is not None
    assert snapshot.balance("USDT") is not None


@pytest.mark.parametrize("asset", ["BNB", "1SYN", "\u6d4b\u8bd5", "T\u00e9st", "BTC USD", "X-Y", " SYN "])
def test_exact_asset_roundtrip(payload, asset):
    payload["balances"].append({"asset": asset, "free": "0", "locked": "0", "ignored": True})
    balance = parse_account(payload).balance(asset)
    assert balance.asset == asset
    assert not hasattr(balance, "ignored")


@pytest.mark.parametrize(("asset", "rule"), [
    ("", Rule.EMPTY_ASSET), (" \u00a0", Rule.WHITESPACE_ONLY_ASSET),
    (None, Rule.INVALID_TYPE), (True, Rule.INVALID_TYPE), (42, Rule.INVALID_TYPE),
    ([], Rule.INVALID_TYPE), ({}, Rule.INVALID_TYPE),
    ("SYN\x00", Rule.UNSAFE_ASSET_CHARACTER), ("SYN\n", Rule.UNSAFE_ASSET_CHARACTER),
    ("SYN\r", Rule.UNSAFE_ASSET_CHARACTER), ("SYN\x85", Rule.UNSAFE_ASSET_CHARACTER),
    ("SYN\u202e", Rule.UNSAFE_ASSET_CHARACTER), ("SYN\u200d", Rule.UNSAFE_ASSET_CHARACTER),
    ("SYN\u2028", Rule.UNSAFE_ASSET_CHARACTER), ("SYN\u2029", Rule.UNSAFE_ASSET_CHARACTER),
    ("SYN\ud800", Rule.INVALID_UNICODE_ASSET),
])
def test_unsafe_unrelated_asset_rejects_entire_snapshot(payload, asset, rule):
    payload["balances"].append({"asset": asset, "free": "0", "locked": "0"})
    assert_diagnostic(payload, AccountParseReason.INVALID_BALANCE, Field.ASSET, rule)


def test_exact_identity_distinguishes_case_normalization_and_lookalikes(payload):
    assets = ("btc", "usdt", "SYN\u00e9", "SYNe\u0301", "\u0412TC", "\uff35SDT")
    payload["balances"].extend({"asset": a, "free": "1", "locked": "0"} for a in assets)
    snapshot = parse_account(payload)
    assert len(snapshot.balances) == 2 + len(assets)
    assert snapshot.balance("BTC") is snapshot.balances[0]
    assert snapshot.balance("USDT") is snapshot.balances[1]
    for expected, row in zip(assets, snapshot.balances[2:], strict=True):
        assert snapshot.balance(expected) is row
    payload["balances"] = payload["balances"][2:]
    lookalikes_only = parse_account(payload)
    assert lookalikes_only.balance("BTC") is None
    assert lookalikes_only.balance("USDT") is None


@pytest.mark.parametrize("asset", ["BTC", "SYN\u6d4b\u8bd5"])
def test_exact_duplicate_identifiers_still_fail(payload, asset):
    row = {"asset": asset, "free": "0", "locked": "0"}
    payload["balances"] = [row, row.copy()]
    assert_diagnostic(payload, AccountParseReason.INVALID_BALANCE, Field.ASSET, Rule.DUPLICATE_ASSET)


@pytest.mark.parametrize(("free", "rule"), [("bad", Rule.INVALID_DECIMAL_FORMAT), ("-1", Rule.NEGATIVE_SIGN)])
def test_unicode_asset_does_not_bypass_balance_validation(payload, free, rule):
    payload["balances"].append({"asset": "SYN\u6d4b\u8bd5", "free": free, "locked": "0"})
    assert_diagnostic(payload, AccountParseReason.INVALID_BALANCE, Field.FREE, rule)
