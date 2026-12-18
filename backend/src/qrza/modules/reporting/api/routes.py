"""Reports (API spec section 11.3, P2).

Under /api/v1/workspaces/{workspace_id} (active workspace members only; anyone
else gets the same 404 as for a workspace that does not exist), each over expense
dates ``from`` to ``to`` (default: the last 366 days; at most 366 days):

- ``GET /reports/personal`` gives the caller's paid, share and net by month and
  category, the payments they completed in the period and what is open now.
- ``GET /reports/groups/{group_id}`` gives a group's totals by month and
  category and each person's paid, share and net; 404 unless the caller can
  open the group (``?oversight=true`` for Owners and Admins).
- ``GET /reports/workspace`` gives totals across the groups the caller can open
  and the open balances in them; Owners and Admins only, every group with
  ``?oversight=true``.

Reports read under the caller's row-level security like every other read.
They are heavy, so they share one per-user rate limit, are never cached, and
each statement has a time limit: one that runs out answers 503 ``report_timeout``.
The default ``to`` is today in Asia/Karachi (see ``domain.reports``).
"""

import uuid
from datetime import date
from decimal import Decimal
from typing import Annotated

from fastapi import APIRouter, Query, Request, Response
from redis.asyncio import Redis

from qrza.core.errors import ApiError
from qrza.core.money import currency_exponent
from qrza.core.rate_limit import RateRule, enforce
from qrza.modules.groups.public import GroupsError
from qrza.modules.reporting.api.schemas import (
    CategoryPaidShare,
    CategoryRef,
    CategorySpent,
    GroupReportResponse,
    MonthPaidShare,
    MonthSpent,
    OutstandingResponse,
    PaidShareResponse,
    PersonalReportResponse,
    PersonPaidShare,
    PersonRef,
    SettledResponse,
    SpentResponse,
    WorkspaceReportResponse,
)
from qrza.modules.reporting.domain.errors import ReportError
from qrza.modules.reporting.domain.reports import (
    Breakdown,
    Category,
    PaidShare,
    Period,
    Spent,
    report_period,
    today,
)
from qrza.modules.reporting.service import reports
from qrza.modules.tenancy.public import WorkspaceSession

router = APIRouter(prefix="/workspaces/{workspace_id}/reports", tags=["reports"])

REPORTS_PER_USER = 30  # per minute, all reports together
Oversight = Annotated[bool, Query(description="Owner/Admin read of groups they are not in")]
From = Annotated[date | None, Query(alias="from")]
To = Annotated[date | None, Query(alias="to")]
_NO_STORE = "private, no-store"


def _api_error(error: ReportError | GroupsError) -> ApiError:
    return ApiError(error.status, error.code, str(error) or error.message)


async def _start(
    request: Request, response: Response, user_id: uuid.UUID, dates: tuple[date | None, ...]
) -> Period:
    """Rate limit, no caching, and the period asked for."""
    redis: Redis = request.app.state.redis
    await enforce(redis, [RateRule("report:user", str(user_id), REPORTS_PER_USER)])
    response.headers["Cache-Control"] = _NO_STORE
    try:
        return report_period(dates[0], dates[1], today())
    except ReportError as error:
        raise _api_error(error) from None


def _text(units: int, currency: str) -> str:
    text = str(Decimal(abs(units)).scaleb(-currency_exponent(currency)))
    return f"-{text}" if units < 0 else text


def _category(category: Category) -> CategoryRef:
    return CategoryRef(id=category.id, name=category.name)


def _paid_share(value: PaidShare, currency: str) -> dict[str, str]:
    return {
        "paid": _text(value.paid, currency),
        "share": _text(value.share, currency),
        "net": _text(value.net, currency),
    }


def _spent(value: Spent, currency: str) -> dict[str, object]:
    return {"expense_count": value.expenses, "amount": _text(value.amount, currency)}


def _spending(spending: Breakdown[Spent], currency: str) -> dict[str, object]:
    return {
        "totals": SpentResponse.model_validate(_spent(spending.total, currency)),
        "by_month": [
            MonthSpent.model_validate({"month": m, **_spent(v, currency)})
            for m, v in spending.by_month
        ],
        "by_category": [
            CategorySpent.model_validate({"category": _category(c), **_spent(v, currency)})
            for c, v in spending.by_category
        ],
    }


def _period(period: Period, currency: str) -> dict[str, object]:
    return {"date_from": period.start, "date_to": period.end, "currency": currency}


@router.get("/personal", response_model=PersonalReportResponse)
async def personal_report(
    scope: WorkspaceSession,
    request: Request,
    response: Response,
    date_from: From = None,
    date_to: To = None,
) -> PersonalReportResponse:
    period = await _start(request, response, scope.user_id, (date_from, date_to))
    try:
        found = await reports.personal(scope, period)
    except ReportError as error:
        raise _api_error(error) from None
    currency = found.currency
    spending = found.spending
    return PersonalReportResponse.model_validate(
        {
            **_period(period, currency),
            "totals": PaidShareResponse.model_validate(_paid_share(spending.total, currency)),
            "by_month": [
                MonthPaidShare.model_validate({"month": m, **_paid_share(v, currency)})
                for m, v in spending.by_month
            ],
            "by_category": [
                CategoryPaidShare.model_validate(
                    {"category": _category(c), **_paid_share(v, currency)}
                )
                for c, v in spending.by_category
            ],
            "settled": SettledResponse(
                paid=_text(found.settled_paid, currency),
                received=_text(found.settled_received, currency),
            ),
            "outstanding": OutstandingResponse(
                owed_to_me=_text(found.owed_to_me, currency),
                i_owe=_text(found.i_owe, currency),
                net=_text(found.owed_to_me - found.i_owe, currency),
            ),
        }
    )


@router.get("/groups/{group_id}", response_model=GroupReportResponse)
async def group_report(
    *,
    group_id: uuid.UUID,
    scope: WorkspaceSession,
    request: Request,
    response: Response,
    date_from: From = None,
    date_to: To = None,
    oversight: Oversight = False,
) -> GroupReportResponse:
    period = await _start(request, response, scope.user_id, (date_from, date_to))
    try:
        found = await reports.group(scope, group_id, period, oversight=oversight)
    except (ReportError, GroupsError) as error:
        raise _api_error(error) from None
    currency = found.currency
    return GroupReportResponse.model_validate(
        {
            **_period(period, currency),
            "group_id": found.group_id,
            **_spending(found.spending, currency),
            "people": [
                PersonPaidShare.model_validate(
                    {
                        "person": PersonRef(id=p.id, display_name=p.display_name),
                        **_paid_share(v, currency),
                    }
                )
                for p, v in found.people
            ],
        }
    )


@router.get("/workspace", response_model=WorkspaceReportResponse)
async def workspace_report(
    *,
    scope: WorkspaceSession,
    request: Request,
    response: Response,
    date_from: From = None,
    date_to: To = None,
    oversight: Oversight = False,
) -> WorkspaceReportResponse:
    period = await _start(request, response, scope.user_id, (date_from, date_to))
    try:
        found = await reports.workspace(scope, period, oversight=oversight)
    except (ReportError, GroupsError) as error:
        raise _api_error(error) from None
    currency = found.currency
    return WorkspaceReportResponse.model_validate(
        {
            **_period(period, currency),
            **_spending(found.spending, currency),
            "open_balances": _text(found.open_balances, currency),
        }
    )
