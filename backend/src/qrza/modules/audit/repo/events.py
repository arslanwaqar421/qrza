"""Reading audit events, and writing the one kind the application writes itself.

Row-level security decides what the caller sees: Owners and Admins the
workspace-wide events, and a group's events only whoever can open the group
(participants, or an Owner or Admin with oversight on).
"""

import json
import uuid
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from sqlalchemy import Row, text
from sqlalchemy.ext.asyncio import AsyncSession

from qrza.core.paging import KeyShape, KeyValue, after_key, after_params

_COLUMNS = (
    "SELECT e.id, e.group_id, e.actor_user_id, e.actor_type, u.display_name AS actor_name,"
    " e.action, e.entity_type, e.entity_id, e.summary, e.before, e.after, e.created_at, e.seq"
    " FROM audit_events e LEFT JOIN users u ON u.id = e.actor_user_id"
)
_SORT = ("e.created_at", "e.seq")
_ORDER = " ORDER BY e.created_at DESC, e.seq DESC LIMIT :limit"
#: The cursor key of ``list_events``, in ``_SORT`` order.
LIST_KEY: KeyShape = (datetime, int)

_FILTERS = {
    "actor_id": "e.actor_user_id = :actor_id",
    "action": "e.action = :action",
    "entity_type": "e.entity_type = :entity_type",
    "entity_id": "e.entity_id = :entity_id",
    "group_id": "e.group_id = :group_id",
    "since": "e.created_at >= :since",
    "until": "e.created_at < :until",
}


@dataclass(frozen=True, slots=True)
class EventRow:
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
    #: The order events were written in; it breaks ties in time.
    seq: int


def list_key(row: EventRow) -> tuple[datetime, int]:
    return (row.created_at, row.seq)


def _event(row: Row[Any]) -> EventRow:
    return EventRow(
        id=row.id,
        group_id=row.group_id,
        actor_id=row.actor_user_id,
        actor_type=row.actor_type,
        actor_name=row.actor_name,
        action=row.action,
        entity_type=row.entity_type,
        entity_id=row.entity_id,
        summary=row.summary,
        before=row.before,
        after=row.after,
        created_at=row.created_at,
        seq=row.seq,
    )


async def list_events(
    session: AsyncSession,
    filters: Mapping[str, Any],
    limit: int,
    after: tuple[KeyValue, ...] | None = None,
) -> list[EventRow]:
    """Newest first, ``limit`` rows after the ``LIST_KEY`` key ``after`` (from the
    newest without it), of the current workspace; ``filters`` keys are those of
    ``_FILTERS``, a None value is no filter, and ``open_groups_only`` keeps the
    events of groups the caller can open."""
    params: dict[str, Any] = {"limit": limit}
    where = ["e.workspace_id = app.current_workspace()"]
    if after is not None:
        where.append(after_key(_SORT, descending=True))
        params.update(after_params(after))
    if filters.get("open_groups_only"):
        # Groups row-level security lets the caller open, which leaves out the
        # oversight reads of other groups that Owners and Admins also see.
        where.append("e.group_id IN (SELECT g.id FROM groups g)")
    for name, clause in _FILTERS.items():
        value = filters.get(name)
        if value is not None:
            where.append(clause)
            params[name] = value
    # Only the fixed clauses above are joined in; every value is a bound parameter.
    sql = f"{_COLUMNS} WHERE {' AND '.join(where)}{_ORDER}"
    result = await session.execute(text(sql), params)
    return [_event(r) for r in result.all()]


async def insert_event(
    session: AsyncSession,
    *,
    action: str,
    workspace_id: uuid.UUID,
    actor_id: uuid.UUID,
    group_id: uuid.UUID | None,
    entity_type: str,
    entity_id: uuid.UUID,
    summary: str,
    after: Mapping[str, Any] | None = None,
) -> None:
    """One event the application writes itself; the insert policy admits only the
    kinds it lists (an oversight read, a payment account reveal)."""
    await session.execute(
        text(
            "INSERT INTO audit_events (workspace_id, group_id, actor_user_id, actor_type,"
            " action, entity_type, entity_id, summary, after, request_id)"
            " VALUES (:ws, :g, :me, 'user', :action, :etype, :eid, :summary,"
            " CAST(:after AS jsonb),"
            " left(nullif(current_setting('app.request_id', true), ''), 128))"
        ),
        {
            "ws": workspace_id,
            "g": group_id,
            "me": actor_id,
            "action": action,
            "etype": entity_type,
            "eid": entity_id,
            "summary": summary,
            "after": json.dumps(dict(after)) if after is not None else None,
        },
    )


async def actor_name(session: AsyncSession, user_id: uuid.UUID) -> str | None:
    result = await session.execute(
        text("SELECT left(display_name, 60) FROM users WHERE id = :id"), {"id": user_id}
    )
    name = result.scalar_one_or_none()
    return str(name) if name is not None else None


async def group_name(session: AsyncSession, group_id: uuid.UUID) -> str | None:
    """The group's name, cut to 60 characters, if the caller can read it."""
    result = await session.execute(
        text("SELECT left(name, 60) FROM groups WHERE id = :id"), {"id": group_id}
    )
    name = result.scalar_one_or_none()
    return str(name) if name is not None else None
