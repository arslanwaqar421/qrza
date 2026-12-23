"""Audit log (API spec 11.2), under /api/v1/workspaces/{workspace_id}:

- ``GET /audit-events`` -> 200 page, newest first, for Owners and Admins (403
  forbidden for anyone else). It holds the workspace-wide events and the events
  of the groups the caller is in; another group's events are read through that
  group's activity with ``?oversight=true``, which is audited. Filters: ``actor_id``, ``action``,
  ``entity_type``, ``entity_id``, ``group_id``, ``from`` (inclusive) and ``to``
  (exclusive), timestamps with a time zone.

Each event: who (``actor``, null for the system), ``action`` (``member.role_changed``,
``expense.edited``, ``oversight.read``, ...), the entity it is about, a
human-readable ``summary`` and the masked ``before`` / ``after`` of what
changed. The group activity timeline is served by the groups module
(``activity_page``). Answers are never cached.
"""

import uuid
from typing import Annotated

from fastapi import APIRouter, Query, Response
from pydantic import AwareDatetime

from qrza.core.errors import ApiError
from qrza.core.paging import CURSOR_PAGE_DEFAULT, PageCursor, PageLimit
from qrza.modules.audit.api.schemas import (
    ActivityListResponse,
    ActivityResponse,
    ActorResponse,
    AuditEventListResponse,
    AuditEventResponse,
)
from qrza.modules.audit.domain.errors import AuditError
from qrza.modules.audit.domain.model import ACTION_MAX, ENTITY_TYPE_MAX, AuditEvent, AuditFilter
from qrza.modules.audit.service import events
from qrza.modules.tenancy.public import WorkspaceSession

router = APIRouter(prefix="/workspaces/{workspace_id}", tags=["audit"])

NO_STORE = "private, no-store"

Action = Annotated[
    str | None, Query(min_length=1, max_length=ACTION_MAX, pattern=r"^[a-z_]+\.[a-z_]+$")
]
EntityType = Annotated[
    str | None, Query(min_length=1, max_length=ENTITY_TYPE_MAX, pattern=r"^[a-z_]+$")
]
Since = Annotated[AwareDatetime | None, Query(alias="from")]
Until = Annotated[AwareDatetime | None, Query(alias="to")]


def _actor(event: AuditEvent) -> ActorResponse | None:
    if event.actor_id is None:
        return None
    return ActorResponse(id=event.actor_id, display_name=event.actor_name)


def activity_item(event: AuditEvent) -> ActivityResponse:
    return ActivityResponse(
        id=event.id,
        actor=_actor(event),
        action=event.action,
        entity_type=event.entity_type,
        entity_id=event.entity_id,
        summary=event.summary,
        created_at=event.created_at,
    )


def activity_page(found: list[AuditEvent], following: str | None) -> ActivityListResponse:
    return ActivityListResponse(data=[activity_item(e) for e in found], next_cursor=following)


def _event(event: AuditEvent) -> AuditEventResponse:
    return AuditEventResponse(
        **activity_item(event).model_dump(),
        group_id=event.group_id,
        actor_type=event.actor_type,
        before=event.before,
        after=event.after,
    )


@router.get("/audit-events", response_model=AuditEventListResponse)
async def list_audit_events(
    *,
    scope: WorkspaceSession,
    response: Response,
    actor_id: uuid.UUID | None = None,
    action: Action = None,
    entity_type: EntityType = None,
    entity_id: uuid.UUID | None = None,
    group_id: uuid.UUID | None = None,
    since: Since = None,
    until: Until = None,
    limit: PageLimit = CURSOR_PAGE_DEFAULT,
    cursor: PageCursor = None,
) -> AuditEventListResponse:
    if since is not None and until is not None and since >= until:
        raise ApiError(422, "invalid_period", "'from' must be before 'to'.")
    found = AuditFilter(
        actor_id=actor_id,
        action=action,
        entity_type=entity_type,
        entity_id=entity_id,
        group_id=group_id,
        since=since,
        until=until,
    )
    try:
        page, following = await events.audit_log(scope, found, limit, cursor)
    except AuditError as error:
        raise ApiError(error.status, error.code, error.message) from None
    response.headers["Cache-Control"] = NO_STORE
    return AuditEventListResponse(data=[_event(e) for e in page], next_cursor=following)
