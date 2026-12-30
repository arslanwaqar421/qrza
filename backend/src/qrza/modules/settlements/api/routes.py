"""Settlements (API spec section 9.2, P1).

Under /api/v1/workspaces/{workspace_id} (active workspace members, and external
participants for the debts of the groups they take part in; anyone else gets the
same 404 as for a workspace that does not exist):

- ``POST /settlements`` records a payment against one debt. Only the debtor or
  the creditor records it, whatever their role. It needs an ``Idempotency-Key``
  (428 without one): the same key and body replays with
  ``Idempotent-Replayed: true``, returning the settlement as it stands now (it
  may have been confirmed since), not a stored copy of the first response; the
  same key with another body is 409 idempotency_key_reused. Keys are per user
  and workspace. The workspace policy decides whether it completes at
  once or waits for the recipient; a recipient recording money they received
  completes it at once.
- ``POST /settlements/batch`` records what one person paid another over up to 50 of
  the debts between them, all or nothing, one settlement per debt. It takes an
  ``Idempotency-Key`` in the same way, and the other person is notified once.
- ``GET /settlements`` lists what the caller can see, newest first (their own,
  and those of groups they take part in); ``role`` narrows to the caller's side.
  ``GET /settlements/{id}`` adds the status history and the attached proof.
- ``POST /settlements/{id}/confirm`` and ``/reject`` are for the recipient,
  ``/cancel`` for whoever recorded it, all only while it is pending.
  ``POST /settlements/batch/{confirm,reject,cancel}`` answers several, all or none.
- Reads take ``?oversight=true`` for Owners and Admins; writes are rate limited
  per user.
"""

import re
import uuid
from typing import Annotated, Literal

from fastapi import APIRouter, Header, Query, Request, Response, status
from redis.asyncio import Redis

from qrza.core.errors import ApiError
from qrza.core.money import Money, MoneyError
from qrza.core.paging import CURSOR_PAGE_DEFAULT, PageCursor, PageLimit
from qrza.core.rate_limit import RateRule, enforce
from qrza.modules.attachments.public import attachment_response
from qrza.modules.groups.public import GroupsError, ParticipantSession
from qrza.modules.settlements.api.schemas import (
    AnswerBatchRequest,
    MoneyBody,
    MoneyResponse,
    PersonResponse,
    RecordBatchRequest,
    RecordSettlementRequest,
    RejectSettlementRequest,
    SettlementBatchResponse,
    SettlementDetailResponse,
    SettlementListResponse,
    SettlementResponse,
    StatusChangeResponse,
)
from qrza.modules.settlements.domain.errors import SettlementError
from qrza.modules.settlements.domain.model import Person, Settlement, SettlementFilter
from qrza.modules.settlements.service import settlements

router = APIRouter(prefix="/workspaces/{workspace_id}", tags=["settlements"])

# Per minute, per user.
SETTLEMENT_RECORD_PER_USER = 30
SETTLEMENT_CHANGE_PER_USER = 60

Oversight = Annotated[bool, Query(description="Owner/Admin read of groups they are not in")]
IdempotencyKey = Annotated[str | None, Header(alias="Idempotency-Key")]
# API spec 1.4: a UUID or 16 to 128 safe characters.
_KEY = re.compile(r"^[A-Za-z0-9_-]{16,128}$")
_KEY_RULE = "Idempotency-Key must be 16 to 128 letters, digits, - or _"
_NO_STORE = "private, no-store"


def _api_error(error: SettlementError | GroupsError) -> ApiError:
    return ApiError(error.status, error.code, str(error) or error.message)


async def _limit(request: Request, user_id: uuid.UUID, action: str, limit: int) -> None:
    redis: Redis = request.app.state.redis
    await enforce(redis, [RateRule(f"{action}:user", str(user_id), limit)])


def _key(value: str | None) -> str:
    if value is None:
        raise ApiError(428, "idempotency_key_required", "send an Idempotency-Key header")
    value = value.strip()
    if not _KEY.fullmatch(value):
        raise ApiError(422, "invalid_idempotency_key", _KEY_RULE)
    return value


def _money(body: MoneyBody) -> Money:
    try:
        amount = Money.from_decimal(body.amount, body.currency)
    except MoneyError as error:
        raise ApiError(422, "invalid_money", str(error)) from None
    if amount.is_zero():
        raise ApiError(422, "invalid_money", "the amount must be above zero")
    return amount


def _person(person: Person) -> PersonResponse:
    return PersonResponse(id=person.id, display_name=person.display_name)


def _response(s: Settlement) -> SettlementResponse:
    return SettlementResponse.model_validate(_fields(s))


def _fields(s: Settlement) -> dict[str, object]:
    return {
        "id": s.id,
        "group_id": s.group_id,
        "debt_id": s.debt_id,
        "expense_id": s.expense_id,
        "payer": _person(s.payer),
        "recipient": _person(s.recipient),
        "recorded_by": s.recorded_by,
        "amount": MoneyResponse(amount=str(s.amount.to_decimal()), currency=s.amount.currency),
        "method": s.method,
        "note": s.note,
        "status": s.status,
        "policy_applied": s.policy_applied,
        "created_at": s.created_at,
        "completed_at": s.completed_at,
        "responded_at": s.responded_at,
        "response_note": s.response_note,
    }


@router.post("/settlements", status_code=status.HTTP_201_CREATED, response_model=SettlementResponse)
async def record_settlement(
    body: RecordSettlementRequest,
    scope: ParticipantSession,
    request: Request,
    response: Response,
    idempotency_key: IdempotencyKey = None,
) -> SettlementResponse:
    key = _key(idempotency_key)
    await _limit(request, scope.user_id, "settlement_record", SETTLEMENT_RECORD_PER_USER)
    new = settlements.NewSettlement(
        body.debt_id, _money(body.amount), body.method, body.note or None
    )
    try:
        recorded = await settlements.record(scope, new, key)
    except SettlementError as error:
        raise _api_error(error) from None
    if recorded.replayed:
        response.headers["Idempotent-Replayed"] = "true"
    response.headers["Cache-Control"] = _NO_STORE
    return _response(recorded.settlement)


@router.post(
    "/settlements/batch",
    status_code=status.HTTP_201_CREATED,
    response_model=SettlementBatchResponse,
)
async def record_batch(
    body: RecordBatchRequest,
    scope: ParticipantSession,
    request: Request,
    response: Response,
    idempotency_key: IdempotencyKey = None,
) -> SettlementBatchResponse:
    key = _key(idempotency_key)
    await _limit(request, scope.user_id, "settlement_record", SETTLEMENT_RECORD_PER_USER)
    items = [(item.debt_id, _money(item.amount)) for item in body.items]
    try:
        recorded = await settlements.record_batch(
            scope, settlements.NewBatch(items, body.method, body.note or None), key
        )
    except SettlementError as error:
        raise _api_error(error) from None
    if recorded.replayed:
        response.headers["Idempotent-Replayed"] = "true"
    response.headers["Cache-Control"] = _NO_STORE
    return SettlementBatchResponse(data=[_response(s) for s in recorded.settlements])


@router.get("/settlements", response_model=SettlementListResponse)
async def list_settlements(
    scope: ParticipantSession,
    response: Response,
    *,
    limit: PageLimit = CURSOR_PAGE_DEFAULT,
    cursor: PageCursor = None,
    oversight: Oversight = False,
    role: Literal["payer", "recipient"] | None = None,
    settlement_status: Annotated[
        Literal["pending", "completed", "rejected", "cancelled"] | None, Query(alias="status")
    ] = None,
    group_id: uuid.UUID | None = None,
    debt_id: uuid.UUID | None = None,
) -> SettlementListResponse:
    filters = SettlementFilter(
        role=role, status=settlement_status, group_id=group_id, debt_id=debt_id
    )
    try:
        found, following = await settlements.list_settlements(
            scope, filters, limit, cursor, oversight=oversight
        )
    except (SettlementError, GroupsError) as error:
        raise _api_error(error) from None
    response.headers["Cache-Control"] = _NO_STORE
    return SettlementListResponse(data=[_response(s) for s in found], next_cursor=following)


@router.get("/settlements/{settlement_id}", response_model=SettlementDetailResponse)
async def get_settlement(
    settlement_id: uuid.UUID,
    scope: ParticipantSession,
    response: Response,
    oversight: Oversight = False,
) -> SettlementDetailResponse:
    try:
        found, changes, proof = await settlements.get_settlement(
            scope, settlement_id, oversight=oversight
        )
    except (SettlementError, GroupsError) as error:
        raise _api_error(error) from None
    response.headers["Cache-Control"] = _NO_STORE
    return SettlementDetailResponse.model_validate(
        {
            **_fields(found),
            "history": [
                StatusChangeResponse(
                    from_status=c.from_status,
                    to_status=c.to_status,
                    actor_id=c.actor_id,
                    note=c.note,
                    created_at=c.created_at,
                )
                for c in changes
            ],
            "attachments": [attachment_response(a) for a in proof],
        }
    )


_ANSWERS = {"confirm": "completed", "reject": "rejected", "cancel": "cancelled"}


async def _answer(
    request: Request,
    response: Response,
    scope: ParticipantSession,
    settlement_ids: list[uuid.UUID],
    action: Literal["confirm", "reject", "cancel"],
    *,
    note: str | None = None,
) -> list[SettlementResponse]:
    await _limit(request, scope.user_id, "settlement_change", SETTLEMENT_CHANGE_PER_USER)
    try:
        moved = await settlements.move(scope, settlement_ids, _ANSWERS[action], note or None)
    except SettlementError as error:
        raise _api_error(error) from None
    response.headers["Cache-Control"] = _NO_STORE
    return [_response(s) for s in moved]


# Before the routes of one settlement: "batch" is not an id.
@router.post("/settlements/batch/{action}", response_model=SettlementBatchResponse)
async def answer_batch(
    action: Literal["confirm", "reject", "cancel"],
    body: AnswerBatchRequest,
    scope: ParticipantSession,
    request: Request,
    response: Response,
) -> SettlementBatchResponse:
    if body.note is not None and action != "reject":
        raise ApiError(422, "invalid_settlement", "only a rejection takes a note")
    moved = await _answer(request, response, scope, body.settlement_ids, action, note=body.note)
    return SettlementBatchResponse(data=moved)


@router.post("/settlements/{settlement_id}/confirm", response_model=SettlementResponse)
async def confirm_settlement(
    settlement_id: uuid.UUID, scope: ParticipantSession, request: Request, response: Response
) -> SettlementResponse:
    return (await _answer(request, response, scope, [settlement_id], "confirm"))[0]


@router.post("/settlements/{settlement_id}/reject", response_model=SettlementResponse)
async def reject_settlement(
    settlement_id: uuid.UUID,
    scope: ParticipantSession,
    request: Request,
    response: Response,
    body: RejectSettlementRequest | None = None,
) -> SettlementResponse:
    note = body.note if body is not None else None
    return (await _answer(request, response, scope, [settlement_id], "reject", note=note))[0]


@router.post("/settlements/{settlement_id}/cancel", response_model=SettlementResponse)
async def cancel_settlement(
    settlement_id: uuid.UUID, scope: ParticipantSession, request: Request, response: Response
) -> SettlementResponse:
    return (await _answer(request, response, scope, [settlement_id], "cancel"))[0]
