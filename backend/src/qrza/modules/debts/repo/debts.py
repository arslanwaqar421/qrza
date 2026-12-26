"""Reads of debts and the write-off entry, on the caller's session.

Row-level security decides what is seen: a debt shows to its debtor and
creditor and to anyone who can read its group. The list and the balances read
only debts where the caller is a party. The triggers of migration 0005 own the
write-off rules (Owner only, the whole outstanding amount, no pending payment)
and the policy of migration 0013 refuses an Owner writing off a debt they owe.
All values are bound parameters; the only SQL assembled here is from fixed
fragments.
"""

import uuid
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from qrza.core.paging import KeyShape, KeyValue, after_key, after_params
from qrza.core.sql import display_name_sql


@dataclass(frozen=True, slots=True)
class DebtRow:
    id: uuid.UUID
    group_id: uuid.UUID
    expense_id: uuid.UUID
    expense_title: str | None
    debtor_user_id: uuid.UUID
    debtor_name: str | None
    debtor_avatar_id: uuid.UUID | None
    creditor_user_id: uuid.UUID
    creditor_name: str | None
    creditor_avatar_id: uuid.UUID | None
    currency: str
    original_amount: Decimal
    current_amount: Decimal
    outstanding_amount: Decimal
    status: str
    created_at: datetime
    settled_at: datetime | None


@dataclass(frozen=True, slots=True)
class EntryRow:
    entry_type: str
    amount: Decimal
    outstanding_after: Decimal
    settlement_id: uuid.UUID | None
    actor_user_id: uuid.UUID
    created_at: datetime


@dataclass(frozen=True, slots=True)
class SettlementRow:
    id: uuid.UUID
    amount: Decimal
    currency: str
    method: str
    status: str
    created_at: datetime


@dataclass(frozen=True, slots=True)
class PersonNetRow:
    user_id: uuid.UUID
    display_name: str | None
    avatar_id: uuid.UUID | None
    currency: str
    net: Decimal


_DEBTOR = display_name_sql("ud", "d.debtor_user_id", "d.group_id")
_CREDITOR = display_name_sql("uc", "d.creditor_user_id", "d.group_id")
_SELECT = (
    "SELECT d.id, d.group_id, d.expense_id, e.title AS expense_title,"  # noqa: S608
    f" d.debtor_user_id, {_DEBTOR} AS debtor_name,"
    " app.user_avatar(d.debtor_user_id) AS debtor_avatar_id,"
    f" d.creditor_user_id, {_CREDITOR} AS creditor_name,"
    " app.user_avatar(d.creditor_user_id) AS creditor_avatar_id, d.currency,"
    " d.original_amount, d.current_amount, d.outstanding_amount, d.status,"
    " d.created_at, d.settled_at"
    " FROM debts d"
    " LEFT JOIN expenses e ON e.id = d.expense_id"
    " LEFT JOIN users ud ON ud.id = d.debtor_user_id"
    " LEFT JOIN users uc ON uc.id = d.creditor_user_id"
    " WHERE d.workspace_id = app.current_workspace()"
)
_MINE = " AND app.current_user_id() IN (d.debtor_user_id, d.creditor_user_id)"
_ROLES = {
    "debtor": " AND d.debtor_user_id = app.current_user_id()",
    "creditor": " AND d.creditor_user_id = app.current_user_id()",
}
# Each filter is a fixed fragment; only its value is bound.
_FILTERS = {
    "status": " AND d.status = :status",
    "group_id": " AND d.group_id = :group_id",
    "counterparty_id": " AND :counterparty_id IN (d.debtor_user_id, d.creditor_user_id)",
}
_NOT_SUPERSEDED = " AND d.status <> 'superseded'"
_SORT = ("d.created_at", "d.id")
_ORDER = " ORDER BY d.created_at DESC, d.id DESC"
#: The cursor key of ``list_mine``, in ``_SORT`` order.
LIST_KEY: KeyShape = (datetime, uuid.UUID)


def _row(r: Any) -> DebtRow:
    return DebtRow(
        id=r.id,
        group_id=r.group_id,
        expense_id=r.expense_id,
        expense_title=r.expense_title,
        debtor_user_id=r.debtor_user_id,
        debtor_name=r.debtor_name,
        debtor_avatar_id=r.debtor_avatar_id,
        creditor_user_id=r.creditor_user_id,
        creditor_name=r.creditor_name,
        creditor_avatar_id=r.creditor_avatar_id,
        currency=str(r.currency),
        original_amount=r.original_amount,
        current_amount=r.current_amount,
        outstanding_amount=r.outstanding_amount,
        status=r.status,
        created_at=r.created_at,
        settled_at=r.settled_at,
    )


def list_key(row: DebtRow) -> tuple[datetime, uuid.UUID]:
    return (row.created_at, row.id)


async def list_mine(
    session: AsyncSession,
    filters: Mapping[str, Any],
    limit: int,
    after: tuple[KeyValue, ...] | None = None,
) -> list[DebtRow]:
    """Up to ``limit + 1`` of the caller's own debts, newest first, after the
    ``LIST_KEY`` key ``after`` when given. ``filters`` maps ``role`` and names in
    ``_FILTERS`` to values; None means not filtered, and with no status superseded
    debts are left out."""
    sql = _SELECT + _MINE
    params: dict[str, Any] = {"limit": limit + 1}
    if after is not None:
        sql += " AND " + after_key(_SORT, descending=True)
        params.update(after_params(after))
    for name, value in filters.items():
        if value is None:
            continue
        if name == "role":
            sql += _ROLES[value]
        else:
            sql += _FILTERS[name]
            params[name] = value
    if filters.get("status") is None:
        sql += _NOT_SUPERSEDED
    sql += _ORDER + " LIMIT :limit"
    rows = await session.execute(text(sql), params)
    return [_row(r) for r in rows]


async def get(session: AsyncSession, debt_id: uuid.UUID) -> DebtRow | None:
    rows = await session.execute(text(_SELECT + " AND d.id = :id"), {"id": debt_id})
    row = rows.one_or_none()
    return _row(row) if row is not None else None


async def entries(session: AsyncSession, debt_id: uuid.UUID) -> list[EntryRow]:
    rows = await session.execute(
        text(
            "SELECT l.entry_type, l.amount, l.outstanding_after, l.settlement_id,"
            " l.actor_user_id, l.created_at FROM debt_ledger_entries l"
            " WHERE l.debt_id = :id AND l.workspace_id = app.current_workspace()"
            " ORDER BY l.created_at, l.entry_type <> 'origination', l.id"
        ),
        {"id": debt_id},
    )
    return [
        EntryRow(
            r.entry_type,
            r.amount,
            r.outstanding_after,
            r.settlement_id,
            r.actor_user_id,
            r.created_at,
        )
        for r in rows
    ]


async def settlements(session: AsyncSession, debt_id: uuid.UUID) -> list[SettlementRow]:
    rows = await session.execute(
        text(
            "SELECT s.id, s.amount, s.currency, s.method, s.status, s.created_at"
            " FROM settlements s WHERE s.debt_id = :id"
            " AND s.workspace_id = app.current_workspace()"
            " ORDER BY s.created_at, s.id"
        ),
        {"id": debt_id},
    )
    return [
        SettlementRow(r.id, r.amount, str(r.currency), r.method, r.status, r.created_at)
        for r in rows
    ]


async def my_totals(session: AsyncSession) -> list[PersonNetRow]:
    """The caller's net with each person over open debts in the workspace:
    positive when that person owes the caller."""
    name = display_name_sql("u", "x.user_id", "x.group_id")
    rows = await session.execute(
        text(
            "SELECT n.user_id, max(n.name) AS display_name,"  # noqa: S608
            " app.user_avatar(n.user_id) AS avatar_id, n.currency, sum(n.net) AS net FROM ("
            f" SELECT x.user_id, {name} AS name, x.currency, sum(x.delta) AS net FROM ("
            "  SELECT d.debtor_user_id AS user_id, d.group_id, d.currency,"
            "    d.outstanding_amount AS delta"
            "    FROM debts d WHERE d.workspace_id = app.current_workspace()"
            "    AND d.creditor_user_id = app.current_user_id()"
            "    AND d.status IN ('open', 'partially_settled')"
            "  UNION ALL"
            "  SELECT d.creditor_user_id, d.group_id, d.currency, -d.outstanding_amount"
            "    FROM debts d WHERE d.workspace_id = app.current_workspace()"
            "    AND d.debtor_user_id = app.current_user_id()"
            "    AND d.status IN ('open', 'partially_settled')) x"
            " LEFT JOIN users u ON u.id = x.user_id"
            " GROUP BY x.user_id, x.group_id, u.display_name, x.currency) n"
            " GROUP BY n.user_id, n.currency ORDER BY n.user_id"
        )
    )
    return [
        PersonNetRow(r.user_id, r.display_name, r.avatar_id, str(r.currency), r.net) for r in rows
    ]


async def write_off(session: AsyncSession, debt_id: uuid.UUID, outstanding: Decimal) -> None:
    """Close the debt for its whole outstanding amount. The trigger checks the
    caller is the Owner, that ``outstanding`` is still the whole balance and that
    no payment is pending, and fills in ``outstanding_after``."""
    await session.execute(
        text(
            "INSERT INTO debt_ledger_entries (workspace_id, debt_id, entry_type, amount,"
            " outstanding_after, actor_user_id)"
            " VALUES (app.current_workspace(), :id, 'write_off', :amount, 0,"
            " app.current_user_id())"
        ),
        {"id": debt_id, "amount": -outstanding},
    )
