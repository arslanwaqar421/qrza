"""Invite outside people to one group, and answer such an invitation.

A group's managers invite an email that is not an active member's: the token is
mailed (see the API layer) and only its SHA-256 is stored; the database sets the
7-day expiry and refuses personal workspaces, archived groups and workspaces,
a second pending invitation for the same email and group and, to an Owner or
Admin only, a member's email (a Member managing their own group is not told whose
email it is: the invitation is made, and accepting it refuses members).

Answering runs in one transaction, as the invitee: find the invitation by its
token (which locks the token, so concurrent answers run one after another),
switch the context to its workspace, present the token and check it can still be
taken up, then that it is addressed to the caller's verified email. Accepting
records the answer and adds the caller to the group as an external participant
(or brings back their earlier participation: an external one as it was, one that
ended with their workspace membership as external); the database allows that
only in the transaction that accepted the invitation. Every unusable token gets
the same ``InvalidGroupInvitationError``.
"""

import uuid
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime

from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from qrza.core.db import TenantContext, apply_tenant_context, sqlstate, tenant_session
from qrza.core.ids import uuid7
from qrza.core.logging import get_logger
from qrza.core.paging import cursor_page, read_cursor
from qrza.modules.auth.public import get_own_profile
from qrza.modules.groups.domain.errors import (
    AlreadyWorkspaceMemberError,
    EmailNotVerifiedError,
    InvalidGroupInvitationError,
    InvitationEmailMismatchError,
    InvitationNotFoundError,
    InvitationNotPendingError,
    PersonalWorkspaceRestrictedError,
    UserDeactivatedError,
)
from qrza.modules.groups.domain.model import (
    GroupInvitation,
    InvitationPreview,
    JoinedGroup,
    Page,
)
from qrza.modules.groups.repo import access as access_repo
from qrza.modules.groups.repo import invitations as repo
from qrza.modules.groups.repo import participants as participants_repo
from qrza.modules.groups.service.access import managed, require_manager, visible, writable
from qrza.modules.groups.service.errors import translated
from qrza.modules.membership.public import new_token, token_hash
from qrza.modules.tenancy.public import WorkspaceScope, get_workspace

Sessions = async_sessionmaker[AsyncSession]

_INSUFFICIENT_PRIVILEGE = "42501"

log = get_logger(__name__)


@dataclass(frozen=True, slots=True)
class IssuedInvitation:
    """A new invitation and its token (for the mail only)."""

    invitation: GroupInvitation
    token: str = field(repr=False)


def _invitation(row: repo.InvitationRow) -> GroupInvitation:
    return GroupInvitation(**asdict(row))


async def create_invitation(
    scope: WorkspaceScope, group_id: uuid.UUID, email: str
) -> IssuedInvitation:
    group = await visible(scope, group_id)
    require_manager(scope, group)
    if (await get_workspace(scope)).type != "organization":
        raise PersonalWorkspaceRestrictedError
    await writable(scope, group)
    if await repo.email_is_deactivated(scope.session, email):
        raise UserDeactivatedError
    token, hashed = new_token()
    with translated():
        # A pending invitation past its expiry no longer holds the email's slot.
        await repo.expire_stale(scope.session, group_id, email)
        row = await repo.insert(scope.session, uuid7(), group_id, email=email, token_hash=hashed)
    invitation = _invitation(row)
    log.info(
        "group_invitation_created",
        workspace_id=str(scope.workspace_id),
        group_id=str(group_id),
        invitation_id=str(invitation.id),
        by=str(scope.user_id),
    )
    return IssuedInvitation(invitation=invitation, token=token)


async def list_invitations(
    scope: WorkspaceScope, group_id: uuid.UUID, page: Page
) -> tuple[list[GroupInvitation], str | None]:
    """The group's invitations, newest first; never a token or its hash. A
    cursor this list did not give out is a 400."""
    after = read_cursor(page.cursor, repo.LIST_KEY)
    group = await visible(scope, group_id)
    require_manager(scope, group)
    rows = await repo.list_page(scope.session, group_id, page.limit + 1, after)
    found, following = cursor_page(rows, page.limit, repo.list_key)
    return [_invitation(r) for r in found], following


async def revoke_invitation(
    scope: WorkspaceScope, group_id: uuid.UUID, invitation_id: uuid.UUID
) -> None:
    await managed(scope, group_id)
    row = await repo.get(scope.session, group_id, invitation_id)
    if row is None:
        raise InvitationNotFoundError
    if _invitation(row).effective_status(datetime.now(UTC)) != "pending":
        raise InvitationNotPendingError
    with translated():
        if not await repo.revoke(scope.session, group_id, invitation_id):
            raise InvitationNotPendingError
    log.info(
        "group_invitation_revoked",
        workspace_id=str(scope.workspace_id),
        group_id=str(group_id),
        invitation_id=str(invitation_id),
        by=str(scope.user_id),
    )


async def preview(sessions: Sessions, token: str) -> InvitationPreview:
    """The group, workspace and inviter names of a live invitation; nothing else."""
    hashed = token_hash(token)
    if hashed is None:
        raise InvalidGroupInvitationError
    async with tenant_session(sessions, TenantContext()) as session:
        row = await repo.preview(session, hashed)
    if row is None:
        raise InvalidGroupInvitationError
    return InvitationPreview(
        group_name=row.group_name,
        workspace_name=row.workspace_name,
        inviter_name=row.inviter_name,
        expires_at=row.expires_at,
    )


async def accept(sessions: Sessions, user_id: uuid.UUID, token: str) -> JoinedGroup:
    """Join the invitation's group as an external participant; already taking part
    is success."""
    return await _answer(sessions, user_id, token, accepting=True)


async def reject(sessions: Sessions, user_id: uuid.UUID, token: str) -> None:
    await _answer(sessions, user_id, token, accepting=False)


async def _answer(
    sessions: Sessions, user_id: uuid.UUID, token: str, *, accepting: bool
) -> JoinedGroup:
    hashed = token_hash(token)
    if hashed is None:
        raise InvalidGroupInvitationError
    profile = await get_own_profile(sessions, user_id)
    verified = profile is not None and profile.email_verified_at is not None
    try:
        async with tenant_session(sessions, TenantContext(user_id=user_id)) as session:
            found = await repo.find_by_token(session, hashed)
            if found is None:
                raise InvalidGroupInvitationError
            await apply_tenant_context(
                session, TenantContext(user_id=user_id, workspace_id=found.workspace_id)
            )
            await repo.present_token(session, hashed)
            if not await repo.is_open(session, found.invitation_id):
                raise InvalidGroupInvitationError
            if not verified:
                raise EmailNotVerifiedError
            terms = await repo.acceptable_terms(session, found.invitation_id)
            if terms is None:
                raise InvitationEmailMismatchError
            if accepting and await access_repo.member_role(session) is not None:
                raise AlreadyWorkspaceMemberError
            await _record(session, user_id, found.invitation_id, terms, accepting=accepting)
    except IntegrityError:
        # The same person joining through two invitations at once: the other won.
        raise InvalidGroupInvitationError from None
    log.info(
        "group_invitation_accepted" if accepting else "group_invitation_rejected",
        workspace_id=str(found.workspace_id),
        group_id=str(terms.group_id),
        invitation_id=str(found.invitation_id),
        user_id=str(user_id),
    )
    return JoinedGroup(workspace_id=found.workspace_id, group_id=terms.group_id)


async def _record(
    session: AsyncSession,
    user_id: uuid.UUID,
    invitation_id: uuid.UUID,
    terms: repo.Terms,
    *,
    accepting: bool,
) -> None:
    try:
        if not await repo.record_answer(
            session, invitation_id, "accepted" if accepting else "rejected"
        ):
            raise InvalidGroupInvitationError
        if not accepting:
            return
        # Visible only now: the caller's own earlier participation, if any.
        status = await participants_repo.status_of(session, terms.group_id, user_id)
        if status is None:
            await participants_repo.add_external(session, terms.group_id, terms.created_by)
        elif await participants_repo.kind_of(session, terms.group_id, user_id) == "member":
            # It ended with their workspace membership: they come back as external.
            if not await participants_repo.rejoin_as_external(session, terms.group_id):
                raise InvalidGroupInvitationError
        elif status != "active" and not await participants_repo.reactivate(
            session, terms.group_id, user_id
        ):
            raise InvalidGroupInvitationError
    except DBAPIError as error:
        # The policies refused it: the invitation stopped being acceptable.
        if sqlstate(error) == _INSUFFICIENT_PRIVILEGE:
            raise InvalidGroupInvitationError from None
        raise
