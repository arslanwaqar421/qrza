"""The signed-in user's push devices (API spec 11.1), each change in one
transaction with only the user in context.

Known limit: anyone who knows an Expo push token can register it to their own
account, which moves the device off the account that had it. That is how a
device that signs in to another account moves, and the token is not treated as
a secret that proves the device is the caller's; the app registers its token
again on every launch, so a device taken this way returns to its own account
the next time it is opened.
"""

import uuid

from qrza.core.db import TenantContext, tenant_session
from qrza.modules.notifications.domain.errors import PushDeviceNotFoundError
from qrza.modules.notifications.domain.model import MAX_PUSH_DEVICES, PushDevice
from qrza.modules.notifications.repo import devices as repo
from qrza.modules.notifications.service.notifications import Sessions


async def register(
    sessions: Sessions,
    user_id: uuid.UUID,
    session_id: uuid.UUID,
    *,
    token: str,
    platform: str,
    app_version: str,
) -> PushDevice:
    """Register (or refresh) a device for the sign-in ``session_id``; past the cap
    the least recently registered of the user's devices is removed."""
    async with tenant_session(sessions, TenantContext(user_id=user_id)) as session:
        row = await repo.register(
            session, token=token, platform=platform, app_version=app_version, session_id=session_id
        )
        await repo.keep_newest(session, MAX_PUSH_DEVICES)
    return PushDevice(row.id, row.platform, row.app_version, row.created_at)


async def remove(sessions: Sessions, user_id: uuid.UUID, device_id: uuid.UUID) -> None:
    """Someone else's device is not found, the same as one that does not exist."""
    async with tenant_session(sessions, TenantContext(user_id=user_id)) as session:
        if not await repo.remove(session, device_id):
            raise PushDeviceNotFoundError
