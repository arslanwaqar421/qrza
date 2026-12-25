"""The ``expense_comments`` table (migration 0021).

Row-level security shows a comment to whoever can see its expense and lets
only its author change it; the guard trigger sets the author and the times and
checks everything else. Names come from ``users`` (co-members of the
workspace), else from ``app.group_profiles`` (co-participants of the group, so
external participants are named too). All values are bound parameters.
"""

import uuid
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from qrza.core.paging import KeyShape, KeyValue, after_key, after_params


@dataclass(frozen=True, slots=True)
class CommentRow:
    id: uuid.UUID
    expense_id: uuid.UUID
    parent_id: uuid.UUID | None
    author_id: uuid.UUID | None  # None once deleted
    author_name: str | None
    author_avatar_id: uuid.UUID | None
    body: str | None
    deleted: bool
    created_at: datetime
    edited_at: datetime | None


# A deleted comment's placeholder names no author.
_SELECT = (
    "SELECT c.id, c.expense_id, c.parent_id,"
    " CASE WHEN c.deleted_at IS NULL THEN c.author_id END AS author_id,"
    " CASE WHEN c.deleted_at IS NULL THEN coalesce(u.display_name,"
    "  (SELECT p.display_name FROM app.group_profiles(e.group_id) p"
    "  WHERE p.user_id = c.author_id)) END AS author_name,"
    " CASE WHEN c.deleted_at IS NULL THEN app.user_avatar(c.author_id) END AS author_avatar_id,"
    " c.body, c.deleted_at IS NOT NULL AS deleted, c.created_at, c.edited_at"
    " FROM expense_comments c JOIN expenses e ON e.id = c.expense_id"
    " LEFT JOIN users u ON u.id = c.author_id"
)


def _row(r: Any) -> CommentRow:
    return CommentRow(
        id=r.id,
        expense_id=r.expense_id,
        parent_id=r.parent_id,
        author_id=r.author_id,
        author_name=r.author_name,
        author_avatar_id=r.author_avatar_id,
        body=r.body,
        deleted=bool(r.deleted),
        created_at=r.created_at,
        edited_at=r.edited_at,
    )


async def expense_group(session: AsyncSession, expense_id: uuid.UUID) -> uuid.UUID | None:
    """The group of the expense, if the caller can see it in the current workspace."""
    rows = await session.execute(
        text(
            "SELECT e.group_id FROM expenses e"
            " WHERE e.id = :e AND e.workspace_id = app.current_workspace()"
        ),
        {"e": expense_id},
    )
    found = rows.scalar_one_or_none()
    return found if isinstance(found, uuid.UUID) else None


_SORT = ("c.created_at", "c.id")
#: The cursor key of ``list_for``, in ``_SORT`` order.
LIST_KEY: KeyShape = (datetime, uuid.UUID)


def list_key(row: CommentRow) -> tuple[datetime, uuid.UUID]:
    return (row.created_at, row.id)


async def list_for(
    session: AsyncSession,
    expense_id: uuid.UUID,
    limit: int,
    after: tuple[KeyValue, ...] | None = None,
) -> list[CommentRow]:
    """Up to ``limit + 1`` comments of the expense, oldest first, after the
    ``LIST_KEY`` key ``after`` when given."""
    sql = _SELECT + " WHERE c.expense_id = :e"
    params: dict[str, Any] = {"e": expense_id, "limit": limit + 1}
    if after is not None:
        sql += " AND " + after_key(_SORT, descending=False)
        params.update(after_params(after))
    rows = await session.execute(text(sql + " ORDER BY c.created_at, c.id LIMIT :limit"), params)
    return [_row(r) for r in rows]


async def one(session: AsyncSession, comment_id: uuid.UUID) -> CommentRow | None:
    row = (
        await session.execute(
            text(_SELECT + " WHERE c.id = :c AND c.workspace_id = app.current_workspace()"),
            {"c": comment_id},
        )
    ).first()
    return _row(row) if row is not None else None


async def insert(
    session: AsyncSession, expense_id: uuid.UUID, parent_id: uuid.UUID | None, body: str
) -> uuid.UUID:
    # The guard sets the author and the times, and checks the expense and the parent.
    result = await session.execute(
        text(
            "INSERT INTO expense_comments (workspace_id, expense_id, author_id, parent_id, body)"
            " VALUES (app.current_workspace(), :e, app.current_user_id(), :p, :b) RETURNING id"
        ),
        {"e": expense_id, "p": parent_id, "b": body},
    )
    return uuid.UUID(str(result.scalar_one()))


async def edit(session: AsyncSession, comment_id: uuid.UUID, body: str) -> bool:
    """False when the policy admits no row."""
    result = await session.execute(
        text("UPDATE expense_comments SET body = :b WHERE id = :c RETURNING id"),
        {"c": comment_id, "b": body},
    )
    return result.first() is not None


async def delete(session: AsyncSession, comment_id: uuid.UUID) -> bool:
    """Soft delete (the guard clears the text); False when the policy admits no row."""
    result = await session.execute(
        text("UPDATE expense_comments SET deleted_at = now() WHERE id = :c RETURNING id"),
        {"c": comment_id},
    )
    return result.first() is not None
