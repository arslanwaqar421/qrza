"""Public interface of the groups module.

Other modules may import only from this file, never from groups.api, .service,
.domain or .repo. ``router`` serves groups, participants, balances and
categories under /api/v1/workspaces/{workspace_id}.

For modules that act inside a group:

- ``visible_group`` returns the group if the caller can see it, else raises
  ``GroupNotFoundError`` (the same answer as for no such group).
- ``writable_group`` additionally refuses an archived group or workspace.
- ``oversight_reading`` runs a block of reads with oversight on, for Owners
  and Admins who ask for it; anyone else gets ``OversightForbiddenError``.
"""

import uuid

from qrza.modules.groups.api.routes import router
from qrza.modules.groups.domain.errors import (
    GroupArchivedError,
    GroupNotFoundError,
    GroupsError,
    OversightForbiddenError,
    WorkspaceArchivedError,
)
from qrza.modules.groups.domain.model import Group
from qrza.modules.groups.service.access import reading as oversight_reading
from qrza.modules.groups.service.access import visible as visible_group
from qrza.modules.groups.service.access import writable as _writable
from qrza.modules.tenancy.public import WorkspaceScope


async def writable_group(scope: WorkspaceScope, group_id: uuid.UUID) -> Group:
    """The group, if the caller can see it and it (and its workspace) can still change."""
    group = await visible_group(scope, group_id)
    await _writable(scope, group)
    return group


__all__ = [
    "Group",
    "GroupArchivedError",
    "GroupNotFoundError",
    "GroupsError",
    "OversightForbiddenError",
    "WorkspaceArchivedError",
    "oversight_reading",
    "router",
    "visible_group",
    "writable_group",
]
