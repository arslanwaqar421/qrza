"""Offer, accept, decline and cancel a workspace ownership transfer.

Only the Owner offers, to another active member of an active organization
workspace, and only one offer is pending at a time. Its target accepts or
declines it; the Owner who offered may cancel it. Accepting, in the one
transaction of the request, records the acceptance, makes the target Owner, the
previous Owner Admin, and names the target on the workspace. The database
allows those three changes only in the transaction that accepted the transfer
(migration 0015), and requires exactly one Owner at commit.

A transfer is visible only to the Owner and its target; anyone else gets
``TransferNotFoundError``.

When the target's membership ends (they leave or are removed), the database
cancels the pending offer to them (migration 0015). Offering and accepting need
an active workspace; declining and cancelling stay allowed in an archived one,
since they only clear a stale offer.
"""

import uuid
from dataclasses import asdict
from datetime import UTC, datetime, timedelta

from sqlalchemy.exc import IntegrityError

from qrza.core.db import db_constraint
from qrza.core.ids import uuid7
from qrza.core.logging import get_logger
from qrza.modules.membership.domain.errors import (
    ForbiddenError,
    InvalidTransferTargetError,
    TransferAlreadyPendingError,
    TransferNotFoundError,
    TransferNotPendingError,
    TransferPersonalWorkspaceError,
    WorkspaceArchivedError,
)
from qrza.modules.membership.domain.model import OwnershipTransfer
from qrza.modules.membership.repo import members as members_repo
from qrza.modules.membership.repo import transfers as repo
from qrza.modules.membership.service.errors import translated
from qrza.modules.tenancy.public import WorkspaceScope, get_workspace, set_workspace_owner

EXPIRES_IN = timedelta(days=7)
_ONE_PENDING = "one_pending_transfer_per_workspace"

log = get_logger(__name__)


def _transfer(row: repo.TransferRow) -> OwnershipTransfer:
    return OwnershipTransfer(**asdict(row))


async def _found(scope: WorkspaceScope, transfer_id: uuid.UUID) -> OwnershipTransfer:
    row = await repo.get(scope.session, transfer_id)
    if row is None:
        raise TransferNotFoundError
    return _transfer(row)


def _pending(transfer: OwnershipTransfer) -> None:
    if transfer.effective_status(datetime.now(UTC)) != "pending":
        raise TransferNotPendingError


async def pending_transfer(scope: WorkspaceScope) -> OwnershipTransfer | None:
    """The pending, unexpired offer, for the Owner and its target; None for anyone else."""
    row = await repo.pending(scope.session)
    if row is None:
        return None
    transfer = _transfer(row)
    return transfer if transfer.effective_status(datetime.now(UTC)) == "pending" else None


async def offer(scope: WorkspaceScope, to_user_id: uuid.UUID) -> OwnershipTransfer:
    if not scope.is_owner:
        raise ForbiddenError
    workspace = await get_workspace(scope)
    if workspace.type != "organization":
        raise TransferPersonalWorkspaceError
    if workspace.archived:
        raise WorkspaceArchivedError
    if to_user_id == scope.user_id:
        raise InvalidTransferTargetError
    if await members_repo.get_active(scope.session, to_user_id) is None:
        raise InvalidTransferTargetError
    current = await repo.pending(scope.session)
    if current is not None:
        with translated():
            if _transfer(current).effective_status(datetime.now(UTC)) != "pending":
                await repo.expire(scope.session, current.id)
            elif await members_repo.get_active(scope.session, current.to_user_id) is not None:
                raise TransferAlreadyPendingError
            else:
                # Its target is no longer a member (the database normally ends it
                # then): it no longer stands in the way.
                await repo.respond(scope.session, current.id, "cancelled")
    transfer_id = uuid7()
    try:
        with translated():
            await repo.insert(scope.session, transfer_id, to_user_id, EXPIRES_IN)
    except IntegrityError as error:
        # Another offer won the race for the one pending slot.
        if db_constraint(error) == _ONE_PENDING:
            raise TransferAlreadyPendingError from None
        raise
    # Notifications (not built yet): both people get a mandatory notification here.
    log.info(
        "ownership_transfer_offered",
        workspace_id=str(scope.workspace_id),
        transfer_id=str(transfer_id),
        to=str(to_user_id),
        by=str(scope.user_id),
    )
    return await _found(scope, transfer_id)


async def accept(scope: WorkspaceScope, transfer_id: uuid.UUID) -> OwnershipTransfer:
    """The target becomes Owner and the previous Owner becomes Admin."""
    transfer = await _found(scope, transfer_id)
    if transfer.to_user_id != scope.user_id:
        raise ForbiddenError
    _pending(transfer)
    if (await get_workspace(scope)).archived:
        raise WorkspaceArchivedError
    with translated():
        if not await repo.respond(scope.session, transfer_id, "accepted"):
            raise TransferNotPendingError
        # In this order: the new Owner may then demote the previous one.
        promoted = await members_repo.set_role(scope.session, scope.user_id, "owner")
        demoted = await members_repo.set_role(scope.session, transfer.from_user_id, "admin")
        named = await set_workspace_owner(scope, scope.user_id)
    if not (promoted and demoted and named):  # pragma: no cover - the database allows all three
        raise TransferNotPendingError
    # Notifications (not built yet): both people get a mandatory notification here.
    log.info(
        "ownership_transfer_accepted",
        workspace_id=str(scope.workspace_id),
        transfer_id=str(transfer_id),
        previous_owner=str(transfer.from_user_id),
        owner=str(scope.user_id),
    )
    return await _found(scope, transfer_id)


async def decline(scope: WorkspaceScope, transfer_id: uuid.UUID) -> OwnershipTransfer:
    """The target turns the offer down; allowed in an archived workspace too."""
    transfer = await _found(scope, transfer_id)
    if transfer.to_user_id != scope.user_id:
        raise ForbiddenError
    return await _end(scope, transfer, "declined")


async def cancel(scope: WorkspaceScope, transfer_id: uuid.UUID) -> OwnershipTransfer:
    """The Owner withdraws the offer; allowed in an archived workspace too."""
    transfer = await _found(scope, transfer_id)
    if not scope.is_owner or transfer.from_user_id != scope.user_id:
        raise ForbiddenError
    return await _end(scope, transfer, "cancelled")


async def _end(
    scope: WorkspaceScope, transfer: OwnershipTransfer, status: str
) -> OwnershipTransfer:
    _pending(transfer)
    with translated():
        if not await repo.respond(scope.session, transfer.id, status):
            raise TransferNotPendingError
    # Notifications (not built yet): both people get a mandatory notification here.
    log.info(
        f"ownership_transfer_{status}",
        workspace_id=str(scope.workspace_id),
        transfer_id=str(transfer.id),
        by=str(scope.user_id),
    )
    return await _found(scope, transfer.id)
