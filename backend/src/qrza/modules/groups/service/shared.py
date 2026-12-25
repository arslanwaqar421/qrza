"""The groups someone is a guest of: how they find their way back to them.

A guest is no member of the group's workspace, so no workspace list shows it.
"""

import uuid

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from qrza.core.db import TenantContext, tenant_session
from qrza.core.paging import CURSOR_PAGE_MAX, cursor_page, read_cursor
from qrza.modules.groups.domain.model import Page, SharedGroup
from qrza.modules.groups.repo import shared as repo


async def list_shared_groups(
    sessions: async_sessionmaker[AsyncSession], user_id: uuid.UUID, page: Page
) -> tuple[list[SharedGroup], str | None]:
    """A page of the groups the caller is a guest of, last joined first, with the
    caller's own net in each, and the next page's cursor. A cursor this list did
    not give out is a 400."""
    after = read_cursor(page.cursor, repo.LIST_KEY)
    async with tenant_session(sessions, TenantContext(user_id=user_id)) as session:
        rows = await repo.list_mine(session, page.limit + 1, after)
    found, following = cursor_page(rows, page.limit, repo.list_key)
    return [
        SharedGroup(
            workspace_id=row.workspace_id,
            workspace_name=row.workspace_name,
            workspace_status=row.workspace_status,
            currency=row.currency,
            settlement_policy=row.settlement_policy,
            group_id=row.group_id,
            group_name=row.group_name,
            group_status=row.group_status,
            shared_by=row.shared_by,
            joined_at=row.joined_at,
            net=row.net,
        )
        for row in found
    ], following


async def shared_groups_of(
    sessions: async_sessionmaker[AsyncSession], user_id: uuid.UUID
) -> list[SharedGroup]:
    """Every group the caller is a guest of, last joined first."""
    found, cursor = await list_shared_groups(sessions, user_id, Page(CURSOR_PAGE_MAX))
    while cursor is not None:
        more, cursor = await list_shared_groups(sessions, user_id, Page(CURSOR_PAGE_MAX, cursor))
        found += more
    return found
