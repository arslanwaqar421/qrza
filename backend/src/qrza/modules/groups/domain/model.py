"""Groups, participants, balances and categories as the API sees them."""

import uuid
from dataclasses import dataclass
from datetime import datetime

# Workspace roles that may create groups and categories (never a viewer).
CONTRIBUTOR_ROLES = ("owner", "admin", "member")
OVERSIGHT_ROLES = ("owner", "admin")

PAGE_MAX = 200


@dataclass(frozen=True, slots=True)
class Page:
    limit: int
    offset: int = 0


@dataclass(frozen=True, slots=True)
class Group:
    """A group and whether the caller manages it."""

    id: uuid.UUID
    name: str
    description: str | None
    status: str
    created_by: uuid.UUID
    archived_at: datetime | None
    version: int
    created_at: datetime
    updated_at: datetime
    is_manager: bool

    @property
    def archived(self) -> bool:
        return self.status != "active"


@dataclass(frozen=True, slots=True)
class NewGroup:
    name: str
    description: str | None


@dataclass(frozen=True, slots=True)
class GroupChanges:
    """Fields to change; None leaves a field as it is (description_given clears it)."""

    name: str | None = None
    description: str | None = None
    description_given: bool = False

    def columns(self) -> dict[str, str | None]:
        changes: dict[str, str | None] = {}
        if self.name is not None:
            changes["name"] = self.name
        if self.description_given:
            changes["description"] = self.description
        return changes


@dataclass(frozen=True, slots=True)
class Participant:
    """An active participant. ``role`` is derived, never stored: 'manager' for the
    creator and the workspace Owner/Admins, else their workspace role
    ('member' or 'viewer'), or 'external'."""

    user_id: uuid.UUID
    display_name: str
    role: str
    status: str
    joined_at: datetime


@dataclass(frozen=True, slots=True)
class ParticipantBalance:
    """One person's net in a group, in minor units: positive when they are owed."""

    user_id: uuid.UUID
    display_name: str | None
    currency: str
    net: int


@dataclass(frozen=True, slots=True)
class Category:
    id: uuid.UUID
    name: str
    icon: str
    color: str
    system: bool


@dataclass(frozen=True, slots=True)
class NewCategory:
    name: str
    icon: str
    color: str
