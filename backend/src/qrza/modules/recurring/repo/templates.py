"""The ``recurring_expenses`` and ``recurring_occurrences`` tables (migration 0022).

Row-level security shows a template to whoever can see its group (and to its
creator) and lets its creator, an Owner or an Admin change it; the guard sets
the author, the times and the version. All values are bound parameters.
"""

import json
import uuid
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from qrza.core.paging import KeyShape, KeyValue, after_key, after_params


@dataclass(frozen=True, slots=True)
class TemplateRow:
    id: uuid.UUID
    workspace_id: uuid.UUID
    group_id: uuid.UUID
    created_by: uuid.UUID
    template: dict[str, Any]
    rule: Any
    interval: int
    start_date: date
    end_date: date | None
    next_occurrence: date
    status: Any
    skipped_dates: list[date]
    failure_count: int
    last_error_code: str | None
    version: int
    created_at: datetime
    updated_at: datetime


@dataclass(frozen=True, slots=True)
class DueRow:
    id: uuid.UUID
    workspace_id: uuid.UUID
    created_by: uuid.UUID


# What a client or the worker may set; the guard owns the rest.
_COLUMNS = {
    "template": "template = CAST(CAST(:template AS text) AS jsonb)",
    "rule": "rule = :rule",
    "interval": "interval_count = :interval",
    "start_date": "start_date = :start_date",
    "end_date": "end_date = :end_date",
    "next_occurrence": "next_occurrence = :next_occurrence",
    "status": "status = :status",
    "skipped_dates": "skipped_dates = CAST(:skipped_dates AS date[])",
    "failure_count": "failure_count = :failure_count",
    "last_error_code": "last_error_code = :last_error_code",
}

_SELECT = (
    "SELECT id, workspace_id, group_id, created_by, template, rule,"
    " interval_count AS interval, start_date, end_date, next_occurrence, status,"
    " skipped_dates, failure_count, last_error_code, version, created_at, updated_at"
    " FROM recurring_expenses"
)


def _row(r: Any) -> TemplateRow:
    template = json.loads(r.template) if isinstance(r.template, str) else dict(r.template)
    return TemplateRow(
        id=r.id,
        workspace_id=r.workspace_id,
        group_id=r.group_id,
        created_by=r.created_by,
        template=template,
        rule=r.rule,
        interval=r.interval,
        start_date=r.start_date,
        end_date=r.end_date,
        next_occurrence=r.next_occurrence,
        status=r.status,
        skipped_dates=sorted(r.skipped_dates),
        failure_count=r.failure_count,
        last_error_code=r.last_error_code,
        version=r.version,
        created_at=r.created_at,
        updated_at=r.updated_at,
    )


def _value(name: str, value: object) -> object:
    return json.dumps(value) if name == "template" else value


async def insert(
    session: AsyncSession,
    group_id: uuid.UUID,
    *,
    template: dict[str, Any],
    rule: str,
    interval: int,
    start_date: date,
    end_date: date | None,
) -> uuid.UUID:
    """A new template in the current workspace, first due on ``start_date``."""
    result = await session.execute(
        text(
            "INSERT INTO recurring_expenses (workspace_id, group_id, created_by, template, rule,"
            " interval_count, start_date, end_date, next_occurrence)"
            " VALUES (app.current_workspace(), :g, app.current_user_id(),"
            " CAST(CAST(:template AS text) AS jsonb), :rule, :interval, :start, :end, :start)"
            " RETURNING id"
        ),
        {
            "g": group_id,
            "template": json.dumps(template),
            "rule": rule,
            "interval": interval,
            "start": start_date,
            "end": end_date,
        },
    )
    return uuid.UUID(str(result.scalar_one()))


async def one(
    session: AsyncSession, recurring_id: uuid.UUID, *, lock: bool = False
) -> TemplateRow | None:
    """The template in the current workspace, if the caller can see it; ``lock``
    takes its row lock (the caller must be able to change it)."""
    sql = _SELECT + " WHERE id = :id AND workspace_id = app.current_workspace()"
    found = (
        await session.execute(text(sql + (" FOR UPDATE" if lock else "")), {"id": recurring_id})
    ).first()
    return _row(found) if found is not None else None


_SORT = ("created_at", "id")
#: The cursor key of ``list_for_group``, in ``_SORT`` order.
LIST_KEY: KeyShape = (datetime, uuid.UUID)


def list_key(row: TemplateRow) -> tuple[datetime, uuid.UUID]:
    return (row.created_at, row.id)


async def list_for_group(
    session: AsyncSession,
    group_id: uuid.UUID,
    limit: int,
    after: tuple[KeyValue, ...] | None = None,
) -> list[TemplateRow]:
    """Up to ``limit + 1`` templates of the group, oldest first, after the
    ``LIST_KEY`` key ``after`` when given."""
    sql = _SELECT + " WHERE group_id = :g AND workspace_id = app.current_workspace()"
    params: dict[str, Any] = {"g": group_id, "limit": limit + 1}
    if after is not None:
        sql += " AND " + after_key(_SORT, descending=False)
        params.update(after_params(after))
    rows = await session.execute(text(sql + " ORDER BY created_at, id LIMIT :limit"), params)
    return [_row(r) for r in rows]


async def update(session: AsyncSession, recurring_id: uuid.UUID, **values: object) -> bool:
    """Set the given columns (names from ``_COLUMNS`` only); False when the policy
    admits no row."""
    sets = ", ".join(_COLUMNS[name] for name in values)
    result = await session.execute(
        text(f"UPDATE recurring_expenses SET {sets} WHERE id = :id RETURNING id"),  # noqa: S608
        {"id": recurring_id, **{name: _value(name, v) for name, v in values.items()}},
    )
    return result.first() is not None


async def link(
    session: AsyncSession, recurring_id: uuid.UUID, day: date, expense_id: uuid.UUID
) -> None:
    await session.execute(
        text(
            "INSERT INTO recurring_occurrences (workspace_id, recurring_expense_id,"
            " occurrence_date, expense_id) VALUES (app.current_workspace(), :r, :d, :e)"
        ),
        {"r": recurring_id, "d": day, "e": expense_id},
    )


async def linked_dates(
    session: AsyncSession, recurring_id: uuid.UUID, days: list[date]
) -> set[date]:
    """Which of ``days`` already have an expense posted by the template."""
    if not days:
        return set()
    rows = await session.execute(
        text(
            "SELECT occurrence_date FROM recurring_occurrences"
            " WHERE recurring_expense_id = :r AND occurrence_date = ANY(:days)"
        ),
        {"r": recurring_id, "days": days},
    )
    return {r.occurrence_date for r in rows}


async def my_role(session: AsyncSession) -> str | None:
    """The caller's role in the current workspace, None unless an active member."""
    result = await session.execute(text("SELECT app.member_role(app.current_workspace())"))
    role = result.scalar_one()
    return str(role) if role is not None else None


async def my_status(session: AsyncSession) -> str | None:
    """The caller's own account status (as auth reads it), None for no such user."""
    result = await session.execute(text("SELECT status FROM app.current_user_profile()"))
    status = result.scalar_one_or_none()
    return str(status) if status is not None else None


async def due(session: AsyncSession, limit: int) -> list[DueRow]:
    rows = await session.execute(
        text("SELECT id, workspace_id, created_by FROM app.due_recurring_expenses(:n)"),
        {"n": limit},
    )
    return [DueRow(r.id, r.workspace_id, r.created_by) for r in rows]
