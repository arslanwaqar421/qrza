"""Money as whole minor units of one currency.

Amounts are never negative: a ledger stores what was paid, shared or owed, and
direction lives in the debtor/creditor roles, not in a sign. Code that needs a
signed balance (a person's net) works in plain ``int`` minor units instead.

Only currencies with at most two decimals are accepted, because the database
keeps every amount as ``numeric(18, 2)``. Floats are refused everywhere.
"""

from collections.abc import Iterable
from dataclasses import dataclass
from decimal import Decimal

# ISO 4217 minor-unit exponents. Three-decimal currencies are listed so that they
# are refused with a clear reason rather than as unknown codes.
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
    "BHD": 3,
    "KWD": 3,
    "OMR": 3,
}
DB_SCALE = 2
# numeric(18, 2) holds values below 10**16 in major units.
_DB_MAX_MAJOR = 10**16


class MoneyError(ValueError):
    """An amount or currency the ledger cannot hold."""


class UnsupportedCurrencyError(MoneyError):
    pass


class CurrencyMismatchError(MoneyError):
    pass


class NegativeMoneyError(MoneyError):
    pass


def currency_exponent(currency: str) -> int:
    """Decimal places of ``currency``; raises if the ledger cannot store it."""
    exponent = _EXPONENTS.get(currency)
    if exponent is None:
        raise UnsupportedCurrencyError(f"unsupported currency {currency!r}")
    if exponent > DB_SCALE:
        raise UnsupportedCurrencyError(
            f"{currency} uses {exponent} decimals; the ledger stores at most {DB_SCALE}"
        )
    return exponent


def scaled_integer(value: Decimal, places: int) -> int | None:
    """``value * 10**places`` as an exact int, or None if that is not a whole number.

    Pure integer arithmetic on the decimal's digits, so nothing is rounded by the
    decimal context however many digits ``value`` has. ``value`` must be finite.
    """
    _, digits, exponent = value.as_tuple()
    if not isinstance(exponent, int):
        raise MoneyError("a value must be finite")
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
    def zero(cls, currency: str) -> "Money":
        return cls(0, currency)

    @classmethod
    def from_decimal(cls, value: Decimal | int | str, currency: str) -> "Money":
        """Parse an exact decimal; refuses floats and digits beyond the currency's."""
        if isinstance(value, float | bool):
            raise TypeError("money is never built from a float or bool")
        exponent = currency_exponent(currency)
        try:
            amount = Decimal(value)
        except ArithmeticError as exc:
            raise MoneyError("not a decimal amount") from exc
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

    def __sub__(self, other: "Money") -> "Money":
        self._same(other)
        return Money(self.minor_units - other.minor_units, self.currency)

    def __lt__(self, other: "Money") -> bool:
        self._same(other)
        return self.minor_units < other.minor_units

    def __le__(self, other: "Money") -> bool:
        self._same(other)
        return self.minor_units <= other.minor_units

    def __gt__(self, other: "Money") -> bool:
        self._same(other)
        return self.minor_units > other.minor_units

    def __ge__(self, other: "Money") -> bool:
        self._same(other)
        return self.minor_units >= other.minor_units

    def __str__(self) -> str:
        return f"{self.currency} {self.to_decimal()}"


def total(amounts: Iterable[Money], currency: str) -> Money:
    """Sum of ``amounts``, all in ``currency`` (zero when empty)."""
    result = Money.zero(currency)
    for amount in amounts:
        result += amount
    return result
