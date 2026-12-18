"""Notifications and the category x channel preference matrix (API spec 11.1)."""

import uuid
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import Literal, get_args

Category = Literal[
    "expense_added",
    "expense_changed",
    "comment",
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
Platform = Literal["ios", "android"]

CATEGORIES: tuple[str, ...] = get_args(Category)
CHANNELS: tuple[str, ...] = get_args(Channel)
# Always delivered on every channel; a preference for them is ignored.
MANDATORY = frozenset({"ownership_transfer", "security"})


# An Expo push token, as the database also checks it.
PUSH_TOKEN_PATTERN = r"^Expo(nent)?PushToken\[[A-Za-z0-9_-]{1,128}\]$"  # noqa: S105 - a format, not a secret
PUSH_TOKEN_MAX_LENGTH = 150
APP_VERSION_PATTERN = r"^[0-9A-Za-z][0-9A-Za-z.+_-]{0,31}$"
# Registering one more removes the least recently registered.
MAX_PUSH_DEVICES = 10


def default_enabled(category: str, channel: str) -> bool:
    """In-app and push are on for everything; email only for the mandatory
    categories and invitations."""
    if channel == "email":
        return category in MANDATORY or category == "invitation"
    return True


def enabled(stored: Mapping[tuple[str, str], bool], category: str, channel: str) -> bool:
    """Whether the user gets ``category`` on ``channel``: always for a mandatory
    category, else what they chose, else the default."""
    return category in MANDATORY or stored.get(
        (category, channel), default_enabled(category, channel)
    )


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
class PushDevice:
    id: uuid.UUID
    platform: str
    app_version: str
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
            channels={channel: enabled(stored, category, channel) for channel in CHANNELS},
        )
        for category in CATEGORIES
    ]
