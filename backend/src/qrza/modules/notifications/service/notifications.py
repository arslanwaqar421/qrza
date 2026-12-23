"""The signed-in user's notification inbox and preferences (API spec 11.1).

Each use case opens one transaction with only the user in context: both tables
are the user's own across workspaces, and row-level security keeps every other
user's rows out of reach.
"""

import uuid
from collections.abc import Mapping, Sequence

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from qrza.core.db import TenantContext, tenant_session
from qrza.core.paging import cursor_page, read_cursor
from qrza.modules.notifications.domain.errors import NotificationNotFoundError
from qrza.modules.notifications.domain.model import (
    CHANNELS,
    MANDATORY,
    CategoryPreference,
    Notification,
    preference_matrix,
)
from qrza.modules.notifications.repo import notifications as repo

Sessions = async_sessionmaker[AsyncSession]


def _own(user_id: uuid.UUID) -> TenantContext:
    return TenantContext(user_id=user_id)


async def inbox(
    sessions: Sessions,
    user_id: uuid.UUID,
    *,
    unread_only: bool,
    workspace_id: uuid.UUID | None,
    limit: int,
    cursor: str | None = None,
) -> tuple[list[Notification], str | None]:
    """One page of the user's notifications, newest first, and the next page's
    cursor. A cursor this list did not give out is a 400."""
    after = read_cursor(cursor, repo.PAGE_KEY)
    async with tenant_session(sessions, _own(user_id)) as session:
        rows = await repo.page(
            session,
            unread_only=unread_only,
            workspace_id=workspace_id,
            limit=limit + 1,
            after=after,
        )
    found, following = cursor_page(rows, limit, repo.page_key)
    return [
        Notification(
            id=r.id,
            workspace_id=r.workspace_id,
            category=r.category,
            title=r.title,
            body=r.body,
            entity_type=r.entity_type,
            entity_id=r.entity_id,
            data=r.data,
            read_at=r.read_at,
            created_at=r.created_at,
        )
        for r in found
    ], following


# The unread count stops here; past it a client shows "99+".
UNREAD_COUNT_CAP = 99


async def unread_count(sessions: Sessions, user_id: uuid.UUID) -> tuple[int, bool]:
    """The unread count, at most UNREAD_COUNT_CAP, and whether there are more."""
    async with tenant_session(sessions, _own(user_id)) as session:
        found = await repo.unread_count(session, UNREAD_COUNT_CAP + 1)
    return min(found, UNREAD_COUNT_CAP), found > UNREAD_COUNT_CAP


async def unread_counts(
    sessions: Sessions, user_id: uuid.UUID, workspace_ids: Sequence[uuid.UUID]
) -> dict[uuid.UUID, tuple[int, bool]]:
    """Per workspace: its unread count, at most UNREAD_COUNT_CAP, and whether
    there are more."""
    if not workspace_ids:
        return {}
    async with tenant_session(sessions, _own(user_id)) as session:
        found = await repo.unread_counts_by_workspace(session, workspace_ids, UNREAD_COUNT_CAP + 1)
    return {ws: (min(n, UNREAD_COUNT_CAP), n > UNREAD_COUNT_CAP) for ws, n in found.items()}


async def mark_read(sessions: Sessions, user_id: uuid.UUID, notification_id: uuid.UUID) -> None:
    """Someone else's notification is not found, the same as one that does not exist."""
    async with tenant_session(sessions, _own(user_id)) as session:
        if not await repo.mark_read(session, notification_id):
            raise NotificationNotFoundError


async def mark_all_read(
    sessions: Sessions, user_id: uuid.UUID, workspace_id: uuid.UUID | None
) -> None:
    async with tenant_session(sessions, _own(user_id)) as session:
        await repo.mark_all_read(session, workspace_id)


async def preferences(sessions: Sessions, user_id: uuid.UUID) -> list[CategoryPreference]:
    async with tenant_session(sessions, _own(user_id)) as session:
        stored = await repo.preferences(session)
    return preference_matrix(stored)


async def replace_preferences(
    sessions: Sessions, user_id: uuid.UUID, wanted: Mapping[str, Mapping[str, bool]]
) -> list[CategoryPreference]:
    """Store the full matrix; what is given for a mandatory category is ignored."""
    choices = [
        (category, channel, channels[channel])
        for category, channels in wanted.items()
        if category not in MANDATORY
        for channel in CHANNELS
    ]
    async with tenant_session(sessions, _own(user_id)) as session:
        await repo.save_preferences(session, choices)
        stored = await repo.preferences(session)
    return preference_matrix(stored)
