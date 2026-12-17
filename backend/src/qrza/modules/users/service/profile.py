"""Use cases on the caller's own profile."""

import uuid

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from qrza.core.db import TenantContext, tenant_session
from qrza.modules.users.repo.profile import OwnProfile, read_own_profile


async def get_own_profile(
    sessions: async_sessionmaker[AsyncSession], user_id: uuid.UUID
) -> OwnProfile | None:
    async with tenant_session(sessions, TenantContext(user_id=user_id)) as session:
        return await read_own_profile(session)
