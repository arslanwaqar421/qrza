"""Report queries, on the caller's session.

Nothing here widens what the caller sees: every query runs as qrza_app with the
caller's tenant context, so row-level security keeps it to the groups they can
open (with oversight only when the service switched it on) and to their own
debts and payments. Only current revisions of active expenses count: a reversed
expense has status 'reversed', and an edit moves ``current_revision_no``.
Sums are computed here, exactly, over numeric columns; every value is a bound
parameter and the only SQL assembled is from fixed fragments.
"""

import uuid
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

# GROUPING(cur.month, cur.category_id) of each grouping set.
BY_MONTH, BY_CATEGORY, TOTAL = 1, 2, 3

# Longest any one report statement may run, in milliseconds. Report queries pay
# for row-level security on every row they read, so a large workspace must not
# hold a database connection (or a worker slot, for exports) for long.
STATEMENT_TIMEOUT_MS = 15_000


@dataclass(frozen=True, slots=True)
class PaidShareRow:
    level: int
    month: str | None
    category_id: uuid.UUID | None
    category_name: str | None
    paid: Decimal
    share: Decimal


@dataclass(frozen=True, slots=True)
class SpentRow:
    level: int
    month: str | None
    category_id: uuid.UUID | None
    category_name: str | None
    expenses: int
    amount: Decimal


@dataclass(frozen=True, slots=True)
class PersonRow:
    user_id: uuid.UUID
    display_name: str | None
    paid: Decimal
    share: Decimal


# The current revision of each active expense dated in the period, that the
# caller can see.
_CURRENT = (
    "WITH cur AS (SELECT e.id, e.amount, e.category_id,"
    " to_char(e.expense_date, 'YYYY-MM') AS month, r.id AS revision_id"
    " FROM expenses e JOIN expense_revisions r"
    " ON r.expense_id = e.id AND r.revision_no = e.current_revision_no"
    " WHERE e.workspace_id = app.current_workspace() AND e.status = 'active'"
    " AND e.expense_date BETWEEN :date_from AND :date_to"
)
_IN_GROUP = " AND e.group_id = :group_id"
_GROUPING = " GROUP BY GROUPING SETS ((cur.month), (cur.category_id), ())) b"
_NAMED = (
    " LEFT JOIN categories c ON c.id = b.category_id"
    " ORDER BY b.level, b.month, c.name, b.category_id"
)

_PAID_SHARE = (
    ")"  # noqa: S608 (fixed fragments only)
    " SELECT b.level, b.month, b.category_id, c.name AS category_name,"
    " coalesce(b.paid, 0) AS paid, coalesce(b.share, 0) AS share FROM ("
    "  SELECT GROUPING(cur.month, cur.category_id) AS level, cur.month, cur.category_id,"
    "  sum(coalesce(p.amount, 0)) AS paid, sum(coalesce(s.share_amount, 0)) AS share"
    "  FROM cur"
    "  LEFT JOIN expense_payers p"
    "   ON p.revision_id = cur.revision_id AND p.user_id = app.current_user_id()"
    "  LEFT JOIN expense_splits s"
    "   ON s.revision_id = cur.revision_id AND s.user_id = app.current_user_id()"
    "  WHERE p.user_id IS NOT NULL OR s.user_id IS NOT NULL" + _GROUPING + _NAMED
)

_SPENT = (
    ")"  # noqa: S608 (fixed fragments only)
    " SELECT b.level, b.month, b.category_id, c.name AS category_name, b.expenses,"
    " coalesce(b.amount, 0) AS amount FROM ("
    "  SELECT GROUPING(cur.month, cur.category_id) AS level, cur.month, cur.category_id,"
    "  count(*) AS expenses, sum(cur.amount) AS amount FROM cur" + _GROUPING + _NAMED
)

# Names from users (co-members), else from the group's own profiles, so
# external participants are named too.
_PEOPLE = (
    ")"
    " SELECT x.user_id, coalesce(u.display_name, gp.display_name) AS display_name,"
    " sum(x.paid) AS paid, sum(x.share) AS share FROM ("
    "  SELECT p.user_id, p.amount AS paid, 0 AS share"
    "   FROM cur JOIN expense_payers p ON p.revision_id = cur.revision_id"
    "  UNION ALL"
    "  SELECT s.user_id, 0, s.share_amount"
    "   FROM cur JOIN expense_splits s ON s.revision_id = cur.revision_id) x"
    " LEFT JOIN users u ON u.id = x.user_id"
    " LEFT JOIN app.group_profiles(:group_id) gp ON gp.user_id = x.user_id"
    " GROUP BY x.user_id, u.display_name, gp.display_name"
    " ORDER BY sum(x.paid) - sum(x.share) DESC, x.user_id"
)

# The caller's net with each person over open debts, as GET /balances/me nets it.
_MY_OUTSTANDING = text(
    "SELECT coalesce(sum(x.net) FILTER (WHERE x.net > 0), 0) AS owed_to_me,"
    " coalesce(-sum(x.net) FILTER (WHERE x.net < 0), 0) AS i_owe FROM ("
    "  SELECT CASE WHEN d.creditor_user_id = app.current_user_id()"
    "   THEN d.debtor_user_id ELSE d.creditor_user_id END AS other,"
    "  sum(CASE WHEN d.creditor_user_id = app.current_user_id()"
    "   THEN d.outstanding_amount ELSE -d.outstanding_amount END) AS net"
    "  FROM debts d WHERE d.workspace_id = app.current_workspace()"
    "  AND d.status IN ('open', 'partially_settled')"
    "  AND app.current_user_id() IN (d.debtor_user_id, d.creditor_user_id)"
    "  GROUP BY 1) x"
)

_MY_SETTLED = text(
    "SELECT coalesce(sum(s.amount) FILTER (WHERE s.payer_user_id = app.current_user_id()), 0)"
    " AS paid,"
    " coalesce(sum(s.amount) FILTER (WHERE s.recipient_user_id = app.current_user_id()), 0)"
    " AS received"
    " FROM settlements s WHERE s.workspace_id = app.current_workspace()"
    " AND s.status = 'completed'"
    " AND app.current_user_id() IN (s.payer_user_id, s.recipient_user_id)"
    " AND s.completed_at >= :since AND s.completed_at < :until"
)

# The caller's pending payments: those to them (theirs to confirm) and those
# they made (waiting on the recipient), each through its partial index (0042).
_MY_PENDING = text(
    "SELECT (SELECT count(*) FROM settlements s WHERE s.workspace_id = app.current_workspace()"
    "  AND s.recipient_user_id = app.current_user_id() AND s.status = 'pending') AS to_confirm,"
    " (SELECT count(*) FROM settlements s WHERE s.workspace_id = app.current_workspace()"
    "  AND s.payer_user_id = app.current_user_id() AND s.status = 'pending') AS awaiting"
)

# Open debts of the groups the caller can open: a debt they are a party to in
# a group out of their sight stays out.
_OPEN_BALANCES = text(
    "SELECT coalesce(sum(d.outstanding_amount), 0) FROM debts d"
    " WHERE d.workspace_id = app.current_workspace()"
    " AND d.status IN ('open', 'partially_settled')"
    " AND d.group_id IN (SELECT g.id FROM groups g"
    "  WHERE g.workspace_id = app.current_workspace())"
)


async def limit_statement_time(session: AsyncSession) -> None:
    """Cap every statement of the rest of this transaction (``SET LOCAL``): a
    statement that runs longer is cancelled with SQLSTATE 57014."""
    await session.execute(
        text("SELECT set_config('statement_timeout', :ms, true)"),
        {"ms": str(STATEMENT_TIMEOUT_MS)},
    )


def _params(date_from: date, date_to: date, group_id: uuid.UUID | None) -> dict[str, Any]:
    params: dict[str, Any] = {"date_from": date_from, "date_to": date_to}
    if group_id is not None:
        params["group_id"] = group_id
    return params


async def my_paid_share(
    session: AsyncSession, date_from: date, date_to: date
) -> list[PaidShareRow]:
    """The caller's paid and share by month, by category and in total."""
    rows = await session.execute(text(_CURRENT + _PAID_SHARE), _params(date_from, date_to, None))
    return [
        PaidShareRow(r.level, r.month, r.category_id, r.category_name, r.paid, r.share)
        for r in rows
    ]


async def spent(
    session: AsyncSession, date_from: date, date_to: date, group_id: uuid.UUID | None = None
) -> list[SpentRow]:
    """Expense counts and amounts by month, by category and in total, in one group
    or across every group the caller can open."""
    sql = _CURRENT + (_IN_GROUP if group_id is not None else "") + _SPENT
    rows = await session.execute(text(sql), _params(date_from, date_to, group_id))
    return [
        SpentRow(r.level, r.month, r.category_id, r.category_name, r.expenses, r.amount)
        for r in rows
    ]


async def people(
    session: AsyncSession, date_from: date, date_to: date, group_id: uuid.UUID
) -> list[PersonRow]:
    """Each person's paid and share in one group, highest net first."""
    rows = await session.execute(
        text(_CURRENT + _IN_GROUP + _PEOPLE), _params(date_from, date_to, group_id)
    )
    return [PersonRow(r.user_id, r.display_name, r.paid, r.share) for r in rows]


async def my_outstanding(session: AsyncSession) -> tuple[Decimal, Decimal]:
    """What others owe the caller and what the caller owes, now."""
    row = (await session.execute(_MY_OUTSTANDING)).one()
    return row.owed_to_me, row.i_owe


async def my_settled(
    session: AsyncSession, since: datetime, until: datetime
) -> tuple[Decimal, Decimal]:
    """Completed payments the caller made and received, ``since`` <= completed < ``until``."""
    row = (await session.execute(_MY_SETTLED, {"since": since, "until": until})).one()
    return row.paid, row.received


async def my_pending(session: AsyncSession) -> tuple[int, int]:
    """How many pending payments wait for the caller to confirm, and how many they
    made that wait on the recipient."""
    row = (await session.execute(_MY_PENDING)).one()
    return int(row.to_confirm), int(row.awaiting)


async def open_balances(session: AsyncSession) -> Decimal:
    value: Decimal = (await session.execute(_OPEN_BALANCES)).scalar_one()
    return value
