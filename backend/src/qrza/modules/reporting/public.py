"""Public interface of the reporting module.

Other modules may import only from this file, never from reporting.api, .service,
.domain or .repo. ``router`` serves the reports under
/api/v1/workspaces/{workspace_id}/reports and ``exports_router`` their CSV and
PDF exports under .../exports; ``dashboard_router`` serves the home dashboard,
GET /api/v1/workspaces/{workspace_id}/dashboard. The app puts an ``ExportQueue`` on
``app.state.export_builds``; the worker runs ``build_export`` for each
``qrza.build_export`` task (on the ``reports`` queue) and ``fail_export`` once
it gives up on one.
"""

from qrza.modules.reporting.api.dashboard import router as dashboard_router
from qrza.modules.reporting.api.exports import router as exports_router
from qrza.modules.reporting.api.routes import router
from qrza.modules.reporting.domain.exports import (
    BUILD_FAILED,
    BUILD_TIMED_OUT,
    STORAGE_UNAVAILABLE,
)
from qrza.modules.reporting.service.exports import (
    BUILD_TASK,
    EXPORT_QUEUE,
    CeleryExportQueue,
    ExportJob,
    ExportQueue,
    build_export,
    fail_export,
)

__all__ = [
    "BUILD_FAILED",
    "BUILD_TASK",
    "BUILD_TIMED_OUT",
    "EXPORT_QUEUE",
    "STORAGE_UNAVAILABLE",
    "CeleryExportQueue",
    "ExportJob",
    "ExportQueue",
    "build_export",
    "dashboard_router",
    "exports_router",
    "fail_export",
    "router",
]
