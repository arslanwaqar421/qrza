"""Public interface of the tenancy module.

Other modules may import only from this file, never from tenancy.api, .service,
.domain or .repo. Routes that act inside one workspace depend on
``WorkspaceSession`` (``workspace_scope``): it takes ``workspace_id`` from the
path, answers 404 to anyone who is not an active member, and gives the route a
``WorkspaceScope`` whose ``session`` runs with the caller and that workspace in
its tenant context. ``get_workspace`` reads the scope's workspace with the
caller's role; ``workspace_currency`` gives only its base currency, to external
participants too; ``list_workspaces`` pages the user's own workspaces with their
role; ``set_workspace_owner`` names a new Owner, for an accepted
ownership transfer only. ``Sessions`` is the app's session factory, for routes that open
their own transactions.
"""

from qrza.modules.tenancy.api.dependencies import Scope as WorkspaceSession
from qrza.modules.tenancy.api.dependencies import Sessions, workspace_scope
from qrza.modules.tenancy.api.routes import router, workspace_response
from qrza.modules.tenancy.api.schemas import WorkspaceResponse
from qrza.modules.tenancy.domain.model import MANAGER_ROLES, Workspace
from qrza.modules.tenancy.service.context import WorkspaceScope
from qrza.modules.tenancy.service.workspaces import (
    get_workspace,
    list_workspaces,
    set_workspace_owner,
    workspace_currency,
)

__all__ = [
    "MANAGER_ROLES",
    "Sessions",
    "Workspace",
    "WorkspaceResponse",
    "WorkspaceScope",
    "WorkspaceSession",
    "get_workspace",
    "list_workspaces",
    "router",
    "set_workspace_owner",
    "workspace_currency",
    "workspace_response",
    "workspace_scope",
]
