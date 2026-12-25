"""Upload use cases: request a presigned upload, complete it, check it, download it.

1. ``request_upload`` records a pending file and returns a presigned POST for
   exactly its server-made key, its declared type and at most its declared
   size, valid for 5 minutes. Owners, Admins, Members and guests of a group
   may upload (a Viewer only reads), with at most ``MAX_PENDING_UPLOADS``
   waiting at once, while the workspace is not archived and its files stay
   within ``WORKSPACE_STORAGE_BYTES``.
2. ``complete`` marks the caller's own pending upload uploaded; the route then
   queues the check (``qrza.check_upload``) once that has committed.
3. ``check_upload`` (the worker) runs as the uploader in the file's workspace,
   holding the file's check lock: unless they may no longer upload there, it
   reads the uploaded object's size and type, and if they fit what was declared
   copies exactly that version of it to the file's own key (which only the
   server writes) and reads that copy's size, type and first bytes; if it is
   what was declared it marks the file ready, otherwise it deletes both
   objects and marks the file quarantined. A picture (``PICTURES``) is instead kept
   only as one small WEBP at its ``picture_key``.
4. ``download_url`` gives a 5-minute presigned GET for a ready file the caller
   can see; Owners and Admins may ask to look with oversight.

Presigned URLs, form fields and object keys are never logged.

Pending rows whose upload window passed are deleted, with their objects under
``uploads/``, by the worker's hourly clean-up (``qrza.core.cleanup``, migration
0046); ``qrza_app`` itself deletes no rows. The bucket's lifecycle rule expires
anything left under ``uploads/`` as well.
"""

import hashlib
import uuid
from collections.abc import Callable
from contextlib import suppress
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from typing import Protocol

from anyio import to_thread
from celery import Celery
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from qrza.core.antivirus import Scanner
from qrza.core.db import TenantContext, tenant_session
from qrza.core.logging import get_logger
from qrza.core.storage import ObjectStorage, PresignedPost, StorageError
from qrza.modules.attachments.domain.errors import (
    FileNotPendingError,
    FileNotReadyError,
    FileTooLargeError,
    FileTypeNotAllowedError,
    NoSuchFileError,
    StorageQuotaExceededError,
    TooManyPendingUploadsError,
    UploadExpiredError,
    UploadForbiddenError,
    WorkspaceArchivedError,
)
from qrza.modules.attachments.domain.files import (
    CONTENT_TYPES,
    DOWNLOAD_URL_SECONDS,
    MAX_FILE_BYTES,
    PICTURE_TYPE,
    PICTURES,
    SIGNATURE_BYTES,
    UPLOAD_WINDOW_SECONDS,
    WORKSPACE_STORAGE_BYTES,
    StoredFacts,
    download_name,
    fits,
    picture_key,
    upload_key,
    verdict,
)
from qrza.modules.attachments.domain.images import (
    CleanImage,
    clean_image,
    clean_picture,
    thumbnail_key,
)
from qrza.modules.attachments.repo import files as repo
from qrza.modules.groups.public import oversight_reading
from qrza.modules.tenancy.public import WorkspaceScope, get_workspace

CHECK_TASK = "qrza.check_upload"
CHECK_QUEUE = "files"
# Uploads one person may have waiting for their bytes in a workspace.
MAX_PENDING_UPLOADS = 20
# Everyone but a Viewer: a guest uploads for the group they take part in.
_UPLOADERS = ("owner", "admin", "member", "external")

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


class DecodeAttempts(Protocol):
    """Marks a file whose image is being decoded, outside the check's transaction.

    A decode that never ends (a crafted image) is stopped only by the worker's
    hard time limit, which kills the process; the task is then delivered again.
    The mark survives that, so the next check finds it and quarantines the file
    without decoding it again."""

    def begin(self, file_id: uuid.UUID) -> bool:
        """Mark the file; False if it was marked already (a check died decoding it)."""

    def end(self, file_id: uuid.UUID) -> None:
        """The decode finished, either way."""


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
    if purpose == "workspace_logo" and not scope.is_manager:
        raise UploadForbiddenError()
    if purpose == "avatar" and (await get_workspace(scope)).type != "personal":
        raise UploadForbiddenError("upload a profile picture to your personal workspace")
    if content_type not in CONTENT_TYPES:
        raise FileTypeNotAllowedError()
    if size_bytes > MAX_FILE_BYTES:
        raise FileTooLargeError()
    session = scope.session
    if not await repo.workspace_writable(session):
        raise WorkspaceArchivedError()
    await repo.lock_uploads(session)
    if await repo.count_pending(session) >= MAX_PENDING_UPLOADS:
        raise TooManyPendingUploadsError()
    await repo.lock_workspace_uploads(session)
    if await repo.workspace_bytes(session) + size_bytes > WORKSPACE_STORAGE_BYTES:
        raise StorageQuotaExceededError()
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
    async with oversight_reading(scope, oversight) as read:
        row = await repo.get(scope.session, file_id)
        group_id = await repo.group_of(scope.session, file_id) if row is not None else None
        if group_id is not None:
            read.about(group_id, "file", file_id)
    if row is None or row.purpose in PICTURES:  # pictures are served by GET /pictures/{id}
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
    sessions: Sessions,
    storage: ObjectStorage,
    request: CheckRequest,
    *,
    attempts: DecodeAttempts,
    scanner: Scanner | None,
) -> str | None:
    """The worker's check of one uploaded file, as its uploader. Returns the new
    status, or None when there was nothing to check (not found, or not
    uploaded: checked already, or never completed) or the verdict could not be
    recorded (the uploader may no longer upload there). ``StorageError`` and
    ``ScanUnavailableError`` are raised for the caller to retry; the file then
    stays uploaded. ``scanner`` None (local and test only) skips the virus scan.

    The whole check runs in one transaction holding the file's check lock, so a
    second check of the same file waits, then finds it checked and does nothing."""
    context = TenantContext(user_id=request.user_id, workspace_id=request.workspace_id)
    async with tenant_session(sessions, context) as session:
        await repo.lock_check(session, request.file_id)
        row = await repo.get(session, request.file_id)
        if row is None or row.status != "uploaded":
            return None
        allowed = await repo.can_contribute(session)
        facts, sha256 = await _inspect(storage, attempts, scanner, row, allowed=allowed)
        if sha256 is not None and not await _within_quota(session, row, facts.size):
            log.warning("file_over_quota", file_id=str(row.id))
            await _refuse(storage, upload_key(row.object_key), row.object_key)
            sha256 = None
        ready = sha256 is not None
        moved = await repo.mark_checked(
            session, row.id, sha256=sha256, actual_size=_recorded(facts.size)
        )
    status = "ready" if ready else "quarantined"
    if ready:
        # Kept until the verdict is recorded, so a retry can copy it again.
        source = upload_key(row.object_key)
        try:  # the checked copy is what is served; what is left here is never read
            await _off_loop(lambda: storage.delete(source))
        except StorageError as error:
            log.warning("upload_cleanup_failed", file_id=str(row.id), error=str(error))
    if moved:
        log.info("file_checked", file_id=str(row.id), status=status)
        return status
    return None


async def _within_quota(session: AsyncSession, row: repo.FileRow, size: int | None) -> bool:
    """Whether the workspace stays within its quota with the clean copy's size in
    place of what was declared. The quota already counts the declared size, so
    only a copy that grew can overrun it; checked under the same lock as new
    upload requests."""
    if size is None or size <= row.size_bytes:
        return True
    await repo.lock_workspace_uploads(session)
    held = await repo.workspace_bytes(session) - row.size_bytes + size
    return held <= WORKSPACE_STORAGE_BYTES


async def quarantine_upload(
    sessions: Sessions, storage: ObjectStorage, request: CheckRequest
) -> bool:
    """Give up on an uploaded file whose check ran out of time: delete its objects
    and mark it quarantined, as a refused image is. False when it was no longer
    uploaded (checked meanwhile) or the uploader may no longer upload there."""
    context = TenantContext(user_id=request.user_id, workspace_id=request.workspace_id)
    async with tenant_session(sessions, context) as session:
        await repo.lock_check(session, request.file_id)
        row = await repo.get(session, request.file_id)
        if row is None or row.status != "uploaded":
            return False
        await _refuse(storage, upload_key(row.object_key), row.object_key)
        moved = await repo.mark_checked(session, row.id, sha256=None, actual_size=None)
    if moved:
        log.info("file_checked", file_id=str(row.id), status="quarantined")
    return moved


# actual_size_bytes is an integer column; a larger object is recorded as this.
_MAX_RECORDED_SIZE = 2_147_483_647


def _recorded(size: int | None) -> int | None:
    return None if size is None else min(size, _MAX_RECORDED_SIZE)


async def _inspect(
    storage: ObjectStorage,
    attempts: DecodeAttempts,
    scanner: Scanner | None,
    row: repo.FileRow,
    *,
    allowed: bool,
) -> tuple[StoredFacts, bytes | None]:
    """Look at the uploaded object and decide. Unless the uploader may still
    upload, nothing is read. The posted object's size and type are read first,
    so one that is too large or of another type is never copied; otherwise it
    is copied (only if its ETag is still the one read) to the file's own key,
    which only the server writes, and that copy is checked: what is checked is
    exactly what is served, whatever happens under ``uploads/``. A copy that
    passes is scanned for viruses (anything found quarantines it), then
    re-encoded (``clean_image``: no EXIF, GPS or other metadata) and written
    back over itself with its thumbnail, so only clean bytes are
    ever served; the SHA-256 of those bytes is returned (None: refused), and
    ``size`` becomes the clean copy's, which may be larger than declared (at most
    10 MB; the caller checks the quota) and is what is recorded and counted. Its
    thumbnail, at most 512 px, is not counted. A
    refused file has its objects deleted before the verdict is recorded, so if
    recording fails the retry finds no object and quarantines the file again."""
    source = upload_key(row.object_key)
    target = row.object_key
    posted = await _off_loop(lambda: storage.head(source)) if allowed else None
    stored = None
    facts = StoredFacts(
        size=posted.size if posted else None,
        content_type=posted.content_type if posted else None,
        head=b"",
    )
    if posted is not None and fits(
        row.content_type, row.size_bytes, posted.size, posted.content_type
    ):
        etag = posted.etag
        copied = await _off_loop(lambda: storage.copy(source, target, if_match=etag))
        stored = await _off_loop(lambda: storage.head(target)) if copied else None
        head = b""
        if stored is not None and stored.size >= 1:
            head = await _off_loop(lambda: storage.read_prefix(target, SIGNATURE_BYTES))
        facts = StoredFacts(
            size=stored.size if stored else None,
            content_type=stored.content_type if stored else None,
            head=head,
        )
    try:
        clean = None
        if stored is not None and verdict(row.content_type, row.size_bytes, facts):
            size = stored.size
            data = await _off_loop(lambda: storage.read_prefix(target, size))
            # Re-encoding can grow a file; the clean copy is held to the file
            # limit here and to the workspace quota once its size is known.
            if not await _infected(scanner, row, data):
                clean = await _decode_once(attempts, row, data)
        if clean is None:
            await _refuse(storage, source, target)
            return facts, None
        if row.purpose in PICTURES:
            shown_at = picture_key(row.id)
            await _off_loop(lambda: storage.put(shown_at, clean.data, PICTURE_TYPE))
            await _off_loop(lambda: storage.delete(target))
            return replace(facts, size=len(clean.data)), clean.sha256
        content_type = row.content_type
        await _off_loop(lambda: storage.put(target, clean.data, content_type))
        await _off_loop(lambda: storage.put(thumbnail_key(target), clean.thumbnail, content_type))
    except Exception:
        # Whatever went wrong (a retry follows), no copy is left behind unrecorded.
        with suppress(StorageError):
            await _off_loop(lambda: storage.delete(target))
            await _off_loop(lambda: storage.delete(thumbnail_key(target)))
        raise
    return replace(facts, size=len(clean.data)), clean.sha256


async def _infected(scanner: Scanner | None, row: repo.FileRow, data: bytes) -> bool:
    """Whether the scanner found something in the file's bytes (its name is
    logged, never the bytes)."""
    if scanner is None:
        log.warning("file_not_scanned", file_id=str(row.id))
        return False
    found = await _off_loop(lambda: scanner.scan(data))
    if found is not None:
        log.warning("file_infected", file_id=str(row.id), signature=found)
    return found is not None


async def _decode_once(
    attempts: DecodeAttempts, row: repo.FileRow, data: bytes
) -> CleanImage | None:
    """The clean copy, unless an earlier check died decoding this file: then
    None (quarantine), without decoding it again. The mark is cleared only once
    the decode returned, so a check stopped midway (time limit, lost worker)
    leaves it set."""
    if not await _off_loop(lambda: attempts.begin(row.id)):
        log.error("upload_check_died_decoding", file_id=str(row.id))
        return None
    clean = await _off_loop(lambda: _cleaned(row, data))
    await _off_loop(lambda: attempts.end(row.id))
    return clean


def _cleaned(row: repo.FileRow, data: bytes) -> CleanImage | None:
    if row.purpose not in PICTURES:
        return clean_image(data, row.content_type, MAX_FILE_BYTES)
    picture = clean_picture(data, row.content_type, crop=row.purpose != "workspace_logo")
    if picture is None:
        return None
    return CleanImage(picture, thumbnail=b"", sha256=hashlib.sha256(picture).digest())


async def _refuse(storage: ObjectStorage, source: str, target: str) -> None:
    await _off_loop(lambda: storage.delete(target))
    await _off_loop(lambda: storage.delete(thumbnail_key(target)))
    await _off_loop(lambda: storage.delete(source))
