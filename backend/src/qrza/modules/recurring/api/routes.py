"""Recurring expenses (API spec 11.4, P2), under /api/v1/workspaces/{workspace_id},
for active workspace members only (external participants get 404):

- ``GET /groups/{group_id}/recurring-expenses`` -> 200 page, oldest first, for
  whoever can see the group.
- ``POST /groups/{group_id}/recurring-expenses`` {template, rule, interval,
  start_date, end_date?} -> 201: a participant who is not a Viewer. The template
  is the create-expense body without its date, checked as creating the expense
  would check it; the start date is not in the past (a day of slack for time
  zones) and at most a year ahead; at most 50 templates per group (409
  ``recurring_limit``) and 10 per creator in a group (409
  ``recurring_creator_limit``), ended ones not counted. Rule ``once`` is a
  scheduled one-off expense: posted once on ``start_date``, then ended; it
  takes ``interval`` 1 and no ``end_date`` (422 ``invalid_schedule``), and
  counts toward the same limits. The list shows these with rule ``once``.
- ``GET /recurring-expenses/{id}``; ``PATCH /recurring-expenses/{id}`` (needs
  ``If-Match`` with the ETag, the template's version: 428 without, 412 when it
  moved on) changes future occurrences: the creator only (403 for others).
- ``POST /recurring-expenses/{id}/pause`` and ``/resume`` (from today: the
  paused days are not posted, so a one-off expense whose date passed ends),
  ``/skip`` {date} (a coming occurrence; 422 ``invalid_skip`` for a one-off
  expense: end it instead),
  ``DELETE /recurring-expenses/{id}`` -> 204 ends it; the expenses it posted
  stay.

Pause, resume, skip and end are for the creator, an Owner or an Admin in the
group: 404 when the group cannot be seen, 403 otherwise, 409 once ended.
Answers carry the ETag and are never cached; writes are rate limited per user.
Across its groups, a workspace holds at most 200 templates that have not ended
(409 ``recurring_workspace_limit``), and one creator at most 30 of them (409
``recurring_workspace_creator_limit``).
"""

import re
import uuid
from typing import Annotated

from fastapi import APIRouter, Header, Request, Response, status
from redis.asyncio import Redis

from qrza.core.errors import ApiError
from qrza.core.paging import CURSOR_PAGE_DEFAULT, PageCursor, PageLimit
from qrza.core.rate_limit import RateRule, enforce
from qrza.modules.expenses.public import ExpenseError, api_error
from qrza.modules.groups.public import GroupsError
from qrza.modules.recurring.api.schemas import (
    CreateRecurringRequest,
    EditRecurringRequest,
    RecurringExpenseResponse,
    RecurringListResponse,
    SkipRequest,
)
from qrza.modules.recurring.domain.errors import RecurringError
from qrza.modules.recurring.domain.model import RecurringExpense
from qrza.modules.recurring.domain.schedule import Schedule
from qrza.modules.recurring.service import templates
from qrza.modules.tenancy.public import WorkspaceSession

router = APIRouter(prefix="/workspaces/{workspace_id}", tags=["recurring expenses"])

# Per minute, per user.
CREATE_PER_USER = 20
CHANGE_PER_USER = 60

IfMatch = Annotated[str | None, Header(alias="If-Match")]
_ETAG = re.compile(r'^"([1-9][0-9]{0,8})"$')
_NO_STORE = "private, no-store"

Refusal = RecurringError | ExpenseError | GroupsError | ApiError


def _api_error(error: Refusal) -> ApiError:
    if isinstance(error, ApiError):
        return error
    if isinstance(error, RecurringError):
        return ApiError(error.status, error.code, str(error))
    return api_error(error)


async def _limit(request: Request, user_id: uuid.UUID, action: str, limit: int) -> None:
    redis: Redis = request.app.state.redis
    await enforce(redis, [RateRule(f"{action}:user", str(user_id), limit)])


def _expected_version(if_match: str | None) -> int:
    if if_match is None:
        raise ApiError(428, "precondition_required", "send If-Match with the template's ETag")
    match = _ETAG.fullmatch(if_match.strip())
    if match is None:
        raise ApiError(412, "version_conflict", "If-Match does not name a version of this")
    return int(match.group(1))


def _body(found: RecurringExpense) -> RecurringExpenseResponse:
    return RecurringExpenseResponse(
        id=found.id,
        group_id=found.group_id,
        created_by=found.created_by,
        template=found.template,
        rule=found.rule,
        interval=found.interval,
        start_date=found.start_date,
        end_date=found.end_date,
        next_occurrence=None if found.status == "ended" else found.next_occurrence,
        status=found.status,
        skipped_dates=found.skipped_dates,
        failure_count=found.failure_count,
        last_error_code=found.last_error_code,
        version=found.version,
        created_at=found.created_at,
        updated_at=found.updated_at,
    )


def _response(found: RecurringExpense, response: Response) -> RecurringExpenseResponse:
    response.headers["ETag"] = f'"{found.version}"'
    response.headers["Cache-Control"] = _NO_STORE
    return _body(found)


def _path(suffix: str = "") -> str:
    return "/recurring-expenses/{recurring_id}" + suffix


@router.get("/groups/{group_id}/recurring-expenses", response_model=RecurringListResponse)
async def list_recurring(
    group_id: uuid.UUID,
    scope: WorkspaceSession,
    response: Response,
    limit: PageLimit = CURSOR_PAGE_DEFAULT,
    cursor: PageCursor = None,
) -> RecurringListResponse:
    try:
        found, following = await templates.list_templates(scope, group_id, limit, cursor)
    except GroupsError as error:
        raise _api_error(error) from None
    response.headers["Cache-Control"] = _NO_STORE
    return RecurringListResponse(data=[_body(t) for t in found], next_cursor=following)


@router.post(
    "/groups/{group_id}/recurring-expenses",
    status_code=status.HTTP_201_CREATED,
    response_model=RecurringExpenseResponse,
)
async def create_recurring(
    group_id: uuid.UUID,
    body: CreateRecurringRequest,
    scope: WorkspaceSession,
    request: Request,
    response: Response,
) -> RecurringExpenseResponse:
    await _limit(request, scope.user_id, "recurring_create", CREATE_PER_USER)
    schedule = Schedule(body.rule, body.interval, body.start_date, body.end_date)
    try:
        found = await templates.create_template(scope, group_id, body.template, schedule)
    except (RecurringError, ExpenseError, GroupsError, ApiError) as error:
        raise _api_error(error) from None
    return _response(found, response)


@router.get(_path(), response_model=RecurringExpenseResponse)
async def get_recurring(
    recurring_id: uuid.UUID, scope: WorkspaceSession, response: Response
) -> RecurringExpenseResponse:
    try:
        found = await templates.get_template(scope, recurring_id)
    except (RecurringError, GroupsError) as error:
        raise _api_error(error) from None
    return _response(found, response)


@router.patch(_path(), response_model=RecurringExpenseResponse)
async def edit_recurring(
    *,
    recurring_id: uuid.UUID,
    body: EditRecurringRequest,
    scope: WorkspaceSession,
    request: Request,
    response: Response,
    if_match: IfMatch = None,
) -> RecurringExpenseResponse:
    await _limit(request, scope.user_id, "recurring_change", CHANGE_PER_USER)
    expected = _expected_version(if_match)
    changes = templates.Changes(
        template=body.template,
        rule=body.rule,
        interval=body.interval,
        start_date=body.start_date,
        end_date=body.end_date,
        sets_end_date="end_date" in body.model_fields_set,
    )
    try:
        found = await templates.edit_template(scope, recurring_id, expected, changes)
    except (RecurringError, ExpenseError, GroupsError, ApiError) as error:
        raise _api_error(error) from None
    return _response(found, response)


@router.post(_path("/pause"), response_model=RecurringExpenseResponse)
async def pause_recurring(
    recurring_id: uuid.UUID, scope: WorkspaceSession, request: Request, response: Response
) -> RecurringExpenseResponse:
    await _limit(request, scope.user_id, "recurring_change", CHANGE_PER_USER)
    try:
        found = await templates.pause_template(scope, recurring_id)
    except (RecurringError, GroupsError) as error:
        raise _api_error(error) from None
    return _response(found, response)


@router.post(_path("/resume"), response_model=RecurringExpenseResponse)
async def resume_recurring(
    recurring_id: uuid.UUID, scope: WorkspaceSession, request: Request, response: Response
) -> RecurringExpenseResponse:
    await _limit(request, scope.user_id, "recurring_change", CHANGE_PER_USER)
    try:
        found = await templates.resume_template(scope, recurring_id)
    except (RecurringError, GroupsError) as error:
        raise _api_error(error) from None
    return _response(found, response)


@router.post(_path("/skip"), response_model=RecurringExpenseResponse)
async def skip_recurring(
    recurring_id: uuid.UUID,
    body: SkipRequest,
    scope: WorkspaceSession,
    request: Request,
    response: Response,
) -> RecurringExpenseResponse:
    await _limit(request, scope.user_id, "recurring_change", CHANGE_PER_USER)
    try:
        found = await templates.skip_occurrence(scope, recurring_id, body.date)
    except (RecurringError, GroupsError) as error:
        raise _api_error(error) from None
    return _response(found, response)


@router.delete(_path(), status_code=status.HTTP_204_NO_CONTENT)
async def end_recurring(
    recurring_id: uuid.UUID, scope: WorkspaceSession, request: Request
) -> Response:
    await _limit(request, scope.user_id, "recurring_change", CHANGE_PER_USER)
    try:
        await templates.end_template(scope, recurring_id)
    except (RecurringError, GroupsError) as error:
        raise _api_error(error) from None
    return Response(status_code=status.HTTP_204_NO_CONTENT, headers={"Cache-Control": _NO_STORE})
