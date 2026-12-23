"""Group invitations for people outside the workspace.

Under /api/v1/workspaces/{workspace_id}/groups/{group_id}/invitations (active
workspace members only, as every workspace route): the group's managers (its
creator while a Member, and Owners and Admins who take part) invite an email,
list the group's invitations and revoke a pending one. The token is never in a
response: it goes to the invitee by mail, after the transaction commits, in a
link whose fragment carries it. Creating is rate limited per user (per minute
and per day) and per workspace (per day), revoking per user.

Under /api/v1/group-invitations, for the holder of a token:

- ``preview`` (no sign-in) names the group, its workspace and the inviter while
  the invitation can be taken up. Rate limited per client IP.
- ``accept`` and ``reject`` (signed in, with the verified email the invitation
  was sent to) answer it; accepting adds the caller to that one group as an
  external participant. Rate limited per user and per client IP.

Every one of them takes the token in a POST body, as joining a workspace does,
never in the query string, so it stays out of access logs and proxies.

Every unusable token (unknown, expired, used, rejected, revoked) gets the same
410 ``invitation_invalid``. Responses are never cached.
"""

import uuid
from datetime import UTC, datetime

from fastapi import APIRouter, BackgroundTasks, Request, Response, status
from redis.asyncio import Redis

from qrza.core.errors import ApiError
from qrza.core.logging import get_logger
from qrza.core.mail import AppLinks, Mailer
from qrza.core.paging import CURSOR_PAGE_DEFAULT, PageCursor, PageLimit
from qrza.core.rate_limit import RateRule, client_key, enforce, refund, reserve
from qrza.modules.auth.public import CurrentUser
from qrza.modules.groups.api.schemas import (
    CreateGroupInvitationRequest,
    GroupInvitationListResponse,
    GroupInvitationPreviewResponse,
    GroupInvitationResponse,
    GroupInvitationTokenRequest,
    JoinedGroupResponse,
)
from qrza.modules.groups.domain.emails import group_invitation_email
from qrza.modules.groups.domain.errors import GroupsError
from qrza.modules.groups.domain.model import GroupInvitation, Page
from qrza.modules.groups.service import invitations
from qrza.modules.tenancy.public import Sessions, WorkspaceSession

router = APIRouter(tags=["group invitations"])

# Per minute.
INVITE_PER_USER = 10
REVOKE_PER_USER = 60
PREVIEW_PER_IP = 30
ANSWER_PER_USER = 10
ANSWER_PER_IP = 30
# Per day (spec 1.5), and per user so one person cannot spend a workspace's budget.
INVITE_PER_WORKSPACE = 50
INVITE_PER_USER_DAY = 30
DAY = 86_400

PRIVATE_NO_STORE = "private, no-store"
_INVITATIONS = "/workspaces/{workspace_id}/groups/{group_id}/invitations"

log = get_logger(__name__)


def _api_error(error: GroupsError) -> ApiError:
    return ApiError(error.status, error.code, error.message)


def _no_store(response: Response) -> None:
    response.headers["Cache-Control"] = PRIVATE_NO_STORE


def _client(request: Request) -> str:
    return client_key(request.client.host if request.client else None)


def _invitation(invitation: GroupInvitation, now: datetime) -> GroupInvitationResponse:
    return GroupInvitationResponse.model_validate(
        {
            "id": invitation.id,
            "email": invitation.email,
            "status": invitation.effective_status(now),
            "expires_at": invitation.expires_at,
        }
    )


async def _send(mailer: Mailer, links: AppLinks, issued: invitations.IssuedInvitation) -> None:
    """Hand the mail over after the transaction committed; log, never raise, on failure."""
    message = group_invitation_email(issued.invitation.email, links.group_invite(issued.token))
    try:
        await mailer.send(message)
    except Exception as error:  # any failure: the manager can invite again
        log.error("email_enqueue_failed", kind="group_invitation", error=type(error).__name__)


# ---------------------------------------------------------------- managers


@router.post(
    _INVITATIONS, status_code=status.HTTP_201_CREATED, response_model=GroupInvitationResponse
)
async def create_invitation(
    *,
    group_id: uuid.UUID,
    body: CreateGroupInvitationRequest,
    scope: WorkspaceSession,
    request: Request,
    response: Response,
    background: BackgroundTasks,
) -> GroupInvitationResponse:
    # Every attempt counts against the caller's per-minute limit; only invitations
    # actually created count against the daily limits (the caller's and the
    # workspace's), so refusals cannot use up either budget.
    redis: Redis = request.app.state.redis
    await enforce(redis, [RateRule("group_invite:user", str(scope.user_id), INVITE_PER_USER)])
    per_user_day = RateRule("group_invite:user_day", str(scope.user_id), INVITE_PER_USER_DAY, DAY)
    per_workspace = RateRule(
        "group_invite:workspace", str(scope.workspace_id), INVITE_PER_WORKSPACE, DAY
    )
    user_day = await reserve(redis, per_user_day)
    try:
        workspace_day = await reserve(redis, per_workspace)
    except ApiError:
        await refund(redis, user_day)
        raise
    try:
        issued = await invitations.create_invitation(scope, group_id, body.email)
    except GroupsError as error:
        await refund(redis, workspace_day)
        await refund(redis, user_day)
        raise _api_error(error) from None
    # Background tasks run after the response, so after the scope's commit.
    background.add_task(_send, request.app.state.mailer, request.app.state.app_links, issued)
    _no_store(response)
    return _invitation(issued.invitation, datetime.now(UTC))


@router.get(_INVITATIONS, response_model=GroupInvitationListResponse)
async def list_invitations(
    group_id: uuid.UUID,
    scope: WorkspaceSession,
    response: Response,
    limit: PageLimit = CURSOR_PAGE_DEFAULT,
    cursor: PageCursor = None,
) -> GroupInvitationListResponse:
    try:
        found, following = await invitations.list_invitations(scope, group_id, Page(limit, cursor))
    except GroupsError as error:
        raise _api_error(error) from None
    _no_store(response)
    now = datetime.now(UTC)
    return GroupInvitationListResponse(
        data=[_invitation(i, now) for i in found], next_cursor=following
    )


@router.delete(f"{_INVITATIONS}/{{invitation_id}}", status_code=status.HTTP_204_NO_CONTENT)
async def revoke_invitation(
    group_id: uuid.UUID, invitation_id: uuid.UUID, scope: WorkspaceSession, request: Request
) -> Response:
    redis: Redis = request.app.state.redis
    await enforce(
        redis, [RateRule("group_invite_revoke:user", str(scope.user_id), REVOKE_PER_USER)]
    )
    try:
        await invitations.revoke_invitation(scope, group_id, invitation_id)
    except GroupsError as error:
        raise _api_error(error) from None
    return Response(
        status_code=status.HTTP_204_NO_CONTENT, headers={"Cache-Control": PRIVATE_NO_STORE}
    )


# ---------------------------------------------------------------- invitees


@router.post("/group-invitations/preview", response_model=GroupInvitationPreviewResponse)
async def preview_invitation(
    body: GroupInvitationTokenRequest,
    request: Request,
    response: Response,
    sessions: Sessions,
) -> GroupInvitationPreviewResponse:
    redis: Redis = request.app.state.redis
    await enforce(redis, [RateRule("group_invite_preview:ip", _client(request), PREVIEW_PER_IP)])
    _no_store(response)
    try:
        found = await invitations.preview(sessions, body.token)
    except GroupsError as error:
        raise _api_error(error) from None
    return GroupInvitationPreviewResponse(
        group_name=found.group_name,
        workspace_name=found.workspace_name,
        inviter_name=found.inviter_name,
        expires_at=found.expires_at,
    )


async def _answer_limits(request: Request, user_id: uuid.UUID) -> None:
    redis: Redis = request.app.state.redis
    await enforce(
        redis,
        [
            RateRule("group_invite_answer:user", str(user_id), ANSWER_PER_USER),
            RateRule("group_invite_answer:ip", _client(request), ANSWER_PER_IP),
        ],
    )


@router.post("/group-invitations/accept", response_model=JoinedGroupResponse)
async def accept_invitation(
    body: GroupInvitationTokenRequest,
    request: Request,
    response: Response,
    user: CurrentUser,
    sessions: Sessions,
) -> JoinedGroupResponse:
    await _answer_limits(request, user.user_id)
    try:
        joined = await invitations.accept(sessions, user.user_id, body.token)
    except GroupsError as error:
        raise _api_error(error) from None
    _no_store(response)
    return JoinedGroupResponse(workspace_id=joined.workspace_id, group_id=joined.group_id)


@router.post("/group-invitations/reject", status_code=status.HTTP_204_NO_CONTENT)
async def reject_invitation(
    body: GroupInvitationTokenRequest, request: Request, user: CurrentUser, sessions: Sessions
) -> Response:
    await _answer_limits(request, user.user_id)
    try:
        await invitations.reject(sessions, user.user_id, body.token)
    except GroupsError as error:
        raise _api_error(error) from None
    return Response(
        status_code=status.HTTP_204_NO_CONTENT, headers={"Cache-Control": PRIVATE_NO_STORE}
    )
