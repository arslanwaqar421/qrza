"""What each picture belongs to (migration 0058): the caller's own users row, the
workspace in context or a group in it. Row-level security and the tables' guards
decide who may change it, and ``guard_picture`` that the file is the caller's own
checked upload for that purpose."""

import uuid

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession


async def set_avatar(session: AsyncSession, file_id: uuid.UUID | None) -> None:
    await session.execute(
        text("UPDATE users SET avatar_file_id = :file WHERE id = app.current_user_id()"),
        {"file": file_id},
    )


async def set_logo(session: AsyncSession, file_id: uuid.UUID | None) -> None:
    """Does nothing when it is the logo already, so the version stays."""
    await session.execute(
        text(
            "UPDATE workspaces SET logo_file_id = :file WHERE id = app.current_workspace()"
            " AND logo_file_id IS DISTINCT FROM CAST(:file AS uuid)"
        ),
        {"file": file_id},
    )


async def set_group_image(
    session: AsyncSession, group_id: uuid.UUID, file_id: uuid.UUID | None
) -> None:
    """Does nothing when it is the group's image already, so the version stays."""
    await session.execute(
        text(
            "UPDATE groups SET image_file_id = :file"
            " WHERE id = :g AND workspace_id = app.current_workspace()"
            " AND image_file_id IS DISTINCT FROM CAST(:file AS uuid)"
        ),
        {"g": group_id, "file": file_id},
    )


async def can_see(session: AsyncSession, file_id: uuid.UUID) -> bool:
    found = await session.execute(text("SELECT app.can_see_picture(:file)"), {"file": file_id})
    return bool(found.scalar_one())
