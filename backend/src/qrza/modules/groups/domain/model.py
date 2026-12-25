"""Groups, participants, balances and categories as the API sees them."""

import uuid
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal

# Workspace roles that may create groups and categories (never a viewer).
CONTRIBUTOR_ROLES = ("owner", "admin", "member")
OVERSIGHT_ROLES = ("owner", "admin")


@dataclass(frozen=True, slots=True)
class Page:
    limit: int
    #: Where the page starts: a cursor this list gave out, or None for the first.
    cursor: str | None = None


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
    image_id: uuid.UUID | None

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
    deactivated: bool = False
    avatar_id: uuid.UUID | None = None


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
    version: int
    status: str


@dataclass(frozen=True, slots=True)
class CategoryChanges:
    """What a category edit sets; ``None`` leaves a field as it is."""

    name: str | None
    icon: str | None
    color: str | None


@dataclass(frozen=True, slots=True)
class NewCategory:
    name: str
    icon: str
    color: str


# The role a scope carries for someone who takes part in a group of the
# workspace by invitation, without being a member of the workspace.
EXTERNAL_ROLE = "external"


@dataclass(frozen=True, slots=True)
class GroupInvitation:
    """An invitation as its group's managers see it; never its token."""

    id: uuid.UUID
    email: str
    status: str
    expires_at: datetime
    created_by: uuid.UUID
    created_at: datetime
    responded_at: datetime | None

    def effective_status(self, now: datetime) -> str:
        """'expired' once a pending invitation is past its expiry."""
        if self.status == "pending" and self.expires_at <= now:
            return "expired"
        return self.status


@dataclass(frozen=True, slots=True)
class InvitationPreview:
    """What the holder of a token may see before answering."""

    group_name: str
    workspace_name: str
    inviter_name: str
    expires_at: datetime


@dataclass(frozen=True, slots=True)
class JoinedGroup:
    workspace_id: uuid.UUID
    group_id: uuid.UUID


@dataclass(frozen=True, slots=True)
class SharedGroup:
    """A group the caller is a guest of, with what they may know of its workspace."""

    workspace_id: uuid.UUID
    workspace_name: str
    workspace_status: str
    currency: str
    settlement_policy: str
    group_id: uuid.UUID
    group_name: str
    group_status: str
    shared_by: str
    joined_at: datetime
    #: The caller's own balance there: positive when they are owed.
    net: Decimal
