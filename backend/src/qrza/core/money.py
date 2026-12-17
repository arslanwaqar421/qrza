"""Money as whole minor units of one currency.

Amounts are never negative: a ledger stores what was paid, shared or owed, and
direction lives in the debtor/creditor roles, not in a sign. Code that needs a
signed balance (a person's net) works in plain ``int`` minor units instead.

Only currencies with at most two decimals are supported, because the database
keeps every amount as ``numeric(18, 2)``. Floats are refused everywhere.
"""

import re
from dataclasses import dataclass
from decimal import Decimal

# ISO 4217 minor-unit exponents of the supported currencies. Migration 0007
# limits workspaces.base_currency to exactly these codes (a literal copy there).
_EXPONENTS: dict[str, int] = {
    "PKR": 2,
    "USD": 2,
    "EUR": 2,
    "GBP": 2,
    "AED": 2,
    "SAR": 2,
    "QAR": 2,
    "CAD": 2,
    "AUD": 2,
    "INR": 2,
    "JPY": 0,
}
SUPPORTED_CURRENCIES: tuple[str, ...] = tuple(_EXPONENTS)

# numeric(18, 2) holds values below 10**16 in major units.
_DB_MAX_MAJOR = 10**16
# Amount text: up to 16 whole digits (below 10**16) and up to 2 decimals.
_AMOUNT_TEXT = re.compile(r"[0-9]{1,16}(?:\.([0-9]{1,2}))?")

# Most people (payers and sharers together) on one expense. Bounds the work of
# splitting and allocating, and fits expense_splits.position (smallint).
MAX_EXPENSE_PEOPLE = 100

# scaled_integer refuses values with more digits than this, or an exponent this
# far outside the target scale, before doing any arithmetic.
_MAX_DIGITS = 40


class MoneyError(ValueError):
    """An amount or currency the ledger cannot hold."""


class UnsupportedCurrencyError(MoneyError):
    pass


class CurrencyMismatchError(MoneyError):
    pass


class NegativeMoneyError(MoneyError):
    pass


def currency_exponent(currency: str) -> int:
    """Decimal places of ``currency``; raises if the ledger does not support it."""
    exponent = _EXPONENTS.get(currency)
    if exponent is None:
        raise UnsupportedCurrencyError(f"unsupported currency {currency!r}")
    return exponent


def scaled_integer(value: Decimal, places: int) -> int | None:
    """``value * 10**places`` as an exact int, or None if that is not a whole number.

    Pure integer arithmetic on the decimal's digits, so nothing is rounded by the
    decimal context. ``value`` must be finite and have at most 40 digits and an
    exponent within 40 of the target scale, or MoneyError is raised before any
    arithmetic (so a crafted exponent cannot make it build a huge power of ten).
    """
    _, digits, exponent = value.as_tuple()
    if not isinstance(exponent, int):
        raise MoneyError("a value must be finite")
    if len(digits) > _MAX_DIGITS:
        raise MoneyError("a value has too many digits")
    if not any(digits):
        return 0
    if not -(places + _MAX_DIGITS) <= exponent <= _MAX_DIGITS:
        raise MoneyError("a value is out of range")
    magnitude = int("".join(map(str, digits)))
    shift = exponent + places
    scale: int = 10 ** abs(shift)
    if shift >= 0:
        result = magnitude * scale
    else:
        result, rest = divmod(magnitude, scale)
        if rest:
            return None
    return -result if value.is_signed() else result


@dataclass(frozen=True, slots=True)
class Money:
    """A non-negative amount: ``minor_units`` of ``currency`` (paisa for PKR)."""

    minor_units: int
    currency: str

    def __post_init__(self) -> None:
        if type(self.minor_units) is not int:
            raise TypeError("minor_units must be an int")
        exponent = currency_exponent(self.currency)
        if self.minor_units < 0:
            raise NegativeMoneyError("an amount cannot be negative")
        if self.minor_units >= _DB_MAX_MAJOR * 10**exponent:
            raise MoneyError("the amount is too large to store")

    @classmethod
    def from_decimal(cls, value: Decimal | int | str, currency: str) -> "Money":
        """Parse an exact amount; refuses floats and digits beyond the currency's.

        Text must be plain ASCII digits with an optional ``.`` and at most the
        currency's decimal places, e.g. ``"1500.50"``: no sign, spaces,
        underscores, exponent or non-ASCII digits.
        """
        if isinstance(value, float | bool) or not isinstance(value, Decimal | int | str):
            raise TypeError("money is built only from a Decimal, an int or text")
        exponent = currency_exponent(currency)
        if isinstance(value, str):
            match = _AMOUNT_TEXT.fullmatch(value)
            if match is None or len(match.group(1) or "") > exponent:
                raise MoneyError(
                    f"{currency} amounts are written as digits with at most "
                    f"{exponent} decimal places"
                )
        amount = Decimal(value)
        if not amount.is_finite():
            raise MoneyError("an amount must be finite")
        if amount < 0:
            raise NegativeMoneyError("an amount cannot be negative")
        if amount >= _DB_MAX_MAJOR:
            raise MoneyError("the amount is too large to store")
        units = scaled_integer(amount, exponent)
        if units is None:
            raise MoneyError(f"{currency} amounts have at most {exponent} decimal places")
        return cls(units, currency)

    @property
    def exponent(self) -> int:
        return currency_exponent(self.currency)

    def to_decimal(self) -> Decimal:
        """The amount with exactly the currency's decimal places, e.g. ``Decimal('33.34')``."""
        return Decimal(self.minor_units).scaleb(-self.exponent)

    def is_zero(self) -> bool:
        return self.minor_units == 0

    def _same(self, other: "Money") -> None:
        if self.currency != other.currency:
            raise CurrencyMismatchError(f"cannot combine {self.currency} with {other.currency}")

    def __add__(self, other: "Money") -> "Money":
        self._same(other)
        return Money(self.minor_units + other.minor_units, self.currency)

    def __str__(self) -> str:
        return f"{self.currency} {self.to_decimal()}"
