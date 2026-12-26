"""/api/v1/me: the signed-in user's own profile and workspaces (API spec 5.2).

GET and PATCH /me answer the profile. PATCH changes only the fields sent:
display name, phone (E.164, ``null`` clears it) and locale. The phone is
display-only and not unique until phone verification exists (two accounts may
show the same number; nobody can claim a number first or learn whether one has
an account), and phone changes have their own hourly limit.
PUT /me/active-workspace remembers the workspace to open next time; a workspace
the caller is not an active member of is 404, whether or not it exists. POST
/me/onboarding/complete stamps onboarding as done (a repeat keeps the first
time). GET /me/workspaces pages the caller's workspaces with their role, unread
notification count and which one they last opened. POST /me/deactivate (202) ends
the caller's own account until they reactivate it (409 ``open_balances`` first).
POST /me/deletion-request (202 ``{deletion_at}``) ends it for good in 30 days unless
they sign in and cancel (``POST /auth/cancel-deletion``); it needs a sign-in in the
last five minutes, no open balances and no active organization workspace owned.
Writes are rate limited per user; answers are never cached.
"""

import re
import unicodedata
import uuid
from datetime import datetime
from typing import Annotated, Literal, Self

from fastapi import APIRouter, Depends, Request, Response, status
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from qrza.core.errors import ApiError
from qrza.core.mail import Mailer
from qrza.core.paging import CURSOR_PAGE_DEFAULT, PageCursor, PageLimit
from qrza.core.rate_limit import RateRule, enforce
from qrza.modules.auth.public import (
    AccountNotActiveError,
    CurrentUser,
    OpenBalancesError,
    OwnsActiveWorkspaceError,
    ReauthenticationRequiredError,
    deactivate,
    get_own_profile,
    mailer,
    request_deletion,
)
from qrza.modules.notifications.public import unread_counts
from qrza.modules.tenancy.public import list_workspaces
from qrza.modules.users.domain.errors import WorkspaceNotFoundError
from qrza.modules.users.domain.model import ProfileChanges
from qrza.modules.users.service import profile as profile_service

router = APIRouter(tags=["users"])

DISPLAY_NAME_MAX = 60
_E164 = re.compile(r"^\+[1-9][0-9]{7,14}$")
NO_STORE = "private, no-store"

# Per minute, per user, except phone changes (per hour).
PROFILE_UPDATE_PER_USER = 30
PHONE_CHANGE_PER_USER_HOURLY = 5
ACTIVE_WORKSPACE_PER_USER = 60
ONBOARDING_PER_USER = 10
DEACTIVATE_PER_USER = 5
DELETION_REQUESTS_PER_USER = 5
HOUR_SECONDS = 3600


async def _sessions(request: Request) -> async_sessionmaker[AsyncSession]:
    factory: async_sessionmaker[AsyncSession] = request.app.state.session_factory
    return factory


Sessions = Annotated[async_sessionmaker[AsyncSession], Depends(_sessions)]


async def _limit(request: Request, rules: list[RateRule]) -> None:
    redis: Redis = request.app.state.redis
    await enforce(redis, rules)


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
    avatar_id: uuid.UUID | None  # GET /pictures/{avatar_id}


class UpdateProfileRequest(BaseModel):
    """Only the fields sent change; ``phone_e164: null`` clears the phone."""

    model_config = ConfigDict(extra="forbid")

    display_name: str | None = Field(default=None, min_length=1, max_length=DISPLAY_NAME_MAX)
    phone_e164: str | None = Field(default=None, max_length=16)
    locale: Literal["en", "ur"] | None = None

    @field_validator("display_name", mode="before")
    @classmethod
    def _clean_name(cls, value: object) -> object:
        if not isinstance(value, str):
            return value
        value = value.strip()
        if any(unicodedata.category(ch).startswith("C") for ch in value):
            raise ValueError("must not contain control characters")
        return value

    @field_validator("phone_e164", mode="before")
    @classmethod
    def _e164(cls, value: object) -> object:
        if isinstance(value, str):
            value = value.strip()
            if not _E164.fullmatch(value):
                raise ValueError("must be an E.164 number such as +923001234567")
        return value

    @model_validator(mode="after")
    def _something_to_change(self) -> Self:
        if not self.model_fields_set:
            raise ValueError("send at least one field to change")
        for required in ("display_name", "locale"):
            if required in self.model_fields_set and getattr(self, required) is None:
                raise ValueError(f"{required} cannot be null")
        return self


class ActiveWorkspaceRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    workspace_id: uuid.UUID


class DeletionRequestedResponse(BaseModel):
    deletion_at: datetime


class MyWorkspace(BaseModel):
    id: uuid.UUID
    type: Literal["personal", "organization"]
    name: str
    base_currency: str
    status: Literal["active", "archived"]
    role: Literal["owner", "admin", "member", "viewer"]
    unread_count: int
    unread_more: bool
    logo_id: uuid.UUID | None
    last_active: bool


class MyWorkspaceListResponse(BaseModel):
    data: list[MyWorkspace]
    next_cursor: str | None


async def _profile(
    sessions: async_sessionmaker[AsyncSession], user_id: uuid.UUID
) -> ProfileResponse:
    profile = await get_own_profile(sessions, user_id)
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
        avatar_id=profile.avatar_id,
    )


@router.get("/me", response_model=ProfileResponse)
async def me(user: CurrentUser, sessions: Sessions, response: Response) -> ProfileResponse:
    response.headers["Cache-Control"] = NO_STORE
    return await _profile(sessions, user.user_id)


@router.patch("/me", response_model=ProfileResponse)
async def update_me(
    body: UpdateProfileRequest,
    user: CurrentUser,
    sessions: Sessions,
    request: Request,
    response: Response,
) -> ProfileResponse:
    rules = [RateRule("profile_update:user", str(user.user_id), PROFILE_UPDATE_PER_USER)]
    if "phone_e164" in body.model_fields_set:
        rules.append(
            RateRule(
                "phone_change:user:hour",
                str(user.user_id),
                PHONE_CHANGE_PER_USER_HOURLY,
                window_seconds=HOUR_SECONDS,
            )
        )
    await _limit(request, rules)
    changes = ProfileChanges(
        given=frozenset(body.model_fields_set),
        display_name=body.display_name,
        phone_e164=body.phone_e164,
        locale=body.locale,
    )
    await profile_service.update_profile(sessions, user.user_id, changes)
    response.headers["Cache-Control"] = NO_STORE
    return await _profile(sessions, user.user_id)


@router.put("/me/active-workspace", status_code=status.HTTP_204_NO_CONTENT)
async def set_active_workspace(
    body: ActiveWorkspaceRequest, user: CurrentUser, sessions: Sessions, request: Request
) -> Response:
    await _limit(
        request, [RateRule("active_workspace:user", str(user.user_id), ACTIVE_WORKSPACE_PER_USER)]
    )
    try:
        await profile_service.set_active_workspace(sessions, user.user_id, body.workspace_id)
    except WorkspaceNotFoundError:
        raise ApiError(404, "not_found") from None
    return Response(status_code=status.HTTP_204_NO_CONTENT, headers={"Cache-Control": NO_STORE})


@router.post("/me/onboarding/complete", status_code=status.HTTP_204_NO_CONTENT)
async def complete_onboarding(user: CurrentUser, sessions: Sessions, request: Request) -> Response:
    await _limit(request, [RateRule("onboarding:user", str(user.user_id), ONBOARDING_PER_USER)])
    await profile_service.complete_onboarding(sessions, user.user_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT, headers={"Cache-Control": NO_STORE})


@router.post("/me/deactivate", status_code=status.HTTP_202_ACCEPTED)
async def deactivate_account(user: CurrentUser, sessions: Sessions, request: Request) -> Response:
    """Deactivate the caller's own account and end every session. They get it back by
    signing in and confirming (``POST /auth/reactivate``)."""
    await _limit(request, [RateRule("deactivate:user", str(user.user_id), DEACTIVATE_PER_USER)])
    try:
        await deactivate(sessions, user)
    except OpenBalancesError:
        raise ApiError(
            409,
            "open_balances",
            "Settle or cancel your open balances and pending settlements first.",
        ) from None
    except AccountNotActiveError:
        raise ApiError(409, "conflict", "This account cannot be deactivated.") from None
    return Response(status_code=status.HTTP_202_ACCEPTED, headers={"Cache-Control": NO_STORE})


@router.post(
    "/me/deletion-request",
    status_code=status.HTTP_202_ACCEPTED,
    response_model=DeletionRequestedResponse,
)
async def request_account_deletion(
    user: CurrentUser,
    sessions: Sessions,
    mail: Annotated[Mailer, Depends(mailer)],
    request: Request,
    response: Response,
) -> DeletionRequestedResponse:
    """Ask for the caller's own account to be deleted in 30 days and end every session."""
    await _limit(
        request, [RateRule("deletion:user", str(user.user_id), DELETION_REQUESTS_PER_USER)]
    )
    try:
        deletion_at = await request_deletion(sessions, mail, user)
    except ReauthenticationRequiredError:
        raise ApiError(
            403, "reauthentication_required", "Sign in again to delete your account."
        ) from None
    except OpenBalancesError:
        raise ApiError(
            409,
            "member_has_open_balances",
            "Settle or cancel your open balances and pending settlements first.",
        ) from None
    except OwnsActiveWorkspaceError:
        raise ApiError(
            409, "last_owner", "Transfer or archive the workspaces you own first."
        ) from None
    except AccountNotActiveError:
        raise ApiError(409, "conflict", "This account cannot be deleted.") from None
    response.headers["Cache-Control"] = NO_STORE
    return DeletionRequestedResponse(deletion_at=deletion_at)


@router.get("/me/workspaces", response_model=MyWorkspaceListResponse)
async def my_workspaces(
    user: CurrentUser,
    sessions: Sessions,
    response: Response,
    limit: PageLimit = CURSOR_PAGE_DEFAULT,
    cursor: PageCursor = None,
) -> MyWorkspaceListResponse:
    found, following = await list_workspaces(sessions, user.user_id, limit, cursor)
    counts = await unread_counts(sessions, user.user_id, [w.id for w in found])
    profile = await get_own_profile(sessions, user.user_id)
    last_active = profile.last_active_workspace_id if profile is not None else None
    response.headers["Cache-Control"] = NO_STORE
    return MyWorkspaceListResponse(
        data=[
            MyWorkspace(
                id=w.id,
                type=w.type,
                name=w.name,
                base_currency=w.base_currency,
                status=w.status,
                role=w.role,
                unread_count=counts.get(w.id, (0, False))[0],
                unread_more=counts.get(w.id, (0, False))[1],
                logo_id=w.logo_id,
                last_active=w.id == last_active,
            )
            for w in found
        ],
        next_cursor=following,
    )
