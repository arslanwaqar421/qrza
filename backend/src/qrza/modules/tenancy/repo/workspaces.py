"""Reads and writes of workspaces, under row-level security.

Every function runs in the caller's transaction and tenant context. A workspace
is visible to its active members; ``app.member_role`` gives the caller's role.
"""

import uuid
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from qrza.core.paging import KeyShape, KeyValue, after_key_first_descending, after_params

_COLUMNS = (
    "w.id, w.type, w.name, w.description, w.base_currency, w.settlement_policy,"
    " w.oversight_enabled, w.status, w.archived_at, w.version, w.created_at, w.updated_at,"
    " w.logo_file_id AS logo_id, app.member_role(w.id) AS role,"
    " app.workspace_currency_locked(w.id) AS currency_locked"
)

# The only columns PATCH may set, mapped to fixed SQL.
_UPDATABLE = {
    "name": "name = :name",
    "description": "description = :description",
    "base_currency": "base_currency = :base_currency",
    "settlement_policy": "settlement_policy = :settlement_policy",
    # The database also refuses it from anyone but the Owner.
    "oversight_enabled": "oversight_enabled = :oversight_enabled",
}


@dataclass(frozen=True, slots=True)
class WorkspaceRow:
    """A workspace and the caller's role in it."""

    id: uuid.UUID
    type: str
    name: str
    description: str | None
    base_currency: str
    settlement_policy: str
    oversight_enabled: bool
    status: str
    archived_at: datetime | None
    version: int
    created_at: datetime
    updated_at: datetime
    role: str
    currency_locked: bool
    logo_id: uuid.UUID | None


def _workspace(row: Any) -> WorkspaceRow:
    return WorkspaceRow(
        id=row.id,
        type=row.type,
        name=row.name,
        description=row.description,
        base_currency=row.base_currency,
        settlement_policy=row.settlement_policy,
        oversight_enabled=row.oversight_enabled,
        status=row.status,
        archived_at=row.archived_at,
        version=row.version,
        created_at=row.created_at,
        updated_at=row.updated_at,
        role=row.role,
        currency_locked=row.currency_locked,
        logo_id=row.logo_id,
    )


async def member_role(session: AsyncSession, workspace_id: uuid.UUID) -> str | None:
    """The caller's role in the workspace, or None when not an active member."""
    role = (
        await session.execute(text("SELECT app.member_role(:ws)"), {"ws": workspace_id})
    ).scalar_one()
    return str(role) if role is not None else None


async def currency(session: AsyncSession) -> str | None:
    """The base currency of the workspace in context, for its members and guests."""
    found = (await session.execute(text("SELECT app.workspace_currency()"))).scalar_one()
    return str(found) if found is not None else None


_SORT = ("(w.type = 'personal')", "w.created_at", "w.id")
#: The cursor key of ``list_mine``, in ``_SORT`` order.
LIST_KEY: KeyShape = (bool, datetime, uuid.UUID)


def list_key(row: WorkspaceRow) -> tuple[bool, datetime, uuid.UUID]:
    return (row.type == "personal", row.created_at, row.id)


async def list_mine(
    session: AsyncSession, limit: int, after: tuple[KeyValue, ...] | None = None
) -> list[WorkspaceRow]:
    """``limit`` of the caller's workspaces, the personal one first, then oldest
    first, after the ``LIST_KEY`` key ``after`` when given."""
    keyset = ""
    params: dict[str, Any] = {"limit": limit}
    if after is not None:
        keyset = " AND " + after_key_first_descending(_SORT)
        params.update(after_params(after))
    rows = await session.execute(
        text(
            f"SELECT {_COLUMNS} FROM workspaces w"  # noqa: S608 - fixed column list
            " JOIN workspace_members m ON m.workspace_id = w.id"
            f" WHERE m.user_id = app.current_user_id() AND m.status = 'active'{keyset}"
            " ORDER BY w.type = 'personal' DESC, w.created_at, w.id"
            " LIMIT :limit"
        ),
        params,
    )
    return [_workspace(row) for row in rows]


async def get(session: AsyncSession, workspace_id: uuid.UUID) -> WorkspaceRow | None:
    row = (
        await session.execute(
            text(
                f"SELECT {_COLUMNS} FROM workspaces w"  # noqa: S608 - fixed column list
                " WHERE w.id = :ws AND app.member_role(w.id) IS NOT NULL"
            ),
            {"ws": workspace_id},
        )
    ).one_or_none()
    return _workspace(row) if row is not None else None


async def insert_organization(
    session: AsyncSession,
    workspace_id: uuid.UUID,
    *,
    name: str,
    description: str | None,
    base_currency: str,
    settlement_policy: str,
) -> None:
    """An organization workspace with the caller as its Owner."""
    await session.execute(
        text(
            "INSERT INTO workspaces (id, type, name, description, base_currency,"
            " settlement_policy, owner_user_id, created_by) VALUES (:id, 'organization',"
            " :name, :description, :currency, :policy, app.current_user_id(),"
            " app.current_user_id())"
        ),
        {
            "id": workspace_id,
            "name": name,
            "description": description,
            "currency": base_currency,
            "policy": settlement_policy,
        },
    )
    await session.execute(
        text(
            "INSERT INTO workspace_members (workspace_id, user_id, role, joined_via)"
            " VALUES (:ws, app.current_user_id(), 'owner', 'created')"
        ),
        {"ws": workspace_id},
    )


async def update(
    session: AsyncSession, workspace_id: uuid.UUID, changes: Mapping[str, str | bool | None]
) -> bool:
    """Apply changes to the current workspace; False when no row could be updated."""
    assignments = [_UPDATABLE[column] for column in changes]
    result = await session.execute(
        text(
            f"UPDATE workspaces SET {', '.join(assignments)}, version = version + 1"  # noqa: S608
            " WHERE id = :ws AND id = app.current_workspace()"
        ),
        {"ws": workspace_id, **changes},
    )
    return bool(getattr(result, "rowcount", 0))


async def archive(session: AsyncSession, workspace_id: uuid.UUID) -> bool:
    result = await session.execute(
        text(
            "UPDATE workspaces SET status = 'archived', archived_at = now(),"
            " archived_by = app.current_user_id(), version = version + 1"
            " WHERE id = :ws AND id = app.current_workspace() AND status = 'active'"
        ),
        {"ws": workspace_id},
    )
    return bool(getattr(result, "rowcount", 0))


async def restore(session: AsyncSession, workspace_id: uuid.UUID) -> bool:
    result = await session.execute(
        text(
            "UPDATE workspaces SET status = 'active', archived_at = NULL,"
            " archived_by = NULL, version = version + 1"
            " WHERE id = :ws AND id = app.current_workspace() AND status = 'archived'"
        ),
        {"ws": workspace_id},
    )
    return bool(getattr(result, "rowcount", 0))


async def set_owner(session: AsyncSession, workspace_id: uuid.UUID, user_id: uuid.UUID) -> bool:
    """Name a new Owner; the database allows it only to finish an ownership transfer."""
    result = await session.execute(
        text(
            "UPDATE workspaces SET owner_user_id = :user, version = version + 1"
            " WHERE id = :ws AND id = app.current_workspace()"
        ),
        {"ws": workspace_id, "user": user_id},
    )
    return bool(getattr(result, "rowcount", 0))
