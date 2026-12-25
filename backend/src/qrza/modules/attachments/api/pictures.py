"""Profile pictures, workspace logos and group images.

Upload the file as any other (``POST /workspaces/{ws}/uploads``, then complete), with
purpose ``avatar`` (in the caller's personal workspace), ``workspace_logo`` or
``group_image``. Once checked it is set by its id, and shown by the same id:

- ``PUT /me/avatar``, ``PUT /workspaces/{ws}/logo`` and
  ``PUT /workspaces/{ws}/groups/{g}/image`` {file_id} -> 200 {id}. 409 file_not_ready
  until the check is done (ask again shortly), 404 file_not_found for anyone else's
  file or one that was refused and cleaned up, 422 invalid_file_purpose, 403 forbidden,
  409 workspace_archived or group_archived. ``DELETE`` on the same paths removes it (204,
  also when there is none).
- ``GET /pictures/{id}`` -> 200 the image, a WEBP of at most 384 px a side. 404
  picture_not_found unless the caller can see whose it is. An id always means the same
  bytes, so clients may keep them; a new picture has a new id.

The ids come with what they belong to: ``avatar_id`` on people, ``logo_id`` on
workspaces and ``image_id`` on groups, null for none.
"""

import uuid

from fastapi import APIRouter, Request, Response, status
from pydantic import BaseModel
from redis.asyncio import Redis

from qrza.core.errors import ApiError
from qrza.core.logging import get_logger
from qrza.core.rate_limit import RateRule, enforce
from qrza.core.storage import ObjectStorage, StorageError
from qrza.modules.attachments.api.schemas import AttachRequest
from qrza.modules.attachments.domain.errors import FileError
from qrza.modules.attachments.domain.files import PICTURE_TYPE
from qrza.modules.attachments.service import pictures
from qrza.modules.auth.public import CurrentUser
from qrza.modules.groups.public import GroupsError
from qrza.modules.tenancy.public import Sessions, WorkspaceSession

router = APIRouter(tags=["pictures"])

# Per minute, per user. A page of 100 people loads 100 pictures.
PICTURE_CHANGES_PER_MINUTE = 60
PICTURE_READS_PER_MINUTE = 1200

_NO_STORE = "private, no-store"
_KEEP = "private, max-age=86400, immutable"

log = get_logger(__name__)


class PictureResponse(BaseModel):
    id: uuid.UUID


def _api_error(error: FileError | GroupsError) -> ApiError:
    return ApiError(error.status, error.code, str(error))


async def _limit(request: Request, user_id: uuid.UUID, action: str, limit: int) -> None:
    redis: Redis = request.app.state.redis
    await enforce(redis, [RateRule(f"{action}:user", str(user_id), limit)])


async def _limit_changes(request: Request, user_id: uuid.UUID) -> None:
    await _limit(request, user_id, "picture_change", PICTURE_CHANGES_PER_MINUTE)


def _set(response: Response, file_id: uuid.UUID) -> PictureResponse:
    response.headers["Cache-Control"] = _NO_STORE
    return PictureResponse(id=file_id)


def _removed() -> Response:
    return Response(status_code=status.HTTP_204_NO_CONTENT, headers={"Cache-Control": _NO_STORE})


@router.put("/me/avatar", response_model=PictureResponse)
async def set_avatar(
    body: AttachRequest,
    user: CurrentUser,
    sessions: Sessions,
    request: Request,
    response: Response,
) -> PictureResponse:
    await _limit_changes(request, user.user_id)
    try:
        await pictures.set_avatar(sessions, user.user_id, body.file_id)
    except FileError as error:
        raise _api_error(error) from None
    return _set(response, body.file_id)


@router.delete("/me/avatar", status_code=status.HTTP_204_NO_CONTENT)
async def remove_avatar(user: CurrentUser, sessions: Sessions, request: Request) -> Response:
    await _limit_changes(request, user.user_id)
    await pictures.set_avatar(sessions, user.user_id, None)
    return _removed()


@router.put("/workspaces/{workspace_id}/logo", response_model=PictureResponse)
async def set_logo(
    body: AttachRequest, scope: WorkspaceSession, request: Request, response: Response
) -> PictureResponse:
    await _limit_changes(request, scope.user_id)
    try:
        await pictures.set_logo(scope, body.file_id)
    except FileError as error:
        raise _api_error(error) from None
    return _set(response, body.file_id)


@router.delete("/workspaces/{workspace_id}/logo", status_code=status.HTTP_204_NO_CONTENT)
async def remove_logo(scope: WorkspaceSession, request: Request) -> Response:
    await _limit_changes(request, scope.user_id)
    try:
        await pictures.set_logo(scope, None)
    except FileError as error:
        raise _api_error(error) from None
    return _removed()


@router.put("/workspaces/{workspace_id}/groups/{group_id}/image", response_model=PictureResponse)
async def set_group_image(
    group_id: uuid.UUID,
    body: AttachRequest,
    scope: WorkspaceSession,
    request: Request,
    response: Response,
) -> PictureResponse:
    await _limit_changes(request, scope.user_id)
    try:
        await pictures.set_group_image(scope, group_id, body.file_id)
    except (FileError, GroupsError) as error:
        raise _api_error(error) from None
    return _set(response, body.file_id)


@router.delete(
    "/workspaces/{workspace_id}/groups/{group_id}/image", status_code=status.HTTP_204_NO_CONTENT
)
async def remove_group_image(
    group_id: uuid.UUID, scope: WorkspaceSession, request: Request
) -> Response:
    await _limit_changes(request, scope.user_id)
    try:
        await pictures.set_group_image(scope, group_id, None)
    except (FileError, GroupsError) as error:
        raise _api_error(error) from None
    return _removed()


@router.get("/pictures/{picture_id}", response_class=Response)
async def get_picture(
    picture_id: uuid.UUID, user: CurrentUser, sessions: Sessions, request: Request
) -> Response:
    await _limit(request, user.user_id, "picture_read", PICTURE_READS_PER_MINUTE)
    storage: ObjectStorage = request.app.state.file_storage
    try:
        data = await pictures.read_picture(sessions, storage, user.user_id, picture_id)
    except FileError as error:
        raise _api_error(error) from None
    except StorageError as error:
        log.warning("picture_unavailable", error=str(error))
        raise ApiError(503, "storage_unavailable", "Pictures cannot be loaded now.") from None
    return Response(
        data,
        media_type=PICTURE_TYPE,
        headers={"Cache-Control": _KEEP, "X-Content-Type-Options": "nosniff"},
    )
