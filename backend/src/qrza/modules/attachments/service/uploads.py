"""Upload use cases: request a presigned upload, complete it, check it, download it.

1. ``request_upload`` records a pending file and returns a presigned POST for
   exactly its server-made key, its declared type and at most its declared
   size, valid for 5 minutes. Owners, Admins and Members may upload (a Viewer
   only reads), with at most ``MAX_PENDING_UPLOADS`` waiting at once.
2. ``complete`` marks the caller's own pending upload uploaded; the route then
   queues the check (``qrza.check_upload``) once that has committed.
3. ``check_upload`` (the worker) runs as the uploader in the file's workspace:
   unless they may no longer upload there, it copies the uploaded object to the
   file's own key (which only the server writes) and reads that copy's size,
   type and first bytes; if it is what was declared it marks the file ready,
   otherwise it deletes both objects and marks the file quarantined.
4. ``download_url`` gives a 5-minute presigned GET for a ready file the caller
   can see; Owners and Admins may ask to look with oversight.

Presigned URLs, form fields and object keys are never logged.

Known follow-up: ``qrza_app`` deletes no rows, so pending rows whose upload
window expired (and rows never completed) stay in ``files`` until a
maintenance job, which does not exist yet, removes them. Their objects under
``uploads/`` are expired by the bucket's lifecycle rule.
"""

import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Protocol

from anyio import to_thread
from celery import Celery
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from qrza.core.db import TenantContext, tenant_session
from qrza.core.logging import get_logger
from qrza.core.storage import ObjectStorage, PresignedPost, StorageError
from qrza.modules.attachments.domain.errors import (
    FileNotPendingError,
    FileNotReadyError,
    FileTooLargeError,
    FileTypeNotAllowedError,
    NoSuchFileError,
    TooManyPendingUploadsError,
    UploadExpiredError,
    UploadForbiddenError,
)
from qrza.modules.attachments.domain.files import (
    CONTENT_TYPES,
    DOWNLOAD_URL_SECONDS,
    MAX_FILE_BYTES,
    SIGNATURE_BYTES,
    UPLOAD_WINDOW_SECONDS,
    StoredFacts,
    download_name,
    upload_key,
    verdict,
)
from qrza.modules.attachments.repo import files as repo
from qrza.modules.groups.public import oversight_reading
from qrza.modules.tenancy.public import WorkspaceScope

CHECK_TASK = "qrza.check_upload"
CHECK_QUEUE = "files"
# Uploads one person may have waiting for their bytes in a workspace.
MAX_PENDING_UPLOADS = 20
_UPLOADERS = ("owner", "admin", "member")

Sessions = async_sessionmaker[AsyncSession]

log = get_logger(__name__)


@dataclass(frozen=True, slots=True)
class Upload:
    file_id: uuid.UUID
    post: PresignedPost
    expires_at: datetime


@dataclass(frozen=True, slots=True)
class Download:
    url: str
    expires_at: datetime


@dataclass(frozen=True, slots=True)
class CheckRequest:
    """What the worker needs to check one file: ids only."""

    file_id: uuid.UUID
    user_id: uuid.UUID
    workspace_id: uuid.UUID


class CheckQueue(Protocol):
    async def enqueue(self, request: CheckRequest) -> None:
        """Queue the check of one uploaded file."""


class CeleryCheckQueue:
    def __init__(self, celery: Celery) -> None:
        self._celery = celery

    async def enqueue(self, request: CheckRequest) -> None:
        # Publishing talks to Redis, so it runs off the event loop.
        await to_thread.run_sync(self._publish, request)

    def _publish(self, request: CheckRequest) -> None:
        self._celery.send_task(
            CHECK_TASK,
            kwargs={
                "file_id": str(request.file_id),
                "user_id": str(request.user_id),
                "workspace_id": str(request.workspace_id),
            },
            queue=CHECK_QUEUE,
            argsrepr="()",
            kwargsrepr="{...}",
        )


async def request_upload(
    scope: WorkspaceScope,
    storage: ObjectStorage,
    *,
    purpose: str,
    content_type: str,
    size_bytes: int,
) -> Upload:
    if scope.role not in _UPLOADERS:
        raise UploadForbiddenError()
    if content_type not in CONTENT_TYPES:
        raise FileTypeNotAllowedError()
    if size_bytes > MAX_FILE_BYTES:
        raise FileTooLargeError()
    session = scope.session
    await repo.lock_uploads(session)
    if await repo.count_pending(session) >= MAX_PENDING_UPLOADS:
        raise TooManyPendingUploadsError()
    row = await repo.insert(
        session, purpose=purpose, content_type=content_type, size_bytes=size_bytes
    )
    post = storage.presign_post(
        upload_key(row.object_key), row.content_type, row.size_bytes, _window(row)
    )
    return Upload(file_id=row.id, post=post, expires_at=row.upload_expires_at)


def _window(row: repo.FileRow) -> int:
    """Seconds left in the row's upload window, so the presigned POST ends with it."""
    left = (row.upload_expires_at - datetime.now(UTC)).total_seconds()
    return max(1, min(UPLOAD_WINDOW_SECONDS, int(left)))


async def complete(scope: WorkspaceScope, file_id: uuid.UUID) -> CheckRequest:
    """Mark the caller's pending upload uploaded. Completing one already uploaded
    again queues its check again (the check is idempotent), so a client can
    recover if queueing failed; one already checked is refused."""
    session = scope.session
    row = await repo.get(session, file_id, lock=True)
    if row is None or row.uploader_id != scope.user_id:
        raise NoSuchFileError()
    if row.status == "pending":
        if row.expired:
            raise UploadExpiredError()
        await repo.mark_uploaded(session, file_id)
    elif row.status != "uploaded":
        raise FileNotPendingError()
    return CheckRequest(file_id=row.id, user_id=scope.user_id, workspace_id=row.workspace_id)


async def download_url(
    scope: WorkspaceScope, storage: ObjectStorage, file_id: uuid.UUID, *, oversight: bool = False
) -> Download:
    async with oversight_reading(scope, oversight):
        row = await repo.get(scope.session, file_id)
    if row is None:
        raise NoSuchFileError()
    if row.status != "ready":
        raise FileNotReadyError()
    expires_at = datetime.now(UTC) + timedelta(seconds=DOWNLOAD_URL_SECONDS)
    url = storage.presign_get(
        row.object_key,
        row.content_type,
        download_name(str(row.id), row.content_type),
        DOWNLOAD_URL_SECONDS,
    )
    return Download(url=url, expires_at=expires_at)


async def _off_loop[T](call: Callable[[], T]) -> T:
    return await to_thread.run_sync(call)


async def check_upload(
    sessions: Sessions, storage: ObjectStorage, request: CheckRequest
) -> str | None:
    """The worker's check of one uploaded file, as its uploader. Returns the new
    status, or None when there was nothing to check (not found, or not
    uploaded: checked already, or never completed) or the verdict could not be
    recorded (the uploader may no longer upload there). ``StorageError`` is
    raised for the caller to retry; the file then stays uploaded."""
    context = TenantContext(user_id=request.user_id, workspace_id=request.workspace_id)
    async with tenant_session(sessions, context) as session:
        row = await repo.get(session, request.file_id)
        allowed = row is not None and await repo.caller_role(session) in _UPLOADERS
    if row is None or row.status != "uploaded":
        return None
    source = upload_key(row.object_key)
    target = row.object_key
    # Copy first, then check the copy: only the server writes to ``target``, so
    # what is checked is exactly what is served, whatever happens in ``source``.
    copied = allowed and await _off_loop(lambda: storage.copy(source, target))
    stored = await _off_loop(lambda: storage.head(target)) if copied else None
    head = b""
    if stored is not None and stored.size >= 1:
        head = await _off_loop(lambda: storage.read_prefix(target, SIGNATURE_BYTES))
    facts = StoredFacts(
        size=stored.size if stored else None,
        content_type=stored.content_type if stored else None,
        head=head,
    )
    ready = stored is not None and verdict(row.content_type, row.size_bytes, facts)
    if not ready:
        # Deleted before the verdict is recorded: if recording fails, the retry
        # finds no object and quarantines the file again.
        await _off_loop(lambda: storage.delete(target))
        await _off_loop(lambda: storage.delete(source))
    async with tenant_session(sessions, context) as session:
        moved = await repo.mark_checked(session, row.id, ready=ready, actual_size=facts.size)
    status = "ready" if ready else "quarantined"
    if ready:
        # Kept until the verdict is recorded, so a retry can copy it again.
        try:  # the checked copy is what is served; what is left here is never read
            await _off_loop(lambda: storage.delete(source))
        except StorageError as error:
            log.warning("upload_cleanup_failed", file_id=str(row.id), error=str(error))
    if moved:
        log.info("file_checked", file_id=str(row.id), status=status)
        return status
    return None
