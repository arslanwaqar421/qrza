"""File uploads (API spec 8.4, P2), under /api/v1/workspaces/{workspace_id}
(active workspace members only; anyone else gets the same 404 as for a
workspace that does not exist):

- ``POST /uploads`` {purpose, content_type, size_bytes} -> 201 {file_id, url,
  fields, expires_at}: a presigned POST, valid 5 minutes, for JPEG, PNG or WEBP
  up to 10 MB (415 file_type_not_allowed, 413 file_too_large). Owners, Admins
  and Members; a Viewer gets 403. 409 workspace_archived in an archived
  workspace, 409 storage_quota_exceeded once the workspace's files would pass
  its 1 GB storage quota.
- ``POST /uploads/{file_id}/complete`` -> 202: the uploader says the bytes are
  in; the worker then checks them and marks the file ready or quarantined.
  404 for anyone else's file, 410 upload_expired once the window has closed,
  409 file_already_checked after the check.
- ``GET /files/{file_id}/url`` -> 200 {url, expires_at}: a 5-minute download
  link for a ready file the caller can see (for now, their own uploads);
  409 file_not_ready before that, 404 when they cannot see it.

Answers are never cached and never logged with their URLs or form fields.
Requests and completions are rate limited per user.
"""

import uuid

from fastapi import APIRouter, BackgroundTasks, Request, Response, status
from redis.asyncio import Redis

from qrza.core.errors import ApiError
from qrza.core.logging import get_logger
from qrza.core.rate_limit import RateRule, enforce
from qrza.core.storage import ObjectStorage
from qrza.modules.attachments.api.schemas import (
    CompleteResponse,
    DownloadResponse,
    UploadRequest,
    UploadResponse,
)
from qrza.modules.attachments.domain.errors import FileError
from qrza.modules.attachments.service import uploads
from qrza.modules.tenancy.public import WorkspaceSession

router = APIRouter(prefix="/workspaces/{workspace_id}", tags=["attachments"])

# Per user: upload requests per minute and per day, completions and download
# links per minute.
UPLOADS_PER_MINUTE = 30
UPLOADS_PER_DAY = 200
COMPLETES_PER_MINUTE = 60
DOWNLOADS_PER_MINUTE = 120
DAY_SECONDS = 86_400

_NO_STORE = "private, no-store"

log = get_logger(__name__)


def _api_error(error: FileError) -> ApiError:
    return ApiError(error.status, error.code, str(error))


def _storage(request: Request) -> ObjectStorage:
    storage: ObjectStorage = request.app.state.file_storage
    return storage


async def _limit(request: Request, rules: list[RateRule]) -> None:
    redis: Redis = request.app.state.redis
    await enforce(redis, rules)


@router.post("/uploads", status_code=status.HTTP_201_CREATED, response_model=UploadResponse)
async def request_upload(
    body: UploadRequest, scope: WorkspaceSession, request: Request, response: Response
) -> UploadResponse:
    user = str(scope.user_id)
    await _limit(
        request,
        [
            RateRule("upload_request:user", user, UPLOADS_PER_MINUTE),
            RateRule("upload_request:user:day", user, UPLOADS_PER_DAY, DAY_SECONDS),
        ],
    )
    try:
        upload = await uploads.request_upload(
            scope,
            _storage(request),
            purpose=body.purpose,
            content_type=body.content_type,
            size_bytes=body.size_bytes,
        )
    except FileError as error:
        raise _api_error(error) from None
    response.headers["Cache-Control"] = _NO_STORE
    return UploadResponse(
        file_id=upload.file_id,
        url=upload.post.url,
        fields=upload.post.fields,
        expires_at=upload.expires_at,
    )


async def _queue_check(request: Request, check: uploads.CheckRequest) -> None:
    queue: uploads.CheckQueue = request.app.state.upload_checks
    try:
        await queue.enqueue(check)
    except Exception as error:  # committed already: completing again queues it again
        log.error("upload_check_enqueue_failed", error=type(error).__name__)


@router.post(
    "/uploads/{file_id}/complete",
    status_code=status.HTTP_202_ACCEPTED,
    response_model=CompleteResponse,
)
async def complete_upload(
    file_id: uuid.UUID,
    scope: WorkspaceSession,
    request: Request,
    response: Response,
    background: BackgroundTasks,
) -> CompleteResponse:
    await _limit(
        request, [RateRule("upload_complete:user", str(scope.user_id), COMPLETES_PER_MINUTE)]
    )
    try:
        check = await uploads.complete(scope, file_id)
    except FileError as error:
        raise _api_error(error) from None
    # Background tasks run after the response, so after the scope's transaction
    # has committed: the worker never sees the file still pending.
    background.add_task(_queue_check, request, check)
    response.headers["Cache-Control"] = _NO_STORE
    return CompleteResponse(file_id=check.file_id, status="uploaded")


@router.get("/files/{file_id}/url", response_model=DownloadResponse)
async def download_url(
    file_id: uuid.UUID, scope: WorkspaceSession, request: Request, response: Response
) -> DownloadResponse:
    await _limit(request, [RateRule("file_url:user", str(scope.user_id), DOWNLOADS_PER_MINUTE)])
    try:
        link = await uploads.download_url(scope, _storage(request), file_id)
    except FileError as error:
        raise _api_error(error) from None
    response.headers["Cache-Control"] = _NO_STORE
    return DownloadResponse(url=link.url, expires_at=link.expires_at)
