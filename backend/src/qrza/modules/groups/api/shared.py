"""``GET /api/v1/me/shared-groups``: the groups the caller is a guest of (an external
participant, no member of the workspace), last joined first.

Each comes with who shared it, its workspace's name, currency and settlement policy,
which a guest cannot read from the workspace itself, and the caller's own net there:
positive when they are owed, negative when they owe. Never cached.
"""

from fastapi import APIRouter, Response

from qrza.core.paging import CURSOR_PAGE_DEFAULT, PageCursor, PageLimit
from qrza.modules.auth.public import CurrentUser
from qrza.modules.groups.api.schemas import SharedGroupListResponse, SharedGroupResponse
from qrza.modules.groups.domain.model import Page
from qrza.modules.groups.service.shared import list_shared_groups
from qrza.modules.tenancy.public import Sessions

router = APIRouter(tags=["groups"])


@router.get("/me/shared-groups", response_model=SharedGroupListResponse)
async def shared_groups(
    user: CurrentUser,
    sessions: Sessions,
    response: Response,
    limit: PageLimit = CURSOR_PAGE_DEFAULT,
    cursor: PageCursor = None,
) -> SharedGroupListResponse:
    found, following = await list_shared_groups(sessions, user.user_id, Page(limit, cursor))
    response.headers["Cache-Control"] = "private, no-store"
    return SharedGroupListResponse(
        data=[SharedGroupResponse.model_validate(g, from_attributes=True) for g in found],
        next_cursor=following,
    )
