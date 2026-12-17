"""Row-level security on the identity and tenancy tables (DB design sections 3 and 9)."""

import hashlib
import secrets
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from sqlalchemy import Row, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from qrza.core.db import TenantContext, tenant_session

pytestmark = pytest.mark.integration

Sessions = async_sessionmaker[AsyncSession]

IDENTITY_TABLES = (
    "users",
    "auth_identities",
    "auth_sessions",
    "auth_tokens",
    "workspaces",
    "workspace_members",
    "workspace_invitations",
    "ownership_transfers",
)


async def run(
    sessions: Sessions,
    sql: str,
    user: uuid.UUID | None = None,
    workspace: uuid.UUID | None = None,
    **params: Any,
) -> list[Row[Any]]:
    async with tenant_session(sessions, TenantContext(user_id=user, workspace_id=workspace)) as s:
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
    sessions: Sessions, workspace: uuid.UUID, by: uuid.UUID, user: uuid.UUID, role: str
) -> None:
    async with tenant_session(sessions, TenantContext(user_id=by, workspace_id=workspace)) as s:
        await s.execute(
            text(
                "INSERT INTO workspace_members (workspace_id, user_id, role, joined_via,"
                " invited_by) VALUES (:ws, :user, :role, 'direct', :by)"
            ),
            {"ws": workspace, "user": user, "role": role, "by": by},
        )


async def test_every_qrza_table_forces_rls_and_forbids_delete(app_engine: AsyncEngine) -> None:
    async with app_engine.connect() as conn:
        rows = (
            await conn.execute(
                text(
                    "SELECT c.relname, c.relrowsecurity, c.relforcerowsecurity,"
                    " (SELECT count(*) FROM pg_policies p"
                    "   WHERE p.schemaname = 'qrza' AND p.tablename = c.relname) AS policies,"
                    " has_table_privilege('qrza_app', c.oid, 'DELETE') AS can_delete,"
                    " has_table_privilege('qrza_app', c.oid, 'TRUNCATE') AS can_truncate"
                    " FROM pg_class c WHERE c.relnamespace = 'qrza'::regnamespace"
                    " AND c.relkind = 'r' AND c.relname <> 'alembic_version'"
                )
            )
        ).all()
    assert {row.relname for row in rows} >= set(IDENTITY_TABLES)
    for row in rows:
        assert row.relrowsecurity and row.relforcerowsecurity, row.relname
        assert row.policies >= 1, row.relname
        assert not row.can_delete and not row.can_truncate, row.relname


async def test_nothing_is_visible_without_context(app_sessions: Sessions) -> None:
    owner = await make_user(app_sessions)
    await make_workspace(app_sessions, owner)
    for table in IDENTITY_TABLES:
        rows = await run(app_sessions, f"SELECT count(*) FROM {table}")  # noqa: S608
        assert rows[0][0] == 0, table


async def test_a_user_row_can_only_be_created_for_yourself(app_sessions: Sessions) -> None:
    with pytest.raises(DBAPIError, match="row-level security"):
        await run(
            app_sessions,
            "INSERT INTO users (id, display_name) VALUES (:id, 'Mallory')",
            user=uuid.uuid4(),
            id=uuid.uuid4(),
        )


async def test_password_hash_is_only_readable_through_the_login_lookup(
    app_sessions: Sessions,
) -> None:
    fake_hash = "$argon2id$fake"
    user = await make_user(app_sessions, fake_hash)
    with pytest.raises(DBAPIError, match="permission denied"):
        await run(
            app_sessions, "SELECT password_hash FROM users WHERE id = :id", user=user, id=user
        )
    rows = await run(
        app_sessions,
        "SELECT * FROM app.auth_user_for_login(:email)",
        email=f"{user}@EXAMPLE.test",
    )
    assert [(row.id, row.password_hash) for row in rows] == [(user, fake_hash)]


async def test_profiles_are_visible_only_to_people_who_share_a_workspace(
    app_sessions: Sessions,
) -> None:
    alice, bilal = await make_user(app_sessions), await make_user(app_sessions)
    sql = "SELECT id FROM users WHERE id = :id"
    assert await run(app_sessions, sql, user=alice, id=bilal) == []
    workspace = await make_workspace(app_sessions, alice)
    await add_member(app_sessions, workspace, alice, bilal, "member")
    assert len(await run(app_sessions, sql, user=alice, id=bilal)) == 1
    assert len(await run(app_sessions, sql, user=bilal, id=alice)) == 1


async def test_a_user_cannot_update_someone_elses_profile(app_sessions: Sessions) -> None:
    alice, bilal = await make_user(app_sessions), await make_user(app_sessions)
    workspace = await make_workspace(app_sessions, alice)
    await add_member(app_sessions, workspace, alice, bilal, "member")
    await run(
        app_sessions,
        "UPDATE users SET display_name = 'Hacked' WHERE id = :id",
        user=bilal,
        id=alice,
    )
    rows = await run(
        app_sessions, "SELECT display_name FROM users WHERE id = :id", user=alice, id=alice
    )
    assert rows[0].display_name == "Test User"


async def test_members_of_one_workspace_cannot_see_another(app_sessions: Sessions) -> None:
    alice, bilal = await make_user(app_sessions), await make_user(app_sessions)
    alices = await make_workspace(app_sessions, alice)
    bilals = await make_workspace(app_sessions, bilal)
    sql = "SELECT user_id FROM workspace_members WHERE workspace_id = :ws"
    # Pointing the context at a workspace you don't belong to shows nothing.
    assert await run(app_sessions, sql, user=bilal, workspace=alices, ws=alices) == []
    assert await run(app_sessions, "SELECT id FROM workspaces", user=bilal) == [(bilals,)]
    assert await run(app_sessions, sql, user=alice, workspace=alices, ws=alices) == [(alice,)]


async def test_workspace_needs_exactly_one_owner_at_commit(app_sessions: Sessions) -> None:
    alice = await make_user(app_sessions)
    with pytest.raises(DBAPIError, match="exactly one active owner"):
        await run(
            app_sessions,
            "INSERT INTO workspaces (id, type, name, owner_user_id, created_by)"
            " VALUES (:id, 'organization', 'No owner', :me, :me)",
            user=alice,
            id=uuid.uuid4(),
            me=alice,
        )


async def test_you_cannot_create_a_workspace_in_someone_elses_name(
    app_sessions: Sessions,
) -> None:
    alice, mallory = await make_user(app_sessions), await make_user(app_sessions)
    with pytest.raises(DBAPIError, match="row-level security"):
        await run(
            app_sessions,
            "INSERT INTO workspaces (id, type, name, owner_user_id, created_by, personal_owner_id)"
            " VALUES (:id, 'personal', 'Personal', :me, :me, :victim)",
            user=mallory,
            id=uuid.uuid4(),
            me=mallory,
            victim=alice,
        )


async def test_you_cannot_make_yourself_owner_of_an_existing_workspace(
    app_sessions: Sessions,
) -> None:
    alice, mallory = await make_user(app_sessions), await make_user(app_sessions)
    workspace = await make_workspace(app_sessions, alice)
    with pytest.raises(DBAPIError, match="row-level security"):
        await run(
            app_sessions,
            "INSERT INTO workspace_members (workspace_id, user_id, role, joined_via)"
            " VALUES (:ws, :me, 'owner', 'created')",
            user=mallory,
            workspace=workspace,
            ws=workspace,
            me=mallory,
        )


async def test_a_member_cannot_add_members_or_promote_themselves(app_sessions: Sessions) -> None:
    alice, bilal, carol = [await make_user(app_sessions) for _ in range(3)]
    workspace = await make_workspace(app_sessions, alice)
    await add_member(app_sessions, workspace, alice, bilal, "member")
    with pytest.raises(DBAPIError, match="row-level security"):
        await add_member(app_sessions, workspace, bilal, carol, "member")
    with pytest.raises(DBAPIError):
        await run(
            app_sessions,
            "UPDATE workspace_members SET role = 'admin' WHERE user_id = :me",
            user=bilal,
            workspace=workspace,
            me=bilal,
        )
    with pytest.raises(DBAPIError, match="role"):
        await run(
            app_sessions,
            "UPDATE workspace_members SET role = 'admin', status = 'left', left_at = now()"
            " WHERE user_id = :me",
            user=bilal,
            workspace=workspace,
            me=bilal,
        )
    renamed = await run(
        app_sessions,
        "UPDATE workspaces SET name = 'Mine now' WHERE id = :ws RETURNING id",
        user=bilal,
        workspace=workspace,
        ws=workspace,
    )
    assert renamed == []


async def test_a_member_can_leave(app_sessions: Sessions) -> None:
    alice, bilal = await make_user(app_sessions), await make_user(app_sessions)
    workspace = await make_workspace(app_sessions, alice)
    await add_member(app_sessions, workspace, alice, bilal, "viewer")
    await run(
        app_sessions,
        "UPDATE workspace_members SET status = 'left', left_at = now() WHERE user_id = :me",
        user=bilal,
        workspace=workspace,
        me=bilal,
    )
    rows = await run(
        app_sessions,
        "SELECT status FROM workspace_members WHERE user_id = :id",
        user=alice,
        workspace=workspace,
        id=bilal,
    )
    assert rows[0].status == "left"


async def test_an_admin_cannot_touch_the_owner_or_grant_ownership(
    app_sessions: Sessions,
) -> None:
    alice, adnan, carol = [await make_user(app_sessions) for _ in range(3)]
    workspace = await make_workspace(app_sessions, alice)
    await add_member(app_sessions, workspace, alice, adnan, "admin")
    await add_member(app_sessions, workspace, adnan, carol, "member")
    demoted = await run(
        app_sessions,
        "UPDATE workspace_members SET role = 'viewer' WHERE user_id = :owner RETURNING user_id",
        user=adnan,
        workspace=workspace,
        owner=alice,
    )
    assert demoted == []
    with pytest.raises(DBAPIError):
        await run(
            app_sessions,
            "UPDATE workspace_members SET role = 'owner' WHERE user_id = :id",
            user=adnan,
            workspace=workspace,
            id=carol,
        )


async def test_the_owner_cannot_simply_leave(app_sessions: Sessions) -> None:
    alice = await make_user(app_sessions)
    workspace = await make_workspace(app_sessions, alice)
    with pytest.raises(DBAPIError, match="exactly one active owner"):
        await run(
            app_sessions,
            "UPDATE workspace_members SET status = 'left', left_at = now() WHERE user_id = :me",
            user=alice,
            workspace=workspace,
            me=alice,
        )


async def test_refresh_lookup_finds_current_and_previous_tokens(app_sessions: Sessions) -> None:
    alice = await make_user(app_sessions)
    old, new = secrets.token_bytes(32), secrets.token_bytes(32)
    session_id = uuid.uuid4()
    await run(
        app_sessions,
        "INSERT INTO auth_sessions (id, user_id, family_id, refresh_token_hash, expires_at)"
        " VALUES (:id, :user_id, :id, :hash, :expires)",
        user=alice,
        id=session_id,
        user_id=alice,
        hash=hashlib.sha256(old).digest(),
        expires=datetime.now(UTC) + timedelta(days=90),
    )
    await run(
        app_sessions,
        "UPDATE auth_sessions SET previous_token_hash = refresh_token_hash,"
        " refresh_token_hash = :new WHERE id = :id",
        user=alice,
        id=session_id,
        new=hashlib.sha256(new).digest(),
    )
    lookup = "SELECT id, user_id, is_current FROM app.auth_session_for_refresh(:hash)"
    assert await run(app_sessions, lookup, hash=hashlib.sha256(new).digest()) == [
        (session_id, alice, True)
    ]
    assert await run(app_sessions, lookup, hash=hashlib.sha256(old).digest()) == [
        (session_id, alice, False)
    ]
    other = await make_user(app_sessions)
    assert await run(app_sessions, "SELECT id FROM auth_sessions", user=other) == []


async def test_the_app_role_cannot_delete(app_sessions: Sessions) -> None:
    alice = await make_user(app_sessions)
    with pytest.raises(DBAPIError, match="permission denied"):
        await run(app_sessions, "DELETE FROM users WHERE id = :id", user=alice, id=alice)
