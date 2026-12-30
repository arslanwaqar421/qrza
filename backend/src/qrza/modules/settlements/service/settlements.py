"""Recording settlements and moving them through pending, completed, rejected
and cancelled (API spec 9.2 and 9.3).

The database owns the ledger rules: the payer and recipient come from the debt,
the amount may not exceed what is still owed less pending payments, the status
follows the workspace policy (completed at once when the recipient records it),
only the recipient confirms or rejects and only the recorder cancels. This layer
adds the party check, the Idempotency-Key replay, early refusals with specific
codes, and turns the remaining database refusals into SettlementError.
"""

import uuid
from collections.abc import Callable, Sequence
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


async def _payable(scope: WorkspaceScope, debt_id: uuid.UUID, amount: Money) -> repo.DebtRow:
    """The debt, once the caller may record ``amount`` against it."""
    debt = await repo.debt(scope.session, debt_id)
    if debt is None:
        raise DebtNotFoundError()
    if scope.user_id not in (debt.debtor_user_id, debt.creditor_user_id):
        raise SettlementForbiddenError("only the two people on a debt record payments against it")
    if amount.currency != debt.currency:
        raise InvalidSettlementError("the currency must be the debt's currency")
    return debt


async def record(scope: WorkspaceScope, new: NewSettlement, key: str) -> Recorded:
    """Record a payment against one debt, or replay the caller's earlier one with
    the same key and body. Only the debtor or the creditor of the debt records it,
    whatever their role: a Viewer can owe money too."""
    session = scope.session
    # A retry still in flight waits here for the first request to commit, then
    # replays it instead of failing the amount check under the debt's lock.
    await repo.lock_key(session, key)
    earlier = await repo.by_key(session, key)
    if earlier is not None:
        return await _replay(session, earlier, new)
    debt = await _payable(scope, new.debt_id, new.amount)
    try:
        async with session.begin_nested():
            [settlement_id] = await repo.insert(
                session,
                [repo.NewRow(debt, new.amount.to_decimal(), key)],
                method=new.method,
                note=new.note,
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


@dataclass(frozen=True, slots=True)
class NewBatch:
    """One payment between two people, spread over their debts: (debt, amount)."""

    items: Sequence[tuple[uuid.UUID, Money]]
    method: str
    note: str | None


@dataclass(frozen=True, slots=True)
class RecordedBatch:
    settlements: list[Settlement]
    replayed: bool


async def record_batch(scope: WorkspaceScope, new: NewBatch, key: str) -> RecordedBatch:
    """Record what one person paid another over several debts, all or nothing, or
    replay the caller's earlier batch with the same key and body. Every debt is owed
    by the same person to the same person; each gets a settlement of its own."""
    session = scope.session
    amounts = dict(new.items)
    if len(amounts) != len(new.items):
        raise InvalidSettlementError("each debt can be listed once")
    await repo.lock_key(session, key)
    earlier = await repo.by_batch_key(session, key)
    if earlier:
        rows = await repo.get_many(session, earlier)
        same = {r.debt_id: r.amount for r in rows} == {
            debt_id: amount.to_decimal() for debt_id, amount in new.items
        } and all(
            (r.currency, r.method, r.note) == (amounts[r.debt_id].currency, new.method, new.note)
            for r in rows
        )
        if not same:
            raise IdempotencyKeyReusedError()
        return RecordedBatch([_settlement(r) for r in rows], replayed=True)
    debts = [await _payable(scope, debt_id, amount) for debt_id, amount in new.items]
    if len({(d.debtor_user_id, d.creditor_user_id) for d in debts}) != 1:
        raise InvalidSettlementError("the debts must all be owed by one person to one person")
    try:
        async with session.begin_nested():
            await repo.lock_debts(session, list(amounts))
            ids = await repo.insert(
                session,
                [
                    repo.NewRow(d, amounts[d.id].to_decimal(), repo.batch_key(key, d.id))
                    for d in debts
                ],
                method=new.method,
                note=new.note,
            )
    except DBAPIError as error:
        mapped = _translate(error, moving=False)
        if mapped is not None:
            raise mapped from error
        raise
    rows = await repo.get_many(session, ids)
    return RecordedBatch([_settlement(r) for r in rows], replayed=False)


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


async def move(
    scope: WorkspaceScope,
    settlement_ids: Sequence[uuid.UUID],
    to_status: str,
    note: str | None = None,
) -> list[Settlement]:
    """Answer pending payments, all or none of them: the recipient confirms
    ("completed", the debts go down) or rejects ("rejected", they stay as they were),
    whoever recorded them withdraws them ("cancelled")."""
    session = scope.session
    ids = sorted(set(settlement_ids))
    # The rows, then the debts, each in id order; then read them as they are now.
    await repo.lock_rows(session, ids)
    rows = await repo.get_many(session, ids)
    if len(rows) != len(ids):
        raise SettlementNotFoundError()
    for row in rows:
        if to_status == "cancelled":
            if scope.user_id != row.recorded_by:
                raise NotRecorderError()
        elif scope.user_id != row.recipient_user_id:
            raise NotRecipientError()
        if row.status != "pending":
            raise NotPendingError()
    try:
        async with session.begin_nested():
            await repo.lock_debts(session, [r.debt_id for r in rows])
            moved = await repo.move(session, ids, to_status, note)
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
    if moved != len(ids):
        raise SettlementNotFoundError()
    return [_settlement(r) for r in await repo.get_many(session, ids)]
