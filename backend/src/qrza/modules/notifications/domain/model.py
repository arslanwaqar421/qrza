"""Notifications and the category x channel preference matrix (API spec 11.1)."""

import uuid
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import Literal, get_args

Category = Literal[
    "expense_added",
    "expense_changed",
    "settlement_pending",
    "settlement_confirmed",
    "settlement_rejected",
    "invitation",
    "role_changed",
    "ownership_transfer",
    "security",
    "recurring_failed",
]
Channel = Literal["in_app", "push", "email"]

CATEGORIES: tuple[str, ...] = get_args(Category)
CHANNELS: tuple[str, ...] = get_args(Channel)
# Always delivered on every channel; a preference for them is ignored.
MANDATORY = frozenset({"ownership_transfer", "security"})


def default_enabled(category: str, channel: str) -> bool:
    """In-app and push are on for everything; email only for the mandatory
    categories and invitations."""
    if channel == "email":
        return category in MANDATORY or category == "invitation"
    return True


@dataclass(frozen=True, slots=True)
class Notification:
    id: uuid.UUID
    workspace_id: uuid.UUID | None
    category: str
    title: str
    body: str
    entity_type: str | None
    entity_id: uuid.UUID | None
    data: dict[str, object]
    read_at: datetime | None
    created_at: datetime


@dataclass(frozen=True, slots=True)
class CategoryPreference:
    category: str
    mandatory: bool
    channels: dict[str, bool]


def preference_matrix(stored: Mapping[tuple[str, str], bool]) -> list[CategoryPreference]:
    """Every category with every channel: what the user chose, else the default.
    Mandatory categories are always on."""
    return [
        CategoryPreference(
            category=category,
            mandatory=category in MANDATORY,
            channels={
                channel: category in MANDATORY
                or stored.get((category, channel), default_enabled(category, channel))
                for channel in CHANNELS
            },
        )
        for category in CATEGORIES
    ]
