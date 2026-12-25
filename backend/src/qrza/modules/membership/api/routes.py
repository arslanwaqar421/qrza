"""Members, invitations and joining.

Under /api/v1/workspaces/{workspace_id} (active members only; anyone else gets
the same 404 as for a workspace that does not exist):

- members: any member lists them (name and role, never an email; ``q`` matches
  part of a name, ``role`` keeps one role; each shows ``deactivated``, and a search leaves out
  deactivated accounts) and reads ``directory``, the same
  people as a lightweight picker (id, name and role; ``q`` too; never
  deactivated accounts); Owner and
  Admin change roles and remove people as the role matrix allows; anyone but
  the Owner leaves. The list takes ``limit`` (1 to 100) and ``cursor`` and
  answers ``{data, next_cursor}``. Role changes, removals and leaving are rate limited
  per user.
- invitations: Owner and Admin create, list and revoke them. Creating is rate
  limited per workspace and per user, revoking per user. An email invitation is
  also mailed to the invitee, after the response; its token is still returned
  once, so the inviter can share it another way.
- ownership-transfers: the Owner offers ownership to an active member and may
  cancel the offer; its target accepts (becoming Owner, the previous Owner
  becoming Admin) or declines. ``pending`` shows the open offer to those two
  only. Offering and accepting need an active workspace; declining and
  cancelling also work in an archived one, to clear a stale offer. An offer ends
  by itself when its target leaves or is removed. Every write is rate limited
  per user; responses are never cached.

``invitation-links`` creates a shareable link (role, expiry, optional use
limit); it is ``invitations`` with ``kind: link``, under the same limits.
Revoking stays ``POST .../invitations/{id}/revoke``.

For the holder of a token, which always travels in a POST body, never in a URL:
/api/v1/invitations/preview (no sign-in, rate limited per client IP) names the
workspace, the inviter, the role and the expiry; /api/v1/invitations/accept
joins; /api/v1/invitations/reject declines (an email invitation can no longer be
accepted after; a shared link is left as it is). Accepting and rejecting share
one rate limit per user and per client IP, and every refusal is the same
response: 404 ``invitation_invalid``, or 403 ``email_unverified`` for a caller
whose own email is not verified (preview: always 404).
"""

import uuid
from datetime import UTC, datetime
from typing import Annotated, Literal

from fastapi import APIRouter, BackgroundTasks, Query, Request, Response, status
from pydantic import AfterValidator
from redis.asyncio import Redis

from qrza.core.errors import ApiError
from qrza.core.logging import get_logger
from qrza.core.mail import AppLinks, Mailer
from qrza.core.paging import CURSOR_PAGE_DEFAULT, PageCursor, PageLimit
from qrza.core.rate_limit import RateRule, client_key, enforce, refund, reserve
from qrza.core.text import clean_text
from qrza.modules.auth.public import CurrentUser
from qrza.modules.membership.api.schemas import (
    AcceptInvitationRequest,
    ChangeRoleRequest,
    CreatedInvitationResponse,
    CreateInvitationLinkRequest,
    CreateInvitationRequest,
    DirectoryEntryResponse,
    DirectoryResponse,
    InvitationListResponse,
    InvitationPreviewResponse,
    InvitationResponse,
    MemberListResponse,
    MemberResponse,
    OfferTransferRequest,
    PendingTransferResponse,
    TransferPersonResponse,
    TransferResponse,
)
from qrza.modules.membership.domain.emails import workspace_invitation_email
from qrza.modules.membership.domain.errors import MembershipError
from qrza.modules.membership.domain.model import (
    Invitation,
    Member,
    NewInvitation,
    OwnershipTransfer,
)
from qrza.modules.membership.service import invitations, members, transfers
from qrza.modules.tenancy.public import (
    Sessions,
    WorkspaceResponse,
    WorkspaceScope,
    WorkspaceSession,
    workspace_response,
)

router = APIRouter(tags=["membership"])

# Per minute.
ACCEPT_PER_USER = 10
ACCEPT_PER_IP = 30
PREVIEW_PER_IP = 30
INVITE_PER_USER = 10
INVITE_REVOKE_PER_USER = 60
ROLE_CHANGE_PER_USER = 60
MEMBER_REMOVE_PER_USER = 60
LEAVE_PER_USER = 30
TRANSFER_WRITES_PER_USER = 10
# Per hour.
INVITE_PER_WORKSPACE = 30
HOUR = 3600
# Per day (API spec 1.5).
INVITE_PER_WORKSPACE_DAY = 50
DAY = 86400

log = get_logger(__name__)

SEARCH_MAX = 80  # a display name is at most 80 characters


def _search_text(value: str | None) -> str | None:
    """Stripped, with no control characters (which Postgres would refuse), not blank."""
    cleaned = clean_text(value)
    if cleaned == "":
        raise ValueError("must not be blank")
    return cleaned if isinstance(cleaned, str) else None


Search = Annotated[
    str | None,
    Query(alias="q", min_length=1, max_length=SEARCH_MAX, description="Part of a name"),
    AfterValidator(_search_text),
]
RoleFilter = Annotated[Literal["owner", "admin", "member", "viewer"] | None, Query(alias="role")]

NO_STORE = {"Cache-Control": "no-store", "Pragma": "no-cache"}
PRIVATE_NO_STORE = "private, no-store"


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
        deactivated=member.deactivated,
        avatar_id=member.avatar_id,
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


def _transfer(transfer: OwnershipTransfer) -> TransferResponse:
    return TransferResponse(
        id=transfer.id,
        workspace_id=transfer.workspace_id,
        from_user=TransferPersonResponse(id=transfer.from_user_id, display_name=transfer.from_name),
        to_user=TransferPersonResponse(id=transfer.to_user_id, display_name=transfer.to_name),
        status=transfer.effective_status(datetime.now(UTC)),
        expires_at=transfer.expires_at,
        created_at=transfer.created_at,
        responded_at=transfer.responded_at,
    )


# ---------------------------------------------------------------- members


@router.get("/workspaces/{workspace_id}/members", response_model=MemberListResponse)
async def list_members(
    scope: WorkspaceSession,
    limit: PageLimit = CURSOR_PAGE_DEFAULT,
    cursor: PageCursor = None,
    search: Search = None,
    role: RoleFilter = None,
) -> MemberListResponse:
    found, following = await members.list_members(scope, limit, cursor, search=search, role=role)
    return MemberListResponse(data=[_member(m) for m in found], next_cursor=following)


@router.get("/workspaces/{workspace_id}/directory", response_model=DirectoryResponse)
async def directory(
    scope: WorkspaceSession,
    limit: PageLimit = CURSOR_PAGE_DEFAULT,
    cursor: PageCursor = None,
    search: Search = None,
) -> DirectoryResponse:
    found, following = await members.list_members(
        scope, limit, cursor, search=search, hide_deactivated=True
    )
    return DirectoryResponse(
        data=[
            DirectoryEntryResponse(
                id=m.user_id, display_name=m.display_name, role=m.role, avatar_id=m.avatar_id
            )
            for m in found
        ],
        next_cursor=following,
    )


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


async def _send(mailer: Mailer, links: AppLinks, email: str, token: str, days: int) -> None:
    """Hand the mail over after the transaction committed; log, never raise, on failure."""
    message = workspace_invitation_email(email, links.workspace_invite(token), days)
    try:
        await mailer.send(message)
    except Exception as error:  # any failure: the inviter still has the link to share
        log.error("email_enqueue_failed", kind="workspace_invitation", error=type(error).__name__)


async def _issue(
    scope: WorkspaceScope, new: NewInvitation, request: Request, response: Response
) -> CreatedInvitationResponse:
    # Every attempt counts against the caller; only invitations actually created
    # count against the workspace, so nobody can use up its budget with refusals.
    redis: Redis = request.app.state.redis
    await enforce(redis, [RateRule("invitation_create:user", str(scope.user_id), INVITE_PER_USER)])
    per_workspace = RateRule(
        "invitation_create:workspace", str(scope.workspace_id), INVITE_PER_WORKSPACE, HOUR
    )
    per_workspace_day = RateRule(
        "invitation_create:workspace_day", str(scope.workspace_id), INVITE_PER_WORKSPACE_DAY, DAY
    )
    reservation = await reserve(redis, per_workspace)
    try:
        day_reservation = await reserve(redis, per_workspace_day)
    except ApiError:
        await refund(redis, reservation)
        raise
    try:
        issued = await invitations.create_invitation(scope, new)
    except MembershipError as error:
        await refund(redis, day_reservation)
        await refund(redis, reservation)
        raise _api_error(error) from None
    except BaseException:
        # Nothing was created, so the workspace's budget is not spent.
        await refund(redis, day_reservation)
        await refund(redis, reservation)
        raise
    response.headers.update(NO_STORE)
    shown = _invitation(issued.invitation, datetime.now(UTC))
    return CreatedInvitationResponse(**shown.model_dump(), token=issued.token)


@router.post(
    "/workspaces/{workspace_id}/invitations",
    status_code=status.HTTP_201_CREATED,
    response_model=CreatedInvitationResponse,
)
async def create_invitation(
    body: CreateInvitationRequest,
    scope: WorkspaceSession,
    request: Request,
    response: Response,
    background: BackgroundTasks,
) -> CreatedInvitationResponse:
    new = NewInvitation(
        kind=body.kind,
        email=body.email,
        role=body.role,
        max_uses=body.max_uses,
        expires_in_days=body.expires_in_days,
    )
    created = await _issue(scope, new, request, response)
    if created.email is not None:
        # Background tasks run after the response, so after the scope's commit.
        state = request.app.state
        background.add_task(
            _send,
            state.mailer,
            state.app_links,
            created.email,
            created.token,
            body.expires_in_days,
        )
    return created


@router.post(
    "/workspaces/{workspace_id}/invitation-links",
    status_code=status.HTTP_201_CREATED,
    response_model=CreatedInvitationResponse,
)
async def create_invitation_link(
    body: CreateInvitationLinkRequest,
    scope: WorkspaceSession,
    request: Request,
    response: Response,
) -> CreatedInvitationResponse:
    new = NewInvitation(
        kind="link",
        email=None,
        role=body.role,
        max_uses=body.max_uses,
        expires_in_days=body.expires_in_days,
    )
    return await _issue(scope, new, request, response)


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


# ---------------------------------------------------------------- ownership transfers

_TRANSFERS = "/workspaces/{workspace_id}/ownership-transfers"


@router.post(_TRANSFERS, status_code=status.HTTP_201_CREATED, response_model=TransferResponse)
async def offer_ownership(
    body: OfferTransferRequest, scope: WorkspaceSession, request: Request, response: Response
) -> TransferResponse:
    await _limit(request, scope.user_id, "ownership_transfer_offer", TRANSFER_WRITES_PER_USER)
    try:
        offered = await transfers.offer(scope, body.to_user_id)
    except MembershipError as error:
        raise _api_error(error) from None
    response.headers["Cache-Control"] = PRIVATE_NO_STORE
    return _transfer(offered)


@router.get(f"{_TRANSFERS}/pending", response_model=PendingTransferResponse)
async def pending_ownership_transfer(
    scope: WorkspaceSession, response: Response
) -> PendingTransferResponse:
    found = await transfers.pending_transfer(scope)
    response.headers["Cache-Control"] = PRIVATE_NO_STORE
    return PendingTransferResponse(transfer=_transfer(found) if found else None)


@router.post(f"{_TRANSFERS}/{{transfer_id}}/{{action}}", response_model=TransferResponse)
async def respond_to_ownership_transfer(
    transfer_id: uuid.UUID,
    action: Literal["accept", "decline", "cancel"],
    scope: WorkspaceSession,
    request: Request,
    response: Response,
) -> TransferResponse:
    await _limit(request, scope.user_id, f"ownership_transfer_{action}", TRANSFER_WRITES_PER_USER)
    respond = {
        "accept": transfers.accept,
        "decline": transfers.decline,
        "cancel": transfers.cancel,
    }[action]
    try:
        ended = await respond(scope, transfer_id)
    except MembershipError as error:
        raise _api_error(error) from None
    response.headers["Cache-Control"] = PRIVATE_NO_STORE
    return _transfer(ended)


def _client(request: Request) -> str:
    return client_key(request.client.host if request.client else None)


async def _answer_limits(request: Request, user_id: uuid.UUID) -> None:
    """Accepting and rejecting share one budget per user and per client IP."""
    redis: Redis = request.app.state.redis
    await enforce(
        redis,
        [
            RateRule("invitation_accept:user", str(user_id), ACCEPT_PER_USER),
            RateRule("invitation_accept:ip", _client(request), ACCEPT_PER_IP),
        ],
    )


@router.post("/invitations/preview", response_model=InvitationPreviewResponse)
async def preview_invitation(
    body: AcceptInvitationRequest, request: Request, response: Response, sessions: Sessions
) -> InvitationPreviewResponse:
    redis: Redis = request.app.state.redis
    await enforce(redis, [RateRule("invitation_preview:ip", _client(request), PREVIEW_PER_IP)])
    response.headers.update(NO_STORE)
    try:
        found = await invitations.preview_invitation(sessions, body.token)
    except MembershipError as error:
        raise _api_error(error) from None
    return InvitationPreviewResponse(
        workspace_name=found.workspace_name,
        inviter_name=found.inviter_name,
        role=found.role,
        kind=found.kind,
        expires_at=found.expires_at,
    )


@router.post("/invitations/reject", status_code=status.HTTP_204_NO_CONTENT)
async def reject_invitation(
    body: AcceptInvitationRequest, request: Request, user: CurrentUser, sessions: Sessions
) -> Response:
    await _answer_limits(request, user.user_id)
    try:
        await invitations.reject_invitation(sessions, user.user_id, body.token)
    except MembershipError as error:
        raise _api_error(error) from None
    return Response(status_code=status.HTTP_204_NO_CONTENT, headers=NO_STORE)


@router.post("/invitations/accept", response_model=WorkspaceResponse)
async def accept_invitation(
    body: AcceptInvitationRequest, request: Request, user: CurrentUser, sessions: Sessions
) -> WorkspaceResponse:
    await _answer_limits(request, user.user_id)
    try:
        workspace = await invitations.accept_invitation(sessions, user.user_id, body.token)
    except MembershipError as error:
        raise _api_error(error) from None
    return workspace_response(workspace)
