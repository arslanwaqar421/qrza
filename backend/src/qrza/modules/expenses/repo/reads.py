"""Reads of expenses, their revisions, payers, splits and debts.

Every query runs on the caller's session, so row-level security alone decides
which expenses are seen: those of groups the caller takes part in (or, with
oversight on, every group of the workspace for Owners and Admins). Names come
from ``users``, which shows a name only for co-members of the current workspace;
anyone else's name reads as None. All values are bound parameters; the only SQL
assembled here is from fixed fragments.
"""

import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from qrza.core.paging import KeyShape, KeyValue, after_key, after_params
from qrza.core.sql import contains_pattern, display_name_sql


@dataclass(frozen=True, slots=True)
class SummaryRow:
    id: uuid.UUID
    group_id: uuid.UUID
    status: str
    title: str
    amount: Decimal
    currency: str
    category_id: uuid.UUID
    category_name: str | None
    expense_date: date
    split_method: str
    revision_no: int
    version: int
    created_by: uuid.UUID
    created_by_name: str | None
    payer_id: uuid.UUID | None
    payer_name: str | None
    payer_count: int
    my_share: Decimal
    my_paid: Decimal
    created_at: datetime
    updated_at: datetime
    description: str | None
    shown_revision_id: uuid.UUID


@dataclass(frozen=True, slots=True)
class PayerRow:
    revision_id: uuid.UUID
    user_id: uuid.UUID
    amount: Decimal


@dataclass(frozen=True, slots=True)
class SplitLineRow:
    revision_id: uuid.UUID
    user_id: uuid.UUID
    share_amount: Decimal
    input_exact: Decimal | None
    input_percent: Decimal | None
    input_shares: Decimal | None


@dataclass(frozen=True, slots=True)
class DebtLineRow:
    id: uuid.UUID
    debtor_user_id: uuid.UUID
    creditor_user_id: uuid.UUID
    original_amount: Decimal
    outstanding_amount: Decimal
    status: str


@dataclass(frozen=True, slots=True)
class RevisionRow:
    id: uuid.UUID
    revision_no: int
    kind: str
    title: str
    description: str | None
    amount: Decimal
    currency: str
    category_id: uuid.UUID
    expense_date: date
    split_method: str
    reason: str | None
    created_by: uuid.UUID
    created_by_name: str | None
    created_at: datetime


# The current revision's id for expense row ``e``.
_CURRENT = (
    "(SELECT r.id FROM expense_revisions r"
    " WHERE r.expense_id = e.id AND r.revision_no = e.current_revision_no)"
)

# The revision whose figures are shown for expense row ``e``: the latest one that
# is not a reversal. For an active expense it is the current revision; a reversed
# one keeps showing what it was (the reversal itself records zero and nobody).
_SHOWN = (
    "SELECT r.id, r.title, r.description, r.amount, r.category_id, r.expense_date,"
    " r.split_method FROM expense_revisions r"
    " WHERE r.expense_id = e.id AND r.kind <> 'reversal'"
    " ORDER BY r.revision_no DESC LIMIT 1"
)

# my_share and my_paid come from the current revision, so both are zero once the
# expense is reversed: nobody owes anything on it any more.
_SUMMARY = (
    "SELECT e.id, e.group_id, e.status, sh.title, sh.amount, e.currency, sh.category_id,"  # noqa: S608
    " c.name AS category_name, sh.expense_date, sh.split_method,"
    " e.current_revision_no AS revision_no, e.version, e.created_by,"
    f" {display_name_sql('u', 'e.created_by', 'e.group_id')} AS created_by_name,"
    " top.user_id AS payer_id,"
    f" {display_name_sql('up', 'top.user_id', 'e.group_id')} AS payer_name,"
    " coalesce(top.payers, 0) AS payer_count,"
    " coalesce((SELECT s.share_amount FROM expense_splits s"
    f"  WHERE s.revision_id = {_CURRENT} AND s.user_id = app.current_user_id()), 0)"
    " AS my_share,"
    " coalesce((SELECT p.amount FROM expense_payers p"
    f"  WHERE p.revision_id = {_CURRENT} AND p.user_id = app.current_user_id()), 0)"
    " AS my_paid,"
    " e.created_at, e.updated_at, sh.description, sh.id AS shown_revision_id"
    " FROM expenses e"
    f" JOIN LATERAL ({_SHOWN}) sh ON true"
    # Who paid most of what is shown, and how many people paid.
    " LEFT JOIN LATERAL (SELECT p.user_id, count(*) OVER () AS payers FROM expense_payers p"
    "  WHERE p.revision_id = sh.id ORDER BY p.amount DESC, p.user_id LIMIT 1) top ON true"
    " LEFT JOIN users up ON up.id = top.user_id"
    " LEFT JOIN categories c ON c.id = sh.category_id"
    " LEFT JOIN users u ON u.id = e.created_by"
    " WHERE e.workspace_id = app.current_workspace()"
)

# Each filter is a fixed fragment; only its value is bound. Payer and participant
# filters look at the shown revision, so a reversed expense is still found by who
# paid and shared it.
_FILTERS = {
    "group_id": " AND e.group_id = :group_id",
    "category_id": " AND e.category_id = :category_id",
    "paid_by": (
        " AND EXISTS (SELECT 1 FROM expense_payers p WHERE p.revision_id = sh.id"
        " AND p.user_id = :paid_by)"
    ),
    "involving_me": (
        " AND (EXISTS (SELECT 1 FROM expense_payers p WHERE p.revision_id = sh.id"
        " AND p.user_id = app.current_user_id())"
        " OR EXISTS (SELECT 1 FROM expense_splits s WHERE s.revision_id = sh.id"
        " AND s.user_id = app.current_user_id()))"
    ),
    "date_from": " AND e.expense_date >= :date_from",
    "date_to": " AND e.expense_date <= :date_to",
    "status": " AND e.status = :status",
    # The shown revision's text, so a reversed expense is found by what it was.
    "q": " AND (sh.title ILIKE :q ESCAPE '\\' OR sh.description ILIKE :q ESCAPE '\\')",
}
_SORT = ("e.expense_date", "e.created_at", "e.id")
_ORDER = " ORDER BY e.expense_date DESC, e.created_at DESC, e.id DESC"
#: The cursor key of ``list_expenses``, in ``_SORT`` order.
LIST_KEY: KeyShape = (date, datetime, uuid.UUID)


def list_key(row: SummaryRow) -> tuple[date, datetime, uuid.UUID]:
    # The shown revision's date is the expense's: a reversal keeps the date.
    return (row.expense_date, row.created_at, row.id)


def _summary(row: Any) -> SummaryRow:
    return SummaryRow(
        id=row.id,
        group_id=row.group_id,
        status=row.status,
        title=row.title,
        amount=row.amount,
        currency=str(row.currency),
        category_id=row.category_id,
        category_name=row.category_name,
        expense_date=row.expense_date,
        split_method=row.split_method,
        revision_no=row.revision_no,
        version=row.version,
        created_by=row.created_by,
        created_by_name=row.created_by_name,
        payer_id=row.payer_id,
        payer_name=row.payer_name,
        payer_count=row.payer_count,
        my_share=row.my_share,
        my_paid=row.my_paid,
        created_at=row.created_at,
        updated_at=row.updated_at,
        description=row.description,
        shown_revision_id=row.shown_revision_id,
    )


async def list_expenses(
    session: AsyncSession,
    filters: Mapping[str, Any],
    limit: int,
    after: tuple[KeyValue, ...] | None = None,
) -> list[SummaryRow]:
    """Up to ``limit + 1`` expenses, newest expense date first, after the
    ``LIST_KEY`` key ``after`` when given.

    ``filters`` maps names in ``_FILTERS`` to values; None or False means not filtered.
    """
    sql = _SUMMARY
    params: dict[str, Any] = {"limit": limit + 1}
    if after is not None:
        sql += " AND " + after_key(_SORT, descending=True)
        params.update(after_params(after))
    for name, value in filters.items():
        if value is None or value is False:
            continue
        sql += _FILTERS[name]
        if name == "q":
            params[name] = contains_pattern(value)
        elif name != "involving_me":
            params[name] = value
    sql += _ORDER + " LIMIT :limit"
    rows = await session.execute(text(sql), params)
    return [_summary(r) for r in rows]


async def get_summary(session: AsyncSession, expense_id: uuid.UUID) -> SummaryRow | None:
    rows = await session.execute(text(_SUMMARY + " AND e.id = :e"), {"e": expense_id})
    row = rows.one_or_none()
    return _summary(row) if row is not None else None


async def expense_group(session: AsyncSession, expense_id: uuid.UUID) -> uuid.UUID | None:
    """The group of the expense, if the caller can see it in the current workspace."""
    rows = await session.execute(
        text(
            "SELECT e.group_id FROM expenses e"
            " WHERE e.id = :e AND e.workspace_id = app.current_workspace()"
        ),
        {"e": expense_id},
    )
    found = rows.scalar_one_or_none()
    return found if isinstance(found, uuid.UUID) else None


async def category_usable(session: AsyncSession, category_id: uuid.UUID) -> bool:
    """An active system category, or one of the current workspace (as posting checks)."""
    rows = await session.execute(
        text(
            "SELECT EXISTS (SELECT 1 FROM categories c WHERE c.id = :c AND c.status = 'active'"
            " AND (c.workspace_id IS NULL OR c.workspace_id = app.current_workspace()))"
        ),
        {"c": category_id},
    )
    return bool(rows.scalar_one())


async def payers_of(session: AsyncSession, revision_ids: Sequence[uuid.UUID]) -> list[PayerRow]:
    if not revision_ids:
        return []
    rows = await session.execute(
        text(
            "SELECT p.revision_id, p.user_id, p.amount FROM expense_payers p"
            " WHERE p.revision_id = ANY(:ids) ORDER BY p.revision_id, p.amount DESC, p.user_id"
        ),
        {"ids": list(revision_ids)},
    )
    return [PayerRow(r.revision_id, r.user_id, r.amount) for r in rows]


async def splits_of(session: AsyncSession, revision_ids: Sequence[uuid.UUID]) -> list[SplitLineRow]:
    if not revision_ids:
        return []
    rows = await session.execute(
        text(
            "SELECT s.revision_id, s.user_id, s.share_amount, s.input_exact, s.input_percent,"
            " s.input_shares FROM expense_splits s WHERE s.revision_id = ANY(:ids)"
            " ORDER BY s.revision_id, s.position"
        ),
        {"ids": list(revision_ids)},
    )
    return [
        SplitLineRow(
            r.revision_id,
            r.user_id,
            r.share_amount,
            r.input_exact,
            r.input_percent,
            r.input_shares,
        )
        for r in rows
    ]


async def live_debts_of(session: AsyncSession, expense_id: uuid.UUID) -> list[DebtLineRow]:
    """Debts of the expense that are not superseded, oldest first."""
    rows = await session.execute(
        text(
            "SELECT d.id, d.debtor_user_id, d.creditor_user_id, d.original_amount,"
            " d.outstanding_amount, d.status FROM debts d"
            " WHERE d.expense_id = :e AND d.status <> 'superseded'"
            " ORDER BY d.created_at, d.id"
        ),
        {"e": expense_id},
    )
    return [
        DebtLineRow(
            r.id,
            r.debtor_user_id,
            r.creditor_user_id,
            r.original_amount,
            r.outstanding_amount,
            r.status,
        )
        for r in rows
    ]


async def has_settlements(session: AsyncSession, expense_id: uuid.UUID) -> bool:
    """Any completed or pending settlement, or write-off, against the expense."""
    rows = await session.execute(
        text(
            "SELECT EXISTS (SELECT 1 FROM debts d WHERE d.expense_id = :e"
            " AND (d.status = 'written_off' OR EXISTS (SELECT 1 FROM settlements s"
            " WHERE s.debt_id = d.id AND s.status IN ('completed', 'pending'))))"
        ),
        {"e": expense_id},
    )
    return bool(rows.scalar_one())


async def revisions_of(session: AsyncSession, expense_id: uuid.UUID) -> list[RevisionRow]:
    rows = await session.execute(
        text(
            "SELECT r.id, r.revision_no, r.kind, r.title, r.description, r.amount, r.currency,"  # noqa: S608
            " r.category_id, r.expense_date, r.split_method, r.reason, r.created_by,"
            f" {display_name_sql('u', 'r.created_by', 'e.group_id')} AS created_by_name,"
            " r.created_at"
            " FROM expense_revisions r JOIN expenses e ON e.id = r.expense_id"
            " LEFT JOIN users u ON u.id = r.created_by"
            " WHERE r.expense_id = :e ORDER BY r.revision_no"
        ),
        {"e": expense_id},
    )
    return [
        RevisionRow(
            id=r.id,
            revision_no=r.revision_no,
            kind=r.kind,
            title=r.title,
            description=r.description,
            amount=r.amount,
            currency=str(r.currency),
            category_id=r.category_id,
            expense_date=r.expense_date,
            split_method=r.split_method,
            reason=r.reason,
            created_by=r.created_by,
            created_by_name=r.created_by_name,
            created_at=r.created_at,
        )
        for r in rows
    ]
