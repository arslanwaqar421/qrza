"""Reads and writes of ``groups``, under row-level security, always in the
current workspace (``app.current_workspace()``).

A group is visible while ``app.can_access_group`` says so: to its active
participants, and to Owners and Admins only when the transaction runs with
oversight on.
"""

import uuid
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from qrza.core.paging import KeyShape, KeyValue, after_key_first_descending, after_params

_SELECT = (
    "SELECT g.id, g.name, g.description, g.status, g.created_by, g.archived_at, g.version,"
    " g.created_at, g.updated_at, g.image_file_id AS image_id,"
    " app.is_group_manager(g.id) AS is_manager"
    " FROM groups g"
    " WHERE g.workspace_id = app.current_workspace() AND app.can_access_group(g.id)"
)

# The only columns PATCH may set, mapped to fixed SQL. The database stamps the
# version and the archive metadata.
_UPDATABLE = {
    "name": "name = :name",
    "description": "description = :description",
}


@dataclass(frozen=True, slots=True)
class GroupRow:
    id: uuid.UUID
    name: str
    description: str | None
    status: str
    created_by: uuid.UUID
    archived_at: datetime | None
    version: int
    created_at: datetime
    updated_at: datetime
    is_manager: bool
    image_id: uuid.UUID | None


def _group(row: Any) -> GroupRow:
    return GroupRow(
        id=row.id,
        name=row.name,
        description=row.description,
        status=row.status,
        created_by=row.created_by,
        archived_at=row.archived_at,
        version=row.version,
        created_at=row.created_at,
        updated_at=row.updated_at,
        is_manager=bool(row.is_manager),
        image_id=row.image_id,
    )


_SORT = ("g.created_at", "g.id")
#: The cursor key of ``list_visible``, in ``_SORT`` order.
LIST_KEY: KeyShape = (datetime, uuid.UUID)


def list_key(row: GroupRow) -> tuple[datetime, uuid.UUID]:
    return (row.created_at, row.id)


async def list_visible(
    session: AsyncSession, limit: int, after: tuple[KeyValue, ...] | None = None
) -> list[GroupRow]:
    """``limit`` groups, newest first, after the ``LIST_KEY`` key ``after`` when given."""
    sql = _SELECT
    params: dict[str, Any] = {"limit": limit}
    if after is not None:
        sql += " AND " + after_key_first_descending(_SORT)
        params.update(after_params(after))
    rows = await session.execute(
        text(f"{sql} ORDER BY g.created_at DESC, g.id LIMIT :limit"), params
    )
    return [_group(row) for row in rows]


async def get(session: AsyncSession, group_id: uuid.UUID) -> GroupRow | None:
    row = (await session.execute(text(f"{_SELECT} AND g.id = :g"), {"g": group_id})).one_or_none()
    return _group(row) if row is not None else None


async def insert(
    session: AsyncSession, group_id: uuid.UUID, name: str, description: str | None
) -> None:
    """A group in the current workspace with the caller as its creator and first
    participant."""
    await session.execute(
        text(
            "INSERT INTO groups (id, workspace_id, name, description, created_by)"
            " VALUES (:id, app.current_workspace(), :name, :description, app.current_user_id())"
        ),
        {"id": group_id, "name": name, "description": description},
    )
    await session.execute(
        text(
            "INSERT INTO group_participants (workspace_id, group_id, user_id, participant_type,"
            " added_by, joined_via) VALUES (app.current_workspace(), :g, app.current_user_id(),"
            " 'member', app.current_user_id(), 'creator')"
        ),
        {"g": group_id},
    )


async def update(
    session: AsyncSession, group_id: uuid.UUID, changes: Mapping[str, str | None]
) -> bool:
    assignments = [_UPDATABLE[column] for column in changes]
    result = await session.execute(
        text(
            f"UPDATE groups SET {', '.join(assignments)}"  # noqa: S608 - fixed SQL per column
            " WHERE id = :g AND workspace_id = app.current_workspace()"
        ),
        {"g": group_id, **changes},
    )
    return bool(getattr(result, "rowcount", 0))


async def restore(session: AsyncSession, group_id: uuid.UUID) -> bool:
    result = await session.execute(
        text(
            "UPDATE groups SET status = 'active'"
            " WHERE id = :g AND workspace_id = app.current_workspace() AND status = 'archived'"
        ),
        {"g": group_id},
    )
    return bool(getattr(result, "rowcount", 0))


async def archive(session: AsyncSession, group_id: uuid.UUID) -> bool:
    result = await session.execute(
        text(
            "UPDATE groups SET status = 'archived'"
            " WHERE id = :g AND workspace_id = app.current_workspace() AND status = 'active'"
        ),
        {"g": group_id},
    )
    return bool(getattr(result, "rowcount", 0))
