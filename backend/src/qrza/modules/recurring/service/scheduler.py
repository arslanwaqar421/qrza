"""Posting due occurrences of recurring expenses (open decision 10: catch up 30
days, 3 retries, then a recurring_failed notice).

Celery beat runs ``qrza.run_recurring`` every 15 minutes on the "scheduled"
queue. It asks ``app.due_recurring_expenses`` (read-only, SECURITY DEFINER) for
the ids, workspaces and creators of active templates due today or earlier, and
queues one ``qrza.create_recurring_occurrence`` per template with only those
ids. That task runs ``post_due`` as the creator, in the template's workspace:
the template is read again, and locked, under row-level security, and every
expense goes through the expenses module's own create path, so the database
admits it only as the creator, in that workspace, while they may still record
expenses in the group. Ids from the queue never widen what the creator could do
through the API.

For each due date from ``next_occurrence`` to today (none older than 30 days,
none skipped, none past the end), one expense, linked to its date; a date
already linked is not posted again, so a rerun posts nothing twice. Then
``next_occurrence`` moves past today, all in one transaction; a template past
its last occurrence (a ``once`` one-off expense once posted) ends. A refusal by the
expenses or groups module (the creator became a Viewer or left the group, a
participant left, the group was archived, ...) keeps the failing date due and
counts a failure; the third in a row pauses the template, and the database tells
the creator (``recurring_failed``). A creator who is no longer an active member
of the workspace, or whose account is no longer active, gets their template
paused without a notice: they can no longer open it. So does one whose template
has nothing to post but who may no longer write in the group (its skipped dates
could not be tidied, and the run would fail every time). Other database and
connection errors propagate, rolling everything back, for the task to retry.
"""

import uuid
from dataclasses import dataclass
from datetime import date, timedelta

from pydantic import ValidationError
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from qrza.core.db import TenantContext, db_message, sqlstate, tenant_session
from qrza.core.errors import ApiError
from qrza.core.logging import get_logger
from qrza.modules.expenses.public import ExpenseError, ExpenseFields, create_expense, expense_draft
from qrza.modules.groups.public import GroupsError
from qrza.modules.recurring.domain.schedule import Schedule
from qrza.modules.recurring.repo import templates as repo
from qrza.modules.recurring.service.templates import today
from qrza.modules.tenancy.public import WorkspaceScope

RUN_TASK = "qrza.run_recurring"
OCCURRENCE_TASK = "qrza.create_recurring_occurrence"
QUEUE = "scheduled"
RUN_EVERY_SECONDS = 900
# Templates queued per run, at most; the rest wait for the next run.
DUE_BATCH = 500
# Refusals in a row before a template is paused.
MAX_FAILURES = 3
CREATOR_LEFT = "creator_left"
CREATOR_INACTIVE = "creator_inactive"
CREATOR_NO_ACCESS = "creator_no_access"
GROUP_ARCHIVED = "group_archived"

Sessions = async_sessionmaker[AsyncSession]

log = get_logger(__name__)


@dataclass(frozen=True, slots=True)
class Job:
    recurring_id: uuid.UUID
    workspace_id: uuid.UUID
    user_id: uuid.UUID


async def due_jobs(sessions: Sessions, limit: int = DUE_BATCH) -> list[Job]:
    """Active templates due today or earlier, oldest due first (no identity needed)."""
    async with tenant_session(sessions, TenantContext()) as session:
        rows = await repo.due(session, limit)
    return [Job(r.id, r.workspace_id, r.created_by) for r in rows]


async def _post_one(scope: WorkspaceScope, row: repo.TemplateRow, day: date) -> str | None:
    """Post the occurrence of ``day``; the refusal's code, or None once posted."""
    try:
        async with scope.session.begin_nested():
            fields = ExpenseFields.model_validate(row.template)
            created = await create_expense(scope, row.group_id, expense_draft(fields, day))
            await repo.link(scope.session, row.id, day, created.detail.summary.id)
    except (ExpenseError, GroupsError, ApiError) as error:
        return error.code
    except ValidationError:
        return "invalid_template"
    return None


async def post_due(sessions: Sessions, job: Job, *, on: date | None = None) -> None:
    """Post the template's due occurrences as its creator (``on``: today, UTC)."""
    day_now = on or today()
    context = TenantContext(user_id=job.user_id, workspace_id=job.workspace_id)
    async with tenant_session(sessions, context) as session:
        row = await repo.one(session, job.recurring_id, lock=True)
        if (
            row is None
            or row.status != "active"
            or row.created_by != job.user_id
            or row.next_occurrence > day_now
        ):
            return
        role = await repo.my_role(session)
        if role is None or await repo.my_status(session) != "active":
            await _pause(session, row.id, CREATOR_LEFT if role is None else CREATOR_INACTIVE)
            return
        scope = WorkspaceScope(session, job.user_id, job.workspace_id, role)
        schedule = Schedule(row.rule, row.interval, row.start_date, row.end_date)
        skipped = set(row.skipped_dates)
        days = schedule.due(row.next_occurrence, day_now, skipped)
        posted = await repo.linked_dates(session, row.id, days)
        for day in days:
            if day in posted:
                continue
            code = await _post_one(scope, row, day)
            if code is None:
                continue
            failures = min(row.failure_count + 1, MAX_FAILURES)
            paused = {"status": "paused"} if failures >= MAX_FAILURES else {}
            await repo.update(
                session,
                row.id,
                next_occurrence=day,
                failure_count=failures,
                last_error_code=code,
                **paused,
            )
            log.info("recurring_failed", recurring_id=str(row.id), code=code, failures=failures)
            return
        following = schedule.next_unskipped(day_now + timedelta(days=1), skipped)
        kept = sorted(d for d in skipped if d > following)
        # Unchanged columns stay out: a creator who may no longer write in the
        # group can still move the date on (the guard allows only that).
        pruned = {"skipped_dates": kept} if kept != row.skipped_dates else {}
        try:
            async with session.begin_nested():
                await repo.update(
                    session,
                    row.id,
                    next_occurrence=following,
                    status="active" if schedule.within_end(following) else "ended",
                    failure_count=0,
                    last_error_code=None,
                    **pruned,
                )
        except DBAPIError as error:
            # Only tidying the skipped dates is refused, and only when the
            # creator may no longer write in the group (or it was archived).
            if sqlstate(error) == "42501":
                await _pause(session, row.id, CREATOR_NO_ACCESS)
            elif db_message(error) == "the group is archived":
                await _pause(session, row.id, GROUP_ARCHIVED)
            else:
                raise


async def _pause(session: AsyncSession, recurring_id: uuid.UUID, reason: str) -> None:
    """Pause without a notice (the guard lets a creator who lost access do this)."""
    await repo.update(session, recurring_id, status="paused", last_error_code=reason)
    log.info("recurring_paused", recurring_id=str(recurring_id), reason=reason)
