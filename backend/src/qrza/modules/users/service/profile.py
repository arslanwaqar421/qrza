"""Changes to the signed-in user's own profile (API spec 5.2), each in one
transaction with only the user in context. Reads of the profile come from the
auth module (``get_own_profile``), the one read path for it.
"""

import uuid

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from qrza.core.db import TenantContext, tenant_session
from qrza.modules.users.domain.errors import WorkspaceNotFoundError
from qrza.modules.users.domain.model import ProfileChanges
from qrza.modules.users.repo import profile as repo

Sessions = async_sessionmaker[AsyncSession]


def _own(user_id: uuid.UUID) -> TenantContext:
    return TenantContext(user_id=user_id)


async def update_profile(sessions: Sessions, user_id: uuid.UUID, changes: ProfileChanges) -> None:
    """The phone is display-only and not unique until it can be verified, so no
    number is refused for being someone else's (migration 0026)."""
    values: dict[str, object] = {
        name: getattr(changes, name)
        for name in ("display_name", "phone_e164", "locale")
        if name in changes.given
    }
    if not values:
        return
    async with tenant_session(sessions, _own(user_id)) as session:
        await repo.update_own(session, values)


async def set_active_workspace(
    sessions: Sessions, user_id: uuid.UUID, workspace_id: uuid.UUID
) -> None:
    """Remember the workspace to open next time; only one the user is an active
    member of (anything else is not found, whether or not it exists)."""
    async with tenant_session(sessions, _own(user_id)) as session:
        if not await repo.is_active_member(session, workspace_id):
            raise WorkspaceNotFoundError
        await repo.set_last_active_workspace(session, workspace_id)


async def complete_onboarding(sessions: Sessions, user_id: uuid.UUID) -> None:
    async with tenant_session(sessions, _own(user_id)) as session:
        await repo.complete_onboarding(session)
