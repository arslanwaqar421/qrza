"""Reads and writes of ``group_participants``, under row-level security, always
in the current workspace.

Names come from ``app.group_profiles``, which shows only id and display name of
a group's active participants to someone who can see the group; nothing here
reads an email. A member participant counts while they are still an active
member of the workspace, as in ``app.is_group_participant``.
"""

import uuid
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

# The role is derived the way app.is_group_manager decides it.
_SELECT = (
    "SELECT p.user_id, gp.display_name, p.status, p.joined_at,"
    " CASE WHEN p.participant_type = 'external' THEN 'external'"
    "      WHEN g.created_by = p.user_id OR m.role IN ('owner', 'admin') THEN 'manager'"
    "      ELSE m.role END AS role"
    " FROM group_participants p"
    " JOIN groups g ON g.id = p.group_id"
    " JOIN app.group_profiles(:g) gp ON gp.user_id = p.user_id"
    " LEFT JOIN workspace_members m ON m.workspace_id = p.workspace_id"
    "  AND m.user_id = p.user_id AND m.status = 'active'"
    " WHERE p.group_id = :g AND p.workspace_id = app.current_workspace()"
    " AND p.status = 'active' AND (p.participant_type = 'external' OR m.user_id IS NOT NULL)"
)


@dataclass(frozen=True, slots=True)
class ParticipantRow:
    user_id: uuid.UUID
    display_name: str
    role: str
    status: str
    joined_at: datetime


def _participant(row: Any) -> ParticipantRow:
    return ParticipantRow(
        user_id=row.user_id,
        display_name=row.display_name,
        role=row.role,
        status=row.status,
        joined_at=row.joined_at,
    )


async def list_active(
    session: AsyncSession, group_id: uuid.UUID, limit: int, offset: int
) -> list[ParticipantRow]:
    rows = await session.execute(
        text(f"{_SELECT} ORDER BY p.joined_at, p.user_id LIMIT :limit OFFSET :offset"),
        {"g": group_id, "limit": limit, "offset": offset},
    )
    return [_participant(row) for row in rows]


async def get_active(
    session: AsyncSession, group_id: uuid.UUID, user_id: uuid.UUID
) -> ParticipantRow | None:
    row = (
        await session.execute(text(f"{_SELECT} AND p.user_id = :u"), {"g": group_id, "u": user_id})
    ).one_or_none()
    return _participant(row) if row is not None else None


async def status_of(session: AsyncSession, group_id: uuid.UUID, user_id: uuid.UUID) -> str | None:
    """The person's participant status in the group ('active', 'left', 'removed'),
    or None when they never took part."""
    status = (
        await session.execute(
            text(
                "SELECT status FROM group_participants"
                " WHERE group_id = :g AND user_id = :u AND workspace_id = app.current_workspace()"
            ),
            {"g": group_id, "u": user_id},
        )
    ).scalar_one_or_none()
    return str(status) if status is not None else None


async def is_active_member(session: AsyncSession, user_id: uuid.UUID) -> bool:
    """The person is an active member of the current workspace."""
    found = (
        await session.execute(
            text("SELECT app.is_active_member(app.current_workspace(), :u)"), {"u": user_id}
        )
    ).scalar_one()
    return bool(found)


async def add(session: AsyncSession, group_id: uuid.UUID, user_id: uuid.UUID) -> None:
    """Add a workspace member directly, as the caller."""
    await session.execute(
        text(
            "INSERT INTO group_participants (workspace_id, group_id, user_id, participant_type,"
            " added_by, joined_via) VALUES (app.current_workspace(), :g, :u, 'member',"
            " app.current_user_id(), 'direct')"
        ),
        {"g": group_id, "u": user_id},
    )


async def reactivate(session: AsyncSession, group_id: uuid.UUID, user_id: uuid.UUID) -> bool:
    """Bring back someone who left or was removed (the database clears removed_at)."""
    result = await session.execute(
        text(
            "UPDATE group_participants SET status = 'active'"
            " WHERE group_id = :g AND user_id = :u AND workspace_id = app.current_workspace()"
            " AND status <> 'active'"
        ),
        {"g": group_id, "u": user_id},
    )
    return bool(getattr(result, "rowcount", 0))


async def end(session: AsyncSession, group_id: uuid.UUID, user_id: uuid.UUID, status: str) -> bool:
    """End an active participation as 'left' or 'removed' (the database stamps removed_at)."""
    result = await session.execute(
        text(
            "UPDATE group_participants SET status = :status"
            " WHERE group_id = :g AND user_id = :u AND workspace_id = app.current_workspace()"
            " AND status = 'active'"
        ),
        {"g": group_id, "u": user_id, "status": status},
    )
    return bool(getattr(result, "rowcount", 0))


async def profiles(session: AsyncSession, group_id: uuid.UUID) -> dict[uuid.UUID, str]:
    """Display names of the group's active participants, for a caller who can see it."""
    rows = await session.execute(
        text("SELECT user_id, display_name FROM app.group_profiles(:g)"), {"g": group_id}
    )
    return {row.user_id: row.display_name for row in rows}
