"""The workspace a request acts in, from the path, for its active members only.

``workspace_scope`` reads ``workspace_id`` from the path (never from a body),
opens one transaction with the caller and that workspace in its tenant context
and yields it as a ``WorkspaceScope``. Anyone who is not an active member gets
the same 404 as for a workspace that does not exist. The transaction commits
when the route returns, before the response is sent, and rolls back if the route
raises.
"""

import uuid
from collections.abc import AsyncIterator
from typing import Annotated

from fastapi import Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from qrza.core.errors import ApiError
from qrza.core.refusals import note_caller
from qrza.modules.auth.public import CurrentUser
from qrza.modules.tenancy.domain.errors import TenancyError, WorkspaceNotFoundError
from qrza.modules.tenancy.service.context import WorkspaceScope, open_scope


async def session_factory(request: Request) -> async_sessionmaker[AsyncSession]:
    factory: async_sessionmaker[AsyncSession] = request.app.state.session_factory
    return factory


Sessions = Annotated[async_sessionmaker[AsyncSession], Depends(session_factory)]


def api_error(error: TenancyError) -> ApiError:
    return ApiError(error.status, error.code, error.message)


async def workspace_scope(
    workspace_id: uuid.UUID, user: CurrentUser, sessions: Sessions, request: Request
) -> AsyncIterator[WorkspaceScope]:
    async with open_scope(sessions, user.user_id, workspace_id) as scope:
        if scope is None:
            raise api_error(WorkspaceNotFoundError())
        note_caller(request, user.user_id, workspace_id)
        yield scope


# "function" scope: the transaction ends when the route returns, so a failed
# commit is an error response, never a success that did not happen.
Scope = Annotated[WorkspaceScope, Depends(workspace_scope, scope="function")]
