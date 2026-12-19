"""Public interface of the reporting module.

Other modules may import only from this file, never from reporting.api, .service,
.domain or .repo. ``router`` serves the reports under
/api/v1/workspaces/{workspace_id}/reports.
"""

from qrza.modules.reporting.api.routes import router

__all__ = ["router"]
