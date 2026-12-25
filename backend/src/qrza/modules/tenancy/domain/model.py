"""Workspaces as the API sees them."""

import uuid
from dataclasses import dataclass
from datetime import datetime

MANAGER_ROLES = ("owner", "admin")


@dataclass(frozen=True, slots=True)
class Workspace:
    """A workspace and the caller's role in it."""

    id: uuid.UUID
    type: str
    name: str
    description: str | None
    base_currency: str
    settlement_policy: str
    oversight_enabled: bool
    status: str
    archived_at: datetime | None
    version: int
    created_at: datetime
    updated_at: datetime
    role: str
    currency_locked: bool  # the workspace has an expense, so base_currency is fixed
    logo_id: uuid.UUID | None

    @property
    def archived(self) -> bool:
        return self.status != "active"


@dataclass(frozen=True, slots=True)
class NewWorkspace:
    name: str
    description: str | None
    base_currency: str
    settlement_policy: str


@dataclass(frozen=True, slots=True)
class WorkspaceChanges:
    """Fields to change; None leaves a field as it is (description_given clears it)."""

    name: str | None = None
    description: str | None = None
    description_given: bool = False
    base_currency: str | None = None
    settlement_policy: str | None = None
    oversight_enabled: bool | None = None

    def columns(self) -> dict[str, str | bool | None]:
        changes: dict[str, str | bool | None] = {}
        if self.name is not None:
            changes["name"] = self.name
        if self.description_given:
            changes["description"] = self.description
        if self.base_currency is not None:
            changes["base_currency"] = self.base_currency
        if self.settlement_policy is not None:
            changes["settlement_policy"] = self.settlement_policy
        if self.oversight_enabled is not None:
            changes["oversight_enabled"] = self.oversight_enabled
        return changes
