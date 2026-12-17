"""Post, edit and reverse expenses in the caller's transaction.

The service computes each person's share and the net-first debts, then writes
the expense, its revision, payers, splits and debts. The database checks every
row (row-level security, the ledger triggers and, at the end of each call, the
per-expense balance check), so nothing here is trusted beyond what it accepts.
Database refusals come back as ``ExpenseError`` subclasses with fixed messages.

Never opens a session, commits or sets the tenant context: the caller passes the
session of its own ``tenant_session`` block.
"""

import uuid
from collections.abc import Callable
from dataclasses import dataclass
from decimal import Decimal

from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession

from qrza.core.db import sqlstate
from qrza.core.money import Money, MoneyError
from qrza.modules.debts.public import AllocationError, allocate_debts
from qrza.modules.expenses.domain.drafts import (
    DESCRIPTION_MAX,
    REASON_MAX,
    TITLE_MAX,
    EditKind,
    ExpenseDraft,
)
from qrza.modules.expenses.domain.errors import (
    ExpenseError,
    ExpenseNotFoundError,
    ExpensePermissionError,
    ExpenseReversedError,
    GroupArchivedError,
    InvalidExpenseError,
    RevisionConflictError,
    SettlementsExistError,
)
from qrza.modules.expenses.domain.splits import SplitError, calculate_shares
from qrza.modules.expenses.repo import ledger as repo


@dataclass(frozen=True, slots=True)
class _Rows:
    """What one revision writes besides itself."""

    payers: list[tuple[uuid.UUID, Decimal]]
    splits: list[repo.SplitRow]
    debts: list[repo.DebtRow]


_CURRENCY_MESSAGE = "the expense must be in the workspace currency"
_PARTICIPANT_MESSAGE = "everyone on an expense must be an active participant of its group"


async def post_expense(
    session: AsyncSession,
    actor: uuid.UUID,
    workspace_id: uuid.UUID,
    group_id: uuid.UUID,
    draft: ExpenseDraft,
) -> uuid.UUID:
    """Write a new expense as revision 1 with its payers, splits and debts; return its id."""
    _check_text(draft.title, draft.description)
    rows = _ledger_rows(draft)
    expense_id = uuid.uuid4()
    revision = _revision(
        draft, workspace_id, expense_id, actor, revision_no=1, kind="original", reason=None
    )
    async with _translated():
        currency = await repo.workspace_currency(session, workspace_id)
        if currency is not None and currency != draft.amount.currency:
            raise InvalidExpenseError(_CURRENCY_MESSAGE)
        await repo.insert_expense(session, revision, group_id)
        await repo.insert_revision(session, revision, rows.payers, rows.splits)
        await repo.insert_debts(session, revision, group_id, rows.debts)
        await repo.check_ledger_now(session)
    return expense_id


async def edit_expense(
    session: AsyncSession,
    actor: uuid.UUID,
    expense_id: uuid.UUID,
    expected_revision: int,
    draft: ExpenseDraft,
    *,
    kind: EditKind = EditKind.EDIT,
    reason: str | None = None,
) -> int:
    """Replace the expense with ``draft`` as a new revision; return its number.

    ``expected_revision`` is the revision the caller last read; if the expense
    has moved on, RevisionConflictError. Every live debt is superseded and the
    new debts are written; refused with SettlementsExistError once money has
    moved against the expense. A correction needs a reason.
    """
    try:
        kind = EditKind(kind)
    except ValueError:
        raise InvalidExpenseError("an edit is either an edit or a correction") from None
    if kind is EditKind.CORRECTION and not (reason and reason.strip()):
        raise InvalidExpenseError("a correction needs a reason")
    _check_text(draft.title, draft.description, reason)
    rows = _ledger_rows(draft)
    async with _translated():
        current = await _current(session, expense_id, expected_revision)
        if draft.amount.currency != current.currency:
            raise InvalidExpenseError(_CURRENCY_MESSAGE)
        revision = _revision(
            draft,
            current.workspace_id,
            expense_id,
            actor,
            revision_no=current.revision_no + 1,
            kind=kind.value,
            reason=reason,
        )
        await _replace(session, actor, current, revision, rows)
    return revision.revision_no


async def reverse_expense(
    session: AsyncSession,
    actor: uuid.UUID,
    expense_id: uuid.UUID,
    expected_revision: int,
    reason: str,
) -> int:
    """Reverse the expense: a zero revision that supersedes every debt and writes none.

    Same concurrency and settlement rules as ``edit_expense``; returns the
    reversal's revision number.
    """
    if not reason.strip():
        raise InvalidExpenseError("a reversal needs a reason")
    _check_text(None, None, reason)
    async with _translated():
        current = await _current(session, expense_id, expected_revision)
        revision = repo.RevisionRow(
            revision_id=uuid.uuid4(),
            workspace_id=current.workspace_id,
            expense_id=expense_id,
            revision_no=current.revision_no + 1,
            kind="reversal",
            title=current.title,
            description=current.description,
            amount=Money(0, current.currency).to_decimal(),
            currency=current.currency,
            category_id=current.category_id,
            expense_date=current.expense_date,
            split_method=current.split_method,
            reason=reason,
            created_by=actor,
        )
        await _replace(session, actor, current, revision, _Rows([], [], []))
    return revision.revision_no


# ---------------------------------------------------------------- helpers


def _check_text(title: str | None, description: str | None, reason: str | None = None) -> None:
    if title is not None and not (title.strip() and len(title) <= TITLE_MAX):
        raise InvalidExpenseError(f"a title has 1 to {TITLE_MAX} characters")
    if description is not None and len(description) > DESCRIPTION_MAX:
        raise InvalidExpenseError(f"a description has at most {DESCRIPTION_MAX} characters")
    if reason is not None and len(reason) > REASON_MAX:
        raise InvalidExpenseError(f"a reason has at most {REASON_MAX} characters")


def _ledger_rows(draft: ExpenseDraft) -> _Rows:
    """Payers, splits and net-first debts for ``draft``, or InvalidExpenseError."""
    try:
        shares = calculate_shares(draft.amount, draft.split_method, draft.participants)
        debts = allocate_debts(draft.payers, {s.user_id: s.amount for s in shares})
    except (SplitError, AllocationError, MoneyError) as exc:
        raise InvalidExpenseError(str(exc)) from exc
    splits = [
        repo.SplitRow(
            user_id=p.user_id,
            input_exact=p.exact.to_decimal() if p.exact is not None else None,
            input_percent=p.percent,
            input_shares=p.shares,
            share_amount=s.amount.to_decimal(),
        )
        for p, s in zip(draft.participants, shares, strict=True)
    ]
    payers = [(user, amount.to_decimal()) for user, amount in draft.payers.items()]
    return _Rows(
        payers, splits, [repo.DebtRow(d.debtor, d.creditor, d.amount.to_decimal()) for d in debts]
    )


def _revision(
    draft: ExpenseDraft,
    workspace_id: uuid.UUID,
    expense_id: uuid.UUID,
    actor: uuid.UUID,
    *,
    revision_no: int,
    kind: str,
    reason: str | None,
) -> repo.RevisionRow:
    return repo.RevisionRow(
        revision_id=uuid.uuid4(),
        workspace_id=workspace_id,
        expense_id=expense_id,
        revision_no=revision_no,
        kind=kind,
        title=draft.title,
        description=draft.description,
        amount=draft.amount.to_decimal(),
        currency=draft.amount.currency,
        category_id=draft.category_id,
        expense_date=draft.expense_date,
        split_method=draft.split_method.value,
        reason=reason,
        created_by=actor,
    )


async def _current(
    session: AsyncSession, expense_id: uuid.UUID, expected_revision: int
) -> repo.CurrentRevision:
    current = await repo.current_revision(session, expense_id)
    if current is None:
        raise ExpenseNotFoundError
    if current.status == "reversed":
        raise ExpenseReversedError
    if current.revision_no != expected_revision:
        raise RevisionConflictError
    if await repo.money_has_moved(session, expense_id):
        raise SettlementsExistError
    return current


async def _replace(
    session: AsyncSession,
    actor: uuid.UUID,
    current: repo.CurrentRevision,
    revision: repo.RevisionRow,
    rows: _Rows,
) -> None:
    """The next revision: supersede every live debt, write the new ones, make it current."""
    live = await repo.live_debts(session, current.expense_id)
    await repo.insert_revision(session, revision, rows.payers, rows.splits)
    adjustment = await repo.insert_adjustment(session, current, revision)
    await repo.supersede(session, current.workspace_id, adjustment, actor, live)
    await repo.insert_debts(session, revision, current.group_id, rows.debts)
    if not await repo.advance_revision(session, current.expense_id, current.revision_no):
        raise RevisionConflictError
    await repo.check_ledger_now(session)


# Our own trigger messages (migration 0005) that pick a more precise error.
_CHECK_MESSAGES: tuple[tuple[str, type[ExpenseError], str | None], ...] = (
    ("settlements_exist", SettlementsExistError, None),
    ("archived", GroupArchivedError, None),
    ("reversed expense", ExpenseReversedError, None),
    ("revisions advance", RevisionConflictError, None),
    ("currency", InvalidExpenseError, _CURRENCY_MESSAGE),
    ("must be in its group", InvalidExpenseError, _PARTICIPANT_MESSAGE),
)


_BY_STATE: dict[str, Callable[[], ExpenseError]] = {
    # no_data_found: outside the caller's workspace or groups
    "P0002": ExpenseNotFoundError,
    # insufficient_privilege, row-level security included
    "42501": ExpensePermissionError,
    # unique_violation: a concurrent revision took the number
    "23505": RevisionConflictError,
    # foreign_key_violation: unknown category or person
    "23503": lambda: InvalidExpenseError("unknown category or person"),
}


def translate_db_error(error: DBAPIError) -> ExpenseError | None:
    """The ExpenseError for a database refusal, or None for an unexpected failure.

    Only the SQLSTATE and our own trigger wording are read; the returned error
    carries fixed text, never the database's message.
    """
    state = sqlstate(error)
    if state == "23514":  # check_violation
        detail = str(error.orig)
        for marker, kind, message in _CHECK_MESSAGES:
            if marker in detail:
                return kind(message)
        return InvalidExpenseError("the expense does not balance")
    build = _BY_STATE.get(state or "")
    return build() if build is not None else None


class _translated:
    """Turn database refusals inside the block into ExpenseError subclasses."""

    async def __aenter__(self) -> None:
        return None

    async def __aexit__(
        self, kind: type[BaseException] | None, error: BaseException | None, _: object
    ) -> bool:
        if isinstance(error, DBAPIError):
            mapped = translate_db_error(error)
            if mapped is not None:
                raise mapped from error
        return False
