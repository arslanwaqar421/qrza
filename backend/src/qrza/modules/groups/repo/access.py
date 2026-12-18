"""Who the caller is in the current workspace, as the policies decide it."""

import uuid

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession


async def member_role(session: AsyncSession) -> str | None:
    """The caller's role while an active member of the current workspace."""
    role = (
        await session.execute(text("SELECT app.member_role(app.current_workspace())"))
    ).scalar_one_or_none()
    return str(role) if role is not None else None


async def takes_part_in(session: AsyncSession, group_id: uuid.UUID) -> bool:
    """The caller is an active participant of the group, in the current workspace."""
    found = (
        await session.execute(text("SELECT app.is_group_participant(:g)"), {"g": group_id})
    ).scalar_one()
    return bool(found)


async def takes_part_anywhere(session: AsyncSession) -> bool:
    """The caller is an active participant of some group of the current workspace."""
    found = (await session.execute(text("SELECT app.participates_in_workspace()"))).scalar_one()
    return bool(found)


async def group_is_writable(session: AsyncSession, group_id: uuid.UUID) -> bool:
    """The group and its workspace are both still active."""
    found = (
        await session.execute(text("SELECT app.group_is_writable(:g)"), {"g": group_id})
    ).scalar_one()
    return bool(found)


async def oversight_allowed(session: AsyncSession) -> bool:
    """The current workspace's Owner has turned oversight on."""
    found = (await session.execute(text("SELECT app.oversight_allowed()"))).scalar_one()
    return bool(found)
