"""Scopes for the routes external participants use.

``GroupSession`` reads ``workspace_id`` and ``group_id`` from the path and admits
an active member of the workspace (as ``WorkspaceSession`` does) or an active
external participant of that group, whose scope carries the role ``external``.
``ParticipantSession`` admits a member, or an external participant of any group
of the workspace, for routes addressed by an expense, debt, payment or file id. Anyone else gets the
same 404 as for a workspace that does not exist. Every other route keeps
``WorkspaceSession``, so external participants get 404 there.
"""

import uuid
from collections.abc import AsyncIterator
from typing import Annotated

from fastapi import Depends, Request

from qrza.core.errors import ApiError
from qrza.core.refusals import note_caller
from qrza.modules.auth.public import CurrentUser
from qrza.modules.groups.service.scopes import open_group_scope, open_participant_scope
from qrza.modules.tenancy.public import Sessions, WorkspaceScope


def _not_found() -> ApiError:
    return ApiError(404, "not_found", "Not found.")


async def group_scope(
    workspace_id: uuid.UUID,
    group_id: uuid.UUID,
    user: CurrentUser,
    sessions: Sessions,
    request: Request,
) -> AsyncIterator[WorkspaceScope]:
    async with open_group_scope(sessions, user.user_id, workspace_id, group_id) as scope:
        if scope is None:
            raise _not_found()
        note_caller(request, user.user_id, workspace_id)
        yield scope


async def participant_scope(
    workspace_id: uuid.UUID, user: CurrentUser, sessions: Sessions, request: Request
) -> AsyncIterator[WorkspaceScope]:
    async with open_participant_scope(sessions, user.user_id, workspace_id) as scope:
        if scope is None:
            raise _not_found()
        note_caller(request, user.user_id, workspace_id)
        yield scope


# "function" scope, as WorkspaceSession: the transaction commits when the route
# returns, before the response is sent.
GroupSession = Annotated[WorkspaceScope, Depends(group_scope, scope="function")]
ParticipantSession = Annotated[WorkspaceScope, Depends(participant_scope, scope="function")]
