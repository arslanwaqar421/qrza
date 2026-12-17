from decimal import Decimal

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from qrza.core.money import (
    CurrencyMismatchError,
    Money,
    MoneyError,
    NegativeMoneyError,
    UnsupportedCurrencyError,
    scaled_integer,
    total,
)


def test_parses_and_prints_two_decimal_amounts() -> None:
    money = Money.from_decimal(Decimal("33.34"), "PKR")
    assert money == Money(3334, "PKR")
    assert money.to_decimal() == Decimal("33.34")
    assert str(money.to_decimal()) == "33.34"
    assert str(Money(100, "USD")) == "USD 1.00"
    assert Money.from_decimal("1.10", "EUR") == Money(110, "EUR")
    assert Money.from_decimal(7, "JPY").to_decimal() == Decimal(7)


@pytest.mark.parametrize(
    "value", [Decimal("0.001"), "1.234", Decimal("1E-9"), "1.00000000000000000000000000000001"]
)
def test_refuses_more_decimals_than_the_currency(value: Decimal | str) -> None:
    with pytest.raises(MoneyError, match="decimal places"):
        Money.from_decimal(value, "PKR")


def test_refuses_floats_and_bools() -> None:
    with pytest.raises(TypeError):
        Money.from_decimal(1.5, "PKR")  # type: ignore[arg-type]
    with pytest.raises(TypeError):
        Money.from_decimal(True, "PKR")
    with pytest.raises(TypeError):
        Money(1.0, "PKR")  # type: ignore[arg-type]


@pytest.mark.parametrize("value", ["NaN", "Infinity", "abc"])
def test_refuses_non_numbers(value: str) -> None:
    with pytest.raises(MoneyError):
        Money.from_decimal(value, "PKR")


def test_refuses_negative_and_oversized_amounts() -> None:
    with pytest.raises(NegativeMoneyError):
        Money.from_decimal("-0.01", "PKR")
    with pytest.raises(NegativeMoneyError):
        Money(-1, "PKR")
    with pytest.raises(NegativeMoneyError):
        Money(1, "PKR") - Money(2, "PKR")
    assert Money.from_decimal("9999999999999999.99", "PKR").minor_units == 10**18 - 1
    with pytest.raises(MoneyError, match="too large"):
        Money.from_decimal("10000000000000000", "PKR")
    with pytest.raises(MoneyError, match="too large"):
        Money(10**18, "PKR")


def test_refuses_unknown_and_three_decimal_currencies() -> None:
    with pytest.raises(UnsupportedCurrencyError, match="unsupported"):
        Money(1, "XYZ")
    with pytest.raises(UnsupportedCurrencyError, match="at most 2"):
        Money.from_decimal("1.000", "KWD")
    with pytest.raises(UnsupportedCurrencyError):
        Money(1, "pkr")


def test_arithmetic_and_comparison_stay_in_one_currency() -> None:
    a, b = Money(150, "PKR"), Money(50, "PKR")
    assert a + b == Money(200, "PKR")
    assert a - b == Money(100, "PKR")
    assert b < a <= Money(150, "PKR")
    assert a > b >= Money(50, "PKR")
    assert total([a, b, b], "PKR") == Money(250, "PKR")
    assert total([], "USD") == Money.zero("USD")
    assert Money.zero("PKR").is_zero()
    other = Money(1, "USD")
    for op in (
        lambda: a + other,
        lambda: a - other,
        lambda: a < other,
        lambda: a <= other,
        lambda: a > other,
        lambda: a >= other,
    ):
        with pytest.raises(CurrencyMismatchError):
            op()


def test_scaled_integer_is_exact() -> None:
    assert scaled_integer(Decimal("12.3400"), 2) == 1234
    assert scaled_integer(Decimal("-1.5"), 1) == -15
    assert scaled_integer(Decimal("3E+2"), 0) == 300
    assert scaled_integer(Decimal("1." + "0" * 40 + "1"), 2) is None
    with pytest.raises(MoneyError):
        scaled_integer(Decimal("NaN"), 2)


@settings(max_examples=200)
@given(st.integers(min_value=0, max_value=10**18 - 1))
def test_decimal_round_trip(units: int) -> None:
    money = Money(units, "PKR")
    assert Money.from_decimal(money.to_decimal(), "PKR") == money
    assert money.to_decimal().as_tuple().exponent == -2
