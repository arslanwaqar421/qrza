"""The ``expense_attachments`` and ``settlement_attachments`` tables (migration 0020).

Row-level security shows an attachment to whoever can see its expense or
settlement, and the files joined here to whoever can see an active attachment
of them. The guard triggers check everything else and set who attached it.
"""

import uuid
from dataclasses import dataclass
from datetime import datetime
from typing import Literal

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

Parent = Literal["expense", "settlement"]

# Fixed fragments per parent; only values are bound.
_TABLE = {"expense": "expense_attachments", "settlement": "settlement_attachments"}
_ACTIVE = {"expense": " AND a.detached_at IS NULL", "settlement": ""}


@dataclass(frozen=True, slots=True)
class AttachmentRow:
    file_id: uuid.UUID
    content_type: str
    size_bytes: int
    attached_by: uuid.UUID
    attached_at: datetime


def _select(parent: Parent) -> str:
    return (
        "SELECT a.file_id, f.content_type, coalesce(f.actual_size_bytes, f.size_bytes),"  # noqa: S608
        f" a.attached_by, a.attached_at FROM {_TABLE[parent]} a JOIN files f ON f.id = a.file_id"
        f" WHERE a.{parent}_id = :parent{_ACTIVE[parent]}"
    )


async def active(
    session: AsyncSession, parent: Parent, parent_id: uuid.UUID
) -> list[AttachmentRow]:
    """The record's attachments still attached, oldest first."""
    rows = await session.execute(
        text(_select(parent) + " ORDER BY a.attached_at, a.file_id"), {"parent": parent_id}
    )
    return [AttachmentRow(*r) for r in rows]


async def one(
    session: AsyncSession, parent: Parent, parent_id: uuid.UUID, file_id: uuid.UUID
) -> AttachmentRow | None:
    row = (
        await session.execute(
            text(_select(parent) + " AND a.file_id = :file"),
            {"parent": parent_id, "file": file_id},
        )
    ).first()
    return AttachmentRow(*row) if row else None


async def attach(
    session: AsyncSession, parent: Parent, parent_id: uuid.UUID, file_id: uuid.UUID
) -> None:
    # The guard sets attached_by and attached_at, and checks the file and the record.
    await session.execute(
        text(
            f"INSERT INTO {_TABLE[parent]} (file_id, workspace_id, {parent}_id)"  # noqa: S608
            " VALUES (:file, app.current_workspace(), :parent)"
        ),
        {"file": file_id, "parent": parent_id},
    )


async def detach(session: AsyncSession, expense_id: uuid.UUID, file_id: uuid.UUID) -> bool:
    """Detach one active expense attachment; False when the policy admits no row."""
    result = await session.execute(
        text(
            "UPDATE expense_attachments"
            " SET detached_at = now(), detached_by = app.current_user_id()"
            " WHERE expense_id = :e AND file_id = :f AND detached_at IS NULL RETURNING file_id"
        ),
        {"e": expense_id, "f": file_id},
    )
    return result.first() is not None
