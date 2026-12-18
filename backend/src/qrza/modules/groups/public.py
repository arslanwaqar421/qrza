"""Public interface of the groups module.

Other modules may import only from this file, never from groups.api, .service,
.domain or .repo. ``router`` serves groups, participants, balances and
categories under /api/v1/workspaces/{workspace_id}.
"""

from qrza.modules.groups.api.routes import router

__all__ = ["router"]
