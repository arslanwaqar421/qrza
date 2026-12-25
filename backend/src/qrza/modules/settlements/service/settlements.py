"""Recording settlements and moving them through pending, completed, rejected
and cancelled (API spec 9.2 and 9.3).

The database owns the ledger rules: the payer and recipient come from the debt,
the amount may not exceed what is still owed less pending payments, the status
follows the workspace policy (completed at once when the recipient records it),
only the recipient confirms or rejects and only the recorder cancels. This layer
adds the role check, the Idempotency-Key replay, early refusals with specific
codes, and turns the remaining database refusals into SettlementError.
"""

import uuid
from collections.abc import Callable
from dataclasses import asdict, dataclass

from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession

from qrza.core.db import db_constraint, db_message, sqlstate
from qrza.core.money import Money, MoneyError, currency_exponent, scaled_integer
from qrza.core.paging import cursor_page, read_cursor
from qrza.modules.attachments.public import Attachment, settlement_attachments
from qrza.modules.groups.public import oversight_reading
from qrza.modules.settlements.domain.errors import (
    DebtNotFoundError,
    DebtNotOpenError,
    ExceedsOutstandingError,
    ExceedsOutstandingOnConfirmError,
    GroupArchivedError,
    IdempotencyKeyReusedError,
    InvalidSettlementError,
    NotPendingError,
    NotRecipientError,
    NotRecorderError,
    SettlementError,
    SettlementForbiddenError,
    SettlementNotFoundError,
    UserDeactivatedError,
)
from qrza.modules.settlements.domain.model import (
    Person,
    Settlement,
    SettlementFilter,
    StatusChange,
)
from qrza.modules.settlements.repo import settlements as repo
from qrza.modules.tenancy.public import WorkspaceScope

_IDEMPOTENCY_CONSTRAINT = "uq_settlements_idempotency"
_NOT_MOVABLE_MESSAGE = "not allowed to move this settlement"


@dataclass(frozen=True, slots=True)
class NewSettlement:
    debt_id: uuid.UUID
    amount: Money
    method: str
    note: str | None


@dataclass(frozen=True, slots=True)
class Recorded:
    settlement: Settlement
    replayed: bool


def _settlement(row: repo.SettlementRow) -> Settlement:
    units = scaled_integer(row.amount, currency_exponent(row.currency))
    if units is None:  # numeric(18, 2) in a supported currency is always whole
        raise MoneyError("a stored amount has more decimals than its currency")
    return Settlement(
        id=row.id,
        group_id=row.group_id,
        debt_id=row.debt_id,
        expense_id=row.expense_id,
        payer=Person(row.payer_user_id, row.payer_name),
        recipient=Person(row.recipient_user_id, row.recipient_name),
        recorded_by=row.recorded_by,
        amount=Money(units, row.currency),
        method=row.method,
        note=row.note,
        status=row.status,
        policy_applied=row.policy_applied,
        created_at=row.created_at,
        completed_at=row.completed_at,
        responded_at=row.responded_at,
        response_note=row.response_note,
    )


# Our own trigger messages (migration 0005), matched exactly.
_CHECK_MESSAGES: dict[str, Callable[[bool], SettlementError]] = {
    "that is more than is still owed": lambda moving: (
        ExceedsOutstandingOnConfirmError() if moving else ExceedsOutstandingError()
    ),
    "the debt is not open": lambda _: DebtNotOpenError(),
    "the debt is closed": lambda _: DebtNotOpenError(),
    "the group is archived": lambda _: GroupArchivedError(),
    "the settlement does not match the debt": lambda _: InvalidSettlementError(
        "the currency must be the debt's currency"
    ),
}


def _translate(error: DBAPIError, *, moving: bool) -> SettlementError | None:
    """The SettlementError for a known database refusal, or None. Only the
    SQLSTATE, constraint name and our own exact trigger wording are read."""
    state = sqlstate(error)
    if state == "23514":
        message = db_message(error) or ""
        if message.startswith("user_deactivated: "):
            return UserDeactivatedError()
        build = _CHECK_MESSAGES.get(message)
        return build(moving) if build is not None else None
    if state == "P0002":
        return SettlementNotFoundError() if moving else DebtNotFoundError()
    if state == "23505" and db_constraint(error) == _IDEMPOTENCY_CONSTRAINT:
        return IdempotencyKeyReusedError()
    return None


async def _replay(session: AsyncSession, settlement_id: uuid.UUID, new: NewSettlement) -> Recorded:
    row = await repo.get(session, settlement_id)
    if row is None:  # the caller recorded it, so the caller can always see it
        raise SettlementNotFoundError()
    same = (
        row.debt_id == new.debt_id
        and row.currency == new.amount.currency
        and row.amount == new.amount.to_decimal()
        and row.method == new.method
        and row.note == new.note
    )
    if not same:
        raise IdempotencyKeyReusedError()
    return Recorded(_settlement(row), replayed=True)


async def record(scope: WorkspaceScope, new: NewSettlement, key: str) -> Recorded:
    """Record a payment against one debt, or replay the caller's earlier one with
    the same key and body. Only the debtor or the creditor of the debt records it;
    Viewers cannot."""
    session = scope.session
    # A retry still in flight waits here for the first request to commit, then
    # replays it instead of failing the amount check under the debt's lock.
    await repo.lock_key(session, key)
    earlier = await repo.by_key(session, key)
    if earlier is not None:
        return await _replay(session, earlier, new)
    if scope.role == "viewer":
        raise SettlementForbiddenError()
    debt = await repo.debt(session, new.debt_id)
    if debt is None:
        raise DebtNotFoundError()
    if scope.user_id not in (debt.debtor_user_id, debt.creditor_user_id):
        raise SettlementForbiddenError("only the two people on a debt record payments against it")
    if new.amount.currency != debt.currency:
        raise InvalidSettlementError("the currency must be the debt's currency")
    try:
        async with session.begin_nested():
            settlement_id = await repo.insert(
                session,
                debt=debt,
                amount=new.amount.to_decimal(),
                method=new.method,
                note=new.note,
                key=key,
            )
    except DBAPIError as error:
        mapped = _translate(error, moving=False)
        if isinstance(mapped, IdempotencyKeyReusedError):
            # Another request with this key won the race: replay or refuse it.
            raced = await repo.by_key(session, key)
            if raced is not None:
                return await _replay(session, raced, new)
        if mapped is not None:
            raise mapped from error
        raise
    row = await repo.get(session, settlement_id)
    if row is None:
        raise SettlementNotFoundError()
    return Recorded(_settlement(row), replayed=False)


async def get_settlement(
    scope: WorkspaceScope, settlement_id: uuid.UUID, *, oversight: bool = False
) -> tuple[Settlement, list[StatusChange], list[Attachment]]:
    """The settlement, its status history and its attached proof."""
    async with oversight_reading(scope, oversight) as read:
        row = await repo.get(scope.session, settlement_id)
        if row is None:
            raise SettlementNotFoundError()
        read.about(row.group_id, "settlement", settlement_id)
        changes = await repo.history(scope.session, settlement_id)
        proof = await settlement_attachments(scope.session, settlement_id)
    history = [
        StatusChange(c.from_status, c.to_status, c.actor_user_id, c.note, c.created_at)
        for c in changes
    ]
    return _settlement(row), history, proof


async def list_settlements(
    scope: WorkspaceScope,
    filters: SettlementFilter,
    limit: int,
    cursor: str | None = None,
    *,
    oversight: bool = False,
) -> tuple[list[Settlement], str | None]:
    """A page of settlements, newest first, and the next page's cursor. A cursor
    this list did not give out is a 400."""
    after = read_cursor(cursor, repo.LIST_KEY)
    async with oversight_reading(scope, oversight):
        rows = await repo.list_settlements(scope.session, asdict(filters), limit, after)
    page, following = cursor_page(rows, limit, repo.list_key)
    return [_settlement(r) for r in page], following


async def _move(
    scope: WorkspaceScope, settlement_id: uuid.UUID, to_status: str, note: str | None
) -> Settlement:
    if scope.role == "viewer":
        raise SettlementForbiddenError("you cannot change payments here")
    session = scope.session
    row = await repo.get(session, settlement_id)
    if row is None:
        raise SettlementNotFoundError()
    if to_status == "cancelled":
        if scope.user_id != row.recorded_by:
            raise NotRecorderError()
    elif scope.user_id != row.recipient_user_id:
        raise NotRecipientError()
    if row.status != "pending":
        raise NotPendingError()
    try:
        async with session.begin_nested():
            moved = await repo.move(session, settlement_id, to_status, note)
    except DBAPIError as error:
        mapped = _translate(error, moving=True)
        if (
            mapped is None
            and sqlstate(error) == "42501"
            and db_message(error) == _NOT_MOVABLE_MESSAGE
        ):
            # The trigger re-checks party and status under the debt's lock;
            # someone else answered it first.
            mapped = NotPendingError()
        if mapped is not None:
            raise mapped from error
        raise
    if not moved:
        raise SettlementNotFoundError()
    after = await repo.get(session, settlement_id)
    if after is None:
        raise SettlementNotFoundError()
    return _settlement(after)


async def confirm(scope: WorkspaceScope, settlement_id: uuid.UUID) -> Settlement:
    """The recipient confirms a pending payment; the debt goes down."""
    return await _move(scope, settlement_id, "completed", None)


async def reject(scope: WorkspaceScope, settlement_id: uuid.UUID, note: str | None) -> Settlement:
    """The recipient says the money did not arrive; the debt stays as it was."""
    return await _move(scope, settlement_id, "rejected", note)


async def cancel(scope: WorkspaceScope, settlement_id: uuid.UUID) -> Settlement:
    """The person who recorded a pending payment withdraws it."""
    return await _move(scope, settlement_id, "cancelled", None)
