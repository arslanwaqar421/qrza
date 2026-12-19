"""Writes to the caller's own users row, under row-level security (``users_update``
lets a user change only their own row) and ``guard_user_update``, which also
checks that a remembered workspace is one the user is an active member of.
"""

import uuid
from collections.abc import Mapping

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

# The only columns PATCH /me may set, mapped to fixed SQL.
_UPDATABLE = {
    "display_name": "display_name = :display_name",
    "phone_e164": "phone_e164 = :phone_e164",
    "locale": "locale = :locale",
}
PHONE_TAKEN_CONSTRAINT = "users_phone_e164_key"


async def update_own(session: AsyncSession, values: Mapping[str, object]) -> None:
    """Set the named profile columns of the caller's row (names from ``_UPDATABLE`` only)."""
    assignments = ", ".join(_UPDATABLE[name] for name in values)
    await session.execute(
        text(f"UPDATE users SET {assignments} WHERE id = app.current_user_id()"),  # noqa: S608
        dict(values),
    )


async def is_active_member(session: AsyncSession, workspace_id: uuid.UUID) -> bool:
    found = (
        await session.execute(
            text("SELECT app.is_active_member(:ws, app.current_user_id())"), {"ws": workspace_id}
        )
    ).scalar_one()
    return bool(found)


async def set_last_active_workspace(session: AsyncSession, workspace_id: uuid.UUID) -> None:
    await session.execute(
        text("UPDATE users SET last_active_workspace_id = :ws WHERE id = app.current_user_id()"),
        {"ws": workspace_id},
    )


async def complete_onboarding(session: AsyncSession) -> None:
    """Stamp onboarding as done. ``guard_user_update`` keeps the first time on a
    repeat (qrza_app cannot read the column to filter on it)."""
    await session.execute(
        text("UPDATE users SET onboarding_completed_at = now() WHERE id = app.current_user_id()")
    )
