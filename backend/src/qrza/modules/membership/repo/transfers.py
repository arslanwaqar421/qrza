"""Reads and writes of ``ownership_transfers``, under row-level security, always in
the current workspace.

Only the Owner and a transfer's target see it. A name is None when that person
is no longer an active member, since co-members' profiles are visible only
between active members.
"""

import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

_SELECT = (
    "SELECT t.id, t.workspace_id, t.from_user_id, f.display_name AS from_name,"
    " t.to_user_id, d.display_name AS to_name, t.status, t.expires_at, t.created_at,"
    " t.responded_at"
    " FROM ownership_transfers t"
    " LEFT JOIN users f ON f.id = t.from_user_id"
    " LEFT JOIN users d ON d.id = t.to_user_id"
    " WHERE t.workspace_id = app.current_workspace()"
)


@dataclass(frozen=True, slots=True)
class TransferRow:
    id: uuid.UUID
    workspace_id: uuid.UUID
    from_user_id: uuid.UUID
    from_name: str | None
    to_user_id: uuid.UUID
    to_name: str | None
    status: str
    expires_at: datetime
    created_at: datetime
    responded_at: datetime | None


def _transfer(row: Any) -> TransferRow:
    return TransferRow(
        id=row.id,
        workspace_id=row.workspace_id,
        from_user_id=row.from_user_id,
        from_name=row.from_name,
        to_user_id=row.to_user_id,
        to_name=row.to_name,
        status=row.status,
        expires_at=row.expires_at,
        created_at=row.created_at,
        responded_at=row.responded_at,
    )


async def get(session: AsyncSession, transfer_id: uuid.UUID) -> TransferRow | None:
    row = (
        await session.execute(text(f"{_SELECT} AND t.id = :id"), {"id": transfer_id})
    ).one_or_none()
    return _transfer(row) if row is not None else None


async def pending(session: AsyncSession) -> TransferRow | None:
    """The workspace's pending transfer, expired or not, if the caller may see it."""
    row = (await session.execute(text(f"{_SELECT} AND t.status = 'pending'"))).one_or_none()
    return _transfer(row) if row is not None else None


async def expire(session: AsyncSession, transfer_id: uuid.UUID) -> None:
    """Mark a pending transfer past its expiry as expired."""
    await session.execute(
        text(
            "UPDATE ownership_transfers SET status = 'expired'"
            " WHERE id = :id AND workspace_id = app.current_workspace()"
            " AND status = 'pending' AND expires_at <= now()"
        ),
        {"id": transfer_id},
    )


async def insert(
    session: AsyncSession, transfer_id: uuid.UUID, to_user_id: uuid.UUID, expires_in: timedelta
) -> None:
    """Offer the current workspace to ``to_user_id``, expiring ``expires_in`` after
    the database's now(), the clock its guard checks the lifetime against (the
    database stamps the rest)."""
    await session.execute(
        text(
            "INSERT INTO ownership_transfers (id, workspace_id, from_user_id, to_user_id,"
            " expires_at) VALUES (:id, app.current_workspace(), app.current_user_id(), :to,"
            " now() + CAST(:expires_in AS interval))"
        ),
        {"id": transfer_id, "to": to_user_id, "expires_in": expires_in},
    )


async def respond(session: AsyncSession, transfer_id: uuid.UUID, status: str) -> bool:
    """End a pending, unexpired transfer as accepted, declined or cancelled; False
    when it is no longer pending (the database stamps responded_at)."""
    result = await session.execute(
        text(
            "UPDATE ownership_transfers SET status = :status"
            " WHERE id = :id AND workspace_id = app.current_workspace()"
            " AND status = 'pending' AND expires_at > now()"
        ),
        {"id": transfer_id, "status": status},
    )
    return bool(getattr(result, "rowcount", 0))
