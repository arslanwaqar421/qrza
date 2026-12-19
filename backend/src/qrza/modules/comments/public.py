"""Public interface of the comments module.

Other modules may import only from this file, never from comments.api, .service,
.domain or .repo. ``router`` serves the comment endpoints under
/api/v1/workspaces/{workspace_id}.
"""

from qrza.modules.comments.api.routes import router

__all__ = ["router"]
