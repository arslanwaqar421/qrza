"""Request and response bodies for members and invitations."""

import re
import uuid
from datetime import datetime
from typing import Literal, Self

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    ValidationInfo,
    field_validator,
    model_validator,
)

from qrza.core.mail import plain_address
from qrza.modules.membership.domain.tokens import TOKEN_LENGTH

EMAIL_MAX_LENGTH = 254
MAX_USES_LIMIT = 1000
MAX_EXPIRY_DAYS = 30
DEFAULT_EXPIRY_DAYS = 7

# Deliberately plain: one @, no spaces or control characters, a dotted domain.
_EMAIL = re.compile(
    r"^[^@\s\x00-\x1f\x7f]{1,64}@[A-Za-z0-9](?:[A-Za-z0-9-]*[A-Za-z0-9])?(?:\.[A-Za-z0-9](?:[A-Za-z0-9-]*[A-Za-z0-9])?)+$"
)

GrantableRole = Literal["admin", "member", "viewer"]


class _Body(BaseModel):
    model_config = ConfigDict(extra="forbid")


class MemberResponse(BaseModel):
    id: uuid.UUID
    display_name: str
    role: Literal["owner", "admin", "member", "viewer"]
    status: Literal["active", "left", "removed"]
    joined_at: datetime
    deactivated: bool
    avatar_id: uuid.UUID | None  # GET /pictures/{avatar_id}


class MemberListResponse(BaseModel):
    data: list[MemberResponse]
    next_cursor: str | None


class DirectoryEntryResponse(BaseModel):
    """One person in the people picker: just enough to add them to a group or split."""

    id: uuid.UUID
    display_name: str
    role: Literal["owner", "admin", "member", "viewer"]
    avatar_id: uuid.UUID | None


class DirectoryResponse(BaseModel):
    data: list[DirectoryEntryResponse]
    next_cursor: str | None


class ChangeRoleRequest(_Body):
    role: GrantableRole


class CreateInvitationRequest(_Body):
    """An email invitation is for one person (its max_uses is always 1); a link
    invitation is for anyone who has the token, up to max_uses (no limit if
    null) until it expires. An admin link invitation must have max_uses 1."""

    kind: Literal["email", "link"]
    email: str | None = Field(default=None, max_length=EMAIL_MAX_LENGTH)
    role: GrantableRole = "member"
    expires_in_days: int = Field(default=DEFAULT_EXPIRY_DAYS, ge=1, le=MAX_EXPIRY_DAYS)
    max_uses: int | None = Field(default=None, ge=1, le=MAX_USES_LIMIT, validate_default=True)

    @field_validator("email", mode="before")
    @classmethod
    def _normalise_email(cls, value: object) -> object:
        return value.strip().lower() if isinstance(value, str) else value

    @field_validator("email")
    @classmethod
    def _valid_email(cls, value: str | None) -> str | None:
        if value is None:
            return None
        # The mailer's own rule too, so an invitation it could never deliver is
        # refused here instead of stored.
        try:
            plain_address(value)
        except ValueError:
            raise ValueError("must be a valid email address") from None
        if not _EMAIL.match(value):
            raise ValueError("must be a valid email address")
        return value

    @field_validator("max_uses")
    @classmethod
    def _admin_link_is_single_use(cls, value: int | None, info: ValidationInfo) -> int | None:
        # Anyone holding a link becomes its role: an Admin link is for one person.
        if info.data.get("kind") == "link" and info.data.get("role") == "admin" and value != 1:
            raise ValueError("an admin link invitation must have max_uses 1")
        return value

    @model_validator(mode="after")
    def _matches_kind(self) -> Self:
        if self.kind == "email":
            if self.email is None:
                raise ValueError("an email invitation needs an email")
            if self.max_uses not in (None, 1):
                raise ValueError("an email invitation is used once")
        elif self.email is not None:
            raise ValueError("a link invitation has no email")
        return self


class CreateInvitationLinkRequest(_Body):
    """A shareable link: anyone holding its token joins with ``role`` until it
    expires or reaches ``max_uses`` (no limit if null). An Admin link is single use."""

    role: GrantableRole = "member"
    expires_in_days: int = Field(default=DEFAULT_EXPIRY_DAYS, ge=1, le=MAX_EXPIRY_DAYS)
    max_uses: int | None = Field(default=None, ge=1, le=MAX_USES_LIMIT, validate_default=True)

    @model_validator(mode="after")
    def _admin_link_is_single_use(self) -> Self:
        if self.role == "admin" and self.max_uses != 1:
            raise ValueError("an admin link invitation must have max_uses 1")
        return self


class InvitationPreviewResponse(BaseModel):
    """Shown before joining; nothing about the workspace's members."""

    workspace_name: str
    inviter_name: str
    role: GrantableRole
    kind: Literal["email", "link"]
    expires_at: datetime


class InvitationResponse(BaseModel):
    id: uuid.UUID
    kind: Literal["email", "link"]
    email: str | None
    role: GrantableRole
    max_uses: int | None
    use_count: int
    status: Literal["pending", "accepted", "rejected", "revoked", "expired", "exhausted"]
    expires_at: datetime
    created_by: uuid.UUID
    created_at: datetime


class CreatedInvitationResponse(InvitationResponse):
    """The only response that ever carries the token: share it, it is not shown again."""

    token: str


class InvitationListResponse(BaseModel):
    items: list[InvitationResponse]


class AcceptInvitationRequest(_Body):
    """The token of an invitation, in a body so it stays out of URLs and logs; used
    to preview, accept and reject."""

    token: str = Field(min_length=1, max_length=4 * TOKEN_LENGTH)


class OfferTransferRequest(_Body):
    to_user_id: uuid.UUID


class TransferPersonResponse(BaseModel):
    id: uuid.UUID
    # None once the person is no longer an active member.
    display_name: str | None


class TransferResponse(BaseModel):
    id: uuid.UUID
    workspace_id: uuid.UUID
    from_user: TransferPersonResponse
    to_user: TransferPersonResponse
    status: Literal["pending", "accepted", "declined", "cancelled", "expired"]
    expires_at: datetime
    created_at: datetime
    responded_at: datetime | None


class PendingTransferResponse(BaseModel):
    """The pending offer, for the Owner and its target; null for everyone else."""

    transfer: TransferResponse | None
