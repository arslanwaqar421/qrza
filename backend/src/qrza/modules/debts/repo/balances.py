"""Reads of open debts. Every query runs as the caller, so row-level security
decides which debts are seen; nothing here widens that."""

import uuid
from dataclasses import dataclass
from decimal import Decimal

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession


@dataclass(frozen=True, slots=True)
class NetRow:
    user_id: uuid.UUID
    currency: str
    net: Decimal


@dataclass(frozen=True, slots=True)
class DebtRow:
    id: uuid.UUID
    expense_id: uuid.UUID
    debtor_user_id: uuid.UUID
    creditor_user_id: uuid.UUID
    currency: str
    original_amount: Decimal
    outstanding_amount: Decimal
    status: str


_GROUP_NETS = text(
    "SELECT x.user_id, x.currency, sum(x.delta) AS net FROM ("
    "  SELECT d.creditor_user_id AS user_id, d.currency, d.outstanding_amount AS delta"
    "    FROM debts d WHERE d.group_id = :g AND d.status IN ('open', 'partially_settled')"
    "  UNION ALL"
    "  SELECT d.debtor_user_id, d.currency, -d.outstanding_amount"
    "    FROM debts d WHERE d.group_id = :g AND d.status IN ('open', 'partially_settled')) x"
    " GROUP BY x.user_id, x.currency ORDER BY x.user_id, x.currency"
)

_PAIR_NETS = text(
    "SELECT d.currency,"
    " sum(CASE WHEN d.creditor_user_id = :a THEN d.outstanding_amount"
    "          ELSE -d.outstanding_amount END) AS net"
    " FROM debts d WHERE d.group_id = :g AND d.status IN ('open', 'partially_settled')"
    " AND ((d.debtor_user_id = :a AND d.creditor_user_id = :b)"
    "   OR (d.debtor_user_id = :b AND d.creditor_user_id = :a))"
    " GROUP BY d.currency ORDER BY d.currency"
)

_OPEN_DEBTS = text(
    "SELECT d.id, d.expense_id, d.debtor_user_id, d.creditor_user_id, d.currency,"
    " d.original_amount, d.outstanding_amount, d.status"
    " FROM debts d WHERE d.group_id = :g AND d.status IN ('open', 'partially_settled')"
    " AND (CAST(:who AS uuid) IS NULL"
    "      OR CAST(:who AS uuid) IN (d.debtor_user_id, d.creditor_user_id))"
    " ORDER BY d.created_at, d.id"
)


async def group_nets(session: AsyncSession, group_id: uuid.UUID) -> list[NetRow]:
    rows = await session.execute(_GROUP_NETS, {"g": group_id})
    return [NetRow(r.user_id, r.currency, r.net) for r in rows]


async def pair_nets(
    session: AsyncSession, group_id: uuid.UUID, a: uuid.UUID, b: uuid.UUID
) -> list[NetRow]:
    rows = await session.execute(_PAIR_NETS, {"g": group_id, "a": a, "b": b})
    return [NetRow(a, r.currency, r.net) for r in rows]


async def open_debts(
    session: AsyncSession, group_id: uuid.UUID, involving: uuid.UUID | None
) -> list[DebtRow]:
    rows = await session.execute(_OPEN_DEBTS, {"g": group_id, "who": involving})
    return [
        DebtRow(
            r.id,
            r.expense_id,
            r.debtor_user_id,
            r.creditor_user_id,
            r.currency,
            r.original_amount,
            r.outstanding_amount,
            r.status,
        )
        for r in rows
    ]
