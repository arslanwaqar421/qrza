"""Report exports (API spec 11.3, P2), under /api/v1/workspaces/{workspace_id}
(active workspace members only; anyone else gets the same 404 as for a
workspace that does not exist):

- ``POST /exports`` {scope, format, filters?: {group_id?, from?, to?, oversight?}} -> 202
  {export_id}: a CSV or PDF of the personal, group or workspace report,
  refused exactly as that report would be (422 invalid_period, 404 not_found
  for a group the caller cannot open, 403 forbidden for the workspace report
  or oversight of anyone but an Owner or Admin) and 429 too_many_exports with
  3 queued or running already. The worker then builds it as the caller.
- ``GET /exports/{export_id}`` -> 200: where it is (queued, running, ready,
  failed with an error_code, build_timed_out for one queued or running over an
  hour, or expired a day after it was ready) and, while ready, a 5-minute
  download link served as an attachment named
  ``qrza-report-{scope}-{from}-{to}.{csv|pdf}``. Only the requester finds it;
  anyone else gets 404. A ready export whose requester can no longer read the
  report (checked again on every read) shows failed with ``access_lost`` and
  no link. One whose build could not be queued is failed with ``build_failed``.

Requests are rate limited per user (10 an hour); answers are never cached and
never logged with their links.
"""

import uuid

from fastapi import APIRouter, BackgroundTasks, Request, Response, status
from redis.asyncio import Redis

from qrza.core.errors import ApiError
from qrza.core.logging import get_logger
from qrza.core.rate_limit import RateRule, enforce
from qrza.core.refusals import note_oversight
from qrza.core.storage import ObjectStorage
from qrza.modules.groups.public import GroupsError
from qrza.modules.reporting.api.schemas import ExportCreated, ExportRequest, ExportResponse
from qrza.modules.reporting.domain.errors import ReportError
from qrza.modules.reporting.domain.exports import BUILD_FAILED
from qrza.modules.reporting.domain.reports import report_period, today
from qrza.modules.reporting.service import exports
from qrza.modules.tenancy.public import WorkspaceSession

router = APIRouter(prefix="/workspaces/{workspace_id}/exports", tags=["reports"])

EXPORTS_PER_HOUR = 10
EXPORT_READS_PER_MINUTE = 120
HOUR_SECONDS = 3600
_NO_STORE = "private, no-store"

log = get_logger(__name__)


def _api_error(error: ReportError | GroupsError) -> ApiError:
    return ApiError(error.status, error.code, str(error) or error.message)


async def _limit(request: Request, rule: RateRule) -> None:
    redis: Redis = request.app.state.redis
    await enforce(redis, [rule])


async def _queue_build(request: Request, job: exports.ExportJob) -> None:
    """Queue the build. The export has committed already, so if the broker
    refuses, it is marked failed (``build_failed``) at once: nothing would ever
    build it, and it would hold one of the caller's open export slots."""
    queue: exports.ExportQueue = request.app.state.export_builds
    try:
        await queue.enqueue(job)
    except Exception as error:
        log.error("export_enqueue_failed", error=type(error).__name__)
        try:
            await exports.fail_export(request.app.state.session_factory, job, BUILD_FAILED)
        except Exception as failed:  # the database too: it times out within the hour
            log.error("export_enqueue_unmarked", error=type(failed).__name__)


@router.post("", status_code=status.HTTP_202_ACCEPTED, response_model=ExportCreated)
async def request_export(
    body: ExportRequest,
    scope: WorkspaceSession,
    request: Request,
    response: Response,
    background: BackgroundTasks,
) -> ExportCreated:
    user = str(scope.user_id)
    await _limit(request, RateRule("export:user", user, EXPORTS_PER_HOUR, HOUR_SECONDS))
    try:
        filters = body.filters
        if filters.oversight:
            note_oversight(request)  # asked for in the body, so the query does not show it
        period = report_period(filters.date_from, filters.date_to, today())
        job = await exports.request_export(
            scope,
            exports.ExportAsk(
                scope=body.scope,
                file_format=body.format,
                group_id=filters.group_id,
                period=period,
                oversight=filters.oversight,
            ),
        )
    except (ReportError, GroupsError) as error:
        raise _api_error(error) from None
    # Background tasks run after the response, so after the scope's transaction
    # has committed: the worker never misses the export.
    background.add_task(_queue_build, request, job)
    response.headers["Cache-Control"] = _NO_STORE
    return ExportCreated(export_id=job.export_id)


@router.get("/{export_id}", response_model=ExportResponse)
async def export_status(
    export_id: uuid.UUID, scope: WorkspaceSession, request: Request, response: Response
) -> ExportResponse:
    user = str(scope.user_id)
    await _limit(request, RateRule("export_read:user", user, EXPORT_READS_PER_MINUTE))
    storage: ObjectStorage = request.app.state.file_storage
    try:
        found = await exports.export_status(scope, storage, export_id)
    except ReportError as error:
        raise _api_error(error) from None
    response.headers["Cache-Control"] = _NO_STORE
    return ExportResponse(
        id=found.id,
        scope=found.scope,
        format=found.format,
        status=found.status,
        created_at=found.created_at,
        finished_at=found.finished_at,
        error_code=found.error_code,
        download_url=found.download_url,
        download_expires_at=found.download_expires_at,
    )
