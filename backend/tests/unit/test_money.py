import importlib.util
import time
from decimal import Decimal
from pathlib import Path

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from qrza.core.money import (
    SUPPORTED_CURRENCIES,
    CurrencyMismatchError,
    Money,
    MoneyError,
    NegativeMoneyError,
    UnsupportedCurrencyError,
    scaled_integer,
)

MIGRATIONS = Path(__file__).resolve().parents[2] / "migrations" / "versions"


def test_parses_and_prints_amounts() -> None:
    money = Money.from_decimal(Decimal("33.34"), "PKR")
    assert money == Money(3334, "PKR")
    assert money.to_decimal() == Decimal("33.34")
    assert str(money.to_decimal()) == "33.34"
    assert str(Money(100, "USD")) == "USD 1.00"
    assert Money.from_decimal("1.10", "EUR") == Money(110, "EUR")
    assert Money.from_decimal(7, "JPY").to_decimal() == Decimal(7)
    assert Money.from_decimal("1500", "JPY") == Money(1500, "JPY")
    assert Money.from_decimal("0.5", "PKR") == Money(50, "PKR")


@pytest.mark.parametrize(
    "value", [Decimal("0.001"), "1.234", Decimal("1E-9"), Decimal("1.0000000000000000000000001")]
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
        Money.from_decimal(Decimal("-0.01"), "PKR")
    with pytest.raises(NegativeMoneyError):
        Money.from_decimal(-1, "PKR")
    with pytest.raises(NegativeMoneyError):
        Money(-1, "PKR")
    assert Money.from_decimal("9999999999999999.99", "PKR").minor_units == 10**18 - 1
    with pytest.raises(MoneyError, match="too large"):
        Money.from_decimal(Decimal("10000000000000000"), "PKR")
    with pytest.raises(MoneyError, match="too large"):
        Money.from_decimal(10**5000, "PKR")
    with pytest.raises(MoneyError, match="too large"):
        Money.from_decimal(Decimal("1E+999999999"), "PKR")
    with pytest.raises(MoneyError, match="too large"):
        Money(10**18, "PKR")


def test_refuses_unsupported_currencies() -> None:
    with pytest.raises(UnsupportedCurrencyError, match="unsupported"):
        Money(1, "XYZ")
    with pytest.raises(UnsupportedCurrencyError):
        Money.from_decimal("1.000", "KWD")
    with pytest.raises(UnsupportedCurrencyError):
        Money(1, "pkr")


def test_addition_stays_in_one_currency() -> None:
    assert Money(150, "PKR") + Money(50, "PKR") == Money(200, "PKR")
    with pytest.raises(CurrencyMismatchError):
        Money(150, "PKR") + Money(1, "USD")


@pytest.mark.parametrize(
    ("value", "currency"),
    [
        (" 1.50 ", "PKR"),
        ("1.50\n", "PKR"),
        ("1_000.00", "PKR"),
        ("1,000.00", "PKR"),
        ("\uff11\uff12", "PKR"),  # full-width digits
        ("\u0661", "PKR"),  # Arabic-Indic digit one
        ("+1", "PKR"),
        ("-0", "PKR"),
        ("1.", "PKR"),
        (".5", "PKR"),
        ("", "PKR"),
        ("1e2", "PKR"),
        ("0E+999999999", "PKR"),
        ("0E-999999999", "PKR"),
        ("NaN", "PKR"),
        ("Infinity", "PKR"),
        ("10000000000000000", "PKR"),
        ("1" * 5000, "PKR"),
        ("1." + "0" * 5000, "PKR"),
        ("1.0", "JPY"),
    ],
)
def test_text_must_be_plain_ascii_digits(value: str, currency: str) -> None:
    started = time.perf_counter()
    with pytest.raises(MoneyError, match="digits with at most"):
        Money.from_decimal(value, currency)
    assert time.perf_counter() - started < 0.1


@pytest.mark.parametrize(
    "value",
    [
        Decimal("1E-999999"),
        Decimal("1E-99999999"),
        Decimal("1." + "0" * 5000),
        Decimal("0." + "0" * 5000 + "1"),
        Decimal("1" * 41),
    ],
)
def test_decimal_input_with_extreme_digits_or_exponent_fails_fast(value: Decimal) -> None:
    started = time.perf_counter()
    with pytest.raises(MoneyError):
        Money.from_decimal(value, "PKR")
    assert time.perf_counter() - started < 0.1


@pytest.mark.parametrize("value", [Decimal("0E+999999999"), Decimal("0E-999999999"), Decimal("-0")])
def test_zero_with_any_exponent_is_zero(value: Decimal) -> None:
    assert scaled_integer(value, 2) == 0
    assert Money.from_decimal(value, "PKR") == Money(0, "PKR")


def test_scaled_integer_is_exact() -> None:
    assert scaled_integer(Decimal("12.3400"), 2) == 1234
    assert scaled_integer(Decimal("-1.5"), 1) == -15
    assert scaled_integer(Decimal("3E+2"), 0) == 300
    assert scaled_integer(Decimal("1." + "0" * 38 + "1"), 2) is None
    assert scaled_integer(Decimal("1E+40"), 0) == 10**40
    with pytest.raises(MoneyError):
        scaled_integer(Decimal("NaN"), 2)


@pytest.mark.parametrize(
    "value",
    [
        Decimal("1E+41"),
        Decimal("1E-43"),
        Decimal("1E+999999999"),
        Decimal("1E-999999999"),
        Decimal("1" * 41),
        Decimal("1." + "0" * 5000),
    ],
)
def test_scaled_integer_refuses_extreme_values_before_any_arithmetic(value: Decimal) -> None:
    started = time.perf_counter()
    with pytest.raises(MoneyError):
        scaled_integer(value, 2)
    assert time.perf_counter() - started < 0.1


def test_migration_0007_lists_exactly_the_supported_currencies() -> None:
    path = MIGRATIONS / "20261218_0007_supported_currencies.py"
    spec = importlib.util.spec_from_file_location("migration_0007", path)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    assert module.SUPPORTED_CURRENCIES == SUPPORTED_CURRENCIES


@settings(max_examples=200)
@given(st.integers(min_value=0, max_value=10**18 - 1))
def test_decimal_round_trip(units: int) -> None:
    money = Money(units, "PKR")
    assert Money.from_decimal(money.to_decimal(), "PKR") == money
    assert money.to_decimal().as_tuple().exponent == -2
