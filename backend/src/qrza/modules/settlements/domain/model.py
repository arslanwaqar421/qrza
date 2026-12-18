"""Settlements as the API shows them."""

import uuid
from dataclasses import dataclass
from datetime import datetime

from qrza.core.money import Money

METHODS = ("bank_transfer", "jazzcash", "easypaisa", "sadapay", "nayapay", "cash", "other")
NOTE_MAX = 500


@dataclass(frozen=True, slots=True)
class Person:
    id: uuid.UUID
    display_name: str | None


@dataclass(frozen=True, slots=True)
class StatusChange:
    from_status: str | None
    to_status: str
    actor_id: uuid.UUID
    note: str | None
    created_at: datetime


@dataclass(frozen=True, slots=True)
class Settlement:
    id: uuid.UUID
    group_id: uuid.UUID
    debt_id: uuid.UUID
    expense_id: uuid.UUID
    payer: Person
    recipient: Person
    recorded_by: uuid.UUID
    amount: Money
    method: str
    note: str | None
    status: str
    policy_applied: str
    created_at: datetime
    completed_at: datetime | None
    responded_at: datetime | None
    response_note: str | None


@dataclass(frozen=True, slots=True)
class SettlementFilter:
    """Filters of a settlement list; None means not filtered."""

    role: str | None = None  # "payer" or "recipient": the caller's side
    status: str | None = None
    group_id: uuid.UUID | None = None
    debt_id: uuid.UUID | None = None
