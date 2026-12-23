"""Reads and writes of ``categories``: the system categories (no workspace) and
the current workspace's own, under row-level security."""

import uuid
from dataclasses import dataclass
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from qrza.core.paging import KeyShape, KeyValue, after_key_first_descending, after_params

_SELECT = (
    "SELECT c.id, c.name, c.icon, c.color, c.workspace_id IS NULL AS system FROM categories c"
    " WHERE c.status = 'active'"
    " AND (c.workspace_id IS NULL OR c.workspace_id = app.current_workspace())"
)


@dataclass(frozen=True, slots=True)
class CategoryRow:
    id: uuid.UUID
    name: str
    icon: str
    color: str
    system: bool


def _category(row: Any) -> CategoryRow:
    return CategoryRow(
        id=row.id, name=row.name, icon=row.icon, color=row.color, system=bool(row.system)
    )


_SORT = ("(c.workspace_id IS NULL)", "lower(c.name)", "c.id")
# The cursor keeps the name as stored; the database lowers it as it sorts.
_MARKS = (":after_0", "lower(:after_1)", ":after_2")
#: The cursor key of ``list_active``, in ``_SORT`` order.
LIST_KEY: KeyShape = (bool, str, uuid.UUID)


def list_key(row: CategoryRow) -> tuple[bool, str, uuid.UUID]:
    return (row.system, row.name, row.id)


async def list_active(
    session: AsyncSession, limit: int, after: tuple[KeyValue, ...] | None = None
) -> list[CategoryRow]:
    """System categories first, then the workspace's own, each by name; ``limit``
    of them after the ``LIST_KEY`` key ``after`` when given."""
    sql = _SELECT
    params: dict[str, Any] = {"limit": limit}
    if after is not None:
        sql += " AND " + after_key_first_descending(_SORT, marks=_MARKS)
        params.update(after_params(after))
    rows = await session.execute(
        text(f"{sql} ORDER BY system DESC, lower(c.name), c.id LIMIT :limit"), params
    )
    return [_category(row) for row in rows]


async def get(session: AsyncSession, category_id: uuid.UUID) -> CategoryRow | None:
    row = (
        await session.execute(text(f"{_SELECT} AND c.id = :id"), {"id": category_id})
    ).one_or_none()
    return _category(row) if row is not None else None


async def name_taken(session: AsyncSession, name: str) -> bool:
    """A live system or workspace category already has this name, in any case,
    compared NFKC-normalised as the unique index does."""
    found = (
        await session.execute(
            text(
                f"SELECT EXISTS ({_SELECT}"
                " AND lower(normalize(c.name, NFKC)) = lower(normalize(:name, NFKC)))"
            ),
            {"name": name},
        )
    ).scalar_one()
    return bool(found)


async def insert(
    session: AsyncSession, category_id: uuid.UUID, name: str, icon: str, color: str
) -> None:
    await session.execute(
        text(
            "INSERT INTO categories (id, workspace_id, name, icon, color, created_by)"
            " VALUES (:id, app.current_workspace(), :name, :icon, :color, app.current_user_id())"
        ),
        {"id": category_id, "name": name, "icon": icon, "color": color},
    )
