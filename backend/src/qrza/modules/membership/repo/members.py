"""Reads and writes of ``workspace_members``, under row-level security, always in
the current workspace (``app.current_workspace()``).

Co-members' profiles show only ``id`` and ``display_name``; nothing here reads
another user's email.
"""

import uuid
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from qrza.core.paging import KeyShape, KeyValue, after_key, after_params

_SELECT = (
    "SELECT m.user_id, u.display_name, m.role, m.status, m.joined_at,"
    " app.user_is_deactivated(m.user_id) AS deactivated,"
    " app.user_avatar(m.user_id) AS avatar_id"
    " FROM workspace_members m JOIN users u ON u.id = m.user_id"
    " WHERE m.workspace_id = app.current_workspace() AND m.status = 'active'"
)


@dataclass(frozen=True, slots=True)
class MemberRow:
    user_id: uuid.UUID
    display_name: str
    role: str
    status: str
    joined_at: datetime
    deactivated: bool
    avatar_id: uuid.UUID | None


@dataclass(frozen=True, slots=True)
class OwnMembership:
    role: str
    status: str


def _member(row: Any) -> MemberRow:
    return MemberRow(
        user_id=row.user_id,
        display_name=row.display_name,
        role=row.role,
        status=row.status,
        joined_at=row.joined_at,
        deactivated=bool(row.deactivated),
        avatar_id=row.avatar_id,
    )


def _like_pattern(search: str) -> str:
    """``search`` anywhere in the text, its LIKE wildcards taken literally."""
    escaped = search.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{escaped}%"


_SORT = ("m.joined_at", "m.user_id")
#: The cursor key of ``list_active``, in ``_SORT`` order.
LIST_KEY: KeyShape = (datetime, uuid.UUID)


def list_key(row: MemberRow) -> tuple[datetime, uuid.UUID]:
    return (row.joined_at, row.user_id)


async def list_active(
    session: AsyncSession,
    limit: int,
    after: tuple[KeyValue, ...] | None = None,
    *,
    search: str | None = None,
    role: str | None = None,
    hide_deactivated: bool = False,
) -> list[MemberRow]:
    """Active members in join order, after the ``LIST_KEY`` key ``after`` when
    given; ``search`` matches part of the display name (any case) and ``role``
    keeps one role, each only when given; ``hide_deactivated`` leaves out
    people whose accounts are deactivated."""
    sql = _SELECT
    params: dict[str, Any] = {"limit": limit}
    if after is not None:
        sql += " AND " + after_key(_SORT, descending=False)
        params.update(after_params(after))
    if search is not None:
        sql += " AND u.display_name ILIKE :pattern ESCAPE '\\'"
        params["pattern"] = _like_pattern(search)
    if hide_deactivated:
        sql += " AND NOT app.user_is_deactivated(m.user_id)"
    if role is not None:
        sql += " AND m.role = :role"
        params["role"] = role
    rows = await session.execute(
        text(sql + " ORDER BY m.joined_at, m.user_id LIMIT :limit"), params
    )
    return [_member(row) for row in rows]


async def get_active(session: AsyncSession, user_id: uuid.UUID) -> MemberRow | None:
    row = (
        await session.execute(text(f"{_SELECT} AND m.user_id = :u"), {"u": user_id})
    ).one_or_none()
    return _member(row) if row is not None else None


async def set_role(session: AsyncSession, user_id: uuid.UUID, role: str) -> bool:
    result = await session.execute(
        text(
            "UPDATE workspace_members SET role = :role"
            " WHERE workspace_id = app.current_workspace() AND user_id = :u"
            " AND status = 'active'"
        ),
        {"u": user_id, "role": role},
    )
    return bool(getattr(result, "rowcount", 0))


async def end(session: AsyncSession, user_id: uuid.UUID, status: str) -> bool:
    """End an active membership as 'left' or 'removed'."""
    result = await session.execute(
        text(
            "UPDATE workspace_members SET status = :status, left_at = now()"
            " WHERE workspace_id = app.current_workspace() AND user_id = :u"
            " AND status = 'active'"
        ),
        {"u": user_id, "status": status},
    )
    return bool(getattr(result, "rowcount", 0))


async def own(session: AsyncSession) -> OwnMembership | None:
    """The caller's own membership row in the current workspace, ended or not."""
    row = (
        await session.execute(
            text(
                "SELECT role, status FROM workspace_members"
                " WHERE workspace_id = app.current_workspace()"
                " AND user_id = app.current_user_id()"
            )
        )
    ).one_or_none()
    return OwnMembership(role=row.role, status=row.status) if row is not None else None


async def join(session: AsyncSession, role: str, via: str, inviter: uuid.UUID) -> None:
    await session.execute(
        text(
            "INSERT INTO workspace_members (workspace_id, user_id, role, joined_via, invited_by)"
            " VALUES (app.current_workspace(), app.current_user_id(), :role, :via, :by)"
        ),
        {"role": role, "via": via, "by": inviter},
    )


async def rejoin(session: AsyncSession, role: str, via: str, inviter: uuid.UUID) -> bool:
    """Bring the caller's ended membership back (the database stamps joined_at)."""
    result = await session.execute(
        text(
            "UPDATE workspace_members SET status = 'active', left_at = NULL, role = :role,"
            " joined_via = :via, invited_by = :by"
            " WHERE workspace_id = app.current_workspace() AND user_id = app.current_user_id()"
            " AND status <> 'active'"
        ),
        {"role": role, "via": via, "by": inviter},
    )
    return bool(getattr(result, "rowcount", 0))
