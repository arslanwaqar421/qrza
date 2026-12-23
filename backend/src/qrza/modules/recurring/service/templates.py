"""Recurring expense templates for the API (API spec 11.4): list, read, create,
change, pause, resume, skip and end.

Reads follow group access. The template is checked as creating the expense
would check it (``validate_expense``): participants active in the group, the
workspace currency, a valid split and category, never a Viewer. Every occurrence
is posted in the creator's name, so only the creator changes the template and the
schedule; an Owner or an Admin who can write in the group may also pause, resume,
skip and end it.

A ``once`` schedule is a scheduled one-off expense: it posts on its start date
(today or later where the user is, so from yesterday in UTC as for recurring
ones; on create and on every change), then ends. It takes interval
1 and no end date, and has nothing to skip (end it instead); the creator may
move its date. Resuming one whose date passed while it was paused ends it, as
resuming never posts the paused days: move its date first to still post it.
These checks give clear answers early; row-level security and the guard
trigger check each row again and stay the last word. Dates are UTC days.
"""

import uuid
from collections.abc import Awaitable, Callable
from dataclasses import asdict, dataclass
from datetime import UTC, date, datetime, timedelta
from http import HTTPStatus

from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession

from qrza.core.db import db_constraint, db_message, sqlstate
from qrza.core.paging import cursor_page, read_cursor
from qrza.modules.expenses.public import ExpenseFields, expense_draft, validate_expense
from qrza.modules.groups.public import GroupsError, visible_group, writable_group
from qrza.modules.recurring.domain.errors import (
    CreatorLimitError,
    GroupArchivedError,
    InvalidScheduleError,
    InvalidSkipError,
    NotActiveError,
    NotCreatorError,
    NotPausedError,
    RecurringEndedError,
    RecurringError,
    RecurringForbiddenError,
    RecurringNotFoundError,
    TemplateLimitError,
    TooManySkipsError,
    VersionConflictError,
    WorkspaceCreatorLimitError,
    WorkspaceLimitError,
)
from qrza.modules.recurring.domain.model import RecurringExpense
from qrza.modules.recurring.domain.schedule import MAX_SKIPS, Rule, Schedule
from qrza.modules.recurring.repo import templates as repo
from qrza.modules.tenancy.public import WorkspaceScope

# Roles that may add or change templates (a Viewer only reads).
_WRITER_ROLES = ("owner", "admin", "member")
_EDITOR_ROLES = ("owner", "admin")
# A start date may be a day behind UTC (the furthest-behind time zone is UTC-12)
# and at most a year ahead; nothing ends after LATEST_DATE.
_FURTHEST_BEHIND = timedelta(hours=12)
START_AHEAD_DAYS = 366
LATEST_DATE = date(2100, 12, 31)

# Our own trigger messages (migration 0022), matched exactly.
_MESSAGES: dict[str, type[RecurringError]] = {
    "group not found": RecurringNotFoundError,
    "the start date is out of range": InvalidScheduleError,
    "too many recurring expenses in this workspace": WorkspaceLimitError,
    "too many recurring expenses of yours in this workspace": WorkspaceCreatorLimitError,
    "the group is archived": GroupArchivedError,
    "the recurring expense has ended": RecurringEndedError,
    "too many recurring expenses in this group": TemplateLimitError,
    "too many recurring expenses of yours in this group": CreatorLimitError,
}
# Check constraints (migration 0024), matched by name.
_CONSTRAINTS: dict[str, type[RecurringError]] = {
    "ck_recurring_expenses_once": InvalidScheduleError,
}


@dataclass(frozen=True, slots=True)
class Changes:
    """A PATCH: only what it names changes; ``sets_end_date`` with ``end_date``
    None clears the end."""

    template: ExpenseFields | None = None
    rule: Rule | None = None
    interval: int | None = None
    start_date: date | None = None
    end_date: date | None = None
    sets_end_date: bool = False


def today() -> date:
    return datetime.now(UTC).date()


def _view(row: repo.TemplateRow) -> RecurringExpense:
    return RecurringExpense(**asdict(row))


def _translate(error: DBAPIError) -> RecurringError | None:
    state = sqlstate(error)
    if state == "23514" and (constraint := _CONSTRAINTS.get(db_constraint(error) or "")):
        return constraint()
    if state in ("P0002", "23514"):
        found = _MESSAGES.get(db_message(error) or "")
        return found() if found is not None else None
    if state == "42501":
        return RecurringForbiddenError()
    return None


async def _write[T](session: AsyncSession, call: Callable[[AsyncSession], Awaitable[T]]) -> T:
    try:
        async with session.begin_nested():
            return await call(session)
    except DBAPIError as error:
        mapped = _translate(error)
        if mapped is not None:
            raise mapped from error
        raise


def _check_schedule(schedule: Schedule, *, new_start: bool) -> None:
    now = datetime.now(UTC)
    # A one-off's date is checked on every change, with the same slack for time
    # zones as a recurring start: "today" where the user is may be yesterday in UTC.
    if schedule.rule == "once" and schedule.start < (now - _FURTHEST_BEHIND).date():
        raise InvalidScheduleError("the start date cannot be in the past")
    if new_start and schedule.start < (now - _FURTHEST_BEHIND).date():
        raise InvalidScheduleError("the start date cannot be in the past")
    if schedule.start > now.date() + timedelta(days=START_AHEAD_DAYS):
        raise InvalidScheduleError("the start date can be at most a year ahead")
    if schedule.end is not None and not schedule.start <= schedule.end <= LATEST_DATE:
        raise InvalidScheduleError("the end date must be on or after the start date")
    if schedule.rule == "once" and (schedule.interval != 1 or schedule.end is not None):
        raise InvalidScheduleError("a one-off expense takes interval 1 and no end date")


async def _check_template(
    scope: WorkspaceScope, group_id: uuid.UUID, fields: ExpenseFields
) -> None:
    await validate_expense(scope, group_id, expense_draft(fields, today()))


async def _visible(scope: WorkspaceScope, recurring_id: uuid.UUID) -> repo.TemplateRow:
    """The template, if the caller can see its group; else 404."""
    row = await repo.one(scope.session, recurring_id)
    if row is None:
        raise RecurringNotFoundError
    try:
        await visible_group(scope, row.group_id)
    except GroupsError as error:
        if error.status == HTTPStatus.NOT_FOUND:
            raise RecurringNotFoundError from None
        raise
    return row


async def _editable(
    scope: WorkspaceScope, recurring_id: uuid.UUID, *, writable: bool = True
) -> repo.TemplateRow:
    """The template, locked, if the caller may change it: 404 when unseen, 403
    otherwise, 409 once ended; ``writable`` also needs the group writable."""
    row = await _visible(scope, recurring_id)
    if scope.role not in _WRITER_ROLES or (
        row.created_by != scope.user_id and scope.role not in _EDITOR_ROLES
    ):
        raise RecurringForbiddenError
    if row.status == "ended":
        raise RecurringEndedError
    if writable:
        await writable_group(scope, row.group_id)
    locked = await repo.one(scope.session, recurring_id, lock=True)
    if locked is None:  # the policy admits no change by this caller
        raise RecurringForbiddenError
    return locked


async def _changed(
    scope: WorkspaceScope, recurring_id: uuid.UUID, **values: object
) -> RecurringExpense:
    if not await _write(scope.session, lambda s: repo.update(s, recurring_id, **values)):
        raise RecurringForbiddenError
    row = await repo.one(scope.session, recurring_id)
    if row is None:
        raise RecurringNotFoundError
    return _view(row)


# ---------------------------------------------------------------- reads


async def list_templates(
    scope: WorkspaceScope, group_id: uuid.UUID, limit: int, cursor: str | None = None
) -> tuple[list[RecurringExpense], str | None]:
    """A page of the group's templates, oldest first, and the next page's cursor;
    404 for a group not seen, 400 for a cursor this list did not give out."""
    after = read_cursor(cursor, repo.LIST_KEY)
    await visible_group(scope, group_id)
    rows = await repo.list_for_group(scope.session, group_id, limit, after)
    page, following = cursor_page(rows, limit, repo.list_key)
    return [_view(r) for r in page], following


async def get_template(scope: WorkspaceScope, recurring_id: uuid.UUID) -> RecurringExpense:
    return _view(await _visible(scope, recurring_id))


# ---------------------------------------------------------------- writes


async def create_template(
    scope: WorkspaceScope, group_id: uuid.UUID, fields: ExpenseFields, schedule: Schedule
) -> RecurringExpense:
    _check_schedule(schedule, new_start=True)
    await _check_template(scope, group_id, fields)
    recurring_id = await _write(
        scope.session,
        lambda s: repo.insert(
            s,
            group_id,
            template=fields.model_dump(mode="json"),
            rule=schedule.rule,
            interval=schedule.interval,
            start_date=schedule.start,
            end_date=schedule.end,
        ),
    )
    return await get_template(scope, recurring_id)


async def edit_template(
    scope: WorkspaceScope, recurring_id: uuid.UUID, expected_version: int, changes: Changes
) -> RecurringExpense:
    """Change what future occurrences post and when; the next one is worked out
    again from today (one already posted today is not posted again)."""
    row = await _editable(scope, recurring_id)
    if row.created_by != scope.user_id:
        raise NotCreatorError
    if row.version != expected_version:
        raise VersionConflictError
    schedule = Schedule(
        changes.rule or row.rule,
        changes.interval or row.interval,
        changes.start_date or row.start_date,
        changes.end_date if changes.sets_end_date else row.end_date,
    )
    _check_schedule(schedule, new_start=schedule.start != row.start_date)
    values: dict[str, object] = {
        "rule": schedule.rule,
        "interval": schedule.interval,
        "start_date": schedule.start,
        "end_date": schedule.end,
    }
    if changes.template is not None:
        await _check_template(scope, row.group_id, changes.template)
        values["template"] = changes.template.model_dump(mode="json")
    first = max(schedule.start, today())
    skipped = (
        []
        if schedule.rule == "once"
        else [d for d in row.skipped_dates if d >= first and schedule.is_occurrence(d)]
    )
    following = schedule.next_unskipped(first, skipped)
    if not schedule.within_end(following):
        raise InvalidScheduleError("the schedule has no occurrence left")
    values |= {"next_occurrence": following, "skipped_dates": skipped}
    return await _changed(scope, recurring_id, **values)


async def pause_template(scope: WorkspaceScope, recurring_id: uuid.UUID) -> RecurringExpense:
    row = await _editable(scope, recurring_id, writable=False)
    if row.status != "active":
        raise NotActiveError
    return await _changed(scope, recurring_id, status="paused")


async def resume_template(scope: WorkspaceScope, recurring_id: uuid.UUID) -> RecurringExpense:
    """Active again from today: the occurrences of the paused days are not posted
    (so a one-off expense whose date passed ends)."""
    row = await _editable(scope, recurring_id)
    if row.status != "paused":
        raise NotPausedError
    schedule = _view(row).schedule
    following = schedule.next_unskipped(max(schedule.start, today()), row.skipped_dates)
    return await _changed(
        scope,
        recurring_id,
        status="active" if schedule.within_end(following) else "ended",
        next_occurrence=following,
        skipped_dates=[d for d in row.skipped_dates if d > following],
        failure_count=0,
        last_error_code=None,
    )


async def skip_occurrence(
    scope: WorkspaceScope, recurring_id: uuid.UUID, day: date
) -> RecurringExpense:
    """Leave out one coming occurrence (today's too, if not posted yet); a
    one-off expense has nothing to skip."""
    row = await _editable(scope, recurring_id)
    if row.rule == "once":
        raise InvalidSkipError("a one-off expense has nothing to skip; end it instead")
    schedule = _view(row).schedule
    if (
        day < max(today(), row.next_occurrence)
        or not schedule.is_occurrence(day)
        or not schedule.within_end(day)
        or day in row.skipped_dates
    ):
        raise InvalidSkipError
    if len(row.skipped_dates) >= MAX_SKIPS:
        raise TooManySkipsError
    skipped = sorted([*row.skipped_dates, day])
    values: dict[str, object] = {"skipped_dates": skipped}
    if day == row.next_occurrence:
        following = schedule.next_unskipped(day, skipped)
        values |= {
            "next_occurrence": following,
            "skipped_dates": [d for d in skipped if d > following],
        }
        if not schedule.within_end(following):
            values["status"] = "ended"
    return await _changed(scope, recurring_id, **values)


async def end_template(scope: WorkspaceScope, recurring_id: uuid.UUID) -> None:
    """End it for good; the expenses it posted stay. Ending twice is a no-op."""
    try:
        await _editable(scope, recurring_id, writable=False)
    except RecurringEndedError:
        return
    await _changed(scope, recurring_id, status="ended")
