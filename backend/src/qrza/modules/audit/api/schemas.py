"""Response bodies of the audit log and the group activity timeline (API spec 11.2)."""

import uuid
from datetime import datetime
from typing import Any

from pydantic import BaseModel


class ActorResponse(BaseModel):
    """``display_name`` is null when the caller can no longer see that person."""

    id: uuid.UUID
    display_name: str | None


class ActivityResponse(BaseModel):
    id: uuid.UUID
    actor: ActorResponse | None  # null for something the system did
    action: str
    entity_type: str
    entity_id: uuid.UUID | None
    summary: str
    created_at: datetime


class ActivityListResponse(BaseModel):
    items: list[ActivityResponse]
    next_offset: int | None


class AuditEventResponse(ActivityResponse):
    """Sensitive values were masked before they were written, so ``before`` and
    ``after`` never hold full account numbers, tokens or email addresses."""

    group_id: uuid.UUID | None
    actor_type: str
    before: dict[str, Any] | None
    after: dict[str, Any] | None


class AuditEventListResponse(BaseModel):
    items: list[AuditEventResponse]
    next_offset: int | None
