"""Home dashboard (API spec 6.1, P1), under /api/v1/workspaces/{workspace_id}
(active workspace members only; anyone else gets the same 404 as for a
workspace that does not exist):

- ``GET /dashboard`` -> 200: what the caller is owed and owes now, netted per
  person as ``/balances/me`` does; how many pending payments wait for their
  confirmation and how many they made wait on the recipient; and the newest
  events of the groups they can open. It never uses oversight, so an Owner or
  Admin sees only their own groups' activity. Answers are never cached.
"""

from fastapi import APIRouter, Response

from qrza.core.errors import ApiError
from qrza.modules.audit.public import activity_item
from qrza.modules.reporting.api.schemas import DashboardResponse, OutstandingResponse
from qrza.modules.reporting.domain.errors import ReportError
from qrza.modules.reporting.domain.exports import amount
from qrza.modules.reporting.service import reports
from qrza.modules.tenancy.public import WorkspaceSession

router = APIRouter(prefix="/workspaces/{workspace_id}", tags=["dashboard"])

_NO_STORE = "private, no-store"


@router.get("/dashboard", response_model=DashboardResponse)
async def dashboard(scope: WorkspaceSession, response: Response) -> DashboardResponse:
    try:
        found = await reports.dashboard(scope)
    except ReportError as error:
        raise ApiError(error.status, error.code, str(error) or error.message) from None
    response.headers["Cache-Control"] = _NO_STORE
    currency = found.currency
    return DashboardResponse(
        currency=currency,
        outstanding=OutstandingResponse(
            owed_to_me=amount(found.owed_to_me, currency),
            i_owe=amount(found.i_owe, currency),
            net=amount(found.owed_to_me - found.i_owe, currency),
        ),
        pending_to_confirm=found.to_confirm,
        pending_awaiting=found.awaiting_confirmation,
        recent_activity=[activity_item(e) for e in found.activity],
    )
