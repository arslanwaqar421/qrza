"""Request and response bodies for groups, participants, balances and categories."""

import re
import unicodedata
import uuid
from datetime import datetime
from decimal import Decimal
from typing import Literal, Self

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from qrza.core.mail import plain_address
from qrza.modules.membership.public import TOKEN_LENGTH

GROUP_NAME_MAX = 80
GROUP_DESCRIPTION_MAX = 500
CATEGORY_NAME_MAX = 50
DEFAULT_CATEGORY_ICON = "tag"
DEFAULT_CATEGORY_COLOR = "#64748B"

_ICON = re.compile(r"^[a-z0-9_-]{1,40}$")
_COLOR = re.compile(r"^#[0-9A-F]{6}$")


def clean_text(value: object) -> object:
    """Strip surrounding space; refuse control characters."""
    if not isinstance(value, str):
        return value
    value = value.strip()
    if any(unicodedata.category(ch).startswith("C") for ch in value):
        raise ValueError("must not contain control characters")
    return value


def normalise_name(value: object) -> object:
    """A category name as stored: NFKC-normalised (full-width and compatibility
    look-alikes folded, non-breaking spaces made plain), control characters
    refused, runs of space collapsed to one and the ends trimmed."""
    if not isinstance(value, str):
        return value
    value = unicodedata.normalize("NFKC", value)
    if any(unicodedata.category(ch).startswith("C") for ch in value):
        raise ValueError("must not contain control characters")
    return " ".join(value.split())


class _Body(BaseModel):
    model_config = ConfigDict(extra="forbid")


# ---------------------------------------------------------------- groups


class CreateGroupRequest(_Body):
    name: str = Field(min_length=1, max_length=GROUP_NAME_MAX)
    description: str | None = Field(default=None, max_length=GROUP_DESCRIPTION_MAX)

    _clean = field_validator("name", "description", mode="before")(clean_text)


class UpdateGroupRequest(_Body):
    """Only the fields sent change; ``description: null`` clears it."""

    name: str | None = Field(default=None, min_length=1, max_length=GROUP_NAME_MAX)
    description: str | None = Field(default=None, max_length=GROUP_DESCRIPTION_MAX)

    _clean = field_validator("name", "description", mode="before")(clean_text)

    @model_validator(mode="after")
    def _something_to_change(self) -> Self:
        if not self.model_fields_set:
            raise ValueError("send at least one field to change")
        if "name" in self.model_fields_set and self.name is None:
            raise ValueError("name cannot be null")
        return self


class GroupResponse(BaseModel):
    id: uuid.UUID
    name: str
    description: str | None
    status: Literal["active", "archived"]
    created_by: uuid.UUID
    archived_at: datetime | None
    version: int
    created_at: datetime
    updated_at: datetime
    is_manager: bool
    image_id: uuid.UUID | None  # GET /pictures/{image_id}


class GroupListResponse(BaseModel):
    data: list[GroupResponse]
    next_cursor: str | None


# ---------------------------------------------------------------- participants


class AddParticipantRequest(_Body):
    user_id: uuid.UUID


class ParticipantResponse(BaseModel):
    user_id: uuid.UUID
    display_name: str
    role: Literal["manager", "member", "viewer", "external"]
    status: Literal["active", "left", "removed"]
    joined_at: datetime
    deactivated: bool
    avatar_id: uuid.UUID | None  # GET /pictures/{avatar_id}


class ParticipantListResponse(BaseModel):
    data: list[ParticipantResponse]
    next_cursor: str | None


class BalanceResponse(BaseModel):
    """``net`` is a signed decimal: positive when the person is owed, negative when
    they owe."""

    user_id: uuid.UUID
    display_name: str | None
    net: str


class GroupBalancesResponse(BaseModel):
    currency: str
    items: list[BalanceResponse]


# ---------------------------------------------------------------- categories


def _check_icon(value: object) -> object:
    if isinstance(value, str) and not _ICON.match(value):
        raise ValueError("must be 1 to 40 lowercase letters, digits, '-' or '_'")
    return value


def _check_color(value: object) -> object:
    if isinstance(value, str):
        value = value.upper()
        if not _COLOR.match(value):
            raise ValueError("must be a hex colour like #64748B")
    return value


class CreateCategoryRequest(_Body):
    name: str = Field(min_length=1, max_length=CATEGORY_NAME_MAX)
    icon: str = DEFAULT_CATEGORY_ICON
    color: str = DEFAULT_CATEGORY_COLOR

    _clean = field_validator("name", mode="before")(normalise_name)
    _icon = field_validator("icon", mode="before")(_check_icon)
    _color = field_validator("color", mode="before")(_check_color)


class UpdateCategoryRequest(_Body):
    """Fields left out stay as they are; at least one must be sent."""

    name: str | None = Field(default=None, min_length=1, max_length=CATEGORY_NAME_MAX)
    icon: str | None = None
    color: str | None = None

    _clean = field_validator("name", mode="before")(normalise_name)
    _icon = field_validator("icon", mode="before")(_check_icon)
    _color = field_validator("color", mode="before")(_check_color)

    @model_validator(mode="after")
    def _something_to_change(self) -> Self:
        sent = self.model_fields_set
        if not sent & {"name", "icon", "color"}:
            raise ValueError("send at least one of name, icon and color")
        if any(getattr(self, field) is None for field in sent):
            raise ValueError("name, icon and color cannot be null")
        return self


class CategoryResponse(BaseModel):
    id: uuid.UUID
    name: str
    icon: str
    color: str
    system: bool
    version: int
    status: Literal["active", "archived"]


class CategoryListResponse(BaseModel):
    data: list[CategoryResponse]
    next_cursor: str | None


# ---------------------------------------------------------------- invitations

EMAIL_MAX_LENGTH = 254
# Deliberately plain: one @, no spaces or control characters, a dotted domain.
_EMAIL = re.compile(
    r"^[^@\s\x00-\x1f\x7f]{1,64}@[A-Za-z0-9](?:[A-Za-z0-9-]*[A-Za-z0-9])?(?:\.[A-Za-z0-9](?:[A-Za-z0-9-]*[A-Za-z0-9])?)+$"
)


class CreateGroupInvitationRequest(_Body):
    email: str = Field(min_length=3, max_length=EMAIL_MAX_LENGTH)

    @field_validator("email", mode="before")
    @classmethod
    def _normalise_email(cls, value: object) -> object:
        return value.strip().lower() if isinstance(value, str) else value

    @field_validator("email")
    @classmethod
    def _valid_email(cls, value: str) -> str:
        # The mailer's own rule too, so an invitation it could never deliver is
        # refused here instead of stored.
        try:
            plain_address(value)
        except ValueError:
            raise ValueError("must be a valid email address") from None
        if not _EMAIL.match(value):
            raise ValueError("must be a valid email address")
        return value


class GroupInvitationResponse(BaseModel):
    """Never the token: it goes to the invitee by mail only."""

    id: uuid.UUID
    email: str
    status: Literal["pending", "accepted", "rejected", "revoked", "expired"]
    expires_at: datetime


class GroupInvitationListResponse(BaseModel):
    data: list[GroupInvitationResponse]
    next_cursor: str | None


class GroupInvitationTokenRequest(_Body):
    token: str = Field(min_length=1, max_length=4 * TOKEN_LENGTH)


class GroupInvitationPreviewResponse(BaseModel):
    group_name: str
    workspace_name: str
    inviter_name: str
    expires_at: datetime


class JoinedGroupResponse(BaseModel):
    workspace_id: uuid.UUID
    group_id: uuid.UUID


class SharedGroupResponse(BaseModel):
    """``net`` is the caller's own balance in the group, a signed decimal."""

    workspace_id: uuid.UUID
    workspace_name: str
    workspace_status: Literal["active", "archived"]
    currency: str
    settlement_policy: Literal["automatic", "recipient_confirmation"]
    group_id: uuid.UUID
    group_name: str
    group_status: Literal["active", "archived"]
    shared_by: str
    joined_at: datetime
    net: Decimal


class SharedGroupListResponse(BaseModel):
    data: list[SharedGroupResponse]
    next_cursor: str | None
