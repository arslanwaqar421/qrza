"""The caller's push devices (migration 0018).

qrza_app deletes nothing: removing a device clears its token and sets
removed_at, and registering a new token reuses such a row first. Row-level
security shows each user only their own devices, and the one row holding a
token the caller presents (``app.push_token``) while it registers that token.
"""

import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from sqlalchemy import Row, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

_REMOVE = "SET expo_push_token = NULL, removed_at = now(), updated_at = now()"
_PRESENT = text("SELECT set_config('app.push_token', :token, true)")


@dataclass(frozen=True, slots=True)
class DeviceRow:
    id: uuid.UUID
    platform: str
    app_version: str
    created_at: datetime


@dataclass(frozen=True, slots=True)
class Target:
    id: uuid.UUID
    token: str


async def register(
    session: AsyncSession,
    *,
    token: str,
    platform: str,
    app_version: str,
    session_id: uuid.UUID,
) -> DeviceRow:
    """Add the token as the caller's device, or update it if it is already theirs.
    A token another account registered moves to the caller (the device signed in
    to this account since): that binding ends, so the other account's pushes
    stop going to the device, and the device answers to a new id. A new token
    takes over one of the caller's removed rows, under a new id, when they have
    one, so their rows stay bounded."""
    values = {"sid": session_id, "token": token, "platform": platform, "version": app_version}
    await session.execute(_PRESENT, {"token": token})
    row = (
        await session.execute(
            text(
                "UPDATE push_devices SET created_at = CASE WHEN user_id = app.current_user_id()"
                " THEN created_at ELSE now() END, id = CASE WHEN user_id = app.current_user_id()"
                " THEN id ELSE gen_random_uuid() END, user_id = app.current_user_id(),"
                " session_id = :sid, platform = :platform, app_version = :version,"
                " updated_at = now() WHERE expo_push_token = :token"
                " RETURNING id, platform, app_version, created_at"
            ),
            values,
        )
    ).first()
    if row is None:
        row = await _reuse_removed(session, values)
    if row is None:
        # Also covers a concurrent registration of the same token.
        row = (
            await session.execute(
                text(
                    "INSERT INTO push_devices (user_id, session_id, expo_push_token, platform,"
                    " app_version) VALUES (app.current_user_id(), :sid, :token, :platform,"
                    " :version) ON CONFLICT (expo_push_token) DO UPDATE SET"
                    " user_id = EXCLUDED.user_id, session_id = EXCLUDED.session_id,"
                    " platform = EXCLUDED.platform, app_version = EXCLUDED.app_version,"
                    " updated_at = now(),"
                    " id = CASE WHEN push_devices.user_id = EXCLUDED.user_id"
                    " THEN push_devices.id ELSE gen_random_uuid() END,"
                    " created_at = CASE WHEN push_devices.user_id = EXCLUDED.user_id"
                    " THEN push_devices.created_at ELSE now() END"
                    " RETURNING id, platform, app_version, created_at"
                ),
                values,
            )
        ).one()
    await session.execute(_PRESENT, {"token": ""})
    return DeviceRow(row.id, row.platform, row.app_version, row.created_at)


async def _reuse_removed(session: AsyncSession, values: dict[str, object]) -> Row[Any] | None:
    """Put the token on one of the caller's removed rows; None if they have none
    free (or the token was registered meanwhile, which the insert then handles)."""
    try:
        async with session.begin_nested():
            result = await session.execute(
                text(
                    "UPDATE push_devices SET id = gen_random_uuid(), session_id = :sid,"
                    " expo_push_token = :token, platform = :platform, app_version = :version,"
                    " created_at = now(), updated_at = now(), removed_at = NULL"
                    " WHERE id = (SELECT id FROM push_devices"
                    " WHERE user_id = app.current_user_id() AND removed_at IS NOT NULL"
                    " ORDER BY removed_at, id LIMIT 1 FOR UPDATE SKIP LOCKED)"
                    " RETURNING id, platform, app_version, created_at"
                ),
                values,
            )
            return result.first()
    except IntegrityError:
        return None


async def keep_newest(session: AsyncSession, keep: int) -> None:
    """Remove the caller's devices past the ``keep`` most recently registered."""
    await session.execute(
        text(
            f"UPDATE push_devices {_REMOVE} WHERE id IN (SELECT id FROM push_devices"  # noqa: S608
            " WHERE user_id = app.current_user_id() AND removed_at IS NULL"
            " ORDER BY updated_at DESC, id DESC OFFSET :keep)"
        ),
        {"keep": keep},
    )


async def remove(session: AsyncSession, device_id: uuid.UUID) -> bool:
    """False if the caller has no such live device."""
    result = await session.execute(
        text(
            f"UPDATE push_devices {_REMOVE}"
            " WHERE id = :id AND user_id = app.current_user_id() AND removed_at IS NULL"
            " RETURNING id"
        ),
        {"id": device_id},
    )
    return result.first() is not None


async def targets(session: AsyncSession, limit: int) -> list[Target]:
    """The caller's live devices whose sign-in is still live (not revoked, not
    expired), most recently registered first."""
    result = await session.execute(
        text(
            "SELECT d.id, d.expo_push_token FROM push_devices d"
            " JOIN auth_sessions s ON s.id = d.session_id AND s.user_id = d.user_id"
            " AND s.revoked_at IS NULL AND s.expires_at > now()"
            " WHERE d.user_id = app.current_user_id() AND d.removed_at IS NULL"
            " ORDER BY d.updated_at DESC, d.id DESC LIMIT :limit"
        ),
        {"limit": limit},
    )
    return [Target(r.id, r.expo_push_token) for r in result]


async def remove_targets(session: AsyncSession, gone: Sequence[Target]) -> None:
    """Remove each device that still holds the token Expo no longer knows."""
    if not gone:
        return
    await session.execute(
        text(
            f"UPDATE push_devices {_REMOVE}"
            " WHERE id = :id AND expo_push_token = :token AND user_id = app.current_user_id()"
        ),
        [{"id": t.id, "token": t.token} for t in gone],
    )
