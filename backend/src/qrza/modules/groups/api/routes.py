"""Groups, participants, balances and categories.

Under /api/v1/workspaces/{workspace_id} (active workspace members only; anyone
else gets the same 404 as for a workspace that does not exist):

- groups: Owners, Admins and Members create them and become their first
  participant and a manager. Groups are private: a member who does not take
  part gets the same 404 as for a group that does not exist. Managers (the
  creator while an Owner, Admin or Member, and Owners and Admins who take part)
  rename and archive them (not while debts are open), restore archived ones,
  and add and remove participants. Archived groups are read-only until restored.
- ``?oversight=true`` lets an Owner or Admin read every group of the workspace,
  its participants, balances and activity, while the Owner has oversight turned
  on for the workspace (403 oversight_disabled otherwise). It is refused (403)
  for anyone else, never honoured on a write, and every such read is audited.
- activity: the group's timeline (expenses, edits, settlements, write-offs,
  people and settings, oversight reads), newest first, for whoever can see the
  group, external participants included.
- participants: names, derived roles and status, never an email. Anyone leaves
  but the last manager; leaving or removal waits until the person owes and is
  owed nothing there. A creator who is a Member cannot remove an Owner or Admin.
  Leaving or being removed from the workspace ends every participation there.
- writes are rate limited per user.
- categories: the system set plus the workspace's own; Owners, Admins and
  Members add them.

External participants (who joined one group by invitation and are no members of
the workspace) reach only GET groups/{group_id}, its participants and activity,
and leaving it,
through ``GroupSession``; every other route here answers them 404.

Lists take ``limit`` (1 to 100) and ``cursor`` and answer ``{data, next_cursor}``.
"""

import uuid
from typing import Annotated

from fastapi import APIRouter, Query, Request, Response, status
from redis.asyncio import Redis

from qrza.core.errors import ApiError
from qrza.core.money import Money
from qrza.core.paging import CURSOR_PAGE_DEFAULT, PageCursor, PageLimit
from qrza.core.rate_limit import RateRule, enforce
from qrza.modules.audit.public import ActivityListResponse, activity_page
from qrza.modules.groups.api.dependencies import GroupSession
from qrza.modules.groups.api.schemas import (
    AddParticipantRequest,
    BalanceResponse,
    CategoryListResponse,
    CategoryResponse,
    CreateCategoryRequest,
    CreateGroupRequest,
    GroupBalancesResponse,
    GroupListResponse,
    GroupResponse,
    ParticipantListResponse,
    ParticipantResponse,
    UpdateGroupRequest,
)
from qrza.modules.groups.domain.errors import GroupsError
from qrza.modules.groups.domain.model import (
    Category,
    Group,
    GroupChanges,
    NewCategory,
    NewGroup,
    Page,
    Participant,
    ParticipantBalance,
)
from qrza.modules.groups.service import categories, groups, participants
from qrza.modules.tenancy.public import WorkspaceSession

router = APIRouter(prefix="/workspaces/{workspace_id}", tags=["groups"])

# Per minute, per user.
GROUP_CREATE_PER_USER = 30
GROUP_UPDATE_PER_USER = 60
GROUP_ARCHIVE_PER_USER = 30
PARTICIPANT_CHANGE_PER_USER = 60
GROUP_LEAVE_PER_USER = 30
CATEGORY_CREATE_PER_USER = 30
Oversight = Annotated[bool, Query(description="Owner/Admin read of groups they are not in")]


async def _limit(request: Request, scope: WorkspaceSession, action: str, limit: int) -> None:
    """Count one ``action`` against the caller's per-minute limit (429 past it)."""
    redis: Redis = request.app.state.redis
    await enforce(redis, [RateRule(f"{action}:user", str(scope.user_id), limit)])


def _api_error(error: GroupsError) -> ApiError:
    return ApiError(error.status, error.code, error.message)


def _group(group: Group) -> GroupResponse:
    return GroupResponse.model_validate(group, from_attributes=True)


def _participant(participant: Participant) -> ParticipantResponse:
    return ParticipantResponse.model_validate(participant, from_attributes=True)


def _category(category: Category) -> CategoryResponse:
    return CategoryResponse.model_validate(category, from_attributes=True)


def _balance(balance: ParticipantBalance) -> BalanceResponse:
    amount = Money(abs(balance.net), balance.currency).to_decimal()
    return BalanceResponse(
        user_id=balance.user_id,
        display_name=balance.display_name,
        net=str(-amount if balance.net < 0 else amount),
    )


# ---------------------------------------------------------------- groups


@router.get("/groups", response_model=GroupListResponse)
async def list_groups(
    scope: WorkspaceSession,
    limit: PageLimit = CURSOR_PAGE_DEFAULT,
    cursor: PageCursor = None,
    oversight: Oversight = False,
) -> GroupListResponse:
    try:
        found, following = await groups.list_groups(scope, Page(limit, cursor), oversight=oversight)
    except GroupsError as error:
        raise _api_error(error) from None
    return GroupListResponse(data=[_group(g) for g in found], next_cursor=following)


@router.post("/groups", status_code=status.HTTP_201_CREATED, response_model=GroupResponse)
async def create_group(
    body: CreateGroupRequest, scope: WorkspaceSession, request: Request
) -> GroupResponse:
    await _limit(request, scope, "group_create", GROUP_CREATE_PER_USER)
    try:
        created = await groups.create_group(
            scope, NewGroup(name=body.name, description=body.description or None)
        )
    except GroupsError as error:
        raise _api_error(error) from None
    return _group(created)


@router.get("/groups/{group_id}", response_model=GroupResponse)
async def get_group(
    group_id: uuid.UUID, scope: GroupSession, oversight: Oversight = False
) -> GroupResponse:
    try:
        return _group(await groups.get_group(scope, group_id, oversight=oversight))
    except GroupsError as error:
        raise _api_error(error) from None


@router.patch("/groups/{group_id}", response_model=GroupResponse)
async def update_group(
    group_id: uuid.UUID, body: UpdateGroupRequest, scope: WorkspaceSession, request: Request
) -> GroupResponse:
    await _limit(request, scope, "group_update", GROUP_UPDATE_PER_USER)
    changes = GroupChanges(
        name=body.name,
        description=body.description or None,
        description_given="description" in body.model_fields_set,
    )
    try:
        return _group(await groups.update_group(scope, group_id, changes))
    except GroupsError as error:
        raise _api_error(error) from None


@router.post("/groups/{group_id}/archive", response_model=GroupResponse)
async def archive_group(
    group_id: uuid.UUID, scope: WorkspaceSession, request: Request
) -> GroupResponse:
    await _limit(request, scope, "group_archive", GROUP_ARCHIVE_PER_USER)
    try:
        return _group(await groups.archive_group(scope, group_id))
    except GroupsError as error:
        raise _api_error(error) from None


@router.post("/groups/{group_id}/restore", response_model=GroupResponse)
async def restore_group(
    group_id: uuid.UUID, scope: WorkspaceSession, request: Request
) -> GroupResponse:
    await _limit(request, scope, "group_archive", GROUP_ARCHIVE_PER_USER)
    try:
        return _group(await groups.restore_group(scope, group_id))
    except GroupsError as error:
        raise _api_error(error) from None


# ---------------------------------------------------------------- participants


@router.get("/groups/{group_id}/participants", response_model=ParticipantListResponse)
async def list_participants(
    group_id: uuid.UUID,
    scope: GroupSession,
    limit: PageLimit = CURSOR_PAGE_DEFAULT,
    cursor: PageCursor = None,
    oversight: Oversight = False,
) -> ParticipantListResponse:
    try:
        found, following = await participants.list_participants(
            scope, group_id, Page(limit, cursor), oversight=oversight
        )
    except GroupsError as error:
        raise _api_error(error) from None
    return ParticipantListResponse(data=[_participant(p) for p in found], next_cursor=following)


@router.post(
    "/groups/{group_id}/participants",
    status_code=status.HTTP_201_CREATED,
    response_model=ParticipantResponse,
)
async def add_participant(
    group_id: uuid.UUID, body: AddParticipantRequest, scope: WorkspaceSession, request: Request
) -> ParticipantResponse:
    await _limit(request, scope, "participant_change", PARTICIPANT_CHANGE_PER_USER)
    try:
        return _participant(await participants.add_participant(scope, group_id, body.user_id))
    except GroupsError as error:
        raise _api_error(error) from None


@router.delete("/groups/{group_id}/participants/{user_id}", status_code=status.HTTP_204_NO_CONTENT)
async def remove_participant(
    group_id: uuid.UUID, user_id: uuid.UUID, scope: WorkspaceSession, request: Request
) -> Response:
    await _limit(request, scope, "participant_change", PARTICIPANT_CHANGE_PER_USER)
    try:
        await participants.remove_participant(scope, group_id, user_id)
    except GroupsError as error:
        raise _api_error(error) from None
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/groups/{group_id}/leave", status_code=status.HTTP_204_NO_CONTENT)
async def leave_group(group_id: uuid.UUID, scope: GroupSession, request: Request) -> Response:
    await _limit(request, scope, "group_leave", GROUP_LEAVE_PER_USER)
    try:
        await participants.leave(scope, group_id)
    except GroupsError as error:
        raise _api_error(error) from None
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/groups/{group_id}/activity", response_model=ActivityListResponse)
async def group_activity(
    *,
    group_id: uuid.UUID,
    scope: GroupSession,
    response: Response,
    limit: PageLimit = CURSOR_PAGE_DEFAULT,
    cursor: PageCursor = None,
    oversight: Oversight = False,
) -> ActivityListResponse:
    try:
        found, following = await groups.activity(
            scope, group_id, limit, cursor, oversight=oversight
        )
    except GroupsError as error:
        raise _api_error(error) from None
    response.headers["Cache-Control"] = "private, no-store"
    return activity_page(found, following)


@router.get("/groups/{group_id}/balances", response_model=GroupBalancesResponse)
async def group_balances(
    group_id: uuid.UUID, scope: WorkspaceSession, oversight: Oversight = False
) -> GroupBalancesResponse:
    try:
        currency, found = await participants.group_balances(scope, group_id, oversight=oversight)
    except GroupsError as error:
        raise _api_error(error) from None
    return GroupBalancesResponse(currency=currency, items=[_balance(b) for b in found])


# ---------------------------------------------------------------- categories


@router.get("/categories", response_model=CategoryListResponse)
async def list_categories(
    scope: WorkspaceSession, limit: PageLimit = CURSOR_PAGE_DEFAULT, cursor: PageCursor = None
) -> CategoryListResponse:
    found, following = await categories.list_categories(scope, Page(limit, cursor))
    return CategoryListResponse(data=[_category(c) for c in found], next_cursor=following)


@router.post("/categories", status_code=status.HTTP_201_CREATED, response_model=CategoryResponse)
async def create_category(
    body: CreateCategoryRequest, scope: WorkspaceSession, request: Request
) -> CategoryResponse:
    await _limit(request, scope, "category_create", CATEGORY_CREATE_PER_USER)
    try:
        created = await categories.create_category(
            scope, NewCategory(name=body.name, icon=body.icon, color=body.color)
        )
    except GroupsError as error:
        raise _api_error(error) from None
    return _category(created)
