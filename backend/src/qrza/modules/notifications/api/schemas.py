"""Request and response bodies for /api/v1/me/notifications and
/api/v1/me/notification-preferences."""

import uuid
from datetime import datetime
from typing import Any, Self

from pydantic import BaseModel, ConfigDict, Field, StrictBool, model_validator

from qrza.modules.notifications.domain.model import CATEGORIES, Category


class _Body(BaseModel):
    model_config = ConfigDict(extra="forbid")


class NotificationResponse(BaseModel):
    """``title`` and ``body`` are plain text from fixed templates: show them as
    text, never as markup. ``data.actor_name``, when present, is the name of the
    person who acted, which the body also starts with, for clients that style it
    apart."""

    id: uuid.UUID
    workspace_id: uuid.UUID | None
    category: str
    title: str
    body: str
    entity_type: str | None
    entity_id: uuid.UUID | None
    data: dict[str, Any]
    read_at: datetime | None
    created_at: datetime


class NotificationListResponse(BaseModel):
    items: list[NotificationResponse]
    next_offset: int | None


class UnreadCountResponse(BaseModel):
    """Unread notifications in the inbox. ``count`` stops at 99; ``more`` is true
    when there are more than that (show "99+")."""

    count: int = Field(ge=0, le=99)
    more: bool


class Channels(_Body):
    in_app: StrictBool
    push: StrictBool
    email: StrictBool


class CategoryPreferenceBody(_Body):
    category: Category
    channels: Channels


class PreferencesRequest(_Body):
    """The full matrix: every category once, each with every channel."""

    items: list[CategoryPreferenceBody] = Field(max_length=len(CATEGORIES))

    @model_validator(mode="after")
    def every_category_once(self) -> Self:
        given = [item.category for item in self.items]
        if sorted(given) != sorted(CATEGORIES):
            raise ValueError("give every category exactly once")
        return self


class CategoryPreferenceResponse(BaseModel):
    category: str
    mandatory: bool
    channels: Channels


class PreferencesResponse(BaseModel):
    items: list[CategoryPreferenceResponse]
