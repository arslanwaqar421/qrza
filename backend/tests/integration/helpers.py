"""Shared setup for the row-level security tests. Assertions always run as qrza_app."""

import uuid
from typing import Any

from sqlalchemy import Row, text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from qrza.core.db import TenantContext, tenant_session

Sessions = async_sessionmaker[AsyncSession]


async def run(
    sessions: Sessions,
    sql: str,
    user: uuid.UUID | None = None,
    workspace: uuid.UUID | None = None,
    oversight: bool = False,
    **params: Any,
) -> list[Row[Any]]:
    context = TenantContext(user_id=user, workspace_id=workspace, oversight=oversight)
    async with tenant_session(sessions, context) as s:
        result = await s.execute(text(sql), params)
        return list(result.all()) if result.returns_rows else []


async def make_user(sessions: Sessions, password_hash: str | None = None) -> uuid.UUID:
    user_id = uuid.uuid4()
    await run(
        sessions,
        "INSERT INTO users (id, email, display_name, password_hash)"
        " VALUES (:id, :email, 'Test User', :hash)",
        user=user_id,
        id=user_id,
        email=f"{user_id}@example.test",
        hash=password_hash,
    )
    return user_id


async def make_workspace(sessions: Sessions, owner: uuid.UUID) -> uuid.UUID:
    workspace_id = uuid.uuid4()
    async with tenant_session(sessions, TenantContext(user_id=owner)) as s:
        await s.execute(
            text(
                "INSERT INTO workspaces (id, type, name, owner_user_id, created_by)"
                " VALUES (:id, 'organization', 'Flat 4B', :owner, :owner)"
            ),
            {"id": workspace_id, "owner": owner},
        )
        await s.execute(
            text(
                "INSERT INTO workspace_members (workspace_id, user_id, role, joined_via)"
                " VALUES (:ws, :owner, 'owner', 'created')"
            ),
            {"ws": workspace_id, "owner": owner},
        )
    return workspace_id


async def add_member(
    seed: AsyncEngine, workspace: uuid.UUID, by: uuid.UUID, user: uuid.UUID, role: str
) -> None:
    """Stand-in for invitation acceptance, which comes with its own feature."""
    async with seed.begin() as conn:
        await conn.execute(
            text(
                "INSERT INTO qrza.workspace_members (workspace_id, user_id, role, joined_via,"
                " invited_by) VALUES (:ws, :user, :role, 'email_invitation', :by)"
            ),
            {"ws": workspace, "user": user, "role": role, "by": by},
        )


async def make_group(
    sessions: Sessions, workspace: uuid.UUID, creator: uuid.UUID, name: str = "Trip"
) -> uuid.UUID:
    """Create a group and add its creator, the way the API will."""
    group_id = uuid.uuid4()
    await run(
        sessions,
        "INSERT INTO groups (id, workspace_id, name, created_by) VALUES (:id, :ws, :name, :me)",
        user=creator,
        workspace=workspace,
        id=group_id,
        ws=workspace,
        name=name,
        me=creator,
    )
    await run(
        sessions,
        "INSERT INTO group_participants (workspace_id, group_id, user_id, participant_type,"
        " added_by, joined_via) VALUES (:ws, :g, :me, 'member', :me, 'creator')",
        user=creator,
        workspace=workspace,
        ws=workspace,
        g=group_id,
        me=creator,
    )
    return group_id


async def add_participant(
    sessions: Sessions, by: uuid.UUID, workspace: uuid.UUID, group: uuid.UUID, who: uuid.UUID
) -> None:
    await run(
        sessions,
        "INSERT INTO group_participants (workspace_id, group_id, user_id, participant_type,"
        " added_by, joined_via) VALUES (:ws, :g, :who, 'member', :by, 'direct')",
        user=by,
        workspace=workspace,
        ws=workspace,
        g=group,
        who=who,
        by=by,
    )
