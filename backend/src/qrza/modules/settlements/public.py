"""Public interface of the settlements module.

Other modules may import only from this file, never from settlements.api, .service,
.domain or .repo. ``router`` serves the settlement endpoints under
/api/v1/workspaces/{workspace_id}.
"""

from qrza.modules.settlements.api.routes import router

__all__ = ["router"]
