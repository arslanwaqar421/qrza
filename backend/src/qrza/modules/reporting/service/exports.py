"""Report exports as CSV or PDF (API spec 11.3).

1. ``request_export`` checks, as the caller, exactly what the matching report
   would (personal: any member; group: 404 unless they can open the group;
   workspace: Owners and Admins, 403 otherwise; oversight for Owners and Admins
   only, 403 otherwise), allows at most ``MAX_OPEN_EXPORTS`` queued or running
   at once and records the export queued with its resolved period. The route
   queues the build (``qrza.build_export``, ids only) once that has committed.
2. ``build_export`` (the worker) acts as the requester in the export's
   workspace, under their row-level security, and makes the report by calling
   the report use cases themselves, oversight included if it was asked for: if
   the requester can no longer read it (left the workspace, left the group,
   lost the Owner or Admin role), the export fails with ``access_lost``. It
   renders the file, refuses one over ``MAX_EXPORT_BYTES`` (``export_too_large``),
   stores it at the export's server-made key and marks it ready, to expire a day
   later. ``StorageError`` is raised for the caller to retry; the export stays
   running meanwhile, and ``fail_export`` ends it after the last try. An export
   queued or running for over ``OPEN_EXPORT_MINUTES`` is never built: it is
   failed with ``build_timed_out`` instead.
3. ``export_status`` shows the requester (only them: anyone else finds nothing)
   where it is, with a 5-minute download link once ready, until it expires. One
   queued or running for over ``OPEN_EXPORT_MINUTES`` (its worker died or gave
   up without marking it) shows as failed with ``build_timed_out``. Before it
   signs a link it checks again, as at request time, that the caller may still
   read that report: one who lost access since (demoted, left the group, lost
   oversight) sees the export failed with ``access_lost``, and gets no link.

A report statement that runs out of time (``ReportTimeoutError``) fails the
build with ``report_timeout``.

Download links, object keys and report contents are never logged.
"""

import uuid
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from typing import Protocol

from anyio import to_thread
from celery import Celery
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from qrza.core.db import TenantContext, tenant_session
from qrza.core.logging import get_logger
from qrza.core.storage import ObjectStorage
from qrza.modules.groups.public import GroupsError, oversight_reading, visible_group
from qrza.modules.reporting.domain.errors import (
    ExportNotFoundError,
    ReportError,
    ReportForbiddenError,
    ReportTimeoutError,
    TooManyExportsError,
)
from qrza.modules.reporting.domain.exports import (
    ACCESS_LOST,
    BUILD_TIMED_OUT,
    CONTENT_TYPES,
    DOWNLOAD_URL_SECONDS,
    MAX_EXPORT_BYTES,
    MAX_OPEN_EXPORTS,
    OPEN_EXPORT_MINUTES,
    REPORT_TIMEOUT,
    TOO_LARGE,
    Report,
    download_name,
    render,
    report_tables,
)
from qrza.modules.reporting.domain.reports import Period
from qrza.modules.reporting.repo import exports as repo
from qrza.modules.reporting.service import reports
from qrza.modules.tenancy.public import WorkspaceScope

BUILD_TASK = "qrza.build_export"
EXPORT_QUEUE = "reports"
_OPEN = ("queued", "running")

Sessions = async_sessionmaker[AsyncSession]

log = get_logger(__name__)


@dataclass(frozen=True, slots=True)
class ExportAsk:
    scope: str
    file_format: str
    group_id: uuid.UUID | None
    period: Period
    oversight: bool


@dataclass(frozen=True, slots=True)
class ExportJob:
    """What the worker needs to build one export: ids only."""

    export_id: uuid.UUID
    user_id: uuid.UUID
    workspace_id: uuid.UUID


@dataclass(frozen=True, slots=True)
class ExportStatus:
    id: uuid.UUID
    scope: str
    format: str
    # As stored; "expired" once a ready file is gone, "failed" once an open one
    # timed out.
    status: str
    created_at: datetime
    finished_at: datetime | None
    error_code: str | None
    download_url: str | None = None
    download_expires_at: datetime | None = None


def _timed_out(row: repo.ExportRow, now: datetime) -> bool:
    """Queued or running for longer than any build may take."""
    return row.status in _OPEN and now - row.created_at > timedelta(minutes=OPEN_EXPORT_MINUTES)


class ExportQueue(Protocol):
    async def enqueue(self, job: ExportJob) -> None:
        """Queue the build of one export."""


class CeleryExportQueue:
    def __init__(self, celery: Celery) -> None:
        self._celery = celery

    async def enqueue(self, job: ExportJob) -> None:
        # Publishing talks to Redis, so it runs off the event loop.
        await to_thread.run_sync(self._publish, job)

    def _publish(self, job: ExportJob) -> None:
        self._celery.send_task(
            BUILD_TASK,
            kwargs={
                "export_id": str(job.export_id),
                "user_id": str(job.user_id),
                "workspace_id": str(job.workspace_id),
            },
            queue=EXPORT_QUEUE,
            argsrepr="()",
            kwargsrepr="{...}",
        )


async def _check_access(scope: WorkspaceScope, ask: ExportAsk) -> None:
    """Refuse as the matching report would, without making it."""
    if ask.scope == "workspace" and not scope.is_manager:
        raise ReportForbiddenError
    async with oversight_reading(scope, ask.oversight):
        if ask.group_id is not None:
            await visible_group(scope, ask.group_id)


async def _still_allowed(scope: WorkspaceScope, row: repo.ExportRow) -> bool:
    """Whether the caller may still read the report the export holds, checked
    exactly as when they asked for it."""
    ask = ExportAsk(
        scope=row.scope,
        file_format=row.format,
        group_id=row.group_id,
        period=Period(row.date_from, row.date_to),
        oversight=row.oversight,
    )
    try:
        await _check_access(scope, ask)
    except (ReportError, GroupsError):
        return False
    return True


async def request_export(scope: WorkspaceScope, ask: ExportAsk) -> ExportJob:
    await _check_access(scope, ask)
    session = scope.session
    await repo.lock_requests(session)
    if await repo.count_open(session, OPEN_EXPORT_MINUTES) >= MAX_OPEN_EXPORTS:
        raise TooManyExportsError
    row = await repo.insert(
        session,
        scope=ask.scope,
        group_id=ask.group_id,
        file_format=ask.file_format,
        date_from=ask.period.start,
        date_to=ask.period.end,
        oversight=ask.oversight,
    )
    return ExportJob(export_id=row.id, user_id=scope.user_id, workspace_id=scope.workspace_id)


async def export_status(
    scope: WorkspaceScope, storage: ObjectStorage, export_id: uuid.UUID
) -> ExportStatus:
    row = await repo.get(scope.session, export_id)
    if row is None:
        raise ExportNotFoundError
    found = ExportStatus(
        id=row.id,
        scope=row.scope,
        format=row.format,
        status=row.status,
        created_at=row.created_at,
        finished_at=row.finished_at,
        error_code=row.error_code,
    )
    now = datetime.now(UTC)
    if _timed_out(row, now):
        return replace(found, status="failed", error_code=BUILD_TIMED_OUT)
    if row.status != "ready" or row.expires_at is None:
        return found
    seconds = min(DOWNLOAD_URL_SECONDS, int((row.expires_at - now).total_seconds()))
    if seconds < 1:
        return replace(found, status="expired")
    if not await _still_allowed(scope, row):
        return replace(found, status="failed", error_code=ACCESS_LOST)
    name = download_name(row.scope, Period(row.date_from, row.date_to), row.format)
    url = storage.presign_get(row.object_key, CONTENT_TYPES[row.format], name, seconds)
    return replace(found, download_url=url, download_expires_at=now + timedelta(seconds=seconds))


async def _report(scope: WorkspaceScope, row: repo.ExportRow) -> Report:
    period = Period(row.date_from, row.date_to)
    if row.scope == "personal":
        return await reports.personal(scope, period)
    if row.scope == "group" and row.group_id is not None:
        return await reports.group(scope, row.group_id, period, oversight=row.oversight)
    return await reports.workspace(scope, period, oversight=row.oversight)


async def fail_export(sessions: Sessions, job: ExportJob, code: str) -> bool:
    """End a queued or running export as failed with ``code``."""
    context = TenantContext(user_id=job.user_id, workspace_id=job.workspace_id)
    async with tenant_session(sessions, context) as session:
        failed = await repo.mark_failed(session, job.export_id, code)
    if failed:
        log.info("export_built", export_id=str(job.export_id), status="failed", error=code)
    return failed


async def build_export(sessions: Sessions, storage: ObjectStorage, job: ExportJob) -> str | None:
    """Build one export as its requester. Returns the new status, or None when
    there was nothing to build (not found, or not queued or running)."""
    context = TenantContext(user_id=job.user_id, workspace_id=job.workspace_id)
    async with tenant_session(sessions, context) as session:
        row = await repo.get(session, job.export_id, lock=True)
        if row is None or row.status not in _OPEN:
            return None
        if _timed_out(row, datetime.now(UTC)):
            await repo.mark_failed(session, row.id, BUILD_TIMED_OUT)
            log.info("export_built", export_id=str(row.id), status="failed", error=BUILD_TIMED_OUT)
            return "failed"
        if row.status == "queued":
            await repo.mark_running(session, row.id)
    try:
        async with tenant_session(sessions, context) as session:
            role = await repo.caller_role(session)
            if role is None:  # no longer an active member
                raise ReportForbiddenError
            scope = WorkspaceScope(session, job.user_id, job.workspace_id, role)
            report = await _report(scope, row)
    except (ReportError, GroupsError) as error:
        lost = not isinstance(error, ReportTimeoutError)
        await fail_export(sessions, job, ACCESS_LOST if lost else REPORT_TIMEOUT)
        return "failed"
    data = render(row.format, report_tables(row.scope, report))
    if len(data) > MAX_EXPORT_BYTES:
        await fail_export(sessions, job, TOO_LARGE)
        return "failed"
    content_type = CONTENT_TYPES[row.format]
    await to_thread.run_sync(lambda: storage.put(row.object_key, data, content_type))
    async with tenant_session(sessions, context) as session:
        ready = await repo.mark_ready(session, row.id, len(data))
    if not ready:
        return None
    log.info("export_built", export_id=str(row.id), status="ready", size=len(data))
    return "ready"
