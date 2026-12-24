"""List members, change roles, remove members and leave a workspace.

The role matrix is checked here first (``domain.rules``) so callers get a clear
answer, and again by the database (policies and guard triggers), which also
refuses ending a membership while the person has an open balance in any group
of the workspace. Every call runs in the request's ``WorkspaceScope``.
"""

import uuid
from dataclasses import asdict

from qrza.core.logging import get_logger
from qrza.core.paging import cursor_page, read_cursor
from qrza.modules.membership.domain import rules
from qrza.modules.membership.domain.errors import (
    ForbiddenError,
    NotFoundError,
    OwnerCannotLeaveError,
    WorkspaceArchivedError,
)
from qrza.modules.membership.domain.model import Member
from qrza.modules.membership.repo import members as repo
from qrza.modules.membership.service.errors import translated
from qrza.modules.tenancy.public import WorkspaceScope, get_workspace

log = get_logger(__name__)


def _member(row: repo.MemberRow) -> Member:
    return Member(**asdict(row))


async def _writable(scope: WorkspaceScope) -> None:
    if (await get_workspace(scope)).status != "active":
        raise WorkspaceArchivedError


async def list_members(
    scope: WorkspaceScope,
    limit: int,
    cursor: str | None = None,
    *,
    search: str | None = None,
    role: str | None = None,
    hide_deactivated: bool = False,
) -> tuple[list[Member], str | None]:
    """Active members with their name and role, never their email: one page of
    them, and the next page's cursor if there is one. ``search`` matches part of
    the name; ``role`` keeps one role; ``hide_deactivated`` leaves out deactivated
    accounts (a search always does). A cursor this list did not give out is a 400."""
    after = read_cursor(cursor, repo.LIST_KEY)
    rows = await repo.list_active(
        scope.session,
        limit + 1,
        after,
        search=search,
        role=role,
        hide_deactivated=hide_deactivated or search is not None,
    )
    page, following = cursor_page(rows, limit, repo.list_key)
    return [_member(row) for row in page], following


async def _target(scope: WorkspaceScope, user_id: uuid.UUID) -> Member:
    row = await repo.get_active(scope.session, user_id)
    if row is None:
        raise NotFoundError
    return _member(row)


async def change_role(scope: WorkspaceScope, user_id: uuid.UUID, role: str) -> Member:
    if not scope.is_manager:
        raise ForbiddenError
    target = await _target(scope, user_id)
    await _writable(scope)
    if target.role == role:
        return target
    if not rules.can_change_role(scope.role, target.role, role):
        raise ForbiddenError
    with translated():
        changed = await repo.set_role(scope.session, user_id, role)
    if not changed:  # pragma: no cover - the row was read above in this transaction
        raise NotFoundError
    log.info(
        "member_role_changed",
        workspace_id=str(scope.workspace_id),
        user_id=str(user_id),
        role=role,
        by=str(scope.user_id),
    )
    return await _target(scope, user_id)


async def remove_member(scope: WorkspaceScope, user_id: uuid.UUID) -> None:
    if not scope.is_manager:
        raise ForbiddenError
    target = await _target(scope, user_id)
    await _writable(scope)
    if not rules.can_remove(scope.role, target.role):
        raise ForbiddenError if rules.can_leave(target.role) else OwnerCannotLeaveError
    # The database revokes the pending invitations a removed manager issued.
    with translated():
        ended = await repo.end(scope.session, user_id, "removed")
    if not ended:  # pragma: no cover - the row was read above in this transaction
        raise NotFoundError
    log.info(
        "member_removed",
        workspace_id=str(scope.workspace_id),
        user_id=str(user_id),
        by=str(scope.user_id),
    )


async def leave(scope: WorkspaceScope) -> None:
    """Anyone but the Owner leaves; the Owner hands over ownership first."""
    if not rules.can_leave(scope.role):
        raise OwnerCannotLeaveError
    await _writable(scope)
    with translated():
        ended = await repo.end(scope.session, scope.user_id, "left")
    if not ended:  # pragma: no cover - the scope exists only for active members
        raise NotFoundError
    log.info("member_left", workspace_id=str(scope.workspace_id), user_id=str(scope.user_id))
