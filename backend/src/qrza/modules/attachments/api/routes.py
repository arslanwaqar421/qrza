"""File uploads (API spec 8.4, P2), under /api/v1/workspaces/{workspace_id}
(active workspace members, and external participants for the groups they take part
in; anyone else gets the same 404 as for a workspace that does not exist):

- ``POST /uploads`` {purpose, content_type, size_bytes} -> 201 {file_id, url,
  fields, expires_at}: a presigned POST, valid 5 minutes, for JPEG, PNG or WEBP
  up to 10 MB (415 file_type_not_allowed, 413 file_too_large). Owners, Admins,
  Members and external participants; a Viewer gets 403. 409 workspace_archived in an archived
  workspace, 409 storage_quota_exceeded once the workspace's files would pass
  its 1 GB storage quota.
- ``POST /uploads/{file_id}/complete`` -> 202: the uploader says the bytes are
  in; the worker then checks them and marks the file ready or quarantined.
  404 for anyone else's file, 410 upload_expired once the window has closed,
  409 file_already_checked after the check.
- ``GET /files/{file_id}/url`` -> 200 {url, expires_at}: a 5-minute download
  link for a ready file the caller can see: their own uploads, and files
  attached to an expense or settlement they can see (external participants
  included); 409 file_not_ready before that, 404 when they cannot see it.
  ``?oversight=true`` lets Owners and Admins see what they could read with
  oversight (403 forbidden for anyone else).
- ``POST /expenses/{id}/attachments`` {file_id} -> 201 attachment: the creator
  or someone on the expense (never a Viewer) attaches their own ready receipt;
  at most 10 at once. ``DELETE /expenses/{id}/attachments/{file_id}`` -> 204,
  by who attached it, an Owner or an Admin.
- ``POST /settlements/{id}/attachments`` {file_id} -> 201 attachment: the payer
  or the recipient, still able to write in the group, attaches their own ready
  proof to a pending or completed settlement; at most 3, never detached.
  Refusals: 404 expense_not_found / settlement_not_found / file_not_found,
  403 forbidden, 409 file_not_ready, already_attached,
  attachment_limit_reached, expense_reversed, settlement_closed, group_archived, 422
  invalid_file_purpose.

Answers are never cached and never logged with their URLs or form fields.
Requests and completions are rate limited per user.
"""

import uuid
from collections.abc import Awaitable, Callable
from typing import Annotated

from fastapi import APIRouter, BackgroundTasks, Query, Request, Response, status
from redis.asyncio import Redis

from qrza.core.errors import ApiError
from qrza.core.logging import get_logger
from qrza.core.rate_limit import RateRule, enforce
from qrza.core.storage import ObjectStorage
from qrza.modules.attachments.api.schemas import (
    AttachmentResponse,
    AttachRequest,
    CompleteResponse,
    DownloadResponse,
    UploadRequest,
    UploadResponse,
)
from qrza.modules.attachments.domain.attachments import Attachment
from qrza.modules.attachments.domain.errors import FileError
from qrza.modules.attachments.service import links, uploads
from qrza.modules.groups.public import GroupsError, ParticipantSession

router = APIRouter(prefix="/workspaces/{workspace_id}", tags=["attachments"])

# Per user: upload requests per minute and per day, completions and download
# links per minute.
UPLOADS_PER_MINUTE = 30
UPLOADS_PER_DAY = 200
COMPLETES_PER_MINUTE = 60
DOWNLOADS_PER_MINUTE = 120
ATTACHMENT_CHANGES_PER_MINUTE = 60
DAY_SECONDS = 86_400

_NO_STORE = "private, no-store"

Oversight = Annotated[bool, Query(description="Owner/Admin read of groups they are not in")]

log = get_logger(__name__)


def _api_error(error: FileError | GroupsError) -> ApiError:
    return ApiError(error.status, error.code, str(error))


def _storage(request: Request) -> ObjectStorage:
    storage: ObjectStorage = request.app.state.file_storage
    return storage


async def _limit(request: Request, rules: list[RateRule]) -> None:
    redis: Redis = request.app.state.redis
    await enforce(redis, rules)


@router.post("/uploads", status_code=status.HTTP_201_CREATED, response_model=UploadResponse)
async def request_upload(
    body: UploadRequest, scope: ParticipantSession, request: Request, response: Response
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
    scope: ParticipantSession,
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
    file_id: uuid.UUID,
    scope: ParticipantSession,
    request: Request,
    response: Response,
    oversight: Oversight = False,
) -> DownloadResponse:
    await _limit(request, [RateRule("file_url:user", str(scope.user_id), DOWNLOADS_PER_MINUTE)])
    try:
        link = await uploads.download_url(scope, _storage(request), file_id, oversight=oversight)
    except (FileError, GroupsError) as error:
        raise _api_error(error) from None
    response.headers["Cache-Control"] = _NO_STORE
    return DownloadResponse(url=link.url, expires_at=link.expires_at)


def attachment_response(found: Attachment) -> AttachmentResponse:
    return AttachmentResponse(
        file_id=found.file_id,
        content_type=found.content_type,
        size_bytes=found.size_bytes,
        attached_by=found.attached_by,
        attached_at=found.attached_at,
    )


async def _attach(
    scope: ParticipantSession,
    request: Request,
    response: Response,
    call: Callable[[], Awaitable[Attachment]],
) -> AttachmentResponse:
    await _limit(
        request,
        [RateRule("attachment_change:user", str(scope.user_id), ATTACHMENT_CHANGES_PER_MINUTE)],
    )
    try:
        found = await call()
    except FileError as error:
        raise _api_error(error) from None
    response.headers["Cache-Control"] = _NO_STORE
    return attachment_response(found)


@router.post(
    "/expenses/{expense_id}/attachments",
    status_code=status.HTTP_201_CREATED,
    response_model=AttachmentResponse,
)
async def attach_to_expense(
    expense_id: uuid.UUID,
    body: AttachRequest,
    scope: ParticipantSession,
    request: Request,
    response: Response,
) -> AttachmentResponse:
    return await _attach(
        scope, request, response, lambda: links.attach_to_expense(scope, expense_id, body.file_id)
    )


@router.delete(
    "/expenses/{expense_id}/attachments/{file_id}", status_code=status.HTTP_204_NO_CONTENT
)
async def detach_from_expense(
    expense_id: uuid.UUID, file_id: uuid.UUID, scope: ParticipantSession, request: Request
) -> Response:
    await _limit(
        request,
        [RateRule("attachment_change:user", str(scope.user_id), ATTACHMENT_CHANGES_PER_MINUTE)],
    )
    try:
        await links.detach(scope, expense_id, file_id)
    except FileError as error:
        raise _api_error(error) from None
    return Response(status_code=status.HTTP_204_NO_CONTENT, headers={"Cache-Control": _NO_STORE})


@router.post(
    "/settlements/{settlement_id}/attachments",
    status_code=status.HTTP_201_CREATED,
    response_model=AttachmentResponse,
)
async def attach_to_settlement(
    settlement_id: uuid.UUID,
    body: AttachRequest,
    scope: ParticipantSession,
    request: Request,
    response: Response,
) -> AttachmentResponse:
    return await _attach(
        scope,
        request,
        response,
        lambda: links.attach_to_settlement(scope, settlement_id, body.file_id),
    )
