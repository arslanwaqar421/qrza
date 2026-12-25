"""Create, list, revoke, preview, accept and reject workspace invitations.

A new invitation's token is returned once and only its SHA-256 is stored. An
email invitation is also mailed to the invitee, by the API once this has
committed; a link is the inviter's to share. Accepting runs in one
transaction: find the invitation by its token (which locks the token, so
concurrent accepts run one after another), switch the context to its workspace,
present the token, check it can still be accepted, count the use and join (or
rejoin). Every refusal of an accept is the same ``InvalidInvitationError``, or
``EmailUnverifiedError`` for a caller whose own email is not verified.
Rejecting runs the same way: an email invitation is marked rejected and can no
longer be accepted; a link is shared, so rejecting it only checks it is usable
and changes nothing. A preview needs no sign-in and shows only the workspace
and inviter names, the role, the kind and the expiry.

Only an issuer who may still issue an invitation keeps it acceptable: when a
manager leaves, is removed or is demoted, the database revokes the pending
invitations they can no longer issue. Only the Owner revokes an Admin invitation.
"""

import uuid
from dataclasses import asdict
from datetime import UTC, datetime

from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from qrza.core.db import TenantContext, apply_tenant_context, sqlstate, tenant_session
from qrza.core.ids import uuid7
from qrza.core.logging import get_logger
from qrza.modules.auth.public import get_own_profile
from qrza.modules.membership.domain import rules
from qrza.modules.membership.domain.errors import (
    EmailUnverifiedError,
    ForbiddenError,
    InvalidInvitationError,
    InvitationNotPendingError,
    NotFoundError,
    PersonalWorkspaceError,
    WorkspaceArchivedError,
)
from qrza.modules.membership.domain.model import (
    Invitation,
    InvitationPreview,
    IssuedInvitation,
    NewInvitation,
)
from qrza.modules.membership.domain.tokens import new_token, token_hash
from qrza.modules.membership.repo import invitations as repo
from qrza.modules.membership.repo import members as members_repo
from qrza.modules.membership.service.errors import translated
from qrza.modules.tenancy.public import Workspace, WorkspaceScope, get_workspace

Sessions = async_sessionmaker[AsyncSession]

_INSUFFICIENT_PRIVILEGE = "42501"
_JOINED_VIA = {"email": "email_invitation", "link": "link_invitation"}

log = get_logger(__name__)


def _invitation(row: repo.InvitationRow) -> Invitation:
    return Invitation(**asdict(row))


async def _manageable(scope: WorkspaceScope) -> None:
    """The workspace takes invitations: an active organization workspace. Callers
    check the role first."""
    workspace = await get_workspace(scope)
    if workspace.type != "organization":
        raise PersonalWorkspaceError
    if workspace.status != "active":
        raise WorkspaceArchivedError


async def create_invitation(scope: WorkspaceScope, new: NewInvitation) -> IssuedInvitation:
    if not rules.can_invite(scope.role, new.role):
        raise ForbiddenError
    await _manageable(scope)
    token, hashed = new_token()
    with translated():
        row = await repo.insert(
            scope.session,
            uuid7(),
            kind=new.kind,
            email=new.email if new.kind == "email" else None,
            token_hash=hashed,
            role=new.role,
            max_uses=1 if new.kind == "email" else new.max_uses,
            expires_in_days=new.expires_in_days,
        )
    invitation = _invitation(row)
    log.info(
        "invitation_created",
        workspace_id=str(scope.workspace_id),
        invitation_id=str(invitation.id),
        kind=invitation.kind,
        role=invitation.role,
        by=str(scope.user_id),
    )
    return IssuedInvitation(invitation=invitation, token=token)


async def list_invitations(scope: WorkspaceScope) -> list[Invitation]:
    """The workspace's most recent invitations; never a token or its hash."""
    if not scope.is_manager:
        raise ForbiddenError
    return [_invitation(row) for row in await repo.list_recent(scope.session)]


async def revoke_invitation(scope: WorkspaceScope, invitation_id: uuid.UUID) -> Invitation:
    if not scope.is_manager:
        raise ForbiddenError
    row = await repo.get(scope.session, invitation_id)
    if row is None:
        raise NotFoundError
    if not rules.can_invite(scope.role, row.role):
        # Only the Owner revokes an Admin invitation, as only the Owner issues one.
        raise ForbiddenError
    if _invitation(row).effective_status(datetime.now(UTC)) != "pending":
        raise InvitationNotPendingError
    await _manageable(scope)
    with translated():
        revoked = await repo.revoke(scope.session, invitation_id)
    if revoked is None:  # pragma: no cover - read as pending above in this transaction
        raise InvitationNotPendingError
    log.info(
        "invitation_revoked",
        workspace_id=str(scope.workspace_id),
        invitation_id=str(invitation_id),
        by=str(scope.user_id),
    )
    return _invitation(revoked)


async def accept_invitation(sessions: Sessions, user_id: uuid.UUID, token: str) -> Workspace:
    """Join the invitation's workspace; already being an active member is success.

    An email invitation needs the caller's email to be verified. A caller whose own
    email is not verified gets ``EmailUnverifiedError`` for every refusal instead
    of ``InvalidInvitationError``: it depends only on their own profile, read
    before the invitation, so it tells them nothing about the invitation.
    """
    profile = await get_own_profile(sessions, user_id)
    verified = profile is not None and profile.email_verified_at is not None
    try:
        return await _accept_token(sessions, user_id, token)
    except InvalidInvitationError:
        if verified:
            raise
        raise EmailUnverifiedError from None


async def _accept_token(sessions: Sessions, user_id: uuid.UUID, token: str) -> Workspace:
    hashed = token_hash(token)
    if hashed is None:
        raise InvalidInvitationError
    try:
        async with tenant_session(sessions, TenantContext(user_id=user_id)) as session:
            found = await repo.find_by_token(session, hashed)
            if found is None:
                raise InvalidInvitationError
            await apply_tenant_context(
                session, TenantContext(user_id=user_id, workspace_id=found.workspace_id)
            )
            await repo.present_token(session, hashed)
            mine = await members_repo.own(session)
            if mine is not None and mine.status == "active":
                role = mine.role
            else:
                role = await _accept(session, found.invitation_id, rejoin=mine is not None)
            scope = WorkspaceScope(session, user_id, found.workspace_id, role)
            workspace = await get_workspace(scope)
    except IntegrityError:
        # The same user joining through two invitations at once: the other won.
        raise InvalidInvitationError from None
    log.info(
        "invitation_accepted",
        workspace_id=str(found.workspace_id),
        invitation_id=str(found.invitation_id),
        user_id=str(user_id),
    )
    return workspace


async def _accept(session: AsyncSession, invitation_id: uuid.UUID, *, rejoin: bool) -> str:
    terms = await repo.acceptable_terms(session, invitation_id)
    if terms is None:
        raise InvalidInvitationError
    via = _JOINED_VIA[terms.kind]
    try:
        if not await repo.record_acceptance(session, invitation_id):
            raise InvalidInvitationError
        if rejoin:
            if not await members_repo.rejoin(session, terms.role, via, terms.created_by):
                raise InvalidInvitationError
        else:
            await members_repo.join(session, terms.role, via, terms.created_by)
    except DBAPIError as error:
        # The policies refused it: the invitation stopped being acceptable.
        if sqlstate(error) == _INSUFFICIENT_PRIVILEGE:
            raise InvalidInvitationError from None
        raise
    return terms.role


async def preview_invitation(sessions: Sessions, token: str) -> InvitationPreview:
    """What a usable token invites to; ``InvalidInvitationError`` for any other."""
    hashed = token_hash(token)
    if hashed is None:
        raise InvalidInvitationError
    async with tenant_session(sessions, TenantContext()) as session:
        row = await repo.preview(session, hashed)
    if row is None:
        raise InvalidInvitationError
    return InvitationPreview(
        workspace_name=row.workspace_name,
        inviter_name=row.inviter_name,
        role=row.role,
        kind=row.kind,
        expires_at=row.expires_at,
    )


async def reject_invitation(sessions: Sessions, user_id: uuid.UUID, token: str) -> None:
    """Decline an invitation the caller could accept. Refusals are those of an
    accept: ``InvalidInvitationError``, or ``EmailUnverifiedError`` for a caller
    whose own email is not verified."""
    profile = await get_own_profile(sessions, user_id)
    verified = profile is not None and profile.email_verified_at is not None
    try:
        await _reject_token(sessions, user_id, token)
    except InvalidInvitationError:
        if verified:
            raise
        raise EmailUnverifiedError from None


async def _reject_token(sessions: Sessions, user_id: uuid.UUID, token: str) -> None:
    hashed = token_hash(token)
    if hashed is None:
        raise InvalidInvitationError
    async with tenant_session(sessions, TenantContext(user_id=user_id)) as session:
        found = await repo.find_by_token(session, hashed)
        if found is None:
            raise InvalidInvitationError
        await apply_tenant_context(
            session, TenantContext(user_id=user_id, workspace_id=found.workspace_id)
        )
        await repo.present_token(session, hashed)
        terms = await repo.acceptable_terms(session, found.invitation_id)
        if terms is None:
            raise InvalidInvitationError
        if terms.kind == "email":
            try:
                rejected = await repo.record_rejection(session, found.invitation_id)
            except DBAPIError as error:
                if sqlstate(error) == _INSUFFICIENT_PRIVILEGE:
                    raise InvalidInvitationError from None
                raise
            if not rejected:  # pragma: no cover - read as acceptable above, token locked
                raise InvalidInvitationError
    log.info(
        "invitation_rejected",
        workspace_id=str(found.workspace_id),
        invitation_id=str(found.invitation_id),
        kind=terms.kind,
        user_id=str(user_id),
    )
