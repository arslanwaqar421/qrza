"""Reads and writes of ``group_participants``, under row-level security, always
in the current workspace.

Names come from ``app.group_profiles`` and ``app.group_roster``, which show only
id, display name and derived role of a group's active participants to someone
who can see the group; nothing here reads an email. A member participant counts
while they are still an active member of the workspace, as in
``app.is_group_participant``.
"""

import uuid
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from qrza.core.paging import KeyShape, KeyValue, after_key, after_params

# The role is derived the way app.is_group_manager decides it: Owners and Admins,
# and the creator while they may still record expenses (never as a Viewer).
_MANAGER = "(m.role IN ('owner', 'admin') OR (m.role = 'member' AND g.created_by = p.user_id))"

# app.group_roster names the active participants and derives their role for
# anyone who can see the group, external participants included (who read no
# workspace_members row); the rest comes from the caller's own view.
_SELECT = (
    "SELECT p.user_id, r.display_name, r.role, p.status, p.joined_at,"
    " app.user_is_deactivated(p.user_id) AS deactivated,"
    " app.user_avatar(p.user_id) AS avatar_id"
    " FROM group_participants p"
    " JOIN app.group_roster(:g) r ON r.user_id = p.user_id"
    " WHERE p.group_id = :g AND p.workspace_id = app.current_workspace()"
    " AND p.status = 'active'"
)


@dataclass(frozen=True, slots=True)
class ParticipantRow:
    user_id: uuid.UUID
    display_name: str
    role: str
    status: str
    joined_at: datetime
    deactivated: bool
    avatar_id: uuid.UUID | None


def _participant(row: Any) -> ParticipantRow:
    return ParticipantRow(
        user_id=row.user_id,
        display_name=row.display_name,
        role=row.role,
        status=row.status,
        joined_at=row.joined_at,
        deactivated=bool(row.deactivated),
        avatar_id=row.avatar_id,
    )


_SORT = ("p.joined_at", "p.user_id")
#: The cursor key of ``list_active``, in ``_SORT`` order.
LIST_KEY: KeyShape = (datetime, uuid.UUID)


def list_key(row: ParticipantRow) -> tuple[datetime, uuid.UUID]:
    return (row.joined_at, row.user_id)


async def list_active(
    session: AsyncSession,
    group_id: uuid.UUID,
    limit: int,
    after: tuple[KeyValue, ...] | None = None,
) -> list[ParticipantRow]:
    """``limit`` participants, first to join first, after the ``LIST_KEY`` key
    ``after`` when given."""
    sql = _SELECT
    params: dict[str, Any] = {"g": group_id, "limit": limit}
    if after is not None:
        sql += " AND " + after_key(_SORT, descending=False)
        params.update(after_params(after))
    rows = await session.execute(
        text(f"{sql} ORDER BY p.joined_at, p.user_id LIMIT :limit"), params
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


async def kind_of(session: AsyncSession, group_id: uuid.UUID, user_id: uuid.UUID) -> str | None:
    """The person's participant type in the group ('member', 'external'), or None
    when the caller sees no participation of theirs."""
    kind = (
        await session.execute(
            text(
                "SELECT participant_type FROM group_participants"
                " WHERE group_id = :g AND user_id = :u AND workspace_id = app.current_workspace()"
            ),
            {"g": group_id, "u": user_id},
        )
    ).scalar_one_or_none()
    return str(kind) if kind is not None else None


async def is_active_member(session: AsyncSession, user_id: uuid.UUID) -> bool:
    """The person is an active member of the current workspace."""
    found = (
        await session.execute(
            text("SELECT app.is_active_member(app.current_workspace(), :u)"), {"u": user_id}
        )
    ).scalar_one()
    return bool(found)


async def is_deactivated(session: AsyncSession, user_id: uuid.UUID) -> bool:
    """The person's account is deactivated (false for anyone outside the workspace)."""
    found = (
        await session.execute(text("SELECT app.user_is_deactivated(:u)"), {"u": user_id})
    ).scalar_one()
    return bool(found)


async def deactivated_among(session: AsyncSession, user_ids: list[uuid.UUID]) -> set[uuid.UUID]:
    """Those of ``user_ids`` whose accounts are deactivated (outside the workspace: none)."""
    if not user_ids:
        return set()
    rows = await session.execute(
        text("SELECT u FROM unnest(CAST(:ids AS uuid[])) AS u WHERE app.user_is_deactivated(u)"),
        {"ids": user_ids},
    )
    return {row.u for row in rows}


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


async def add_external(session: AsyncSession, group_id: uuid.UUID, inviter: uuid.UUID) -> None:
    """Add the caller as an external participant, invited by ``inviter``; the
    database allows it only in the transaction that accepted that invitation."""
    await session.execute(
        text(
            "INSERT INTO group_participants (workspace_id, group_id, user_id, participant_type,"
            " added_by, joined_via) VALUES (app.current_workspace(), :g, app.current_user_id(),"
            " 'external', :by, 'invitation')"
        ),
        {"g": group_id, "by": inviter},
    )


async def reactivate(session: AsyncSession, group_id: uuid.UUID, user_id: uuid.UUID) -> bool:
    """Bring back someone who left or was removed (the database clears removed_at).

    The row keeps its first joined_at, added_by and joined_via: participant
    history is immutable. Who brought them back, and when, is for the audit log,
    which will record every rejoin (deferred until the audit module lands).
    """
    result = await session.execute(
        text(
            "UPDATE group_participants SET status = 'active'"
            " WHERE group_id = :g AND user_id = :u AND workspace_id = app.current_workspace()"
            " AND status <> 'active'"
        ),
        {"g": group_id, "u": user_id},
    )
    return bool(getattr(result, "rowcount", 0))


async def rejoin_as_external(session: AsyncSession, group_id: uuid.UUID) -> bool:
    """Bring the caller back as an external participant over their participation that
    ended with their workspace membership; the database allows it only in the
    transaction that accepted their invitation to the group, and keeps the rest of
    the row's history."""
    result = await session.execute(
        text(
            "UPDATE group_participants SET status = 'active', participant_type = 'external'"
            " WHERE group_id = :g AND user_id = app.current_user_id()"
            " AND workspace_id = app.current_workspace()"
            " AND participant_type = 'member' AND status <> 'active'"
        ),
        {"g": group_id},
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


async def member_role(session: AsyncSession, user_id: uuid.UUID) -> str | None:
    """The person's role in the current workspace while they are an active member."""
    role = (
        await session.execute(
            text(
                "SELECT role FROM workspace_members WHERE workspace_id = app.current_workspace()"
                " AND user_id = :u AND status = 'active'"
            ),
            {"u": user_id},
        )
    ).scalar_one_or_none()
    return str(role) if role is not None else None


async def other_manager_exists(
    session: AsyncSession, group_id: uuid.UUID, user_id: uuid.UUID
) -> bool:
    """Someone besides this person still manages the group."""
    found = (
        await session.execute(
            text(
                "SELECT EXISTS (SELECT 1 FROM group_participants p"  # noqa: S608 - fixed SQL
                " JOIN groups g ON g.id = p.group_id"
                " JOIN workspace_members m ON m.workspace_id = p.workspace_id"
                "  AND m.user_id = p.user_id AND m.status = 'active'"
                " WHERE p.group_id = :g AND p.workspace_id = app.current_workspace()"
                f" AND p.status = 'active' AND p.user_id <> :u AND {_MANAGER})"
            ),
            {"g": group_id, "u": user_id},
        )
    ).scalar_one()
    return bool(found)


async def profiles(session: AsyncSession, group_id: uuid.UUID) -> dict[uuid.UUID, str]:
    """Display names of the group's active participants, for a caller who can see it."""
    rows = await session.execute(
        text("SELECT user_id, display_name FROM app.group_profiles(:g)"), {"g": group_id}
    )
    return {row.user_id: row.display_name for row in rows}
