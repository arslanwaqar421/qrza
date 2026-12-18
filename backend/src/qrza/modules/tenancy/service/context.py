"""The workspace a request acts in: one transaction with the caller and the
workspace in its tenant context, opened only for an active member."""

import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from qrza.core.db import TenantContext, tenant_session
from qrza.modules.tenancy.domain.model import MANAGER_ROLES
from qrza.modules.tenancy.repo import workspaces as repo


@dataclass(frozen=True, slots=True)
class WorkspaceScope:
    """The caller's open transaction in one workspace they are an active member of.

    ``role`` is read at the start of the transaction; the database checks it
    again on every write.
    """

    session: AsyncSession
    user_id: uuid.UUID
    workspace_id: uuid.UUID
    role: str

    @property
    def is_manager(self) -> bool:
        return self.role in MANAGER_ROLES

    @property
    def is_owner(self) -> bool:
        return self.role == "owner"


@asynccontextmanager
async def open_scope(
    sessions: async_sessionmaker[AsyncSession], user_id: uuid.UUID, workspace_id: uuid.UUID
) -> AsyncIterator[WorkspaceScope | None]:
    """Yield the scope, or None when the caller is not an active member (or there
    is no such workspace). Commits when the block ends, rolls back on error."""
    context = TenantContext(user_id=user_id, workspace_id=workspace_id)
    async with tenant_session(sessions, context) as session:
        role = await repo.member_role(session, workspace_id)
        yield WorkspaceScope(session, user_id, workspace_id, role) if role else None
