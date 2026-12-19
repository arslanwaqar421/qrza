"""Request and response bodies for /api/v1/workspaces."""

import unicodedata
import uuid
from datetime import datetime
from typing import Literal, Self

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from qrza.core.money import SUPPORTED_CURRENCIES

NAME_MAX = 80
DESCRIPTION_MAX = 500

SettlementPolicy = Literal["automatic", "recipient_confirmation"]


def clean_text(value: object) -> object:
    """Strip surrounding space; refuse control characters."""
    if not isinstance(value, str):
        return value
    value = value.strip()
    if any(unicodedata.category(ch).startswith("C") for ch in value):
        raise ValueError("must not contain control characters")
    return value


def supported_currency(value: object) -> object:
    if isinstance(value, str):
        value = value.strip().upper()
        if value not in SUPPORTED_CURRENCIES:
            raise ValueError(f"must be one of {', '.join(SUPPORTED_CURRENCIES)}")
    return value


class _Body(BaseModel):
    model_config = ConfigDict(extra="forbid")


class CreateWorkspaceRequest(_Body):
    name: str = Field(min_length=1, max_length=NAME_MAX)
    description: str | None = Field(default=None, max_length=DESCRIPTION_MAX)
    base_currency: str = "PKR"
    settlement_policy: SettlementPolicy = "automatic"

    _clean = field_validator("name", "description", mode="before")(clean_text)
    _currency = field_validator("base_currency", mode="before")(supported_currency)


class UpdateWorkspaceRequest(_Body):
    """Only the fields sent change; ``description: null`` clears it."""

    name: str | None = Field(default=None, min_length=1, max_length=NAME_MAX)
    description: str | None = Field(default=None, max_length=DESCRIPTION_MAX)
    base_currency: str | None = None
    settlement_policy: SettlementPolicy | None = None
    # Owner only: lets Owners and Admins read, audited, groups they are not in.
    oversight_enabled: bool | None = None

    _clean = field_validator("name", "description", mode="before")(clean_text)
    _currency = field_validator("base_currency", mode="before")(supported_currency)

    @model_validator(mode="after")
    def _something_to_change(self) -> Self:
        if not self.model_fields_set:
            raise ValueError("send at least one field to change")
        for required in ("name", "base_currency", "settlement_policy", "oversight_enabled"):
            if required in self.model_fields_set and getattr(self, required) is None:
                raise ValueError(f"{required} cannot be null")
        return self


class WorkspaceResponse(BaseModel):
    id: uuid.UUID
    type: Literal["personal", "organization"]
    name: str
    description: str | None
    base_currency: str
    settlement_policy: SettlementPolicy
    oversight_enabled: bool
    status: Literal["active", "archived"]
    archived_at: datetime | None
    version: int
    created_at: datetime
    updated_at: datetime
    role: Literal["owner", "admin", "member", "viewer"]


class WorkspaceListResponse(BaseModel):
    items: list[WorkspaceResponse]
    next_offset: int | None = None
