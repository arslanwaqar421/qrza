"""Audit events as the log and the group timeline show them (DB design 6.6).

Rows are written by the database triggers of migration 0040 in the same
transaction as the change they describe; the application itself writes only
``oversight.read``, ``payment_account.revealed`` and ``security.access_denied``.
``summary`` is the human-readable line; ``before`` and ``after`` hold only what
changed, already masked (for a refusal, ``after`` says what kind it was).
"""

import uuid
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Literal

OVERSIGHT_READ = "oversight.read"
PAYMENT_ACCOUNT_REVEALED = "payment_account.revealed"
ACCESS_DENIED = "security.access_denied"
DeniedKind = Literal["role", "oversight", "payment_account"]
LOG_ROLES = ("owner", "admin")

ACTION_MAX = 64
ENTITY_TYPE_MAX = 40


@dataclass(frozen=True, slots=True)
class AuditEvent:
    id: uuid.UUID
    group_id: uuid.UUID | None
    actor_id: uuid.UUID | None
    actor_type: str
    actor_name: str | None
    action: str
    entity_type: str
    entity_id: uuid.UUID | None
    summary: str
    before: dict[str, Any] | None
    after: dict[str, Any] | None
    created_at: datetime


@dataclass(frozen=True, slots=True)
class AuditFilter:
    """Every field narrows the log; ``since`` is inclusive, ``until`` exclusive."""

    actor_id: uuid.UUID | None = None
    action: str | None = None
    entity_type: str | None = None
    entity_id: uuid.UUID | None = None
    group_id: uuid.UUID | None = None
    open_groups_only: bool = False  # only events of groups the caller can open
    since: datetime | None = None
    until: datetime | None = None
