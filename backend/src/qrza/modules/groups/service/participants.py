"""List, add and remove a group's participants, leave a group, and read its balances.

Managers (the creator while they may record expenses, and workspace Owners and
Admins who take part) add active workspace members, viewers included, and remove
anyone but themselves, except that a creator who is a workspace Member cannot
remove an Owner or Admin. Anyone leaves, except the group's last manager. The
database refuses the same, and ending a participation while the person owes or
is owed in the group, and every change to an archived group or workspace.
"""

import uuid
from dataclasses import asdict

from qrza.core.logging import get_logger
from qrza.core.paging import cursor_page, read_cursor
from qrza.modules.debts.public import group_balances as ledger_balances
from qrza.modules.groups.domain.errors import (
    AlreadyParticipantError,
    GroupForbiddenError,
    LastManagerError,
    NotWorkspaceMemberError,
    ParticipantNotFoundError,
    RemoveSelfError,
    UserDeactivatedError,
)
from qrza.modules.groups.domain.model import (
    OVERSIGHT_ROLES,
    Page,
    Participant,
    ParticipantBalance,
)
from qrza.modules.groups.repo import participants as repo
from qrza.modules.groups.service.access import managed, reading, visible, writable
from qrza.modules.groups.service.errors import translated
from qrza.modules.tenancy.public import WorkspaceScope, get_workspace

log = get_logger(__name__)


def _participant(row: repo.ParticipantRow) -> Participant:
    return Participant(**asdict(row))


async def list_participants(
    scope: WorkspaceScope, group_id: uuid.UUID, page: Page, *, oversight: bool = False
) -> tuple[list[Participant], str | None]:
    """Active participants with their name, derived role and status; never an
    email. A cursor this list did not give out is a 400."""
    after = read_cursor(page.cursor, repo.LIST_KEY)
    async with reading(scope, oversight, group_id=group_id):
        await visible(scope, group_id)
        rows = await repo.list_active(scope.session, group_id, page.limit + 1, after)
    found, following = cursor_page(rows, page.limit, repo.list_key)
    return [_participant(r) for r in found], following


async def active_participant_ids(scope: WorkspaceScope, group_id: uuid.UUID) -> set[uuid.UUID]:
    """Ids of the group's active participants, as the ledger counts them (members
    while still active in the workspace, and external participants)."""
    await visible(scope, group_id)
    return set(await repo.profiles(scope.session, group_id))


async def deactivated_among(scope: WorkspaceScope, user_ids: set[uuid.UUID]) -> set[uuid.UUID]:
    """Those of ``user_ids`` whose accounts are deactivated."""
    return await repo.deactivated_among(scope.session, sorted(user_ids))


async def add_participant(
    scope: WorkspaceScope, group_id: uuid.UUID, user_id: uuid.UUID
) -> Participant:
    await managed(scope, group_id)
    if not await repo.is_active_member(scope.session, user_id):
        raise NotWorkspaceMemberError
    if await repo.is_deactivated(scope.session, user_id):
        raise UserDeactivatedError
    status = await repo.status_of(scope.session, group_id, user_id)
    if status == "active":
        raise AlreadyParticipantError
    with translated():
        if status is None:
            await repo.add(scope.session, group_id, user_id)
        else:
            await repo.reactivate(scope.session, group_id, user_id)
    added = await repo.get_active(scope.session, group_id, user_id)
    if added is None:  # pragma: no cover - the row was written above in this transaction
        raise ParticipantNotFoundError
    log.info(
        "group_participant_added",
        workspace_id=str(scope.workspace_id),
        group_id=str(group_id),
        user_id=str(user_id),
        by=str(scope.user_id),
    )
    return _participant(added)


async def remove_participant(
    scope: WorkspaceScope, group_id: uuid.UUID, user_id: uuid.UUID
) -> None:
    await managed(scope, group_id)
    if user_id == scope.user_id:
        raise RemoveSelfError
    if await repo.status_of(scope.session, group_id, user_id) != "active":
        raise ParticipantNotFoundError
    # A creator who manages as a Member cannot remove an Owner or Admin; Owner
    # and Admin participants may remove the creator.
    if scope.role not in OVERSIGHT_ROLES and (
        await repo.member_role(scope.session, user_id) in OVERSIGHT_ROLES
    ):
        raise GroupForbiddenError
    with translated():
        ended = await repo.end(scope.session, group_id, user_id, "removed")
    if not ended:  # pragma: no cover - the row was read above in this transaction
        raise ParticipantNotFoundError
    log.info(
        "group_participant_removed",
        workspace_id=str(scope.workspace_id),
        group_id=str(group_id),
        user_id=str(user_id),
        by=str(scope.user_id),
    )


async def leave(scope: WorkspaceScope, group_id: uuid.UUID) -> None:
    """Any participant leaves, except the group's last manager."""
    group = await visible(scope, group_id)
    await writable(scope, group)
    if group.is_manager and not await repo.other_manager_exists(
        scope.session, group_id, scope.user_id
    ):
        raise LastManagerError
    with translated():
        ended = await repo.end(scope.session, group_id, scope.user_id, "left")
    if not ended:  # pragma: no cover - only participants see the group without oversight
        raise ParticipantNotFoundError
    log.info(
        "group_left",
        workspace_id=str(scope.workspace_id),
        group_id=str(group_id),
        user_id=str(scope.user_id),
    )


async def group_balances(
    scope: WorkspaceScope, group_id: uuid.UUID, *, oversight: bool = False
) -> tuple[str, list[ParticipantBalance]]:
    """The workspace currency and every active participant's net over the group's
    open debts (zero when they owe and are owed nothing). The nets add up to zero."""
    async with reading(scope, oversight, group_id=group_id):
        await visible(scope, group_id)
        names = await repo.profiles(scope.session, group_id)
        nets = await ledger_balances(scope.session, group_id)
    currency = (await get_workspace(scope)).base_currency
    balances = {user: ParticipantBalance(user, name, currency, 0) for user, name in names.items()}
    for net in nets:
        balances[net.user_id] = ParticipantBalance(
            net.user_id, names.get(net.user_id), net.currency, net.net
        )
    ordered = sorted(balances.values(), key=lambda b: ((b.display_name or "").lower(), b.user_id))
    return currency, ordered
