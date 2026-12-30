"""Expenses (API spec section 8.1, P1).

Under /api/v1/workspaces/{workspace_id} (active workspace members only; anyone
else gets the same 404 as for a workspace that does not exist):

- ``POST /groups/{group_id}/expenses`` creates an expense in a group the caller
  takes part in; Viewers cannot. The expense must be in the workspace currency.
  An optional ``Idempotency-Key`` (per user and workspace) makes retries safe:
  the same key, group and body replays with ``Idempotent-Replayed: true``,
  returning the expense as it stands now; the same key with another group or
  body is 409 idempotency_key_reused.
- ``GET /expenses`` and ``GET /groups/{group_id}/expenses`` list what the caller
  can see, newest expense date first. Both filter by ``category_id``,
  ``paid_by``, ``involving_me``, ``from`` and ``to`` (expense dates, inclusive)
  and ``status``, and search with ``q``: any part of the title or description,
  in any case, with ``%`` and ``_`` taken literally (1 to 120 characters,
  cleaned of control characters; a reversed expense is found by what it was).
  Filters combine with AND; ``GET /expenses`` also filters by ``group_id``.
  ``GET /expenses/{id}`` gives the current
  revision with payers, splits, live debts, the caller's share and net.
  ``GET /expenses/{id}/history`` gives every revision. The detail lists the
  files attached to it (attached and detached through the attachments module).
- ``PUT /expenses/{id}`` replaces the expense with a new revision and
  ``POST /expenses/{id}/reverse`` reverses it. Both need ``If-Match`` with the
  ETag (the revision number) last read: 428 without it, 412 when the expense
  has moved on. Only the creator, an Owner or an Admin, and never once money has
  moved against the expense (409 settlements_exist).
- ``POST /expenses/preview-split`` computes shares and debts without saving.
- Reads take ``?oversight=true`` for Owners and Admins reading groups they are
  not in; it is never honoured on a write. Writes are rate limited per user.

External participants (in one group by invitation, no members of the workspace)
reach only ``POST`` and ``GET /groups/{group_id}/expenses`` of their group,
``POST /expenses/preview-split``, ``GET /expenses/{id}`` and its history, for
groups they take part in; every other route here answers them 404.
"""

import hashlib
import json
import re
import uuid
from datetime import date
from decimal import Decimal
from typing import Annotated, Literal

from fastapi import APIRouter, Header, Query, Request, Response, status
from pydantic import AfterValidator
from redis.asyncio import Redis

from qrza.core.errors import ApiError
from qrza.core.money import Money, MoneyError
from qrza.core.paging import CURSOR_PAGE_DEFAULT, PageCursor, PageLimit
from qrza.core.rate_limit import RateRule, enforce
from qrza.core.text import clean_text
from qrza.modules.attachments.public import attachment_response
from qrza.modules.expenses.api.schemas import (
    CategoryRef,
    CreateExpenseRequest,
    DebtResponse,
    EditExpenseRequest,
    ExpenseBody,
    ExpenseFields,
    ExpenseListResponse,
    ExpenseResponse,
    ExpenseSummaryResponse,
    HistoryResponse,
    LedgerBody,
    MoneyResponse,
    PayerResponse,
    PersonResponse,
    PreviewDebt,
    PreviewShare,
    PreviewSplitRequest,
    ReverseExpenseRequest,
    RevisionResponse,
    SplitPreviewResponse,
    SplitResponse,
)
from qrza.modules.expenses.domain.drafts import ExpenseDraft
from qrza.modules.expenses.domain.errors import (
    ExpenseError,
    ExpenseNotFoundError,
    ExpensePermissionError,
    ExpenseReversedError,
    GroupArchivedError,
    IdempotencyKeyReusedError,
    InvalidExpenseError,
    RevisionConflictError,
    SettlementsExistError,
    UserDeactivatedError,
)
from qrza.modules.expenses.domain.splits import Participant, SplitMethod
from qrza.modules.expenses.domain.views import (
    ExpenseDetail,
    ExpenseFilter,
    ExpenseSummary,
    Payer,
    Person,
    RevisionView,
    SplitLine,
)
from qrza.modules.expenses.repo.ledger import Idempotency
from qrza.modules.expenses.service import expenses
from qrza.modules.groups.public import GroupsError, GroupSession, ParticipantSession
from qrza.modules.tenancy.public import WorkspaceSession

router = APIRouter(prefix="/workspaces/{workspace_id}", tags=["expenses"])

# Per minute, per user.
EXPENSE_CREATE_PER_USER = 60
EXPENSE_CHANGE_PER_USER = 60
SPLIT_PREVIEW_PER_USER = 120

Oversight = Annotated[bool, Query(description="Owner/Admin read of groups they are not in")]
IfMatch = Annotated[str | None, Header(alias="If-Match")]
IdempotencyKey = Annotated[str | None, Header(alias="Idempotency-Key")]
# API spec 1.4: a UUID or 16 to 128 safe characters (as for settlements).
_KEY = re.compile(r"^[A-Za-z0-9_-]{16,128}$")
_KEY_RULE = "Idempotency-Key must be 16 to 128 letters, digits, - or _"
# If-Match compares strongly: a weak tag (W/"1") never matches.
_ETAG = re.compile(r'^"([1-9][0-9]{0,8})"$')
# Expense reads are personal (my_share, my_net) and private to the group.
_NO_STORE = "private, no-store"

SEARCH_MAX = 120


def _search_text(value: str | None) -> str | None:
    """Stripped, with no control characters (which Postgres would refuse), not blank."""
    cleaned = clean_text(value)
    if cleaned == "":
        raise ValueError("must not be blank")
    return cleaned if isinstance(cleaned, str) else None


# The filters both expense lists take.
Search = Annotated[
    str | None,
    Query(
        alias="q",
        min_length=1,
        max_length=SEARCH_MAX,
        description="Part of a title or description",
    ),
    AfterValidator(_search_text),
]
DateFrom = Annotated[date | None, Query(alias="from")]
DateTo = Annotated[date | None, Query(alias="to")]
StatusFilter = Annotated[Literal["active", "reversed"] | None, Query(alias="status")]

# HTTP status and stable code for each expense refusal.
_STATUS: dict[type[ExpenseError], tuple[int, str]] = {
    InvalidExpenseError: (422, "invalid_expense"),
    ExpenseNotFoundError: (404, "expense_not_found"),
    ExpensePermissionError: (403, "forbidden"),
    RevisionConflictError: (412, "version_conflict"),
    SettlementsExistError: (409, "settlements_exist"),
    GroupArchivedError: (409, "group_archived"),
    UserDeactivatedError: (409, "user_deactivated"),
    ExpenseReversedError: (409, "expense_reversed"),
    IdempotencyKeyReusedError: (409, "idempotency_key_reused"),
}


def api_error(error: ExpenseError | GroupsError) -> ApiError:
    if isinstance(error, GroupsError):
        return ApiError(error.status, error.code, error.message)
    found = (500, "expense_error")
    for kind in type(error).__mro__:
        if kind in _STATUS:
            found = _STATUS[kind]
            break
    return ApiError(found[0], found[1], str(error))


async def _limit(request: Request, user_id: uuid.UUID, action: str, limit: int) -> None:
    redis: Redis = request.app.state.redis
    await enforce(redis, [RateRule(f"{action}:user", str(user_id), limit)])


def _idempotency_key(value: str | None) -> str | None:
    if value is None:
        return None
    value = value.strip()
    if not _KEY.fullmatch(value):
        raise ApiError(422, "invalid_idempotency_key", _KEY_RULE)
    return value


def _request_hash(group_id: uuid.UUID, body: CreateExpenseRequest) -> bytes:
    """SHA-256 of the validated body and the group, as canonical JSON."""
    canonical = json.dumps(
        {"group_id": str(group_id), "body": body.model_dump(mode="json")},
        sort_keys=True,
        separators=(",", ":"),
    )
    return hashlib.sha256(canonical.encode()).digest()


def _expected_revision(if_match: str | None) -> int:
    if if_match is None:
        raise ApiError(428, "precondition_required", "send If-Match with the expense's ETag")
    match = _ETAG.fullmatch(if_match.strip())
    if match is None:
        raise ApiError(412, "version_conflict", "If-Match does not name a version of this expense")
    return int(match.group(1))


def _etag(response: Response, detail: ExpenseDetail) -> None:
    response.headers["ETag"] = f'"{detail.summary.revision_no}"'


# ---------------------------------------------------------------- request -> draft


def _amount(text: str, currency: str) -> Money:
    try:
        return Money.from_decimal(text, currency)
    except MoneyError as error:
        raise ApiError(422, "invalid_money", str(error)) from None


def _ledger(body: LedgerBody) -> tuple[Money, dict[uuid.UUID, Money], list[Participant]]:
    currency = body.amount.currency
    total = _amount(body.amount.amount, currency)
    payers = {p.user_id: _amount(p.amount, currency) for p in body.payers}
    participants = [
        Participant(
            user_id=p.user_id,
            exact=_amount(p.amount, currency) if p.amount is not None else None,
            percent=Decimal(p.percent) if p.percent is not None else None,
            shares=Decimal(p.shares) if p.shares is not None else None,
        )
        for p in body.split.participants
    ]
    return total, payers, participants


def expense_draft(body: ExpenseFields, expense_date: date) -> ExpenseDraft:
    """The draft ``body`` describes, dated ``expense_date``; ApiError 422 for bad money."""
    total, payers, participants = _ledger(body)
    return ExpenseDraft(
        title=body.title,
        description=body.description or None,
        amount=total,
        category_id=body.category_id,
        expense_date=expense_date,
        split_method=SplitMethod(body.split.method),
        payers=payers,
        participants=participants,
    )


def _draft(body: ExpenseBody) -> ExpenseDraft:
    return expense_draft(body, body.expense_date)


# ---------------------------------------------------------------- domain -> response


def _text(money: Money) -> str:
    """Digits only, with the currency's decimals: ``"6000.00"``."""
    return str(money.to_decimal())


def _signed(units: int, currency: str) -> str:
    text = _text(Money(abs(units), currency))
    return f"-{text}" if units < 0 else text


def _person(person: Person) -> PersonResponse:
    return PersonResponse(id=person.id, display_name=person.display_name)


def _payers(payers: list[Payer]) -> list[PayerResponse]:
    return [PayerResponse(user_id=p.user_id, amount=_text(p.amount)) for p in payers]


def _splits(splits: list[SplitLine]) -> list[SplitResponse]:
    return [
        SplitResponse(
            user_id=s.user_id,
            share=_text(s.share),
            amount=_text(s.exact) if s.exact is not None else None,
            percent=str(s.percent) if s.percent is not None else None,
            shares=str(s.shares) if s.shares is not None else None,
        )
        for s in splits
    ]


def _summary_fields(e: ExpenseSummary) -> dict[str, object]:
    return {
        "id": e.id,
        "group_id": e.group_id,
        "status": e.status,
        "title": e.title,
        "amount": MoneyResponse(amount=_text(e.amount), currency=e.amount.currency),
        "category": CategoryRef(id=e.category_id, name=e.category_name),
        "expense_date": e.expense_date,
        "split_method": e.split_method,
        "revision_no": e.revision_no,
        "version": e.version,
        "created_by": _person(e.created_by),
        "paid_by": _person(e.paid_by) if e.paid_by is not None else None,
        "payer_count": e.payer_count,
        "my_share": _text(e.my_share),
        "my_net": _signed(e.my_net, e.amount.currency),
        "created_at": e.created_at,
        "updated_at": e.updated_at,
    }


def _summary(e: ExpenseSummary) -> ExpenseSummaryResponse:
    return ExpenseSummaryResponse.model_validate(_summary_fields(e))


def _detail(d: ExpenseDetail) -> ExpenseResponse:
    return ExpenseResponse.model_validate(
        {
            **_summary_fields(d.summary),
            "description": d.description,
            "payers": _payers(d.payers),
            "splits": _splits(d.splits),
            "debts": [
                DebtResponse(
                    id=x.id,
                    debtor_id=x.debtor_id,
                    creditor_id=x.creditor_id,
                    original=_text(x.original),
                    outstanding=_text(x.outstanding),
                    status=x.status,
                )
                for x in d.debts
            ],
            "has_completed_settlements": d.has_settlements,
            "attachments": [attachment_response(a) for a in d.attachments],
        }
    )


def _revision(r: RevisionView) -> RevisionResponse:
    return RevisionResponse(
        revision_no=r.revision_no,
        kind=r.kind,
        title=r.title,
        description=r.description,
        amount=MoneyResponse(amount=_text(r.amount), currency=r.amount.currency),
        category_id=r.category_id,
        expense_date=r.expense_date,
        split_method=r.split_method,
        reason=r.reason,
        created_by=_person(r.created_by),
        created_at=r.created_at,
        payers=_payers(r.payers),
        splits=_splits(r.splits),
    )


# ---------------------------------------------------------------- routes


@router.post("/expenses/preview-split", response_model=SplitPreviewResponse)
async def preview_split(
    body: PreviewSplitRequest, scope: ParticipantSession, request: Request
) -> SplitPreviewResponse:
    await _limit(request, scope.user_id, "split_preview", SPLIT_PREVIEW_PER_USER)
    total, payers, participants = _ledger(body)
    draft = ExpenseDraft(
        title="Preview",
        amount=total,
        category_id=uuid.UUID(int=0),
        expense_date=date.today(),
        split_method=SplitMethod(body.split.method),
        payers=payers,
        participants=participants,
    )
    try:
        preview = await expenses.preview_split(scope, body.group_id, draft)
    except (ExpenseError, GroupsError) as error:
        raise api_error(error) from None
    return SplitPreviewResponse(
        currency=total.currency,
        shares=[PreviewShare(user_id=s.user_id, share=_text(s.amount)) for s in preview.shares],
        debts=[
            PreviewDebt(debtor_id=d.debtor, creditor_id=d.creditor, amount=_text(d.amount))
            for d in preview.debts
        ],
    )


@router.post(
    "/groups/{group_id}/expenses",
    status_code=status.HTTP_201_CREATED,
    response_model=ExpenseResponse,
)
async def create_expense(
    group_id: uuid.UUID,
    body: CreateExpenseRequest,
    scope: GroupSession,
    request: Request,
    response: Response,
    *,
    idempotency_key: IdempotencyKey = None,
) -> ExpenseResponse:
    key = _idempotency_key(idempotency_key)
    await _limit(request, scope.user_id, "expense_create", EXPENSE_CREATE_PER_USER)
    idempotency = Idempotency(key, _request_hash(group_id, body)) if key is not None else None
    try:
        created = await expenses.create_expense(scope, group_id, _draft(body), idempotency)
    except (ExpenseError, GroupsError) as error:
        raise api_error(error) from None
    if created.replayed:
        response.headers["Idempotent-Replayed"] = "true"
    _etag(response, created.detail)
    return _detail(created.detail)


@router.get("/expenses", response_model=ExpenseListResponse)
async def list_expenses(
    *,
    scope: WorkspaceSession,
    response: Response,
    limit: PageLimit = CURSOR_PAGE_DEFAULT,
    cursor: PageCursor = None,
    oversight: Oversight = False,
    group_id: uuid.UUID | None = None,
    category_id: uuid.UUID | None = None,
    paid_by: uuid.UUID | None = None,
    involving_me: bool = False,
    date_from: DateFrom = None,
    date_to: DateTo = None,
    expense_status: StatusFilter = None,
    search: Search = None,
) -> ExpenseListResponse:
    filters = ExpenseFilter(
        group_id=group_id,
        category_id=category_id,
        paid_by=paid_by,
        involving_me=involving_me,
        date_from=date_from,
        date_to=date_to,
        status=expense_status,
        q=search,
    )
    try:
        found, following = await expenses.list_expenses(
            scope, filters, limit, cursor, oversight=oversight
        )
    except (ExpenseError, GroupsError) as error:
        raise api_error(error) from None
    response.headers["Cache-Control"] = _NO_STORE
    return ExpenseListResponse(data=[_summary(e) for e in found], next_cursor=following)


@router.get("/groups/{group_id}/expenses", response_model=ExpenseListResponse)
async def list_group_expenses(
    *,
    group_id: uuid.UUID,
    scope: GroupSession,
    response: Response,
    limit: PageLimit = CURSOR_PAGE_DEFAULT,
    cursor: PageCursor = None,
    oversight: Oversight = False,
    category_id: uuid.UUID | None = None,
    paid_by: uuid.UUID | None = None,
    involving_me: bool = False,
    date_from: DateFrom = None,
    date_to: DateTo = None,
    expense_status: StatusFilter = None,
    search: Search = None,
) -> ExpenseListResponse:
    filters = ExpenseFilter(
        group_id=group_id,
        category_id=category_id,
        paid_by=paid_by,
        involving_me=involving_me,
        date_from=date_from,
        date_to=date_to,
        status=expense_status,
        q=search,
    )
    try:
        found, following = await expenses.list_expenses(
            scope, filters, limit, cursor, oversight=oversight
        )
    except (ExpenseError, GroupsError) as error:
        raise api_error(error) from None
    response.headers["Cache-Control"] = _NO_STORE
    return ExpenseListResponse(data=[_summary(e) for e in found], next_cursor=following)


@router.get("/expenses/{expense_id}", response_model=ExpenseResponse)
async def get_expense(
    expense_id: uuid.UUID,
    scope: ParticipantSession,
    response: Response,
    oversight: Oversight = False,
) -> ExpenseResponse:
    try:
        detail = await expenses.get_expense(scope, expense_id, oversight=oversight)
    except (ExpenseError, GroupsError) as error:
        raise api_error(error) from None
    _etag(response, detail)
    response.headers["Cache-Control"] = _NO_STORE
    return _detail(detail)


@router.get("/expenses/{expense_id}/history", response_model=HistoryResponse)
async def expense_history(
    expense_id: uuid.UUID,
    scope: ParticipantSession,
    response: Response,
    oversight: Oversight = False,
) -> HistoryResponse:
    try:
        found = await expenses.expense_history(scope, expense_id, oversight=oversight)
    except (ExpenseError, GroupsError) as error:
        raise api_error(error) from None
    response.headers["Cache-Control"] = _NO_STORE
    return HistoryResponse(items=[_revision(r) for r in found])


@router.put("/expenses/{expense_id}", response_model=ExpenseResponse)
async def edit_expense(
    *,
    expense_id: uuid.UUID,
    body: EditExpenseRequest,
    scope: WorkspaceSession,
    request: Request,
    response: Response,
    if_match: IfMatch = None,
) -> ExpenseResponse:
    await _limit(request, scope.user_id, "expense_change", EXPENSE_CHANGE_PER_USER)
    expected = _expected_revision(if_match)
    try:
        detail = await expenses.edit_expense(
            scope, expense_id, expected, _draft(body), body.reason or None
        )
    except (ExpenseError, GroupsError) as error:
        raise api_error(error) from None
    _etag(response, detail)
    return _detail(detail)


@router.post("/expenses/{expense_id}/reverse", response_model=ExpenseResponse)
async def reverse_expense(
    *,
    expense_id: uuid.UUID,
    body: ReverseExpenseRequest,
    scope: WorkspaceSession,
    request: Request,
    response: Response,
    if_match: IfMatch = None,
) -> ExpenseResponse:
    await _limit(request, scope.user_id, "expense_change", EXPENSE_CHANGE_PER_USER)
    expected = _expected_revision(if_match)
    try:
        detail = await expenses.reverse_expense(scope, expense_id, expected, body.reason)
    except (ExpenseError, GroupsError) as error:
        raise api_error(error) from None
    _etag(response, detail)
    return _detail(detail)
