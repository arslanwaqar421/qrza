"""Debts and balances (API spec section 9.1, P1).

Under /api/v1/workspaces/{workspace_id} (active workspace members only; anyone
else gets the same 404 as for a workspace that does not exist):

- ``GET /debts`` lists the caller's own debts, newest first; ``role`` narrows to
  their side and superseded debts (replaced by an edit) are left out unless
  ``status=superseded`` asks for them.
- ``GET /debts/{id}`` gives one debt with its ledger entries and settlements, to
  its two parties and to anyone who reads its group (``?oversight=true`` for
  Owners and Admins).
- ``GET /balances/me`` gives what others owe the caller, what the caller owes
  and the net with each person across groups. It is for display: paying still
  settles specific debts.
- ``POST /debts/{id}/write-off`` closes a debt for its whole outstanding amount.
  Owner only, never through oversight, and not while a payment is pending.

External participants (guests of one group, no members of the workspace) reach the
reads: the database shows them only the debts of groups they take part in.
"""

import uuid
from typing import Annotated, Literal

from fastapi import APIRouter, Query, Request, Response
from redis.asyncio import Redis

from qrza.core.errors import ApiError
from qrza.core.money import Money
from qrza.core.paging import CURSOR_PAGE_DEFAULT, PageCursor, PageLimit
from qrza.core.rate_limit import RateRule, enforce
from qrza.modules.debts.api.schemas import (
    DebtDetailResponse,
    DebtListResponse,
    DebtResponse,
    DebtSettlementResponse,
    LedgerEntryResponse,
    MoneyResponse,
    MyBalancesResponse,
    PersonNetResponse,
    PersonResponse,
)
from qrza.modules.debts.domain.errors import DebtError
from qrza.modules.debts.domain.views import DebtDetail, DebtFilter, DebtView, Person
from qrza.modules.debts.service import debts
from qrza.modules.groups.public import GroupsError, ParticipantSession
from qrza.modules.tenancy.public import WorkspaceSession

router = APIRouter(prefix="/workspaces/{workspace_id}", tags=["debts"])

WRITE_OFF_PER_USER = 30  # per minute
Oversight = Annotated[bool, Query(description="Owner/Admin read of groups they are not in")]
_NO_STORE = "private, no-store"


def _api_error(error: DebtError | GroupsError) -> ApiError:
    return ApiError(error.status, error.code, str(error) or error.message)


def _text(money: Money) -> str:
    return str(money.to_decimal())


def _signed(units: int, currency: str) -> str:
    text = _text(Money(abs(units), currency))
    return f"-{text}" if units < 0 else text


def _money(money: Money) -> MoneyResponse:
    return MoneyResponse(amount=_text(money), currency=money.currency)


def _person(person: Person) -> PersonResponse:
    return PersonResponse(
        id=person.id, display_name=person.display_name, avatar_id=person.avatar_id
    )


def _fields(d: DebtView) -> dict[str, object]:
    return {
        "id": d.id,
        "group_id": d.group_id,
        "expense_id": d.expense_id,
        "expense_title": d.expense_title,
        "debtor": _person(d.debtor),
        "creditor": _person(d.creditor),
        "original": _money(d.original),
        "current": _money(d.current),
        "outstanding": _money(d.outstanding),
        "status": d.status,
        "created_at": d.created_at,
        "settled_at": d.settled_at,
    }


def _detail(detail: DebtDetail) -> DebtDetailResponse:
    currency = detail.debt.original.currency
    return DebtDetailResponse.model_validate(
        {
            **_fields(detail.debt),
            "entries": [
                LedgerEntryResponse(
                    entry_type=e.entry_type,
                    amount=_signed(e.amount, currency),
                    outstanding_after=_text(e.outstanding_after),
                    settlement_id=e.settlement_id,
                    actor_id=e.actor_id,
                    created_at=e.created_at,
                )
                for e in detail.entries
            ],
            "settlements": [
                DebtSettlementResponse(
                    id=s.id,
                    amount=_text(s.amount),
                    method=s.method,
                    status=s.status,
                    created_at=s.created_at,
                )
                for s in detail.settlements
            ],
        }
    )


@router.get("/debts", response_model=DebtListResponse)
async def list_debts(
    scope: ParticipantSession,
    response: Response,
    *,
    limit: PageLimit = CURSOR_PAGE_DEFAULT,
    cursor: PageCursor = None,
    role: Literal["debtor", "creditor"] | None = None,
    debt_status: Annotated[
        Literal["open", "partially_settled", "settled", "superseded", "written_off"] | None,
        Query(alias="status"),
    ] = None,
    group_id: uuid.UUID | None = None,
    counterparty_id: uuid.UUID | None = None,
) -> DebtListResponse:
    filters = DebtFilter(
        role=role, status=debt_status, group_id=group_id, counterparty_id=counterparty_id
    )
    found, following = await debts.list_my_debts(scope, filters, limit, cursor)
    response.headers["Cache-Control"] = _NO_STORE
    return DebtListResponse(
        data=[DebtResponse.model_validate(_fields(d)) for d in found], next_cursor=following
    )


@router.get("/debts/{debt_id}", response_model=DebtDetailResponse)
async def get_debt(
    debt_id: uuid.UUID,
    scope: ParticipantSession,
    response: Response,
    oversight: Oversight = False,
) -> DebtDetailResponse:
    try:
        found = await debts.get_debt(scope, debt_id, oversight=oversight)
    except (DebtError, GroupsError) as error:
        raise _api_error(error) from None
    response.headers["Cache-Control"] = _NO_STORE
    return _detail(found)


@router.get("/balances/me", response_model=MyBalancesResponse)
async def my_balances(scope: ParticipantSession, response: Response) -> MyBalancesResponse:
    found = await debts.my_balances(scope)
    response.headers["Cache-Control"] = _NO_STORE
    net = found.owed_to_me.minor_units - found.i_owe.minor_units
    return MyBalancesResponse(
        currency=found.currency,
        owed_to_me=_text(found.owed_to_me),
        i_owe=_text(found.i_owe),
        net=_signed(net, found.currency),
        people=[
            PersonNetResponse(person=_person(p.person), net=_signed(p.net, found.currency))
            for p in found.people
        ],
    )


@router.post("/debts/{debt_id}/write-off", response_model=DebtDetailResponse)
async def write_off_debt(
    debt_id: uuid.UUID, scope: WorkspaceSession, request: Request, response: Response
) -> DebtDetailResponse:
    redis: Redis = request.app.state.redis
    await enforce(redis, [RateRule("debt_write_off:user", str(scope.user_id), WRITE_OFF_PER_USER)])
    try:
        found = await debts.write_off(scope, debt_id)
    except DebtError as error:
        raise _api_error(error) from None
    response.headers["Cache-Control"] = _NO_STORE
    return _detail(found)
