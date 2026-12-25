"""Post, edit and reverse expenses in the caller's transaction.

The service computes each person's share and the net-first debts, then writes
the expense, its revision, payers, splits and debts. The database checks every
row (row-level security, the ledger triggers and, at the end of each call, the
per-expense balance check), so nothing here is trusted beyond what it accepts.
Known database refusals come back as ``ExpenseError`` subclasses with fixed
messages; any other database failure is re-raised unchanged.

The acting person is always the session's user (``app.current_user_id()``):
the database records them as the author of every row written here.

Never opens a session, commits or sets the tenant context: the caller passes the
session of its own ``tenant_session`` block.
"""

import uuid
from collections.abc import Callable
from dataclasses import dataclass
from decimal import Decimal

from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession

from qrza.core.db import db_constraint, db_message, sqlstate
from qrza.core.ids import uuid7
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
    UserDeactivatedError,
)
from qrza.modules.expenses.domain.splits import SplitError, calculate_shares
from qrza.modules.expenses.repo import ledger as repo


@dataclass(frozen=True, slots=True)
class _Rows:
    """What one revision writes besides itself."""

    payers: list[tuple[uuid.UUID, Decimal]]
    splits: list[repo.SplitRow]
    debts: list[repo.DebtRow]


CURRENCY_MESSAGE = "the expense must be in the workspace currency"
PARTICIPANT_MESSAGE = "everyone on an expense must be an active participant of its group"


async def post_expense(
    session: AsyncSession,
    workspace_id: uuid.UUID,
    group_id: uuid.UUID,
    draft: ExpenseDraft,
    *,
    idempotency: repo.Idempotency | None = None,
) -> uuid.UUID:
    """Write a new expense as revision 1 with its payers, splits and debts; return its id.

    With ``idempotency``, the key and request hash are stored on the expense."""
    _check_text(draft.title, draft.description)
    rows = _ledger_rows(draft)
    expense_id = uuid7()
    revision = _revision(
        draft, workspace_id, expense_id, revision_no=1, kind="original", reason=None
    )
    async with translated():
        session_workspace, currency = await repo.workspace_currency(session)
        if session_workspace != workspace_id:
            raise ExpenseNotFoundError
        if currency is not None and currency != draft.amount.currency:
            raise InvalidExpenseError(CURRENCY_MESSAGE)
        await repo.insert_expense(session, revision, group_id, idempotency)
        await repo.insert_revision(session, revision, rows.payers, rows.splits)
        await repo.insert_debts(session, revision, group_id, rows.debts)
        await repo.check_ledger_now(session)
    return expense_id


async def edit_expense(
    session: AsyncSession,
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
    async with translated():
        current = await _current(session, expense_id, expected_revision)
        if draft.amount.currency != current.currency:
            raise InvalidExpenseError(CURRENCY_MESSAGE)
        revision = _revision(
            draft,
            current.workspace_id,
            expense_id,
            revision_no=current.revision_no + 1,
            kind=kind.value,
            reason=reason,
        )
        await _replace(session, current, revision, rows)
    return revision.revision_no


async def reverse_expense(
    session: AsyncSession,
    expense_id: uuid.UUID,
    expected_revision: int,
    reason: str | None,
) -> int:
    """Reverse the expense: a zero revision that supersedes every debt and writes none.

    Same concurrency and settlement rules as ``edit_expense``; returns the
    reversal's revision number.
    """
    if reason is None or not reason.strip():
        raise InvalidExpenseError("a reversal needs a reason")
    _check_text(None, None, reason)
    async with translated():
        current = await _current(session, expense_id, expected_revision)
        revision = repo.RevisionRow(
            revision_id=uuid7(),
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
        )
        await _replace(session, current, revision, _Rows([], [], []))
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
    *,
    revision_no: int,
    kind: str,
    reason: str | None,
) -> repo.RevisionRow:
    return repo.RevisionRow(
        revision_id=uuid7(),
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
    # A cheap early exit only: the revision trigger re-checks this under the
    # debts' locks, so a settlement recorded after this read is still refused.
    if await repo.money_has_moved(session, expense_id):
        raise SettlementsExistError
    return current


async def _replace(
    session: AsyncSession,
    current: repo.CurrentRevision,
    revision: repo.RevisionRow,
    rows: _Rows,
) -> None:
    """The next revision: supersede every live debt, write the new ones, make it current."""
    live = await repo.live_debts(session, current.expense_id)
    await repo.insert_revision(session, revision, rows.payers, rows.splits)
    adjustment = await repo.insert_adjustment(session, current, revision)
    await repo.supersede(session, current.workspace_id, adjustment, live)
    await repo.insert_debts(session, revision, current.group_id, rows.debts)
    if not await repo.advance_revision(session, current.expense_id, current.revision_no):
        raise RevisionConflictError
    await repo.check_ledger_now(session)


# Our own trigger messages (migration 0005), matched exactly or by their fixed
# prefix; a check violation with any other message is re-raised unchanged.
_BALANCE_MESSAGE = "the expense does not balance"
_CHECK_MESSAGES: dict[str, Callable[[], ExpenseError]] = {
    "settlements_exist": SettlementsExistError,
    "the group is archived": GroupArchivedError,
    "a reversed expense cannot change": ExpenseReversedError,
    "revisions advance one at a time": RevisionConflictError,
    "expense currency must be the workspace currency": lambda: InvalidExpenseError(
        CURRENCY_MESSAGE
    ),
    "a revision keeps the expense currency": lambda: InvalidExpenseError(CURRENCY_MESSAGE),
    "a debt keeps the expense currency": lambda: InvalidExpenseError(CURRENCY_MESSAGE),
    "everyone on an expense must be in its group": lambda: InvalidExpenseError(PARTICIPANT_MESSAGE),
}
_CHECK_PREFIXES: tuple[tuple[str, Callable[[], ExpenseError]], ...] = (
    ("L1: ", lambda: InvalidExpenseError(_BALANCE_MESSAGE)),
    ("L2: ", lambda: InvalidExpenseError(_BALANCE_MESSAGE)),
    ("L3: ", lambda: InvalidExpenseError(_BALANCE_MESSAGE)),
    (
        "split inputs do not match the ",
        lambda: InvalidExpenseError("the split inputs do not match the split method"),
    ),
    # Migration 0055: a debt with someone whose account is being deleted.
    ("user_deactivated: ", UserDeactivatedError),
)
# unique_violation: only a concurrent revision taking the same number
_REVISION_NUMBER_CONSTRAINT = "uq_expense_revisions_number"
# insufficient_privilege: only row-level security refusing the caller's own write
_RLS_PREFIX = "new row violates row-level security policy"


def _check_violation(message: str | None) -> ExpenseError | None:
    if message is None:
        return None
    build = _CHECK_MESSAGES.get(message)
    if build is not None:
        return build()
    for prefix, build_prefixed in _CHECK_PREFIXES:
        if message.startswith(prefix):
            return build_prefixed()
    return None


def _unique_violation(error: DBAPIError) -> ExpenseError | None:
    if db_constraint(error) == _REVISION_NUMBER_CONSTRAINT:
        return RevisionConflictError()
    return None


def _insufficient_privilege(error: DBAPIError) -> ExpenseError | None:
    message = db_message(error)
    if message is not None and message.startswith(_RLS_PREFIX):
        return ExpensePermissionError()
    return None


_BY_STATE: dict[str, Callable[[DBAPIError], ExpenseError | None]] = {
    # check_violation: only our own ledger and business messages
    "23514": lambda error: _check_violation(db_message(error)),
    "23505": _unique_violation,
    "42501": _insufficient_privilege,
    # no_data_found: outside the caller's workspace or groups
    "P0002": lambda _: ExpenseNotFoundError(),
    # foreign_key_violation: unknown category or person
    "23503": lambda _: InvalidExpenseError("unknown category or person"),
}


def translate_db_error(error: DBAPIError) -> ExpenseError | None:
    """The ExpenseError for a known database refusal, or None for anything else.

    Only the SQLSTATE, the constraint name and our own exact trigger wording are
    read; the returned error carries fixed text, never the database's message.
    """
    translate = _BY_STATE.get(sqlstate(error) or "")
    return translate(error) if translate is not None else None


class translated:
    """Turn known database refusals inside the block into ExpenseError subclasses;
    any other database error propagates unchanged."""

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
