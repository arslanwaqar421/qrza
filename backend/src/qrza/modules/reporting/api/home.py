"""The signed-in person's home, across every workspace they belong to or are a guest
in (never through oversight, and never cached):

- ``GET /me/home`` -> 200 ``{totals, waiting, groups}``: what they are owed and owe
  now, one total per currency and never added together, netted per person inside
  each workspace as ``/balances/me`` does; the newest payments that wait for
  them to confirm (at most 20); and every group they are in, with their own
  signed net, the last used first. A guest's group also says who shared it.
- ``GET /me/activity`` -> 200 page: what happened in all of those groups, newest
  first, each event with its workspace and group.
"""

from fastapi import APIRouter, Response

from qrza.core.paging import CURSOR_PAGE_DEFAULT, PageCursor, PageLimit
from qrza.modules.audit.public import activity_item
from qrza.modules.auth.public import CurrentUser
from qrza.modules.reporting.api.schemas import (
    HomeActivityListResponse,
    HomeActivityResponse,
    HomeGroupResponse,
    HomeResponse,
    MoneyResponse,
    PayerResponse,
    TotalResponse,
    WaitingPaymentResponse,
)
from qrza.modules.reporting.domain.exports import amount
from qrza.modules.reporting.service import home as service
from qrza.modules.tenancy.public import Sessions

router = APIRouter(prefix="/me", tags=["home"])

_NO_STORE = "private, no-store"


@router.get("/home", response_model=HomeResponse)
async def home(user: CurrentUser, sessions: Sessions, response: Response) -> HomeResponse:
    found = await service.home(sessions, user.user_id)
    response.headers["Cache-Control"] = _NO_STORE
    return HomeResponse(
        totals=[
            TotalResponse(
                currency=t.currency,
                owed_to_me=amount(t.owed_to_me, t.currency),
                i_owe=amount(t.i_owe, t.currency),
                net=amount(t.net, t.currency),
            )
            for t in found.totals
        ],
        waiting=[
            WaitingPaymentResponse(
                settlement_id=w.settlement_id,
                workspace_id=w.workspace_id,
                group_id=w.group_id,
                group_name=w.group_name,
                payer=PayerResponse(
                    id=w.payer_id, display_name=w.payer_name, avatar_id=w.payer_avatar_id
                ),
                amount=MoneyResponse(amount=amount(w.amount, w.currency), currency=w.currency),
                created_at=w.created_at,
            )
            for w in found.waiting
        ],
        groups=[
            HomeGroupResponse(
                workspace_id=g.workspace_id,
                workspace_name=g.workspace_name,
                workspace_status=g.workspace_status,
                role=g.role,
                shared_by=g.shared_by,
                group_id=g.group_id,
                group_name=g.group_name,
                group_status=g.group_status,
                image_id=g.image_id,
                currency=g.currency,
                net=amount(g.net, g.currency),
                last_activity_at=g.last_activity_at,
            )
            for g in found.groups
        ],
    )


@router.get("/activity", response_model=HomeActivityListResponse)
async def activity(
    user: CurrentUser,
    sessions: Sessions,
    response: Response,
    limit: PageLimit = CURSOR_PAGE_DEFAULT,
    cursor: PageCursor = None,
) -> HomeActivityListResponse:
    found, following = await service.activity(sessions, user.user_id, limit, cursor)
    response.headers["Cache-Control"] = _NO_STORE
    return HomeActivityListResponse(
        data=[
            HomeActivityResponse(
                **activity_item(p.event).model_dump(),
                workspace_id=p.workspace_id,
                group_id=p.event.group_id,
                group_name=p.group_name,
            )
            for p in found
        ],
        next_cursor=following,
    )
