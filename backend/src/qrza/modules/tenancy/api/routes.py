"""/api/v1/workspaces: list, create, read, edit, archive and restore workspaces.

Who may do what (the database enforces the same): any member reads; Owner and
Admin edit (``PATCH {ws}/settings`` for the settlement policy, the base currency
until the first expense locks it, and the oversight switch, which only the Owner
turns); only the Owner archives and restores. Creating a workspace needs a verified email
(403 ``email_not_verified``). Archived workspaces are read-only. Writes
are rate limited per user. The list takes ``limit`` (1 to 100) and ``cursor``
and answers ``{data, next_cursor}``.
"""

import uuid

from fastapi import APIRouter, Request, status
from redis.asyncio import Redis

from qrza.core.errors import ApiError
from qrza.core.paging import CURSOR_PAGE_DEFAULT, PageCursor, PageLimit
from qrza.core.rate_limit import RateRule, enforce
from qrza.modules.auth.public import CurrentUser, get_own_profile
from qrza.modules.tenancy.api.dependencies import Scope, Sessions, api_error
from qrza.modules.tenancy.api.schemas import (
    CreateWorkspaceRequest,
    UpdateSettingsRequest,
    UpdateWorkspaceRequest,
    WorkspaceListResponse,
    WorkspaceResponse,
)
from qrza.modules.tenancy.domain.errors import TenancyError
from qrza.modules.tenancy.domain.model import NewWorkspace, Workspace, WorkspaceChanges
from qrza.modules.tenancy.service import workspaces

router = APIRouter(prefix="/workspaces", tags=["workspaces"])

# Per minute, per user.
WORKSPACE_CREATE_PER_USER = 10
WORKSPACE_UPDATE_PER_USER = 60
WORKSPACE_ARCHIVE_PER_USER = 30
WORKSPACE_RESTORE_PER_USER = 30


async def _limit(request: Request, user_id: uuid.UUID, action: str, limit: int) -> None:
    """Count one ``action`` against the caller's per-minute limit (429 past it)."""
    redis: Redis = request.app.state.redis
    await enforce(redis, [RateRule(f"{action}:user", str(user_id), limit)])


def workspace_response(workspace: Workspace) -> WorkspaceResponse:
    return WorkspaceResponse.model_validate(workspace, from_attributes=True)


@router.get("", response_model=WorkspaceListResponse)
async def list_workspaces(
    user: CurrentUser,
    sessions: Sessions,
    limit: PageLimit = CURSOR_PAGE_DEFAULT,
    cursor: PageCursor = None,
) -> WorkspaceListResponse:
    found, following = await workspaces.list_workspaces(sessions, user.user_id, limit, cursor)
    return WorkspaceListResponse(data=[workspace_response(w) for w in found], next_cursor=following)


@router.post("", status_code=status.HTTP_201_CREATED, response_model=WorkspaceResponse)
async def create_workspace(
    body: CreateWorkspaceRequest, user: CurrentUser, sessions: Sessions, request: Request
) -> WorkspaceResponse:
    await _limit(request, user.user_id, "workspace_create", WORKSPACE_CREATE_PER_USER)
    profile = await get_own_profile(sessions, user.user_id)
    if profile is None or profile.email_verified_at is None:
        raise ApiError(403, "email_not_verified", "Verify your email to create a workspace.")
    created = await workspaces.create_workspace(
        sessions,
        user.user_id,
        NewWorkspace(
            name=body.name,
            description=body.description or None,
            base_currency=body.base_currency,
            settlement_policy=body.settlement_policy,
        ),
    )
    return workspace_response(created)


@router.get("/{workspace_id}", response_model=WorkspaceResponse)
async def get_workspace(scope: Scope) -> WorkspaceResponse:
    try:
        return workspace_response(await workspaces.get_workspace(scope))
    except TenancyError as error:
        raise api_error(error) from None


@router.patch("/{workspace_id}", response_model=WorkspaceResponse)
async def update_workspace(
    body: UpdateWorkspaceRequest, scope: Scope, request: Request
) -> WorkspaceResponse:
    await _limit(request, scope.user_id, "workspace_update", WORKSPACE_UPDATE_PER_USER)
    sent = body.model_fields_set
    changes = WorkspaceChanges(
        name=body.name,
        description=body.description or None,
        description_given="description" in sent,
        base_currency=body.base_currency,
        settlement_policy=body.settlement_policy,
        oversight_enabled=body.oversight_enabled,
    )
    try:
        return workspace_response(await workspaces.update_workspace(scope, changes))
    except TenancyError as error:
        raise api_error(error) from None


@router.patch("/{workspace_id}/settings", response_model=WorkspaceResponse)
async def update_settings(
    body: UpdateSettingsRequest, scope: Scope, request: Request
) -> WorkspaceResponse:
    await _limit(request, scope.user_id, "workspace_update", WORKSPACE_UPDATE_PER_USER)
    changes = WorkspaceChanges(
        base_currency=body.base_currency,
        settlement_policy=body.settlement_policy,
        oversight_enabled=body.oversight_enabled,
    )
    try:
        return workspace_response(await workspaces.update_workspace(scope, changes))
    except TenancyError as error:
        raise api_error(error) from None


@router.post("/{workspace_id}/archive", response_model=WorkspaceResponse)
async def archive_workspace(scope: Scope, request: Request) -> WorkspaceResponse:
    await _limit(request, scope.user_id, "workspace_archive", WORKSPACE_ARCHIVE_PER_USER)
    try:
        return workspace_response(await workspaces.archive_workspace(scope))
    except TenancyError as error:
        raise api_error(error) from None


@router.post("/{workspace_id}/restore", response_model=WorkspaceResponse)
async def restore_workspace(scope: Scope, request: Request) -> WorkspaceResponse:
    await _limit(request, scope.user_id, "workspace_restore", WORKSPACE_RESTORE_PER_USER)
    try:
        return workspace_response(await workspaces.restore_workspace(scope))
    except TenancyError as error:
        raise api_error(error) from None
