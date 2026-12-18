"""Scopes that also admit external participants, for the few group routes they use.

``WorkspaceSession`` (tenancy) admits active members of the workspace only, and
every other route keeps using it. These open the same transaction for an active
member, or, failing that, for someone who takes part by invitation: in one named
group (``open_group_scope``) or in any group of the workspace
(``open_participant_scope``, for routes addressed by an expense id). Such a
scope carries the role ``external``. The database decides both from the
caller's own rows, and its policies confine an external participant to the
groups they take part in whatever a route does.
"""

import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from qrza.core.db import TenantContext, tenant_session
from qrza.modules.groups.domain.model import EXTERNAL_ROLE
from qrza.modules.groups.repo import access as repo
from qrza.modules.tenancy.public import WorkspaceScope

Sessions = async_sessionmaker[AsyncSession]


@asynccontextmanager
async def open_group_scope(
    sessions: Sessions, user_id: uuid.UUID, workspace_id: uuid.UUID, group_id: uuid.UUID
) -> AsyncIterator[WorkspaceScope | None]:
    """The scope of an active member, or of an active participant of ``group_id``;
    None for anyone else. Commits when the block ends, rolls back on error."""
    context = TenantContext(user_id=user_id, workspace_id=workspace_id)
    async with tenant_session(sessions, context) as session:
        role = await repo.member_role(session)
        if role is None and await repo.takes_part_in(session, group_id):
            role = EXTERNAL_ROLE
        yield WorkspaceScope(session, user_id, workspace_id, role) if role else None


@asynccontextmanager
async def open_participant_scope(
    sessions: Sessions, user_id: uuid.UUID, workspace_id: uuid.UUID
) -> AsyncIterator[WorkspaceScope | None]:
    """The scope of an active member, or of an active participant of some group of
    the workspace; None for anyone else."""
    context = TenantContext(user_id=user_id, workspace_id=workspace_id)
    async with tenant_session(sessions, context) as session:
        role = await repo.member_role(session)
        if role is None and await repo.takes_part_anywhere(session):
            role = EXTERNAL_ROLE
        yield WorkspaceScope(session, user_id, workspace_id, role) if role else None
