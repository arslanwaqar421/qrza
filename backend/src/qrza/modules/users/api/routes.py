"""/api/v1/me: the signed-in user's own profile."""

import uuid
from datetime import datetime

from fastapi import APIRouter, Request
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from qrza.core.errors import ApiError
from qrza.modules.auth.public import CurrentUser
from qrza.modules.users.service.profile import get_own_profile

router = APIRouter(tags=["users"])


class ProfileResponse(BaseModel):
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


@router.get("/me", response_model=ProfileResponse)
async def me(user: CurrentUser, request: Request) -> ProfileResponse:
    sessions: async_sessionmaker[AsyncSession] = request.app.state.session_factory
    profile = await get_own_profile(sessions, user.user_id)
    if profile is None:  # pragma: no cover - require_user has just read the same row
        raise ApiError(401, "unauthenticated")
    return ProfileResponse(
        id=profile.id,
        email=profile.email,
        email_verified_at=profile.email_verified_at,
        display_name=profile.display_name,
        phone_e164=profile.phone_e164,
        locale=profile.locale,
        onboarding_completed_at=profile.onboarding_completed_at,
        last_active_workspace_id=profile.last_active_workspace_id,
        created_at=profile.created_at,
        updated_at=profile.updated_at,
    )
