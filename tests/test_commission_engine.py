import builtins
import io
import os
import runpy
import socket
from dataclasses import replace
from decimal import Decimal, Inexact, ROUND_UP, localcontext
from pathlib import Path

import pytest

from trading_bot.market import commission_engine
from trading_bot.market.commission_engine import (
    CommissionCalculationError,
    CommissionReason as Reason,
    DiscountAssumptions,
    DiscountStatus,
    ExecutedTrade,
    FillCommission,
    LiquidityRole as Role,
    TradeSide as Side,
    ValuationStatus,
    account_fill_commission,
    estimate_commission,
)
from trading_bot.providers import binance_commission
from trading_bot.providers.binance_commission import CommissionProvenance as Source, parse_commission_schedule

D = Decimal


@pytest.fixture(autouse=True)
def offline_only(monkeypatch):
    def forbidden(*args, **kwargs):
        pytest.fail("unexpected network or credential access")

    for name in ("socket", "getaddrinfo", "create_connection"):
        monkeypatch.setattr(socket, name, forbidden)
    original_getitem = type(os.environ).__getitem__

    def guarded_env(env, key):
        if key.startswith(("BINANCE_", "TELEGRAM_")):
            forbidden()
        return original_getitem(env, key)

    monkeypatch.setattr(type(os.environ), "__getitem__", guarded_env)
    for module in (io, builtins):
        original_open = module.open

        def guarded_open(path, *args, _open=original_open, **kwargs):
            if isinstance(path, (str, os.PathLike)) and Path(path).name.lower().startswith(".env"):
                forbidden()
            return _open(path, *args, **kwargs)

        monkeypatch.setattr(module, "open", guarded_open)


@pytest.fixture
def schedule():
    # Fictional worked-example rates from Binance's Spot Commission FAQ.
    def group(maker, taker, buyer, seller):
        return dict(maker=maker, taker=taker, buyer=buyer, seller=seller)

    return parse_commission_schedule({
        "symbol": "BTCUSDT",
        "standardCommission": group("0.00000010", "0.00000020", "0.00000030", "0.00000040"),
        "specialCommission": group("0.01000000", "0.02000000", "0.03000000", "0.04000000"),
        "taxCommission": group("0.00000112", "0.00000114", "0.00000118", "0.00000116"),
        "discount": {
            "enabledForAccount": True, "enabledForSymbol": True, "discountAsset": "BNB", "discount": "0.25000000",
        },
    }, expected_symbol="BTCUSDT", provenance=Source.DOCUMENTED)


def trade(side):
    return ExecutedTrade("BTCUSDT", "BTC", "USDT", side, D("2.000"), D("100.00"))


@pytest.mark.parametrize(("side", "role", "asset", "standard", "special", "tax"), [
    (Side.BUY, Role.MAKER, "BTC", "0.00000080", "0.080", "0.00000460"),
    (Side.BUY, Role.TAKER, "BTC", "0.00000100", "0.100", "0.00000464"),
    (Side.SELL, Role.MAKER, "USDT", "0.00005000", "5", "0.000228"),
    (Side.SELL, Role.TAKER, "USDT", "0.00006000", "6", "0.000230"),
])
def test_received_asset_and_each_rate_combination(schedule, side, role, asset, standard, special, tax):
    result = estimate_commission(trade(side), role, schedule)
    fees = result.undiscounted
    assert fees.asset == asset
    assert (fees.standard, fees.special, fees.tax) == (D(standard), D(special), D(tax))
    assert result.provenance is Source.DOCUMENTED
    assert result.reason is Reason.COMMISSION_UNVERIFIED and not result.execution_ready
    assert result.discount_status is DiscountStatus.UNRESOLVED
    assert result.discount_reason is Reason.DISCOUNT_CONDITIONS_UNRESOLVED


def test_binance_fictional_sell_example(schedule):
    executed = replace(trade(Side.SELL), base_quantity=D("0.49975"), quote_quantity=D("17491.25000000"))
    result = estimate_commission(executed, Role.TAKER, schedule, discount=DiscountAssumptions(
        "BNB", available_balance=D("5"), received_per_discount_asset=D("260"),
    ))
    assert result.undiscounted.standard == D("0.01049475")
    # The FAQ displays tax rounded and has a typo in the intermediate special rate.
    assert result.undiscounted.tax == D("0.040229875")
    assert result.undiscounted.special == D("1049.47500000")
    assert result.discounted.asset == "BNB"
    assert result.discounted.standard.quantize(D("0.000000001")) == D("0.000010091")
    assert result.discounted.tax.quantize(D("0.00000001")) == D("0.00015473")
    assert result.discounted.special.quantize(D("0.000000001")) == D("4.036442308")
    assert result.discounted.total.quantize(D("0.000000001")) == D("4.036607129")


def test_discount_only_standard_and_balance_check(schedule):
    executed = trade(Side.SELL)
    assumptions = DiscountAssumptions("BNB", D("1"), D("10"))
    result = estimate_commission(executed, Role.TAKER, schedule, discount=assumptions)
    fees = result.discounted
    assert result.discount_status is DiscountStatus.CONDITIONAL_ESTIMATE
    assert result.discount_assumptions == assumptions
    assert fees.standard == D("0.0000015")
    assert fees.special == D("0.6")
    assert fees.tax == D("0.000023")
    assert fees.total == D("0.6000245")
    assert result.discounted_valuation.usdt_equivalent == D("6.000245")
    insufficient = estimate_commission(executed, Role.TAKER, schedule, discount=replace(
        assumptions, available_balance=D("0.6000244999999999999999999999999999999999999999999999"),
    ))
    assert insufficient.discount_status is DiscountStatus.INSUFFICIENT_BALANCE
    assert insufficient.discounted is None and insufficient.undiscounted == result.undiscounted
    exact_balance = estimate_commission(executed, Role.TAKER, schedule, discount=replace(
        assumptions, available_balance=D("0.6000245"),
    ))
    assert exact_balance.discount_status is DiscountStatus.CONDITIONAL_ESTIMATE


@pytest.mark.parametrize("flag", ["enabled_for_account", "enabled_for_symbol"])
def test_either_flag_disables_discount(schedule, flag):
    schedule = replace(schedule, discount=replace(schedule.discount, **{flag: False}))
    result = estimate_commission(trade(Side.BUY), Role.MAKER, schedule)
    assert result.discount_status is DiscountStatus.NOT_ELIGIBLE
    assert result.discounted is None and result.undiscounted is not None


@pytest.mark.parametrize("assumptions", [
    DiscountAssumptions("BNB", None, D("10")),
    DiscountAssumptions("BNB", D("10"), None),
])
def test_missing_discount_inputs_preserve_undiscounted_estimate(schedule, assumptions):
    result = estimate_commission(trade(Side.BUY), Role.MAKER, schedule, discount=assumptions)
    assert result.discount_status is DiscountStatus.UNRESOLVED
    assert result.discounted is None and result.undiscounted.total > 0


def test_decimal_context_independence(schedule):
    executed = replace(trade(Side.BUY), base_quantity=D("2.1234567890123456789012345678901234567"))
    assumptions = DiscountAssumptions("BNB", D("123"), D("3"))
    expected = estimate_commission(executed, Role.TAKER, schedule, discount=assumptions)
    with localcontext() as context:
        context.prec = 3
        context.rounding = ROUND_UP
        context.traps[Inexact] = True
        result = estimate_commission(executed, Role.TAKER, schedule, discount=assumptions)
        assert result == expected
        assert result.undiscounted.total == D("0.106178827598762298759876229875987622983147894")


def test_explicit_zero_vs_missing_schedule(schedule):
    missing = estimate_commission(trade(Side.BUY), Role.MAKER, None)
    assert missing.reason is Reason.COMMISSION_UNVERIFIED and missing.undiscounted is None
    zero_group = type(schedule.standard)(D(0), D(0), D(0), D(0))
    zero_schedule = replace(
        schedule, standard=zero_group, special=zero_group, tax=zero_group, provenance=Source.SYNTHETIC,
    )
    zero = estimate_commission(trade(Side.BUY), Role.MAKER, zero_schedule)
    assert zero.undiscounted.total == D(0) and zero.provenance is Source.SYNTHETIC
    assert not zero.execution_ready


@pytest.mark.parametrize(("side", "asset", "net_base", "net_quote", "valuation"), [
    (Side.BUY, "BTC", "1.99", "100", "0.5"),
    (Side.BUY, "USDT", "2", "100.01", "0.01"),
    (Side.SELL, "BTC", "2.01", "100", "0.5"),
    (Side.SELL, "USDT", "2", "99.99", "0.01"),
])
def test_reported_fee_applies_once_to_correct_leg(side, asset, net_base, net_quote, valuation):
    fill = FillCommission(trade(side), D("0.01"), asset, Source.SYNTHETIC)
    result = account_fill_commission(fill)
    assert result.reported is fill
    assert (result.gross_base, result.gross_quote) == (D("2"), D("100"))
    assert (result.net_base, result.net_quote) == (D(net_base), D(net_quote))
    assert result.valuation.usdt_equivalent == D(valuation)


def test_third_asset_is_preserved_and_valued_only_with_explicit_rate():
    fill = FillCommission(trade(Side.BUY), D("0.00123"), "BNB", Source.SYNTHETIC)
    unresolved = account_fill_commission(fill)
    assert unresolved.valuation.status is ValuationStatus.UNRESOLVED
    assert unresolved.valuation.reason is Reason.FEE_VALUATION_UNRESOLVED
    assert unresolved.valuation.usdt_equivalent is None
    valued = account_fill_commission(fill, usdt_per_fee_asset=D("260"))
    assert valued.valuation.status is ValuationStatus.AVAILABLE
    assert valued.valuation.usdt_equivalent == D("0.31980")
    assert valued.reported is fill and valued.reported.amount == D("0.00123")
    assert valued.reason is Reason.COMMISSION_UNVERIFIED
    assert (valued.net_base, valued.net_quote) == (D("2"), D("100"))
    assert not hasattr(valued, "net_profit")


@pytest.mark.parametrize("number", [0.1, D("NaN"), D("Infinity"), D("-1"), D("0")])
def test_invalid_executed_quantity(number):
    with pytest.raises(CommissionCalculationError) as error:
        replace(trade(Side.BUY), base_quantity=number)
    assert error.value.reason is Reason.INVALID_EXECUTED_QUANTITY


def test_bad_side_role_symbol_and_discount_asset(schedule):
    executed = trade(Side.BUY)
    for action, reason in (
        (lambda: replace(executed, side="BUY"), Reason.INVALID_TRADE_SIDE),
        (lambda: estimate_commission(executed, "MAKER", schedule), Reason.INVALID_LIQUIDITY_ROLE),
        (lambda: estimate_commission(executed, Role.MAKER, {"maker": D("0.001")}), Reason.INVALID_COMMISSION_SCHEMA),
        (lambda: estimate_commission(executed, Role.MAKER, replace(schedule, symbol="ETHUSDT")), Reason.SYMBOL_MISMATCH),
        (lambda: estimate_commission(executed, Role.MAKER, schedule, discount=DiscountAssumptions("XYZ")),
         Reason.FEE_ASSET_MISMATCH),
    ):
        with pytest.raises(CommissionCalculationError) as error:
            action()
        assert error.value.reason is reason


def test_invalid_actual_fee_amount_and_valuation():
    executed = trade(Side.SELL)
    with pytest.raises(CommissionCalculationError) as error:
        account_fill_commission(FillCommission(executed, D("100.01"), "USDT", Source.SYNTHETIC))
    assert error.value.reason is Reason.INVALID_FEE_AMOUNT
    with pytest.raises(CommissionCalculationError) as error:
        account_fill_commission(FillCommission(executed, D("1"), "BNB", Source.SYNTHETIC), usdt_per_fee_asset=2.0)
    assert error.value.reason is Reason.INVALID_VALUATION_RATE


def test_modules_import_offline():
    runpy.run_path(binance_commission.__file__, run_name="trading_bot.providers.commission_probe")
    runpy.run_path(commission_engine.__file__, run_name="trading_bot.market.commission_probe")
