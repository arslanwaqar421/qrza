"""Reads and writes of the caller's own notifications and preferences.

Every function takes the caller's session: row-level security limits both tables
to the session's user, with or without a workspace in context. Notifications
are only ever written by the database's notify_* triggers, so nothing here
inserts one.
"""

import json
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from qrza.core.paging import KeyShape, KeyValue, after_key, after_params

# Only while the user is an active member of the notification's workspace, or,
# for a notification about a group, an active external participant in that very
# group: someone removed (or who left) sees none of its notifications until they
# rejoin, and coming back as an external in one group shows that group's alone.
# ``data`` is written only by the notify_* triggers (qrza_app may update read_at
# and sent_at alone), and its group_id comes from a uuid column.
_IN_MY_WORKSPACE = (
    "(n.workspace_id IS NULL OR app.is_active_member(n.workspace_id, n.user_id)"
    " OR app.is_external_participant(n.workspace_id, CAST(n.data->>'group_id' AS uuid)))"
)
# A category the user turned off for in_app stays out of the inbox and the count.
_SHOWN = (
    f"n.user_id = app.current_user_id() AND {_IN_MY_WORKSPACE}"  # noqa: S608 - constants only
    " AND NOT EXISTS (SELECT 1 FROM notification_preferences p"
    " WHERE p.user_id = n.user_id AND p.category = n.category AND p.channel = 'in_app'"
    " AND NOT p.enabled)"
)
_COLUMNS = (
    "n.id, n.workspace_id, n.category, n.title, n.body, n.entity_type, n.entity_id, n.data,"
    " n.read_at, n.created_at"
)


@dataclass(frozen=True, slots=True)
class NotificationRow:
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


def _data(value: object) -> dict[str, Any]:
    if isinstance(value, str):
        value = json.loads(value)
    return dict(value) if isinstance(value, dict) else {}


def _row(r: Any) -> NotificationRow:
    return NotificationRow(
        id=r.id,
        workspace_id=r.workspace_id,
        category=r.category,
        title=r.title,
        body=r.body,
        entity_type=r.entity_type,
        entity_id=r.entity_id,
        data=_data(r.data),
        read_at=r.read_at,
        created_at=r.created_at,
    )


_SORT = ("n.created_at", "n.id")
#: The cursor key of ``page``, in ``_SORT`` order.
PAGE_KEY: KeyShape = (datetime, uuid.UUID)


def page_key(row: NotificationRow) -> tuple[datetime, uuid.UUID]:
    return (row.created_at, row.id)


async def page(
    session: AsyncSession,
    *,
    unread_only: bool,
    workspace_id: uuid.UUID | None,
    limit: int,
    after: tuple[KeyValue, ...] | None = None,
) -> list[NotificationRow]:
    """Newest first; ``limit`` rows after the ``PAGE_KEY`` key ``after`` when given."""
    params: dict[str, Any] = {"unread": unread_only, "ws": workspace_id, "limit": limit}
    keyset = ""
    if after is not None:
        keyset = " AND " + after_key(_SORT, descending=True)
        params.update(after_params(after))
    result = await session.execute(
        text(
            f"SELECT {_COLUMNS} FROM notifications n WHERE {_SHOWN}"  # noqa: S608
            " AND (NOT :unread OR n.read_at IS NULL)"
            " AND (CAST(:ws AS uuid) IS NULL OR n.workspace_id = CAST(:ws AS uuid))"
            f"{keyset} ORDER BY n.created_at DESC, n.id DESC LIMIT :limit"
        ),
        params,
    )
    return [_row(r) for r in result]


async def unread_count(session: AsyncSession, cap: int) -> int:
    """Unread rows shown in the inbox, counting no further than ``cap``."""
    result = await session.execute(
        text(
            "SELECT count(*) FROM (SELECT 1 FROM notifications n"  # noqa: S608
            f" WHERE {_SHOWN} AND n.read_at IS NULL LIMIT :cap) unread"
        ),
        {"cap": cap},
    )
    return int(result.scalar_one())


async def unread_counts_by_workspace(
    session: AsyncSession, workspace_ids: Sequence[uuid.UUID], cap: int
) -> dict[uuid.UUID, int]:
    """For each workspace, its unread rows shown in the inbox, counting no further
    than ``cap`` in any one."""
    result = await session.execute(
        text(
            "SELECT w.id, (SELECT count(*) FROM (SELECT 1 FROM notifications n"  # noqa: S608
            f" WHERE {_SHOWN} AND n.read_at IS NULL AND n.workspace_id = w.id"
            " LIMIT :cap) unread) AS unread"
            " FROM unnest(CAST(:ids AS uuid[])) AS w(id)"
        ),
        {"ids": list(workspace_ids), "cap": cap},
    )
    return {r.id: int(r.unread) for r in result}


async def mark_read(session: AsyncSession, notification_id: uuid.UUID) -> bool:
    """Mark one read (keeping the first time); False if the caller has no such one."""
    result = await session.execute(
        text(
            "UPDATE notifications n SET read_at = coalesce(n.read_at, now())"  # noqa: S608
            f" WHERE n.id = :id AND n.user_id = app.current_user_id() AND {_IN_MY_WORKSPACE}"
            " RETURNING n.id"
        ),
        {"id": notification_id},
    )
    return result.first() is not None


async def mark_all_read(session: AsyncSession, workspace_id: uuid.UUID | None) -> None:
    await session.execute(
        text(
            "UPDATE notifications n SET read_at = now()"  # noqa: S608
            f" WHERE n.user_id = app.current_user_id() AND n.read_at IS NULL AND {_IN_MY_WORKSPACE}"
            " AND (CAST(:ws AS uuid) IS NULL OR n.workspace_id = CAST(:ws AS uuid))"
        ),
        {"ws": workspace_id},
    )


async def preferences(session: AsyncSession) -> dict[tuple[str, str], bool]:
    """The caller's stored choices, by (category, channel)."""
    result = await session.execute(
        text(
            "SELECT category, channel, enabled FROM notification_preferences"
            " WHERE user_id = app.current_user_id()"
        )
    )
    return {(r.category, r.channel): bool(r.enabled) for r in result}


async def save_preferences(session: AsyncSession, choices: Sequence[tuple[str, str, bool]]) -> None:
    """Store each (category, channel, enabled), replacing what was there."""
    if not choices:
        return
    await session.execute(
        text(
            "INSERT INTO notification_preferences (user_id, category, channel, enabled)"
            " VALUES (app.current_user_id(), :category, :channel, :enabled)"
            " ON CONFLICT (user_id, category, channel)"
            " DO UPDATE SET enabled = EXCLUDED.enabled, updated_at = now()"
        ),
        [{"category": c, "channel": ch, "enabled": e} for c, ch, e in choices],
    )


async def caused(session: AsyncSession) -> list[tuple[uuid.UUID, uuid.UUID]]:
    """(notification, recipient) of each notification this transaction caused,
    read last before COMMIT (``app.notifications_caused``, migration 0018)."""
    result = await session.execute(
        text("SELECT notification_id, recipient_id FROM app.notifications_caused()")
    )
    return [(r.notification_id, r.recipient_id) for r in result]


async def own(session: AsyncSession, notification_id: uuid.UUID) -> NotificationRow | None:
    """One of the caller's notifications, whatever their in_app preference; None
    once they are neither an active member of its workspace nor an active
    external participant in the group it is about."""
    result = await session.execute(
        text(
            f"SELECT {_COLUMNS} FROM notifications n"  # noqa: S608
            " WHERE n.id = :id AND n.user_id = app.current_user_id()"
            f" AND {_IN_MY_WORKSPACE}"
        ),
        {"id": notification_id},
    )
    r = result.first()
    return None if r is None else _row(r)


async def mark_sent(session: AsyncSession, notification_id: uuid.UUID) -> None:
    """Record that delivery sent one of the caller's notifications (keeping the
    first time)."""
    await session.execute(
        text(
            "UPDATE notifications n SET sent_at = coalesce(n.sent_at, now())"
            " WHERE n.id = :id AND n.user_id = app.current_user_id()"
        ),
        {"id": notification_id},
    )


async def has_recent_sent_like(
    session: AsyncSession, note: NotificationRow, window_seconds: int
) -> bool:
    """Whether the caller has another notification of ``note``'s category about
    the same entity, made before it (by time, then id, so of two made at the
    same moment only the later one waits) within ``window_seconds``, that
    delivery actually sent."""
    if note.entity_type is None or note.entity_id is None:
        return False
    result = await session.execute(
        text(
            "SELECT EXISTS (SELECT 1 FROM notifications n"
            " WHERE n.user_id = app.current_user_id() AND n.sent_at IS NOT NULL"
            " AND n.category = :category AND n.entity_type = :type AND n.entity_id = :entity"
            " AND (n.created_at, n.id) < (CAST(:at AS timestamptz), CAST(:id AS uuid))"
            " AND n.created_at > CAST(:at AS timestamptz) - make_interval(secs => :window))"
        ),
        {
            "id": note.id,
            "category": note.category,
            "type": note.entity_type,
            "entity": note.entity_id,
            "at": note.created_at,
            "window": window_seconds,
        },
    )
    return bool(result.scalar_one())
