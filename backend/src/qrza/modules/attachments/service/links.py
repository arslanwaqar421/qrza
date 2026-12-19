"""Attaching files to expenses and settlements (API spec 8.1, 8.4 and 9.2).

The database decides: the guard triggers check that the record is visible and
writable, that the caller may attach to it (creator or someone on an expense,
never a Viewer; payer or recipient of a pending or completed settlement, still
able to write in its group), that the file is their own
ready upload for that purpose, and the limits (10 active per expense, 3 per
settlement) under a lock on the record. This layer turns those refusals into
``FileError``s. Detaching (expenses only) is for who attached the file, an Owner
or an Admin.
"""

import uuid

from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession

from qrza.core.db import db_constraint, db_message, sqlstate
from qrza.modules.attachments.domain.attachments import Attachment
from qrza.modules.attachments.domain.errors import (
    AlreadyAttachedError,
    AttachForbiddenError,
    AttachmentLimitError,
    AttachmentNotFoundError,
    ExpenseNotFoundError,
    ExpenseReversedError,
    FileError,
    FileNotReadyError,
    GroupArchivedError,
    NoSuchFileError,
    SettlementClosedError,
    SettlementNotFoundError,
    WrongPurposeError,
)
from qrza.modules.attachments.repo import links as repo
from qrza.modules.tenancy.public import WorkspaceScope

# Our own trigger messages (migration 0020), matched exactly.
_MESSAGES: dict[str, type[FileError]] = {
    "expense not found": ExpenseNotFoundError,
    "settlement not found": SettlementNotFoundError,
    "file not found": NoSuchFileError,
    "the file is not ready": FileNotReadyError,
    "the file was uploaded for another purpose": WrongPurposeError,
    "attachment limit reached": AttachmentLimitError,
    "the expense is reversed": ExpenseReversedError,
    "the settlement is closed": SettlementClosedError,
    "the group is archived": GroupArchivedError,
}
_KEYS = {"pk_expense_attachments", "pk_settlement_attachments"}
_DETACHERS = ("owner", "admin")


def _translate(error: DBAPIError) -> FileError | None:
    state = sqlstate(error)
    if state in ("P0002", "23514"):
        found = _MESSAGES.get(db_message(error) or "")
        return found() if found is not None else None
    if state == "42501":
        return AttachForbiddenError()
    if state == "23505" and db_constraint(error) in _KEYS:
        return AlreadyAttachedError()
    return None


def _view(row: repo.AttachmentRow) -> Attachment:
    return Attachment(
        row.file_id, row.content_type, row.size_bytes, row.attached_by, row.attached_at
    )


async def expense_attachments(session: AsyncSession, expense_id: uuid.UUID) -> list[Attachment]:
    """The files attached to an expense the caller can see, oldest first."""
    return [_view(r) for r in await repo.active(session, "expense", expense_id)]


async def settlement_attachments(
    session: AsyncSession, settlement_id: uuid.UUID
) -> list[Attachment]:
    """The proof attached to a settlement the caller can see, oldest first."""
    return [_view(r) for r in await repo.active(session, "settlement", settlement_id)]


async def attach_to_expense(
    scope: WorkspaceScope, expense_id: uuid.UUID, file_id: uuid.UUID
) -> Attachment:
    return await _attach(scope, "expense", expense_id, file_id)


async def attach_to_settlement(
    scope: WorkspaceScope, settlement_id: uuid.UUID, file_id: uuid.UUID
) -> Attachment:
    return await _attach(scope, "settlement", settlement_id, file_id)


async def _attach(
    scope: WorkspaceScope, parent: repo.Parent, parent_id: uuid.UUID, file_id: uuid.UUID
) -> Attachment:
    session = scope.session
    try:
        async with session.begin_nested():
            await repo.attach(session, parent, parent_id, file_id)
    except DBAPIError as error:
        mapped = _translate(error)
        if mapped is not None:
            raise mapped from error
        raise
    row = await repo.one(session, parent, parent_id, file_id)
    if row is None:  # the caller just attached it, so the caller can see it
        raise NoSuchFileError()
    return _view(row)


async def detach(scope: WorkspaceScope, expense_id: uuid.UUID, file_id: uuid.UUID) -> None:
    session = scope.session
    row = await repo.one(session, "expense", expense_id, file_id)
    if row is None:
        raise AttachmentNotFoundError()
    if row.attached_by != scope.user_id and scope.role not in _DETACHERS:
        raise AttachForbiddenError()
    try:
        async with session.begin_nested():
            detached = await repo.detach(session, expense_id, file_id)
    except DBAPIError as error:
        mapped = _translate(error)
        if mapped is not None:
            raise mapped from error
        raise
    if not detached:  # the policy also wants them still able to write in the group
        raise AttachForbiddenError()
