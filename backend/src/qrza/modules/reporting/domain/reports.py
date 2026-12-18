"""The report period and what each report holds.

Amounts are signed whole minor units of the workspace currency (a net can be
negative); the API writes them as decimal text.
"""

import uuid
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal

from qrza.core.money import MoneyError, currency_exponent, scaled_integer
from qrza.modules.reporting.domain.errors import InvalidPeriodError

# At most a leap year, so a report spans at most 13 calendar months.
MAX_DAYS = 366


@dataclass(frozen=True, slots=True)
class Period:
    """Expense dates from ``start`` to ``end``, both included."""

    start: date
    end: date


def report_period(date_from: date | None, date_to: date | None, today: date) -> Period:
    """The period asked for; by default the last 366 days up to ``today``."""
    end = date_to or today
    start = date_from or end - timedelta(days=MAX_DAYS - 1)
    if end < start:
        raise InvalidPeriodError("'to' must not be before 'from'.")
    if (end - start).days >= MAX_DAYS:
        raise InvalidPeriodError(f"A report covers at most {MAX_DAYS} days.")
    return Period(start, end)


def to_units(value: Decimal, currency: str) -> int:
    """A stored amount (or a sum of them) as signed minor units, exactly."""
    units = scaled_integer(value, currency_exponent(currency))
    if units is None:  # sums of numeric(18, 2) in a supported currency are whole
        raise MoneyError("a stored amount has more decimals than its currency")
    return units


@dataclass(frozen=True, slots=True)
class Category:
    id: uuid.UUID
    name: str | None


@dataclass(frozen=True, slots=True)
class Person:
    id: uuid.UUID
    display_name: str | None


@dataclass(frozen=True, slots=True)
class PaidShare:
    """What someone paid towards expenses and their share of them."""

    paid: int
    share: int

    @property
    def net(self) -> int:
        return self.paid - self.share


@dataclass(frozen=True, slots=True)
class Spent:
    """How many expenses and how much they came to."""

    expenses: int
    amount: int


@dataclass(frozen=True, slots=True)
class Breakdown[T]:
    """A total, by month (``YYYY-MM``) and by category, months in order."""

    total: T
    by_month: list[tuple[str, T]]
    by_category: list[tuple[Category, T]]


@dataclass(frozen=True, slots=True)
class PersonalReport:
    period: Period
    currency: str
    spending: Breakdown[PaidShare]
    settled_paid: int  # completed payments the caller made in the period
    settled_received: int  # and received
    owed_to_me: int  # open now, netted per person as balances/me does
    i_owe: int


@dataclass(frozen=True, slots=True)
class GroupReport:
    period: Period
    currency: str
    group_id: uuid.UUID
    spending: Breakdown[Spent]
    people: list[tuple[Person, PaidShare]]


@dataclass(frozen=True, slots=True)
class WorkspaceReport:
    period: Period
    currency: str
    spending: Breakdown[Spent]
    open_balances: int  # outstanding on open debts of the groups in the report
