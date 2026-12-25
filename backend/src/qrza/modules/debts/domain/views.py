"""Debts and balances as the API shows them."""

import uuid
from dataclasses import dataclass
from datetime import datetime

from qrza.core.money import Money


@dataclass(frozen=True, slots=True)
class Person:
    id: uuid.UUID
    display_name: str | None
    avatar_id: uuid.UUID | None = None


@dataclass(frozen=True, slots=True)
class DebtView:
    id: uuid.UUID
    group_id: uuid.UUID
    expense_id: uuid.UUID
    expense_title: str | None
    debtor: Person
    creditor: Person
    original: Money
    current: Money
    outstanding: Money
    status: str
    created_at: datetime
    settled_at: datetime | None


@dataclass(frozen=True, slots=True)
class LedgerEntry:
    entry_type: str
    amount: int  # signed minor units: positive adds to the debt, negative pays it down
    outstanding_after: Money
    settlement_id: uuid.UUID | None
    actor_id: uuid.UUID
    created_at: datetime


@dataclass(frozen=True, slots=True)
class SettlementLine:
    id: uuid.UUID
    amount: Money
    method: str
    status: str
    created_at: datetime


@dataclass(frozen=True, slots=True)
class DebtDetail:
    debt: DebtView
    entries: list[LedgerEntry]
    settlements: list[SettlementLine]


@dataclass(frozen=True, slots=True)
class PersonNet:
    person: Person
    net: int  # signed minor units: positive when they owe the caller


@dataclass(frozen=True, slots=True)
class MyBalances:
    currency: str
    owed_to_me: Money
    i_owe: Money
    people: list[PersonNet]


@dataclass(frozen=True, slots=True)
class DebtFilter:
    """Filters of the caller's debt list; None means not filtered."""

    role: str | None = None  # "debtor" or "creditor": the caller's side
    status: str | None = None  # None leaves out superseded debts
    group_id: uuid.UUID | None = None
    counterparty_id: uuid.UUID | None = None
