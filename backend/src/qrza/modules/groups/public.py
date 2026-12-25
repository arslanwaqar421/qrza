"""Public interface of the groups module.

Other modules may import only from this file, never from groups.api, .service,
.domain or .repo. ``router`` serves groups, participants, balances, categories
and group invitations under /api/v1/workspaces/{workspace_id}, and answering a
group invitation under /api/v1/group-invitations, and the caller's groups as a
guest under /api/v1/me/shared-groups.

``GroupSession`` (path ``workspace_id`` and ``group_id``) and
``ParticipantSession`` (path ``workspace_id``) are the only scopes that admit
external participants, with the role ``external``; use them only on routes
meant for them, and ``WorkspaceSession`` everywhere else.

For modules that act inside a group:

- ``visible_group`` returns the group if the caller can see it, else raises a
  ``GroupsError`` answering 404 (the same answer as for no such group).
- ``writable_group`` additionally refuses an archived group or workspace.
- ``active_participant_ids`` gives the ids of a visible group's active
  participants, as the ledger counts them.
- ``deactivated_among`` picks out the ids whose accounts are deactivated.
- ``open_participant_scope`` opens a scope in one workspace outside a route, for a
  member or a guest, and ``shared_groups_of`` lists every group someone is a guest
  of.
- ``oversight_reading`` runs a block of reads with oversight on, for Owners
  and Admins who ask for it; anyone else gets a 403 ``GroupsError``.
"""

import uuid

from fastapi import APIRouter

from qrza.modules.groups.api.dependencies import GroupSession, ParticipantSession
from qrza.modules.groups.api.invitations import router as _invitations_router
from qrza.modules.groups.api.routes import router as _groups_router
from qrza.modules.groups.api.shared import router as _shared_router
from qrza.modules.groups.domain.errors import GroupsError
from qrza.modules.groups.domain.model import Group
from qrza.modules.groups.service.access import reading as oversight_reading
from qrza.modules.groups.service.access import visible as visible_group
from qrza.modules.groups.service.access import writable as _writable
from qrza.modules.groups.service.participants import active_participant_ids, deactivated_among
from qrza.modules.groups.service.scopes import open_participant_scope
from qrza.modules.groups.service.shared import shared_groups_of
from qrza.modules.tenancy.public import WorkspaceScope

router = APIRouter()
router.include_router(_groups_router)
router.include_router(_invitations_router)
router.include_router(_shared_router)


async def writable_group(scope: WorkspaceScope, group_id: uuid.UUID) -> Group:
    """The group, if the caller can see it and it (and its workspace) can still change."""
    group = await visible_group(scope, group_id)
    await _writable(scope, group)
    return group


__all__ = [
    "GroupSession",
    "GroupsError",
    "ParticipantSession",
    "active_participant_ids",
    "deactivated_among",
    "open_participant_scope",
    "oversight_reading",
    "router",
    "shared_groups_of",
    "visible_group",
    "writable_group",
]
