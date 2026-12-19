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
participant left, the category was archived, ...) keeps the failing date due and
counts a failure; the third in a row pauses the template, and the database tells
the creator (``recurring_failed``). So does a refusal by the database itself that
neither module names (a data or integrity check, a privilege check or a raised
exception: ``database_refused``), and a task that gave up after its retries
(``record_gave_up``: ``retries_exhausted``), so no template fails forever. An
archived group or workspace pauses the template at once, with that reason and
no notice: retrying cannot help until it is unarchived. A creator who is no
longer an active member of the workspace, or whose account is no longer active, gets their template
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
WORKSPACE_ARCHIVED = "workspace_archived"
# Refusals that stay until someone acts: paused at once, not retried.
_PAUSE_AT_ONCE = frozenset({GROUP_ARCHIVED, WORKSPACE_ARCHIVED})
DATABASE_REFUSED = "database_refused"
RETRIES_EXHAUSTED = "retries_exhausted"
# SQLSTATEs (or their classes) of a database refusal that a rerun meets again:
# data exceptions, integrity violations, a raised exception, no data found and
# insufficient privilege. Connection, serialization and deadlock errors are not
# among them; they propagate for the task to retry.
_REFUSAL_CLASSES = ("22", "23")
_REFUSAL_STATES = frozenset({"P0001", "P0002", "42501"})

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


def _refused(error: DBAPIError) -> bool:
    """Whether the database refused the statement for good (see ``_REFUSAL_CLASSES``)."""
    state = sqlstate(error) or ""
    return state[:2] in _REFUSAL_CLASSES or state in _REFUSAL_STATES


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
    except DBAPIError as error:
        if not _refused(error):
            raise
        log.warning("recurring_database_refused", recurring_id=str(row.id), state=sqlstate(error))
        return DATABASE_REFUSED
    return None


async def _count_failure(
    session: AsyncSession, row: repo.TemplateRow, code: str, due_on: date
) -> None:
    """One more failure in a row, ``due_on`` kept due; the third pauses it, and the
    database then tells the creator."""
    failures = min(row.failure_count + 1, MAX_FAILURES)
    paused = {"status": "paused"} if failures >= MAX_FAILURES else {}
    await repo.update(
        session,
        row.id,
        next_occurrence=due_on,
        failure_count=failures,
        last_error_code=code,
        **paused,
    )
    log.info("recurring_failed", recurring_id=str(row.id), code=code, failures=failures)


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
            if code in _PAUSE_AT_ONCE:
                await _pause(session, row.id, code, next_occurrence=day)
            else:
                await _count_failure(session, row, code, day)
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


async def record_gave_up(sessions: Sessions, job: Job, *, on: date | None = None) -> None:
    """Count one failure for a template whose task gave up after its retries
    (database or connection errors every time), as its creator: the third in a
    row pauses it, as a refusal would. Nothing for a template that is no longer
    active and due, or not the job's creator's."""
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
        await _count_failure(session, row, RETRIES_EXHAUSTED, row.next_occurrence)


async def _pause(
    session: AsyncSession,
    recurring_id: uuid.UUID,
    reason: str,
    *,
    next_occurrence: date | None = None,
) -> None:
    """Pause without a notice (the guard lets a creator who lost access do this);
    ``next_occurrence``: the date that is still due, if it moved."""
    moved = {"next_occurrence": next_occurrence} if next_occurrence is not None else {}
    await repo.update(session, recurring_id, status="paused", last_error_code=reason, **moved)
    log.info("recurring_paused", recurring_id=str(recurring_id), reason=reason)
