"""Expenses as the API reads them: the current revision, its people and debts.

Amounts are ``Money`` (never negative). A person's net on an expense is what
they paid minus their share, a signed ``int`` of minor units.
"""

import uuid
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal

from qrza.core.money import Money
from qrza.modules.attachments.public import Attachment


@dataclass(frozen=True, slots=True)
class Person:
    """A user id and the name the caller may see (None when it is hidden)."""

    id: uuid.UUID
    display_name: str | None


@dataclass(frozen=True, slots=True)
class Payer:
    user_id: uuid.UUID
    amount: Money


@dataclass(frozen=True, slots=True)
class SplitLine:
    user_id: uuid.UUID
    share: Money
    exact: Money | None
    percent: Decimal | None
    shares: Decimal | None


@dataclass(frozen=True, slots=True)
class DebtLine:
    id: uuid.UUID
    debtor_id: uuid.UUID
    creditor_id: uuid.UUID
    original: Money
    outstanding: Money
    status: str


@dataclass(frozen=True, slots=True)
class ExpenseSummary:
    """One line of an expense list."""

    id: uuid.UUID
    group_id: uuid.UUID
    status: str
    title: str
    amount: Money
    category_id: uuid.UUID
    category_name: str | None
    expense_date: date
    split_method: str
    revision_no: int
    version: int
    created_by: Person
    paid_by: Person | None  # whoever paid most
    payer_count: int
    my_share: Money
    my_net: int
    created_at: datetime
    updated_at: datetime


@dataclass(frozen=True, slots=True)
class ExpenseDetail:
    summary: ExpenseSummary
    description: str | None
    payers: list[Payer]
    splits: list[SplitLine]
    debts: list[DebtLine]
    has_settlements: bool
    attachments: list[Attachment]


@dataclass(frozen=True, slots=True)
class RevisionView:
    revision_no: int
    kind: str
    title: str
    description: str | None
    amount: Money
    category_id: uuid.UUID
    expense_date: date
    split_method: str
    reason: str | None
    created_by: Person
    created_at: datetime
    payers: list[Payer]
    splits: list[SplitLine]


@dataclass(frozen=True, slots=True)
class ExpenseFilter:
    """Filters of an expense list; None means not filtered."""

    group_id: uuid.UUID | None = None
    category_id: uuid.UUID | None = None
    paid_by: uuid.UUID | None = None
    involving_me: bool = False
    date_from: date | None = None
    date_to: date | None = None
    status: str | None = None
    q: str | None = None  # any part of the title or description, in any case
