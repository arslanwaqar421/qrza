"""The signed-in user's push devices (API spec 11.1), under /api/v1/me.

- ``POST /me/push-devices`` registers an Expo push token for this sign-in (201).
  The same token again updates the device; a token another account registered
  moves to the caller; past 10 devices the least recently registered goes.
- ``DELETE /me/push-devices/{id}`` removes one (404 for anyone else's).

Signing out removes the devices that sign-in registered, and a device gets no
pushes once its sign-in has expired. Answers are never cached; both writes are
rate limited per user, and registering also to 10 an hour.
"""

import uuid

from fastapi import APIRouter, Request, Response, status
from redis.asyncio import Redis

from qrza.core.errors import ApiError
from qrza.core.rate_limit import RateRule, enforce
from qrza.modules.auth.public import CurrentUser
from qrza.modules.notifications.api.schemas import PushDeviceRequest, PushDeviceResponse
from qrza.modules.notifications.domain.errors import NotificationError
from qrza.modules.notifications.service import devices
from qrza.modules.tenancy.public import Sessions

router = APIRouter(tags=["notifications"])  # mounted under /me by routes.py

# Per minute, per user (registering and removing).
DEVICE_WRITES_PER_USER = 30
# Per hour, per user: registrations only.
DEVICE_REGISTRATIONS_PER_USER_HOURLY = 10
HOUR_SECONDS = 3600

_NO_STORE = "private, no-store"


async def _limit(request: Request, user_id: uuid.UUID, *, registering: bool = False) -> None:
    redis: Redis = request.app.state.redis
    rules = [RateRule("push_device_write:user", str(user_id), DEVICE_WRITES_PER_USER)]
    if registering:
        rules.append(
            RateRule(
                "push_device_register:user:hour",
                str(user_id),
                DEVICE_REGISTRATIONS_PER_USER_HOURLY,
                window_seconds=HOUR_SECONDS,
            )
        )
    await enforce(redis, rules)


@router.post(
    "/push-devices", status_code=status.HTTP_201_CREATED, response_model=PushDeviceResponse
)
async def register_device(
    body: PushDeviceRequest,
    user: CurrentUser,
    sessions: Sessions,
    request: Request,
    response: Response,
) -> PushDeviceResponse:
    await _limit(request, user.user_id, registering=True)
    device = await devices.register(
        sessions,
        user.user_id,
        user.session_id,
        token=body.expo_push_token,
        platform=body.platform,
        app_version=body.app_version,
    )
    response.headers["Cache-Control"] = _NO_STORE
    return PushDeviceResponse.model_validate(device, from_attributes=True)


@router.delete("/push-devices/{device_id}", status_code=status.HTTP_204_NO_CONTENT)
async def remove_device(
    device_id: uuid.UUID, user: CurrentUser, sessions: Sessions, request: Request
) -> Response:
    await _limit(request, user.user_id)
    try:
        await devices.remove(sessions, user.user_id, device_id)
    except NotificationError as error:
        raise ApiError(error.status, error.code, str(error)) from None
    return Response(status_code=status.HTTP_204_NO_CONTENT, headers={"Cache-Control": _NO_STORE})
