"""The ``report_exports`` table (migration 0023).

Row-level security shows the caller only their own exports in the workspace in
context, and the guard trigger sets every server-owned value: the requester,
the object key, the status and the times. Only the worker's build moves an
export on, with ``app.export_build`` on in its transaction.
"""

import uuid
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

_COLUMNS = (
    "id, workspace_id, requested_by, scope, group_id, format,"
    " (filters->>'from')::date, (filters->>'to')::date,"
    " coalesce((filters->>'oversight')::boolean, false), status, object_key,"
    " size_bytes, error_code, created_at, finished_at, expires_at"
)


@dataclass(frozen=True, slots=True)
class ExportRow:
    id: uuid.UUID
    workspace_id: uuid.UUID
    requested_by: uuid.UUID
    scope: str
    group_id: uuid.UUID | None
    format: str
    date_from: date
    date_to: date
    oversight: bool
    status: str
    object_key: str
    size_bytes: int | None
    error_code: str | None
    created_at: datetime
    finished_at: datetime | None
    expires_at: datetime | None


async def lock_requests(session: AsyncSession) -> None:
    """Serialise the caller's export requests until this transaction ends, so the
    open-export cap holds under concurrent requests."""
    await session.execute(
        text(
            "SELECT pg_advisory_xact_lock(hashtextextended("
            "'qrza.exports:' || app.current_user_id()::text, 0))"
        )
    )


async def count_open(session: AsyncSession, minutes: int) -> int:
    """The caller's exports in this workspace queued or running, made in the last
    ``minutes``."""
    result = await session.execute(
        text(
            "SELECT count(*) FROM report_exports WHERE requested_by = app.current_user_id()"
            " AND status IN ('queued', 'running')"
            " AND created_at > now() - make_interval(mins => :minutes)"
        ),
        {"minutes": minutes},
    )
    return int(result.scalar_one())


async def insert(
    session: AsyncSession,
    *,
    scope: str,
    group_id: uuid.UUID | None,
    file_format: str,
    date_from: date,
    date_to: date,
    oversight: bool,
) -> ExportRow:
    row = (
        await session.execute(
            text(
                # The guard sets the requester, key, status and times.
                "INSERT INTO report_exports (workspace_id, scope, group_id, format, filters)"  # noqa: S608
                " VALUES (app.current_workspace(), :scope, :group, :format,"
                " jsonb_build_object('from', CAST(:from AS date), 'to', CAST(:to AS date),"
                " 'oversight', CAST(:oversight AS boolean)))"
                f" RETURNING {_COLUMNS}"
            ),
            {
                "scope": scope,
                "group": group_id,
                "format": file_format,
                "from": date_from,
                "to": date_to,
                "oversight": oversight,
            },
        )
    ).one()
    return ExportRow(*row)


async def get(
    session: AsyncSession, export_id: uuid.UUID, *, lock: bool = False
) -> ExportRow | None:
    suffix = " FOR UPDATE" if lock else ""
    row = (
        await session.execute(
            text(f"SELECT {_COLUMNS} FROM report_exports WHERE id = :id{suffix}"),  # noqa: S608
            {"id": export_id},
        )
    ).first()
    return ExportRow(*row) if row else None


async def caller_role(session: AsyncSession) -> str | None:
    """The caller's role in the workspace in context; None unless an active member."""
    result = await session.execute(text("SELECT app.member_role(app.current_workspace())"))
    role: str | None = result.scalar_one()
    return role


async def _move(session: AsyncSession, export_id: uuid.UUID, sql: str, **params: Any) -> bool:
    # The guard admits a move only with this on in the transaction, which only
    # the worker's build sets.
    await session.execute(text("SELECT set_config('app.export_build', 'on', true)"))
    result = await session.execute(text(sql), {"id": export_id, **params})
    return result.first() is not None


async def mark_running(session: AsyncSession, export_id: uuid.UUID) -> bool:
    return await _move(
        session,
        export_id,
        "UPDATE report_exports SET status = 'running'"
        " WHERE id = :id AND status = 'queued' RETURNING id",
    )


async def mark_ready(session: AsyncSession, export_id: uuid.UUID, size: int) -> bool:
    return await _move(
        session,
        export_id,
        "UPDATE report_exports SET status = 'ready', size_bytes = :size"
        " WHERE id = :id AND status = 'running' RETURNING id",
        size=size,
    )


async def mark_failed(session: AsyncSession, export_id: uuid.UUID, code: str) -> bool:
    return await _move(
        session,
        export_id,
        "UPDATE report_exports SET status = 'failed', error_code = :code"
        " WHERE id = :id AND status IN ('queued', 'running') RETURNING id",
        code=code,
    )
