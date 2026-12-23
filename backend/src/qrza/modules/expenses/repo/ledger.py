"""Writes and reads of expenses, revisions and their debts.

Every function takes the caller's session: it runs in the caller's transaction,
as the caller, with their tenant context, so row-level security and the ledger
triggers check each row. Values always travel as bound parameters. The author
or actor of every row is the session's user, written as ``app.current_user_id()``
in SQL, never a value passed in.
"""

import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from qrza.core.ids import uuid7


@dataclass(frozen=True, slots=True)
class RevisionRow:
    """What a new revision says, column for column."""

    revision_id: uuid.UUID
    workspace_id: uuid.UUID
    expense_id: uuid.UUID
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


@dataclass(frozen=True, slots=True)
class SplitRow:
    user_id: uuid.UUID
    input_exact: Decimal | None
    input_percent: Decimal | None
    input_shares: Decimal | None
    share_amount: Decimal


@dataclass(frozen=True, slots=True)
class DebtRow:
    debtor: uuid.UUID
    creditor: uuid.UUID
    amount: Decimal


@dataclass(frozen=True, slots=True)
class CurrentRevision:
    """An expense and its current revision, as the caller sees them."""

    expense_id: uuid.UUID
    workspace_id: uuid.UUID
    group_id: uuid.UUID
    currency: str
    status: str
    revision_id: uuid.UUID
    revision_no: int
    title: str
    description: str | None
    category_id: uuid.UUID
    expense_date: date
    split_method: str


@dataclass(frozen=True, slots=True)
class LiveDebt:
    id: uuid.UUID
    outstanding_amount: Decimal


async def workspace_currency(session: AsyncSession) -> tuple[uuid.UUID | None, str | None]:
    """The session's workspace and its base currency.

    Only the session's own workspace is read, so no other workspace's currency
    is ever revealed; the currency is None when the caller cannot read the row.
    """
    result = await session.execute(
        text(
            "SELECT app.current_workspace() AS ws, (SELECT base_currency FROM workspaces"
            " WHERE id = app.current_workspace()) AS currency"
        )
    )
    row = result.one()
    return row.ws, (str(row.currency) if row.currency is not None else None)


@dataclass(frozen=True, slots=True)
class Idempotency:
    """An Idempotency-Key and the hash of the request it came with."""

    key: str
    request_hash: bytes


@dataclass(frozen=True, slots=True)
class KeyedExpense:
    id: uuid.UUID
    request_hash: bytes


async def lock_key(session: AsyncSession, key: str) -> None:
    """Hold the caller's Idempotency-Key in this workspace until the transaction
    ends, so a retry still in flight waits for the first and then replays it."""
    await session.execute(
        text(
            "SELECT pg_advisory_xact_lock(hashtextextended('qrza.expense-key:'"
            " || app.current_workspace()::text || ':' || app.current_user_id()::text"
            " || ':' || :k, 0))"
        ),
        {"k": key},
    )


async def by_key(session: AsyncSession, key: str) -> KeyedExpense | None:
    """The caller's own expense in this workspace created with this
    Idempotency-Key, if they can still see it."""
    rows = await session.execute(
        text(
            "SELECT e.id, e.request_hash FROM expenses e"
            " WHERE e.workspace_id = app.current_workspace()"
            " AND e.created_by = app.current_user_id() AND e.idempotency_key = :k"
        ),
        {"k": key},
    )
    row = rows.one_or_none()
    return KeyedExpense(row.id, bytes(row.request_hash)) if row is not None else None


async def insert_expense(
    session: AsyncSession,
    revision: RevisionRow,
    group_id: uuid.UUID,
    idempotency: Idempotency | None = None,
) -> None:
    """The expense header; the database mirrors its first revision into it."""
    await session.execute(
        text(
            "INSERT INTO expenses (id, workspace_id, group_id, title, amount, currency,"
            " category_id, expense_date, split_method, created_by, idempotency_key,"
            " request_hash) VALUES (:id, :ws, :g, :title, :amount, :cur, :cat, :day, :method,"
            " app.current_user_id(), :key, :hash)"
        ),
        {
            "key": idempotency.key if idempotency is not None else None,
            "hash": idempotency.request_hash if idempotency is not None else None,
            "id": revision.expense_id,
            "ws": revision.workspace_id,
            "g": group_id,
            "title": revision.title,
            "amount": revision.amount,
            "cur": revision.currency,
            "cat": revision.category_id,
            "day": revision.expense_date,
            "method": revision.split_method,
        },
    )


async def insert_revision(
    session: AsyncSession,
    revision: RevisionRow,
    payers: Sequence[tuple[uuid.UUID, Decimal]],
    splits: Sequence[SplitRow],
) -> None:
    """A revision with its payers and splits (splits keep the given order)."""
    await session.execute(
        text(
            "INSERT INTO expense_revisions (id, workspace_id, expense_id, revision_no, kind,"
            " title, description, amount, currency, category_id, expense_date, split_method,"
            " reason, created_by) VALUES (:id, :ws, :e, :no, :kind, :title, :description,"
            " :amount, :cur, :cat, :day, :method, :reason, app.current_user_id())"
        ),
        {
            "id": revision.revision_id,
            "ws": revision.workspace_id,
            "e": revision.expense_id,
            "no": revision.revision_no,
            "kind": revision.kind,
            "title": revision.title,
            "description": revision.description,
            "amount": revision.amount,
            "cur": revision.currency,
            "cat": revision.category_id,
            "day": revision.expense_date,
            "method": revision.split_method,
            "reason": revision.reason,
        },
    )
    if payers:
        await session.execute(
            text(
                "INSERT INTO expense_payers (workspace_id, revision_id, user_id, amount)"
                " VALUES (:ws, :r, :u, :a)"
            ),
            [
                {"ws": revision.workspace_id, "r": revision.revision_id, "u": u, "a": a}
                for u, a in payers
            ],
        )
    if splits:
        await session.execute(
            text(
                "INSERT INTO expense_splits (workspace_id, revision_id, user_id, position,"
                " input_exact, input_percent, input_shares, share_amount)"
                " VALUES (:ws, :r, :u, :p, :exact, :percent, :shares, :share)"
            ),
            [
                {
                    "ws": revision.workspace_id,
                    "r": revision.revision_id,
                    "u": s.user_id,
                    "p": position,
                    "exact": s.input_exact,
                    "percent": s.input_percent,
                    "shares": s.input_shares,
                    "share": s.share_amount,
                }
                for position, s in enumerate(splits)
            ],
        )


async def insert_debts(
    session: AsyncSession,
    revision: RevisionRow,
    group_id: uuid.UUID,
    debts: Sequence[DebtRow],
) -> None:
    """Debts of a revision; the database writes each one's origination entry."""
    if not debts:
        return
    await session.execute(
        text(
            "INSERT INTO debts (id, workspace_id, group_id, expense_id, origin_revision_id,"
            " debtor_user_id, creditor_user_id, currency, original_amount, current_amount,"
            " outstanding_amount) VALUES (:id, :ws, :g, :e, :r, :d, :c, :cur, :a, :a, 0)"
        ),
        [
            {
                "id": uuid7(),
                "ws": revision.workspace_id,
                "g": group_id,
                "e": revision.expense_id,
                "r": revision.revision_id,
                "d": d.debtor,
                "c": d.creditor,
                "cur": revision.currency,
                "a": d.amount,
            }
            for d in debts
        ],
    )


async def insert_adjustment(
    session: AsyncSession, current: CurrentRevision, revision: RevisionRow
) -> uuid.UUID:
    adjustment_id = uuid7()
    await session.execute(
        text(
            "INSERT INTO expense_adjustments (id, workspace_id, expense_id, from_revision_id,"
            " to_revision_id, kind, reason, created_by)"
            " VALUES (:id, :ws, :e, :f, :t, :kind, :reason, app.current_user_id())"
        ),
        {
            "id": adjustment_id,
            "ws": revision.workspace_id,
            "e": revision.expense_id,
            "f": current.revision_id,
            "t": revision.revision_id,
            "kind": revision.kind,
            "reason": revision.reason,
        },
    )
    return adjustment_id


async def supersede(
    session: AsyncSession,
    workspace_id: uuid.UUID,
    adjustment_id: uuid.UUID,
    debts: Sequence[LiveDebt],
) -> None:
    """Close each debt in full against the adjustment that replaced its revision."""
    if not debts:
        return
    await session.execute(
        text(
            "INSERT INTO debt_ledger_entries (workspace_id, debt_id, entry_type, amount,"
            " outstanding_after, expense_adjustment_id, actor_user_id)"
            " VALUES (:ws, :d, 'supersede', :a, 0, :adj, app.current_user_id())"
        ),
        [
            {
                "ws": workspace_id,
                "d": d.id,
                "a": -d.outstanding_amount,
                "adj": adjustment_id,
            }
            for d in debts
        ],
    )


async def advance_revision(session: AsyncSession, expense_id: uuid.UUID, expected: int) -> bool:
    """Make revision ``expected + 1`` current; False if the expense was not at ``expected``."""
    result = await session.execute(
        text(
            "UPDATE expenses SET current_revision_no = :next"
            " WHERE id = :e AND current_revision_no = :expected RETURNING id"
        ),
        {"e": expense_id, "expected": expected, "next": expected + 1},
    )
    return result.first() is not None


async def current_revision(session: AsyncSession, expense_id: uuid.UUID) -> CurrentRevision | None:
    result = await session.execute(
        text(
            "SELECT e.id, e.workspace_id, e.group_id, e.currency, e.status, r.id AS revision_id,"
            " r.revision_no, r.title, r.description, r.category_id, r.expense_date,"
            " r.split_method FROM expenses e JOIN expense_revisions r"
            " ON r.expense_id = e.id AND r.revision_no = e.current_revision_no"
            " WHERE e.id = :e"
        ),
        {"e": expense_id},
    )
    row = result.one_or_none()
    if row is None:
        return None
    return CurrentRevision(
        expense_id=row.id,
        workspace_id=row.workspace_id,
        group_id=row.group_id,
        currency=row.currency,
        status=row.status,
        revision_id=row.revision_id,
        revision_no=row.revision_no,
        title=row.title,
        description=row.description,
        category_id=row.category_id,
        expense_date=row.expense_date,
        split_method=row.split_method,
    )


async def live_debts(session: AsyncSession, expense_id: uuid.UUID) -> list[LiveDebt]:
    """Debts of the expense that are not superseded, in a stable order."""
    result = await session.execute(
        text(
            "SELECT id, outstanding_amount FROM debts"
            " WHERE expense_id = :e AND status <> 'superseded' ORDER BY id"
        ),
        {"e": expense_id},
    )
    return [LiveDebt(r.id, r.outstanding_amount) for r in result]


async def money_has_moved(session: AsyncSession, expense_id: uuid.UUID) -> bool:
    """True when any live debt of the expense was written off or has a completed
    or pending settlement (the same test the database makes before a new
    revision). Superseded debts never carry money (migration 0048)."""
    result = await session.execute(
        text(
            "SELECT EXISTS (SELECT 1 FROM debts d WHERE d.expense_id = :e"
            " AND d.status <> 'superseded'"
            " AND (d.status = 'written_off' OR EXISTS (SELECT 1 FROM settlements s"
            " WHERE s.debt_id = d.id AND s.status IN ('completed', 'pending'))))"
        ),
        {"e": expense_id},
    )
    return bool(result.scalar_one())


async def check_ledger_now(session: AsyncSession) -> None:
    """Run the deferred per-expense ledger check now instead of at commit, so a
    refusal surfaces here; later writes in the transaction are deferred again.

    ``SET CONSTRAINTS ... IMMEDIATE`` fires every check still pending in the
    transaction, so this also runs the checks queued by earlier writes of the
    same transaction (another expense, or a caller's own statements), and a
    refusal here may be about one of those."""
    await session.execute(text("SET CONSTRAINTS qrza.check_expense IMMEDIATE"))
    await session.execute(text("SET CONSTRAINTS qrza.check_expense DEFERRED"))
