"""Personal, group and workspace reports (API spec 11.3).

Every report reads on the caller's own session, so row-level security decides
which groups count, exactly as for any other read: a report never includes a
group the caller cannot open. Owners and Admins reach groups they are not in
only through oversight, which they ask for and ``oversight_reading`` honours
for them alone. The personal report never uses oversight.

In the personal report, ``outstanding`` matches /balances/me: it includes
debts in groups the caller can no longer open (say, after leaving with an open
balance), while ``paid`` and ``share`` cover only groups they can open.

Each report caps how long its statements may run (``repo.STATEMENT_TIMEOUT_MS``,
for the rest of the transaction); one that runs out ends with
``ReportTimeoutError`` rather than holding a database connection.
"""

import uuid
from collections.abc import AsyncIterator, Callable, Sequence
from contextlib import asynccontextmanager
from typing import Protocol

from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession

from qrza.core.db import sqlstate
from qrza.modules.audit.public import recent_group_activity
from qrza.modules.groups.public import oversight_reading, visible_group
from qrza.modules.reporting.domain.errors import ReportForbiddenError, ReportTimeoutError
from qrza.modules.reporting.domain.reports import (
    Breakdown,
    Category,
    Dashboard,
    GroupReport,
    PaidShare,
    Period,
    Person,
    PersonalReport,
    Spent,
    WorkspaceReport,
    day_bounds,
    to_units,
)
from qrza.modules.reporting.repo import reports as repo
from qrza.modules.tenancy.public import WorkspaceScope, get_workspace


class _Grouped(Protocol):
    @property
    def level(self) -> int: ...
    @property
    def month(self) -> str | None: ...
    @property
    def category_id(self) -> uuid.UUID | None: ...
    @property
    def category_name(self) -> str | None: ...


def _breakdown[R: _Grouped, T](
    rows: Sequence[R], value: Callable[[R], T], empty: T
) -> Breakdown[T]:
    total = empty
    by_month: list[tuple[str, T]] = []
    by_category: list[tuple[Category, T]] = []
    for row in rows:
        if row.level == repo.BY_MONTH and row.month is not None:
            by_month.append((row.month, value(row)))
        elif row.level == repo.BY_CATEGORY and row.category_id is not None:
            by_category.append((Category(row.category_id, row.category_name), value(row)))
        elif row.level == repo.TOTAL:
            total = value(row)
    return Breakdown(total, by_month, by_category)


_QUERY_CANCELED = "57014"


@asynccontextmanager
async def _bounded(session: AsyncSession) -> AsyncIterator[None]:
    """Run the block's queries under the report statement timeout."""
    await repo.limit_statement_time(session)
    try:
        yield
    except DBAPIError as error:
        if sqlstate(error) == _QUERY_CANCELED:
            raise ReportTimeoutError from None
        raise


def _spent(rows: Sequence[repo.SpentRow], currency: str) -> Breakdown[Spent]:
    return _breakdown(rows, lambda r: Spent(r.expenses, to_units(r.amount, currency)), Spent(0, 0))


async def personal(scope: WorkspaceScope, period: Period) -> PersonalReport:
    """The caller's paid, share and net by month and category, the payments they
    completed in the period, and what is open between them and others now."""
    currency = (await get_workspace(scope)).base_currency
    session = scope.session
    since, until = day_bounds(period)
    async with _bounded(session):
        rows = await repo.my_paid_share(session, period.start, period.end)
        paid, received = await repo.my_settled(session, since, until)
        owed_to_me, i_owe = await repo.my_outstanding(session)
    return PersonalReport(
        period=period,
        currency=currency,
        spending=_breakdown(
            rows,
            lambda r: PaidShare(to_units(r.paid, currency), to_units(r.share, currency)),
            PaidShare(0, 0),
        ),
        settled_paid=to_units(paid, currency),
        settled_received=to_units(received, currency),
        owed_to_me=to_units(owed_to_me, currency),
        i_owe=to_units(i_owe, currency),
    )


async def group(
    scope: WorkspaceScope, group_id: uuid.UUID, period: Period, *, oversight: bool = False
) -> GroupReport:
    """One group's totals and each person's paid, share and net; 404 unless the
    caller can open the group."""
    currency = (await get_workspace(scope)).base_currency
    async with _bounded(scope.session), oversight_reading(scope, oversight, group_id=group_id):
        await visible_group(scope, group_id)
        rows = await repo.spent(scope.session, period.start, period.end, group_id)
        found = await repo.people(scope.session, period.start, period.end, group_id)
    return GroupReport(
        period=period,
        currency=currency,
        group_id=group_id,
        spending=_spent(rows, currency),
        people=[
            (
                Person(p.user_id, p.display_name),
                PaidShare(to_units(p.paid, currency), to_units(p.share, currency)),
            )
            for p in found
        ],
    )


DASHBOARD_ACTIVITY = 10  # newest events on the home screen


async def dashboard(scope: WorkspaceScope) -> Dashboard:
    """What the caller owes and is owed now (as /balances/me nets it), their
    pending payments either way, and the newest activity in their groups. Never
    through oversight."""
    currency = (await get_workspace(scope)).base_currency
    session = scope.session
    async with _bounded(session):
        owed_to_me, i_owe = await repo.my_outstanding(session)
        to_confirm, awaiting = await repo.my_pending(session)
        activity = await recent_group_activity(scope, DASHBOARD_ACTIVITY)
    return Dashboard(
        currency=currency,
        owed_to_me=to_units(owed_to_me, currency),
        i_owe=to_units(i_owe, currency),
        to_confirm=to_confirm,
        awaiting_confirmation=awaiting,
        activity=activity,
    )


async def workspace(
    scope: WorkspaceScope, period: Period, *, oversight: bool = False
) -> WorkspaceReport:
    """Totals across the groups the caller can open (every group with oversight),
    and what is still owed in them. Owners and Admins only."""
    if not scope.is_manager:
        raise ReportForbiddenError
    currency = (await get_workspace(scope)).base_currency
    async with _bounded(scope.session), oversight_reading(scope, oversight):
        rows = await repo.spent(scope.session, period.start, period.end)
        open_balances = await repo.open_balances(scope.session)
    return WorkspaceReport(
        period=period,
        currency=currency,
        spending=_spent(rows, currency),
        open_balances=to_units(open_balances, currency),
    )
