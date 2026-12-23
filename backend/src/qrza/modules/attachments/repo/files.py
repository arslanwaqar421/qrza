"""The ``files`` table (migration 0019).

Row-level security shows the caller only files they may read (their own
uploads in the workspace in context, and files attached to an expense or
settlement they can see, migration 0020), and the guard trigger sets every
server-owned value: the uploader, the object key, the status and the times.
"""

import uuid
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

_COLUMNS = (
    "id, workspace_id, uploader_id, purpose, content_type, size_bytes, object_key, status,"
    " upload_expires_at, upload_expires_at <= now() AS expired"
)


@dataclass(frozen=True, slots=True)
class FileRow:
    id: uuid.UUID
    workspace_id: uuid.UUID
    uploader_id: uuid.UUID
    purpose: str
    content_type: str
    size_bytes: int
    object_key: str
    status: str
    upload_expires_at: datetime
    expired: bool


async def lock_uploads(session: AsyncSession) -> None:
    """Serialise the caller's upload requests until this transaction ends, so the
    pending-upload cap holds under concurrent requests."""
    await session.execute(
        text(
            "SELECT pg_advisory_xact_lock(hashtextextended("
            "'qrza.uploads:' || app.current_user_id()::text, 0))"
        )
    )


async def lock_workspace_uploads(session: AsyncSession) -> None:
    """Serialise upload requests in the workspace in context until this
    transaction ends, so its storage quota holds under concurrent requests.
    Taken after ``lock_uploads``, always in that order."""
    await session.execute(
        text(
            "SELECT pg_advisory_xact_lock(hashtextextended("
            "'qrza.uploads.workspace:' || app.current_workspace()::text, 0))"
        )
    )


async def lock_check(session: AsyncSession, file_id: uuid.UUID) -> None:
    """Serialise checks of one file until this transaction ends, so two checks of
    it (a retry and a re-queued one) never copy, delete or record at once."""
    await session.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended('qrza.file_check:' || :id, 0))"),
        {"id": str(file_id)},
    )


async def workspace_writable(session: AsyncSession) -> bool:
    """Whether the workspace in context is active (not archived)."""
    result = await session.execute(
        text("SELECT app.workspace_is_writable(app.current_workspace())")
    )
    return bool(result.scalar_one())


async def workspace_bytes(session: AsyncSession) -> int:
    """Bytes the workspace in context holds in files that count against its quota:
    uploaded, ready, or pending with the upload window still open."""
    result = await session.execute(text("SELECT app.workspace_file_bytes()"))
    return int(result.scalar_one() or 0)


async def caller_role(session: AsyncSession) -> str | None:
    """The caller's role in the workspace in context; None unless an active member."""
    result = await session.execute(text("SELECT app.member_role(app.current_workspace())"))
    role: str | None = result.scalar_one()
    return role


async def count_pending(session: AsyncSession) -> int:
    """The caller's uploads in this workspace still waiting for their bytes."""
    result = await session.execute(
        text(
            "SELECT count(*) FROM files WHERE uploader_id = app.current_user_id()"
            " AND status = 'pending' AND upload_expires_at > now()"
        )
    )
    return int(result.scalar_one())


async def insert(
    session: AsyncSession, *, purpose: str, content_type: str, size_bytes: int
) -> FileRow:
    row = (
        await session.execute(
            text(
                # The guard sets the uploader, key, status and times.
                "INSERT INTO files (workspace_id, purpose, content_type, size_bytes)"  # noqa: S608
                " VALUES (app.current_workspace(), :purpose, :type, :size)"
                f" RETURNING {_COLUMNS}"
            ),
            {"purpose": purpose, "type": content_type, "size": size_bytes},
        )
    ).one()
    return FileRow(*row)


async def get(session: AsyncSession, file_id: uuid.UUID, *, lock: bool = False) -> FileRow | None:
    suffix = " FOR UPDATE" if lock else ""
    row = (
        await session.execute(
            text(f"SELECT {_COLUMNS} FROM files WHERE id = :id{suffix}"),  # noqa: S608
            {"id": file_id},
        )
    ).first()
    return FileRow(*row) if row else None


async def group_of(session: AsyncSession, file_id: uuid.UUID) -> uuid.UUID | None:
    """The group of the expense or settlement the file is attached to, as far as
    the caller can see it."""
    found = (
        await session.execute(
            text(
                "SELECT coalesce("
                "(SELECT e.group_id FROM expense_attachments a"
                " JOIN expenses e ON e.id = a.expense_id WHERE a.file_id = :id),"
                "(SELECT s.group_id FROM settlement_attachments a"
                " JOIN settlements s ON s.id = a.settlement_id WHERE a.file_id = :id))"
            ),
            {"id": file_id},
        )
    ).scalar_one_or_none()
    return found if isinstance(found, uuid.UUID) else None


async def mark_uploaded(session: AsyncSession, file_id: uuid.UUID) -> None:
    await session.execute(
        text("UPDATE files SET status = 'uploaded' WHERE id = :id AND status = 'pending'"),
        {"id": file_id},
    )


async def mark_checked(
    session: AsyncSession, file_id: uuid.UUID, *, sha256: bytes | None, actual_size: int | None
) -> bool:
    """Record the worker's verdict on an uploaded file: ready, with the SHA-256 of
    its clean copy, or quarantined (``sha256`` None). The guard admits this move
    only with ``app.file_check`` on in the transaction, which nothing else sets."""
    await session.execute(text("SELECT set_config('app.file_check', 'on', true)"))
    result = await session.execute(
        text(
            "UPDATE files SET status = :status, actual_size_bytes = :size, sha256 = :sha256"
            " WHERE id = :id AND status = 'uploaded' RETURNING id"
        ),
        {
            "id": file_id,
            "status": "quarantined" if sha256 is None else "ready",
            "size": actual_size,
            "sha256": sha256,
        },
    )
    return result.first() is not None
