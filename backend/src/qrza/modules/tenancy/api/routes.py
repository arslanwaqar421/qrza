"""/api/v1/workspaces: list, create, read, edit and archive workspaces.

Who may do what (the database enforces the same): any member reads; Owner and
Admin edit; only the Owner archives. Archived workspaces are read-only.
"""

from fastapi import APIRouter, status

from qrza.modules.auth.public import CurrentUser
from qrza.modules.tenancy.api.dependencies import Scope, Sessions, api_error
from qrza.modules.tenancy.api.schemas import (
    CreateWorkspaceRequest,
    UpdateWorkspaceRequest,
    WorkspaceListResponse,
    WorkspaceResponse,
)
from qrza.modules.tenancy.domain.errors import TenancyError
from qrza.modules.tenancy.domain.model import NewWorkspace, Workspace, WorkspaceChanges
from qrza.modules.tenancy.service import workspaces

router = APIRouter(prefix="/workspaces", tags=["workspaces"])


def workspace_response(workspace: Workspace) -> WorkspaceResponse:
    return WorkspaceResponse.model_validate(workspace, from_attributes=True)


@router.get("", response_model=WorkspaceListResponse)
async def list_workspaces(user: CurrentUser, sessions: Sessions) -> WorkspaceListResponse:
    found = await workspaces.list_workspaces(sessions, user.user_id)
    return WorkspaceListResponse(items=[workspace_response(w) for w in found])


@router.post("", status_code=status.HTTP_201_CREATED, response_model=WorkspaceResponse)
async def create_workspace(
    body: CreateWorkspaceRequest, user: CurrentUser, sessions: Sessions
) -> WorkspaceResponse:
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
async def update_workspace(body: UpdateWorkspaceRequest, scope: Scope) -> WorkspaceResponse:
    sent = body.model_fields_set
    changes = WorkspaceChanges(
        name=body.name,
        description=body.description or None,
        description_given="description" in sent,
        base_currency=body.base_currency,
        settlement_policy=body.settlement_policy,
    )
    try:
        return workspace_response(await workspaces.update_workspace(scope, changes))
    except TenancyError as error:
        raise api_error(error) from None


@router.post("/{workspace_id}/archive", response_model=WorkspaceResponse)
async def archive_workspace(scope: Scope) -> WorkspaceResponse:
    try:
        return workspace_response(await workspaces.archive_workspace(scope))
    except TenancyError as error:
        raise api_error(error) from None
