"""Members, invitations and joining.

Under /api/v1/workspaces/{workspace_id} (active members only; anyone else gets
the same 404 as for a workspace that does not exist):

- members: any member lists them (name and role, never an email); Owner and
  Admin change roles and remove people as the role matrix allows; anyone but
  the Owner leaves. The list takes ``limit`` (1 to 200) and ``offset`` and
  answers ``next_offset``. Role changes, removals and leaving are rate limited
  per user.
- invitations: Owner and Admin create, list and revoke them. Creating is rate
  limited per workspace and per user, revoking per user.

/api/v1/invitations/accept joins the workspace of a token the caller holds. It
is rate limited per user and per client IP, and every refusal is the same
response: 404 ``invitation_invalid``, or 403 ``email_unverified`` for a caller
whose own email is not verified.
"""

import uuid
from datetime import UTC, datetime

from fastapi import APIRouter, Request, Response, status
from redis.asyncio import Redis

from qrza.core.errors import ApiError
from qrza.core.paging import Limit, Offset
from qrza.core.rate_limit import RateRule, client_key, enforce, refund, reserve
from qrza.modules.auth.public import CurrentUser
from qrza.modules.membership.api.schemas import (
    AcceptInvitationRequest,
    ChangeRoleRequest,
    CreatedInvitationResponse,
    CreateInvitationRequest,
    InvitationListResponse,
    InvitationResponse,
    MemberListResponse,
    MemberResponse,
)
from qrza.modules.membership.domain.errors import MembershipError
from qrza.modules.membership.domain.model import Invitation, Member, NewInvitation
from qrza.modules.membership.service import invitations, members
from qrza.modules.tenancy.public import (
    Sessions,
    WorkspaceResponse,
    WorkspaceSession,
    workspace_response,
)

router = APIRouter(tags=["membership"])

# Per minute.
ACCEPT_PER_USER = 10
ACCEPT_PER_IP = 30
INVITE_PER_USER = 10
INVITE_REVOKE_PER_USER = 60
ROLE_CHANGE_PER_USER = 60
MEMBER_REMOVE_PER_USER = 60
LEAVE_PER_USER = 30
# Per hour.
INVITE_PER_WORKSPACE = 30
HOUR = 3600

NO_STORE = {"Cache-Control": "no-store", "Pragma": "no-cache"}


async def _limit(request: Request, user_id: uuid.UUID, action: str, limit: int) -> None:
    """Count one ``action`` against the caller's per-minute limit (429 past it)."""
    redis: Redis = request.app.state.redis
    await enforce(redis, [RateRule(f"{action}:user", str(user_id), limit)])


def _api_error(error: MembershipError) -> ApiError:
    return ApiError(error.status, error.code, error.message)


def _member(member: Member) -> MemberResponse:
    return MemberResponse(
        id=member.user_id,
        display_name=member.display_name,
        role=member.role,
        status=member.status,
        joined_at=member.joined_at,
    )


def _invitation(invitation: Invitation, now: datetime) -> InvitationResponse:
    return InvitationResponse(
        id=invitation.id,
        kind=invitation.kind,
        email=invitation.email,
        role=invitation.role,
        max_uses=invitation.max_uses,
        use_count=invitation.use_count,
        status=invitation.effective_status(now),
        expires_at=invitation.expires_at,
        created_by=invitation.created_by,
        created_at=invitation.created_at,
    )


# ---------------------------------------------------------------- members


@router.get("/workspaces/{workspace_id}/members", response_model=MemberListResponse)
async def list_members(
    scope: WorkspaceSession, limit: Limit = 50, offset: Offset = 0
) -> MemberListResponse:
    found, next_offset = await members.list_members(scope, limit, offset)
    return MemberListResponse(items=[_member(m) for m in found], next_offset=next_offset)


@router.patch("/workspaces/{workspace_id}/members/{user_id}", response_model=MemberResponse)
async def change_role(
    user_id: uuid.UUID, body: ChangeRoleRequest, scope: WorkspaceSession, request: Request
) -> MemberResponse:
    await _limit(request, scope.user_id, "member_role_change", ROLE_CHANGE_PER_USER)
    try:
        return _member(await members.change_role(scope, user_id, body.role))
    except MembershipError as error:
        raise _api_error(error) from None


@router.delete(
    "/workspaces/{workspace_id}/members/{user_id}", status_code=status.HTTP_204_NO_CONTENT
)
async def remove_member(user_id: uuid.UUID, scope: WorkspaceSession, request: Request) -> Response:
    await _limit(request, scope.user_id, "member_remove", MEMBER_REMOVE_PER_USER)
    try:
        await members.remove_member(scope, user_id)
    except MembershipError as error:
        raise _api_error(error) from None
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/workspaces/{workspace_id}/leave", status_code=status.HTTP_204_NO_CONTENT)
async def leave(scope: WorkspaceSession, request: Request) -> Response:
    await _limit(request, scope.user_id, "workspace_leave", LEAVE_PER_USER)
    try:
        await members.leave(scope)
    except MembershipError as error:
        raise _api_error(error) from None
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# ---------------------------------------------------------------- invitations


@router.post(
    "/workspaces/{workspace_id}/invitations",
    status_code=status.HTTP_201_CREATED,
    response_model=CreatedInvitationResponse,
)
async def create_invitation(
    body: CreateInvitationRequest, scope: WorkspaceSession, request: Request, response: Response
) -> CreatedInvitationResponse:
    # Every attempt counts against the caller; only invitations actually created
    # count against the workspace, so nobody can use up its budget with refusals.
    redis: Redis = request.app.state.redis
    await enforce(redis, [RateRule("invitation_create:user", str(scope.user_id), INVITE_PER_USER)])
    per_workspace = RateRule(
        "invitation_create:workspace", str(scope.workspace_id), INVITE_PER_WORKSPACE, HOUR
    )
    reservation = await reserve(redis, per_workspace)
    try:
        issued = await invitations.create_invitation(
            scope,
            NewInvitation(
                kind=body.kind,
                email=body.email,
                role=body.role,
                max_uses=body.max_uses,
                expires_in_days=body.expires_in_days,
            ),
        )
    except MembershipError as error:
        await refund(redis, reservation)
        raise _api_error(error) from None
    except BaseException:
        # Nothing was created, so the workspace's budget is not spent.
        await refund(redis, reservation)
        raise
    response.headers.update(NO_STORE)
    shown = _invitation(issued.invitation, datetime.now(UTC))
    return CreatedInvitationResponse(**shown.model_dump(), token=issued.token)


@router.get("/workspaces/{workspace_id}/invitations", response_model=InvitationListResponse)
async def list_invitations(scope: WorkspaceSession) -> InvitationListResponse:
    try:
        found = await invitations.list_invitations(scope)
    except MembershipError as error:
        raise _api_error(error) from None
    now = datetime.now(UTC)
    return InvitationListResponse(items=[_invitation(i, now) for i in found])


@router.post(
    "/workspaces/{workspace_id}/invitations/{invitation_id}/revoke",
    response_model=InvitationResponse,
)
async def revoke_invitation(
    invitation_id: uuid.UUID, scope: WorkspaceSession, request: Request
) -> InvitationResponse:
    await _limit(request, scope.user_id, "invitation_revoke", INVITE_REVOKE_PER_USER)
    try:
        revoked = await invitations.revoke_invitation(scope, invitation_id)
    except MembershipError as error:
        raise _api_error(error) from None
    return _invitation(revoked, datetime.now(UTC))


@router.post("/invitations/accept", response_model=WorkspaceResponse)
async def accept_invitation(
    body: AcceptInvitationRequest, request: Request, user: CurrentUser, sessions: Sessions
) -> WorkspaceResponse:
    redis: Redis = request.app.state.redis
    ip = client_key(request.client.host if request.client else None)
    await enforce(
        redis,
        [
            RateRule("invitation_accept:user", str(user.user_id), ACCEPT_PER_USER),
            RateRule("invitation_accept:ip", ip, ACCEPT_PER_IP),
        ],
    )
    try:
        workspace = await invitations.accept_invitation(sessions, user.user_id, body.token)
    except MembershipError as error:
        raise _api_error(error) from None
    return workspace_response(workspace)
