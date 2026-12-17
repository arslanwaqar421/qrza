"""The caller's own profile, read through ``app.current_user_profile()``.

``qrza_app`` may read only id and display_name of users rows directly; this
definer function returns the caller's own row and never the password hash.
"""

import uuid
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession


@dataclass(frozen=True, slots=True)
class OwnProfile:
    id: uuid.UUID
    email: str | None
    email_verified_at: datetime | None
    display_name: str
    phone_e164: str | None
    locale: str
    onboarding_completed_at: datetime | None
    last_active_workspace_id: uuid.UUID | None
    created_at: datetime
    updated_at: datetime


async def read_own_profile(session: AsyncSession) -> OwnProfile | None:
    row = (
        await session.execute(
            text(
                "SELECT id, email, email_verified_at, display_name, phone_e164, locale,"
                " onboarding_completed_at, last_active_workspace_id, created_at, updated_at"
                " FROM app.current_user_profile()"
            )
        )
    ).one_or_none()
    if row is None:
        return None
    return OwnProfile(
        id=row.id,
        email=row.email,
        email_verified_at=row.email_verified_at,
        display_name=row.display_name,
        phone_e164=row.phone_e164,
        locale=row.locale,
        onboarding_completed_at=row.onboarding_completed_at,
        last_active_workspace_id=row.last_active_workspace_id,
        created_at=row.created_at,
        updated_at=row.updated_at,
    )
