"""Reads and writes of settlements on the caller's session.

Row-level security decides what is seen: a settlement shows to its payer and
recipient, and to anyone who can read its group. The triggers of migration 0005
own every rule of a write (who may record or move it, the amount against what is
still owed, the status from the workspace policy). All values are bound
parameters; the only SQL assembled here is from fixed fragments.
"""

import uuid
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from qrza.core.ids import uuid7
from qrza.core.paging import KeyShape, KeyValue, after_key, after_params
from qrza.core.sql import display_name_sql


@dataclass(frozen=True, slots=True)
class DebtRow:
    id: uuid.UUID
    group_id: uuid.UUID
    debtor_user_id: uuid.UUID
    creditor_user_id: uuid.UUID
    currency: str


@dataclass(frozen=True, slots=True)
class SettlementRow:
    id: uuid.UUID
    group_id: uuid.UUID
    debt_id: uuid.UUID
    expense_id: uuid.UUID
    payer_user_id: uuid.UUID
    payer_name: str | None
    recipient_user_id: uuid.UUID
    recipient_name: str | None
    recorded_by: uuid.UUID
    amount: Decimal
    currency: str
    method: str
    note: str | None
    status: str
    policy_applied: str
    created_at: datetime
    completed_at: datetime | None
    responded_at: datetime | None
    response_note: str | None


@dataclass(frozen=True, slots=True)
class HistoryRow:
    from_status: str | None
    to_status: str
    actor_user_id: uuid.UUID
    note: str | None
    created_at: datetime


_PAYER = display_name_sql("up", "s.payer_user_id", "s.group_id")
_RECIPIENT = display_name_sql("ur", "s.recipient_user_id", "s.group_id")
_SELECT = (
    "SELECT s.id, s.group_id, s.debt_id, d.expense_id, s.payer_user_id,"  # noqa: S608
    f" {_PAYER} AS payer_name, s.recipient_user_id, {_RECIPIENT} AS recipient_name,"
    " s.recorded_by, s.amount, s.currency, s.method, s.note, s.status, s.policy_applied,"
    " s.created_at, s.completed_at, s.responded_at, s.response_note"
    " FROM settlements s"
    " JOIN debts d ON d.id = s.debt_id"
    " LEFT JOIN users up ON up.id = s.payer_user_id"
    " LEFT JOIN users ur ON ur.id = s.recipient_user_id"
    " WHERE s.workspace_id = app.current_workspace()"
)

# Each filter is a fixed fragment; only its value is bound. The caller's side
# (role) picks one of two fixed fragments and binds nothing.
_ROLES = {
    "payer": " AND s.payer_user_id = app.current_user_id()",
    "recipient": " AND s.recipient_user_id = app.current_user_id()",
}
_FILTERS = {
    "status": " AND s.status = :status",
    "group_id": " AND s.group_id = :group_id",
    "debt_id": " AND s.debt_id = :debt_id",
}
_SORT = ("s.created_at", "s.id")
_ORDER = " ORDER BY s.created_at DESC, s.id DESC"
#: The cursor key of ``list_settlements``, in ``_SORT`` order.
LIST_KEY: KeyShape = (datetime, uuid.UUID)


def list_key(row: SettlementRow) -> tuple[datetime, uuid.UUID]:
    return (row.created_at, row.id)


def _row(row: Any) -> SettlementRow:
    return SettlementRow(
        id=row.id,
        group_id=row.group_id,
        debt_id=row.debt_id,
        expense_id=row.expense_id,
        payer_user_id=row.payer_user_id,
        payer_name=row.payer_name,
        recipient_user_id=row.recipient_user_id,
        recipient_name=row.recipient_name,
        recorded_by=row.recorded_by,
        amount=row.amount,
        currency=str(row.currency),
        method=row.method,
        note=row.note,
        status=row.status,
        policy_applied=row.policy_applied,
        created_at=row.created_at,
        completed_at=row.completed_at,
        responded_at=row.responded_at,
        response_note=row.response_note,
    )


async def debt(session: AsyncSession, debt_id: uuid.UUID) -> DebtRow | None:
    """The debt, if the caller can see it (a party, or someone who reads its group)."""
    rows = await session.execute(
        text(
            "SELECT d.id, d.group_id, d.debtor_user_id, d.creditor_user_id, d.currency"
            " FROM debts d WHERE d.id = :d AND d.workspace_id = app.current_workspace()"
        ),
        {"d": debt_id},
    )
    row = rows.one_or_none()
    if row is None:
        return None
    return DebtRow(
        row.id, row.group_id, row.debtor_user_id, row.creditor_user_id, str(row.currency)
    )


async def lock_key(session: AsyncSession, key: str) -> None:
    """Hold the caller's Idempotency-Key in this workspace until the transaction
    ends, so a retry still in flight waits for the first and then replays it."""
    await session.execute(
        text(
            "SELECT pg_advisory_xact_lock(hashtextextended('qrza.settlement-key:'"
            " || app.current_workspace()::text || ':' || app.current_user_id()::text"
            " || ':' || :k, 0))"
        ),
        {"k": key},
    )


async def by_key(session: AsyncSession, key: str) -> uuid.UUID | None:
    """The caller's own settlement in this workspace recorded with this
    Idempotency-Key, if any."""
    rows = await session.execute(
        text(
            "SELECT s.id FROM settlements s WHERE s.workspace_id = app.current_workspace()"
            " AND s.recorded_by = app.current_user_id() AND s.idempotency_key = :k"
        ),
        {"k": key},
    )
    return rows.scalar_one_or_none()


async def insert(
    session: AsyncSession,
    *,
    debt: DebtRow,
    amount: Decimal,
    method: str,
    note: str | None,
    key: str,
) -> uuid.UUID:
    """Record a payment against ``debt`` by the caller. The trigger fills in the
    recorder, policy, status and times; the values given for them here are
    placeholders it overwrites."""
    settlement_id = uuid7()
    await session.execute(
        text(
            "INSERT INTO settlements (id, workspace_id, group_id, debt_id, payer_user_id,"
            " recipient_user_id, recorded_by, amount, currency, method, note, policy_applied,"
            " status, idempotency_key)"
            " VALUES (:id, app.current_workspace(), :g, :d, :payer, :recipient,"
            " app.current_user_id(), :amount, :currency, :method, :note, 'automatic',"
            " 'pending', :key)"
        ),
        {
            "id": settlement_id,
            "g": debt.group_id,
            "d": debt.id,
            "payer": debt.debtor_user_id,
            "recipient": debt.creditor_user_id,
            "amount": amount,
            "currency": debt.currency,
            "method": method,
            "note": note,
            "key": key,
        },
    )
    return settlement_id


async def get(session: AsyncSession, settlement_id: uuid.UUID) -> SettlementRow | None:
    rows = await session.execute(text(_SELECT + " AND s.id = :id"), {"id": settlement_id})
    row = rows.one_or_none()
    return _row(row) if row is not None else None


async def list_settlements(
    session: AsyncSession,
    filters: Mapping[str, Any],
    limit: int,
    after: tuple[KeyValue, ...] | None = None,
) -> list[SettlementRow]:
    """Up to ``limit + 1`` settlements, newest first, after the ``LIST_KEY`` key
    ``after`` when given. ``filters`` maps names in ``_FILTERS`` to values; None
    means not filtered."""
    sql = _SELECT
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
    sql += _ORDER + " LIMIT :limit"
    rows = await session.execute(text(sql), params)
    return [_row(r) for r in rows]


async def history(session: AsyncSession, settlement_id: uuid.UUID) -> list[HistoryRow]:
    rows = await session.execute(
        text(
            "SELECT h.from_status, h.to_status, h.actor_user_id, h.note, h.created_at"
            " FROM settlement_status_history h WHERE h.settlement_id = :id"
            " ORDER BY h.created_at, h.from_status IS NOT NULL, h.id"
        ),
        {"id": settlement_id},
    )
    return [
        HistoryRow(r.from_status, r.to_status, r.actor_user_id, r.note, r.created_at) for r in rows
    ]


async def move(
    session: AsyncSession, settlement_id: uuid.UUID, to_status: str, note: str | None
) -> bool:
    """Move a pending settlement; False when no row the caller may change matched."""
    rows = await session.execute(
        text(
            "UPDATE settlements SET status = :to, response_note = :note"
            " WHERE id = :id AND workspace_id = app.current_workspace() RETURNING id"
        ),
        {"id": settlement_id, "to": to_status, "note": note},
    )
    return rows.one_or_none() is not None
