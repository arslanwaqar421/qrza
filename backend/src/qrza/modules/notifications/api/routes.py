"""The signed-in user's notifications (API spec 11.1), under /api/v1/me.

- ``GET /me/notifications`` is the inbox across workspaces, newest first;
  ``?unread=true`` and ``?workspace_id=`` narrow it. Categories the user turned
  off for in_app are left out, here and in the unread count.
- ``POST /me/notifications/{id}/read`` marks one read (404 for anyone else's);
  ``POST /me/notifications/read-all`` marks all, or one workspace's.
- ``GET`` and ``PUT /me/notification-preferences`` read and replace the
  category x channel matrix. Mandatory categories are flagged and stay on
  whatever is sent.

Answers are never cached; writes are rate limited per user.
"""

import uuid

from fastapi import APIRouter, Request, Response, status
from redis.asyncio import Redis

from qrza.core.errors import ApiError
from qrza.core.paging import CURSOR_PAGE_DEFAULT, PageCursor, PageLimit
from qrza.core.rate_limit import RateRule, enforce
from qrza.modules.auth.public import CurrentUser
from qrza.modules.notifications.api import devices
from qrza.modules.notifications.api.schemas import (
    CategoryPreferenceResponse,
    Channels,
    NotificationListResponse,
    NotificationResponse,
    PreferencesRequest,
    PreferencesResponse,
    UnreadCountResponse,
)
from qrza.modules.notifications.domain.errors import NotificationError
from qrza.modules.notifications.domain.model import CategoryPreference
from qrza.modules.notifications.service import notifications
from qrza.modules.tenancy.public import Sessions

router = APIRouter(prefix="/me", tags=["notifications"])
router.include_router(devices.router)

# Per minute, per user.
NOTIFICATION_WRITES_PER_USER = 120

_NO_STORE = "private, no-store"


async def _limit(request: Request, user_id: uuid.UUID) -> None:
    redis: Redis = request.app.state.redis
    await enforce(
        redis, [RateRule("notification_write:user", str(user_id), NOTIFICATION_WRITES_PER_USER)]
    )


def _matrix(found: list[CategoryPreference]) -> PreferencesResponse:
    return PreferencesResponse(
        items=[
            CategoryPreferenceResponse(
                category=p.category, mandatory=p.mandatory, channels=Channels(**p.channels)
            )
            for p in found
        ]
    )


@router.get("/notifications", response_model=NotificationListResponse)
async def list_notifications(
    user: CurrentUser,
    sessions: Sessions,
    response: Response,
    *,
    unread: bool = False,
    workspace_id: uuid.UUID | None = None,
    limit: PageLimit = CURSOR_PAGE_DEFAULT,
    cursor: PageCursor = None,
) -> NotificationListResponse:
    found, following = await notifications.inbox(
        sessions,
        user.user_id,
        unread_only=unread,
        workspace_id=workspace_id,
        limit=limit,
        cursor=cursor,
    )
    response.headers["Cache-Control"] = _NO_STORE
    return NotificationListResponse(
        data=[NotificationResponse.model_validate(n, from_attributes=True) for n in found],
        next_cursor=following,
    )


@router.get("/notifications/unread-count", response_model=UnreadCountResponse)
async def unread_count(
    user: CurrentUser, sessions: Sessions, response: Response
) -> UnreadCountResponse:
    count, more = await notifications.unread_count(sessions, user.user_id)
    response.headers["Cache-Control"] = _NO_STORE
    return UnreadCountResponse(count=count, more=more)


@router.post("/notifications/read-all", status_code=status.HTTP_204_NO_CONTENT)
async def mark_all_read(
    user: CurrentUser,
    sessions: Sessions,
    request: Request,
    workspace_id: uuid.UUID | None = None,
) -> Response:
    await _limit(request, user.user_id)
    await notifications.mark_all_read(sessions, user.user_id, workspace_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT, headers={"Cache-Control": _NO_STORE})


@router.post("/notifications/{notification_id}/read", status_code=status.HTTP_204_NO_CONTENT)
async def mark_read(
    notification_id: uuid.UUID, user: CurrentUser, sessions: Sessions, request: Request
) -> Response:
    await _limit(request, user.user_id)
    try:
        await notifications.mark_read(sessions, user.user_id, notification_id)
    except NotificationError as error:
        raise ApiError(error.status, error.code, str(error)) from None
    return Response(status_code=status.HTTP_204_NO_CONTENT, headers={"Cache-Control": _NO_STORE})


@router.get("/notification-preferences", response_model=PreferencesResponse)
async def get_preferences(
    user: CurrentUser, sessions: Sessions, response: Response
) -> PreferencesResponse:
    found = await notifications.preferences(sessions, user.user_id)
    response.headers["Cache-Control"] = _NO_STORE
    return _matrix(found)


@router.put("/notification-preferences", response_model=PreferencesResponse)
async def replace_preferences(
    body: PreferencesRequest,
    user: CurrentUser,
    sessions: Sessions,
    request: Request,
    response: Response,
) -> PreferencesResponse:
    await _limit(request, user.user_id)
    wanted: dict[str, dict[str, bool]] = {
        item.category: item.channels.model_dump() for item in body.items
    }
    found = await notifications.replace_preferences(sessions, user.user_id, wanted)
    response.headers["Cache-Control"] = _NO_STORE
    return _matrix(found)
