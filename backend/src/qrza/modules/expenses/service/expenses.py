"""Expense use cases for the API: read, list, create, edit, reverse and preview.

Authorisation follows the permission matrix (API spec 3.2): anyone who can see
a group reads its expenses; participants who are not Viewers add expenses; the
creator, an Owner or an Admin edits or reverses one. These checks give clear
answers early; row-level security and the ledger triggers check every row again
and stay the last word.
"""

import uuid
from collections import defaultdict
from dataclasses import asdict, dataclass
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

from sqlalchemy.exc import DBAPIError

from qrza.core.db import db_constraint
from qrza.core.money import Money, MoneyError, currency_exponent, scaled_integer
from qrza.core.paging import cursor_page, read_cursor
from qrza.modules.attachments.public import expense_attachments
from qrza.modules.debts.public import AllocationError, Debt, allocate_debts
from qrza.modules.expenses.domain.drafts import ExpenseDraft
from qrza.modules.expenses.domain.errors import (
    ExpenseNotFoundError,
    ExpensePermissionError,
    IdempotencyKeyReusedError,
    InvalidExpenseError,
    UserDeactivatedError,
)
from qrza.modules.expenses.domain.splits import Share, SplitError, calculate_shares
from qrza.modules.expenses.domain.views import (
    DebtLine,
    ExpenseDetail,
    ExpenseFilter,
    ExpenseSummary,
    Payer,
    Person,
    RevisionView,
    SplitLine,
)
from qrza.modules.expenses.repo import ledger, reads
from qrza.modules.expenses.service import posting
from qrza.modules.groups.public import (
    active_participant_ids,
    deactivated_among,
    oversight_reading,
    visible_group,
    writable_group,
)
from qrza.modules.tenancy.public import WorkspaceScope, workspace_currency

# Roles that may record expenses (a Viewer only reads). An external participant
# records them in the one group they take part in.
_CREATOR_ROLES = ("owner", "admin", "member", "external")
# Roles that may edit or reverse an expense (their own, or anyone's as an editor);
# an external participant never does.
_WRITER_ROLES = ("owner", "admin", "member")
# Roles that may edit or reverse anyone's expense in a group they take part in.
_EDITOR_ROLES = ("owner", "admin")
# An expense may be dated at most a day after today in the furthest-ahead time
# zone (UTC+14), so "tomorrow" is accepted wherever the person is.
FUTURE_DATE_DAYS = 1
_FURTHEST_AHEAD = timedelta(hours=14)
# Nothing is dated before this.
EARLIEST_DATE = date(2000, 1, 1)
_IDEMPOTENCY_CONSTRAINT = "uq_expenses_idempotency"


@dataclass(frozen=True, slots=True)
class SplitPreview:
    shares: list[Share]
    debts: list[Debt]


def _money(value: Decimal, currency: str) -> Money:
    units = scaled_integer(value, currency_exponent(currency))
    if units is None:  # numeric(18, 2) in a supported currency is always whole
        raise MoneyError("a stored amount has more decimals than its currency")
    return Money(units, currency)


def _summary(row: reads.SummaryRow) -> ExpenseSummary:
    paid = _money(row.my_paid, row.currency)
    share = _money(row.my_share, row.currency)
    return ExpenseSummary(
        id=row.id,
        group_id=row.group_id,
        status=row.status,
        title=row.title,
        amount=_money(row.amount, row.currency),
        category_id=row.category_id,
        category_name=row.category_name,
        expense_date=row.expense_date,
        split_method=row.split_method,
        revision_no=row.revision_no,
        version=row.version,
        created_by=Person(row.created_by, row.created_by_name),
        paid_by=Person(row.payer_id, row.payer_name) if row.payer_id is not None else None,
        payer_count=row.payer_count,
        my_share=share,
        my_net=paid.minor_units - share.minor_units,
        created_at=row.created_at,
        updated_at=row.updated_at,
    )


def _check_date(draft: ExpenseDraft) -> None:
    latest = (datetime.now(UTC) + _FURTHEST_AHEAD).date() + timedelta(days=FUTURE_DATE_DAYS)
    if draft.expense_date > latest:
        raise InvalidExpenseError("an expense cannot be dated more than a day ahead")
    if draft.expense_date < EARLIEST_DATE:
        raise InvalidExpenseError("an expense cannot be dated before 2000-01-01")


def _require_role(scope: WorkspaceScope, roles: tuple[str, ...]) -> None:
    if scope.role not in roles:
        raise ExpensePermissionError


# ---------------------------------------------------------------- reads


async def list_expenses(
    scope: WorkspaceScope,
    filters: ExpenseFilter,
    limit: int,
    cursor: str | None = None,
    *,
    oversight: bool = False,
) -> tuple[list[ExpenseSummary], str | None]:
    """A page of expenses the caller can see, newest expense date first, and
    the next page's cursor. A cursor this list did not give out is a 400.

    With a group filter, a group the caller cannot see is a 404 (raised by the
    groups module), not an empty page.
    """
    after = read_cursor(cursor, reads.LIST_KEY)
    async with oversight_reading(scope, oversight, group_id=filters.group_id):
        if filters.group_id is not None:
            await visible_group(scope, filters.group_id)
        rows = await reads.list_expenses(scope.session, asdict(filters), limit, after)
    page, following = cursor_page(rows, limit, reads.list_key)
    return [_summary(r) for r in page], following


async def get_expense(
    scope: WorkspaceScope, expense_id: uuid.UUID, *, oversight: bool = False
) -> ExpenseDetail:
    async with oversight_reading(scope, oversight) as read:
        detail = await _detail(scope, expense_id)
        read.about(detail.summary.group_id, "expense", expense_id)
    return detail


async def expense_history(
    scope: WorkspaceScope, expense_id: uuid.UUID, *, oversight: bool = False
) -> list[RevisionView]:
    """Every revision of the expense, oldest first, with its payers and splits."""
    async with oversight_reading(scope, oversight) as read:
        group_id = await reads.expense_group(scope.session, expense_id)
        if group_id is None:
            raise ExpenseNotFoundError
        read.about(group_id, "expense", expense_id, part="history")
        revisions = await reads.revisions_of(scope.session, expense_id)
        ids = [r.id for r in revisions]
        payers = _by_revision(await reads.payers_of(scope.session, ids))
        splits = _by_revision(await reads.splits_of(scope.session, ids))
    return [
        RevisionView(
            revision_no=r.revision_no,
            kind=r.kind,
            title=r.title,
            description=r.description,
            amount=_money(r.amount, r.currency),
            category_id=r.category_id,
            expense_date=r.expense_date,
            split_method=r.split_method,
            reason=r.reason,
            created_by=Person(r.created_by, r.created_by_name),
            created_at=r.created_at,
            payers=[_payer(p, r.currency) for p in payers[r.id]],
            splits=[_split(s, r.currency) for s in splits[r.id]],
        )
        for r in revisions
    ]


def _by_revision[T: (reads.PayerRow, reads.SplitLineRow)](
    rows: list[T],
) -> defaultdict[uuid.UUID, list[T]]:
    grouped: defaultdict[uuid.UUID, list[T]] = defaultdict(list)
    for row in rows:
        grouped[row.revision_id].append(row)
    return grouped


def _payer(row: reads.PayerRow, currency: str) -> Payer:
    return Payer(row.user_id, _money(row.amount, currency))


def _split(row: reads.SplitLineRow, currency: str) -> SplitLine:
    return SplitLine(
        user_id=row.user_id,
        share=_money(row.share_amount, currency),
        exact=_money(row.input_exact, currency) if row.input_exact is not None else None,
        percent=row.input_percent,
        shares=row.input_shares,
    )


async def _detail(scope: WorkspaceScope, expense_id: uuid.UUID) -> ExpenseDetail:
    session = scope.session
    row = await reads.get_summary(session, expense_id)
    if row is None:
        raise ExpenseNotFoundError
    currency = row.currency
    # A reversed expense shows the payers and splits it had; its debts are all
    # superseded, so none is live.
    payers = await reads.payers_of(session, [row.shown_revision_id])
    splits = await reads.splits_of(session, [row.shown_revision_id])
    debts = await reads.live_debts_of(session, expense_id)
    return ExpenseDetail(
        summary=_summary(row),
        description=row.description,
        payers=[_payer(p, currency) for p in payers],
        splits=[_split(s, currency) for s in splits],
        debts=[
            DebtLine(
                id=d.id,
                debtor_id=d.debtor_user_id,
                creditor_id=d.creditor_user_id,
                original=_money(d.original_amount, currency),
                outstanding=_money(d.outstanding_amount, currency),
                status=d.status,
            )
            for d in debts
        ],
        has_settlements=await reads.has_settlements(session, expense_id),
        attachments=await expense_attachments(session, expense_id),
    )


# ---------------------------------------------------------------- writes


async def preview_split(
    scope: WorkspaceScope, group_id: uuid.UUID, draft: ExpenseDraft
) -> SplitPreview:
    """Each share and the resulting debts for ``draft``, saving nothing.

    Refused, as posting would refuse it, when the draft is not in the workspace
    currency or names someone who is not an active participant of the group.
    """
    participants = await active_participant_ids(scope, group_id)
    if draft.amount.currency != await workspace_currency(scope):
        raise InvalidExpenseError(posting.CURRENCY_MESSAGE)
    named = set(draft.payers) | {p.user_id for p in draft.participants}
    if not named <= participants:
        raise InvalidExpenseError(posting.PARTICIPANT_MESSAGE)
    try:
        shares = calculate_shares(draft.amount, draft.split_method, draft.participants)
        debts = allocate_debts(draft.payers, {s.user_id: s.amount for s in shares})
    except (SplitError, AllocationError, MoneyError) as exc:
        raise InvalidExpenseError(str(exc)) from exc
    return SplitPreview(shares, debts)


async def validate_expense(scope: WorkspaceScope, group_id: uuid.UUID, draft: ExpenseDraft) -> None:
    """Refuse ``draft`` as ``create_expense`` would, save its date, without posting it."""
    _require_role(scope, _CREATOR_ROLES)
    await writable_group(scope, group_id)
    await preview_split(scope, group_id, draft)
    if not await reads.category_usable(scope.session, draft.category_id):
        raise InvalidExpenseError("unknown category or person")


@dataclass(frozen=True, slots=True)
class Created:
    detail: ExpenseDetail
    replayed: bool


async def _replay(
    scope: WorkspaceScope, earlier: ledger.KeyedExpense, request_hash: bytes
) -> Created:
    """The caller's earlier expense with this key, as it stands now, when the
    request is the same; IdempotencyKeyReusedError when it is not."""
    if earlier.request_hash != request_hash:
        raise IdempotencyKeyReusedError
    return Created(await _detail(scope, earlier.id), replayed=True)


async def _refuse_deactivated(
    scope: WorkspaceScope, draft: ExpenseDraft, already: set[uuid.UUID]
) -> None:
    """A deactivated person may not be newly put on an expense; ``already`` are
    those it already includes, who may stay."""
    named = (set(draft.payers) | {p.user_id for p in draft.participants}) - already
    if named and await deactivated_among(scope, named):
        raise UserDeactivatedError


async def create_expense(
    scope: WorkspaceScope,
    group_id: uuid.UUID,
    draft: ExpenseDraft,
    idempotency: ledger.Idempotency | None = None,
) -> Created:
    """Post a new expense, or with an Idempotency-Key replay the caller's earlier
    one made with the same key and request (keys are per user and workspace)."""
    session = scope.session
    if idempotency is not None:
        # A retry still in flight waits here for the first request to commit,
        # then replays it.
        await ledger.lock_key(session, idempotency.key)
        earlier = await ledger.by_key(session, idempotency.key)
        if earlier is not None:
            return await _replay(scope, earlier, idempotency.request_hash)
    _require_role(scope, _CREATOR_ROLES)
    await writable_group(scope, group_id)
    _check_date(draft)
    await _refuse_deactivated(scope, draft, set())
    if idempotency is None:
        expense_id = await posting.post_expense(session, scope.workspace_id, group_id, draft)
        return Created(await _detail(scope, expense_id), replayed=False)
    try:
        async with session.begin_nested():
            expense_id = await posting.post_expense(
                session, scope.workspace_id, group_id, draft, idempotency=idempotency
            )
    except DBAPIError as error:
        if db_constraint(error) != _IDEMPOTENCY_CONSTRAINT:
            raise
        # Another request with this key won the race: replay or refuse it.
        raced = await ledger.by_key(session, idempotency.key)
        if raced is None:  # made in a group the caller no longer sees
            raise IdempotencyKeyReusedError from error
        return await _replay(scope, raced, idempotency.request_hash)
    return Created(await _detail(scope, expense_id), replayed=False)


async def _editable(scope: WorkspaceScope, expense_id: uuid.UUID) -> reads.SummaryRow:
    """The expense, if the caller may change it: 404 when unseen, 403 otherwise."""
    row = await reads.get_summary(scope.session, expense_id)
    if row is None:
        raise ExpenseNotFoundError
    _require_role(scope, _WRITER_ROLES)
    if row.created_by != scope.user_id and scope.role not in _EDITOR_ROLES:
        raise ExpensePermissionError
    await writable_group(scope, row.group_id)
    return row


async def edit_expense(
    scope: WorkspaceScope,
    expense_id: uuid.UUID,
    expected_revision: int,
    draft: ExpenseDraft,
    reason: str | None,
) -> ExpenseDetail:
    current = await _editable(scope, expense_id)
    _check_date(draft)
    # An archived category stays on an expense that has it; switching to one is refused.
    if draft.category_id != current.category_id and not await reads.category_usable(
        scope.session, draft.category_id
    ):
        raise InvalidExpenseError("unknown category or person")
    revision = [current.shown_revision_id]
    included = {p.user_id for p in await reads.payers_of(scope.session, revision)}
    included |= {s.user_id for s in await reads.splits_of(scope.session, revision)}
    await _refuse_deactivated(scope, draft, included)
    await posting.edit_expense(scope.session, expense_id, expected_revision, draft, reason=reason)
    return await _detail(scope, expense_id)


async def reverse_expense(
    scope: WorkspaceScope, expense_id: uuid.UUID, expected_revision: int, reason: str
) -> ExpenseDetail:
    await _editable(scope, expense_id)
    await posting.reverse_expense(scope.session, expense_id, expected_revision, reason)
    return await _detail(scope, expense_id)
