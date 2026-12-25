"""The home screen: one person's money and groups across every workspace."""

import uuid
from dataclasses import dataclass
from datetime import datetime

from qrza.modules.audit.public import AuditEvent


@dataclass(frozen=True, slots=True)
class CurrencyTotal:
    """Open now in one currency, netted per person inside each workspace."""

    currency: str
    owed_to_me: int
    i_owe: int

    @property
    def net(self) -> int:
        return self.owed_to_me - self.i_owe


@dataclass(frozen=True, slots=True)
class HomeGroup:
    workspace_id: uuid.UUID
    workspace_name: str
    workspace_status: str
    role: str  # in the workspace, or "external" for a guest
    shared_by: str | None  # guests only
    group_id: uuid.UUID
    group_name: str
    group_status: str
    image_id: uuid.UUID | None
    currency: str
    net: int  # the caller's own, positive when they are owed
    last_activity_at: datetime


@dataclass(frozen=True, slots=True)
class WaitingPayment:
    """A payment to the caller that waits for them to say it arrived."""

    settlement_id: uuid.UUID
    workspace_id: uuid.UUID
    group_id: uuid.UUID
    group_name: str
    payer_id: uuid.UUID
    payer_name: str | None
    payer_avatar_id: uuid.UUID | None
    amount: int
    currency: str
    created_at: datetime


@dataclass(frozen=True, slots=True)
class Home:
    totals: list[CurrencyTotal]
    waiting: list[WaitingPayment]
    groups: list[HomeGroup]


@dataclass(frozen=True, slots=True)
class PlacedEvent:
    """An event with the names of where it happened."""

    event: AuditEvent
    workspace_id: uuid.UUID
    group_name: str
