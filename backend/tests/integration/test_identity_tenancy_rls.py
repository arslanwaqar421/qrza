"""Row-level security on the identity and tenancy tables (DB design sections 3 and 9)."""

import hashlib
import secrets
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from sqlalchemy import Row, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncEngine

from qrza.core.db import TenantContext, tenant_session

from .helpers import Sessions, add_member, make_user, make_workspace, run

pytestmark = pytest.mark.integration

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


async def update_member(
    sessions: Sessions, by: uuid.UUID, workspace: uuid.UUID, target: uuid.UUID, assignments: str
) -> list[Row[Any]]:
    return await run(
        sessions,
        f"UPDATE workspace_members SET {assignments}"  # noqa: S608
        " WHERE workspace_id = :ws AND user_id = :target RETURNING role, status",
        user=by,
        workspace=workspace,
        ws=workspace,
        target=target,
    )


async def member_status(
    sessions: Sessions, owner: uuid.UUID, workspace: uuid.UUID, target: uuid.UUID
) -> tuple[str, str]:
    rows = await run(
        sessions,
        "SELECT role, status FROM workspace_members WHERE workspace_id = :ws AND user_id = :id",
        user=owner,
        workspace=workspace,
        ws=workspace,
        id=target,
    )
    return rows[0].role, rows[0].status


LEAVE = "status = 'left', left_at = now()"
REMOVE = "status = 'removed', left_at = now()"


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
    app_sessions: Sessions, seed: AsyncEngine
) -> None:
    alice, bilal = await make_user(app_sessions), await make_user(app_sessions)
    sql = "SELECT id, display_name FROM users WHERE id = :id"
    assert await run(app_sessions, sql, user=alice, id=bilal) == []
    workspace = await make_workspace(app_sessions, alice)
    await add_member(seed, workspace, alice, bilal, "member")
    # Only inside the workspace they share, and only id and name.
    assert await run(app_sessions, sql, user=alice, id=bilal) == []
    assert len(await run(app_sessions, sql, user=alice, workspace=workspace, id=bilal)) == 1
    assert len(await run(app_sessions, sql, user=bilal, workspace=workspace, id=alice)) == 1
    with pytest.raises(DBAPIError, match="permission denied"):
        await run(app_sessions, "SELECT email FROM users WHERE id = :id", user=alice, id=alice)


async def test_your_own_profile_is_read_through_current_user_profile(
    app_sessions: Sessions,
) -> None:
    alice, bilal = await make_user(app_sessions), await make_user(app_sessions)
    rows = await run(app_sessions, "SELECT * FROM app.current_user_profile()", user=alice)
    assert [(r.id, r.email, r.token_version) for r in rows] == [(alice, f"{alice}@example.test", 1)]
    assert "password_hash" not in rows[0]._fields
    mine = "SELECT id FROM app.current_user_profile()"
    assert await run(app_sessions, mine, user=bilal) == [(bilal,)]
    assert await run(app_sessions, mine) == []


async def test_a_user_cannot_update_someone_elses_profile(
    app_sessions: Sessions, seed: AsyncEngine
) -> None:
    alice, bilal = await make_user(app_sessions), await make_user(app_sessions)
    workspace = await make_workspace(app_sessions, alice)
    await add_member(seed, workspace, alice, bilal, "member")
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


async def test_a_user_cannot_add_another_user_to_their_own_workspace(
    app_sessions: Sessions,
) -> None:
    alice, mallory = await make_user(app_sessions), await make_user(app_sessions)
    workspace = await make_workspace(app_sessions, mallory)
    with pytest.raises(DBAPIError, match="row-level security"):
        await run(
            app_sessions,
            "INSERT INTO workspace_members (workspace_id, user_id, role, joined_via, invited_by)"
            " VALUES (:ws, :victim, 'member', 'direct', :me)",
            user=mallory,
            workspace=workspace,
            ws=workspace,
            victim=alice,
            me=mallory,
        )
    # Had that worked, sharing a workspace would have exposed Alice's profile.
    assert (
        await run(
            app_sessions,
            "SELECT id FROM users WHERE id = :id",
            user=mallory,
            workspace=workspace,
            id=alice,
        )
        == []
    )


async def test_a_member_cannot_add_members_or_promote_themselves(
    app_sessions: Sessions, seed: AsyncEngine
) -> None:
    alice, bilal, carol = [await make_user(app_sessions) for _ in range(3)]
    workspace = await make_workspace(app_sessions, alice)
    await add_member(seed, workspace, alice, bilal, "member")
    with pytest.raises(DBAPIError, match="row-level security"):
        await run(
            app_sessions,
            "INSERT INTO workspace_members (workspace_id, user_id, role, joined_via)"
            " VALUES (:ws, :new, 'member', 'direct')",
            user=bilal,
            workspace=workspace,
            ws=workspace,
            new=carol,
        )
    with pytest.raises(DBAPIError, match="change this member's role"):
        await update_member(app_sessions, bilal, workspace, bilal, "role = 'admin'")
    with pytest.raises(DBAPIError, match="change this member's role"):
        await update_member(app_sessions, bilal, workspace, bilal, f"role = 'admin', {LEAVE}")
    # An upsert is held to the INSERT policy first, so it cannot reach existing rows.
    with pytest.raises(DBAPIError, match="row-level security"):
        await run(
            app_sessions,
            "INSERT INTO workspace_members (workspace_id, user_id, role, joined_via)"
            " VALUES (:ws, :me, 'member', 'direct')"
            " ON CONFLICT (workspace_id, user_id) DO UPDATE SET role = 'admin'",
            user=bilal,
            workspace=workspace,
            ws=workspace,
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


async def test_a_member_can_leave(app_sessions: Sessions, seed: AsyncEngine) -> None:
    alice, bilal = await make_user(app_sessions), await make_user(app_sessions)
    workspace = await make_workspace(app_sessions, alice)
    await add_member(seed, workspace, alice, bilal, "viewer")
    await update_member(app_sessions, bilal, workspace, bilal, LEAVE)
    assert await member_status(app_sessions, alice, workspace, bilal) == ("viewer", "left")


async def test_a_leaving_member_cannot_rewrite_how_they_joined(
    app_sessions: Sessions, seed: AsyncEngine
) -> None:
    alice, bilal = await make_user(app_sessions), await make_user(app_sessions)
    workspace = await make_workspace(app_sessions, alice)
    await add_member(seed, workspace, alice, bilal, "member")
    for change in (
        "joined_via = 'created'",
        "invited_by = NULL",
        "joined_at = now() - interval '1 year'",
    ):
        with pytest.raises(DBAPIError, match="membership history cannot be changed"):
            await update_member(app_sessions, bilal, workspace, bilal, f"{change}, {LEAVE}")


async def test_an_ended_membership_cannot_be_reactivated(
    app_sessions: Sessions, seed: AsyncEngine
) -> None:
    alice, adnan, bilal, carol = [await make_user(app_sessions) for _ in range(4)]
    workspace = await make_workspace(app_sessions, alice)
    for user, role in ((adnan, "admin"), (bilal, "member"), (carol, "member")):
        await add_member(seed, workspace, alice, user, role)
    await update_member(app_sessions, bilal, workspace, bilal, LEAVE)
    await update_member(app_sessions, alice, workspace, carol, REMOVE)
    for manager in (alice, adnan):
        for target in (bilal, carol):
            with pytest.raises(DBAPIError, match="ended membership cannot be changed"):
                await update_member(
                    app_sessions, manager, workspace, target, "status = 'active', left_at = NULL"
                )
    assert await member_status(app_sessions, alice, workspace, carol) == ("member", "removed")


async def test_an_admin_manages_only_members_and_viewers(
    app_sessions: Sessions, seed: AsyncEngine
) -> None:
    alice, adnan, aisha, mona, vic = [await make_user(app_sessions) for _ in range(5)]
    workspace = await make_workspace(app_sessions, alice)
    for user, role in ((adnan, "admin"), (aisha, "admin"), (mona, "member"), (vic, "viewer")):
        await add_member(seed, workspace, alice, user, role)
    with pytest.raises(DBAPIError, match="change this member's role"):
        await update_member(app_sessions, adnan, workspace, aisha, "role = 'member'")
    with pytest.raises(DBAPIError, match="not allowed to remove this member"):
        await update_member(app_sessions, adnan, workspace, aisha, REMOVE)
    with pytest.raises(DBAPIError, match="change this member's role"):
        await update_member(app_sessions, adnan, workspace, mona, "role = 'admin'")
    with pytest.raises(DBAPIError, match="only the member can leave"):
        await update_member(app_sessions, adnan, workspace, mona, LEAVE)
    assert await update_member(app_sessions, adnan, workspace, mona, "role = 'viewer'") == [
        ("viewer", "active")
    ]
    assert await update_member(app_sessions, adnan, workspace, vic, "role = 'member'") == [
        ("member", "active")
    ]
    assert await update_member(app_sessions, adnan, workspace, mona, REMOVE) == [
        ("viewer", "removed")
    ]


async def test_the_owner_can_promote_and_remove_an_admin(
    app_sessions: Sessions, seed: AsyncEngine
) -> None:
    alice, bilal = await make_user(app_sessions), await make_user(app_sessions)
    workspace = await make_workspace(app_sessions, alice)
    await add_member(seed, workspace, alice, bilal, "member")
    assert await update_member(app_sessions, alice, workspace, bilal, "role = 'admin'") == [
        ("admin", "active")
    ]
    assert await update_member(app_sessions, alice, workspace, bilal, REMOVE) == [
        ("admin", "removed")
    ]


async def test_an_admin_cannot_touch_the_owner_or_grant_ownership(
    app_sessions: Sessions, seed: AsyncEngine
) -> None:
    alice, adnan, carol = [await make_user(app_sessions) for _ in range(3)]
    workspace = await make_workspace(app_sessions, alice)
    await add_member(seed, workspace, alice, adnan, "admin")
    await add_member(seed, workspace, adnan, carol, "member")
    assert await update_member(app_sessions, adnan, workspace, alice, "role = 'viewer'") == []
    with pytest.raises(DBAPIError, match="change this member's role"):
        await update_member(app_sessions, adnan, workspace, carol, "role = 'owner'")
    # Not even the Owner can hand out 'owner' outside a transfer.
    with pytest.raises(DBAPIError, match="change this member's role"):
        await update_member(app_sessions, alice, workspace, carol, "role = 'owner'")


async def test_the_owner_cannot_simply_leave(app_sessions: Sessions) -> None:
    alice = await make_user(app_sessions)
    workspace = await make_workspace(app_sessions, alice)
    with pytest.raises(DBAPIError, match="owner cannot leave or be removed"):
        await update_member(app_sessions, alice, workspace, alice, LEAVE)


async def test_an_admin_can_rename_but_not_archive_or_hand_over(
    app_sessions: Sessions, seed: AsyncEngine
) -> None:
    alice, adnan = await make_user(app_sessions), await make_user(app_sessions)
    workspace = await make_workspace(app_sessions, alice)
    await add_member(seed, workspace, alice, adnan, "admin")

    async def as_admin(assignments: str) -> list[Row[Any]]:
        return await run(
            app_sessions,
            f"UPDATE workspaces SET {assignments} WHERE id = :ws RETURNING name",  # noqa: S608
            user=adnan,
            workspace=workspace,
            ws=workspace,
            me=adnan,
        )

    assert await as_admin("name = 'Flat 4C', settlement_policy = 'recipient_confirmation'") == [
        ("Flat 4C",)
    ]
    for change in (
        "status = 'archived', archived_at = now(), archived_by = :me",
        "owner_user_id = :me",
    ):
        with pytest.raises(DBAPIError, match="only the owner can archive"):
            await as_admin(change)
    for change in ("type = 'personal', personal_owner_id = :me", "created_by = :me"):
        with pytest.raises(DBAPIError, match="workspace identity cannot be changed"):
            await as_admin(change)


async def test_an_archived_workspace_still_needs_an_owner(
    app_sessions: Sessions, seed: AsyncEngine
) -> None:
    alice = await make_user(app_sessions)
    workspace = await make_workspace(app_sessions, alice)
    await run(
        app_sessions,
        "UPDATE workspaces SET status = 'archived', archived_at = now(), archived_by = :me"
        " WHERE id = :ws",
        user=alice,
        workspace=workspace,
        ws=workspace,
        me=alice,
    )
    # The app role can't insert an archived workspace at all, so seed one past RLS.
    with pytest.raises(DBAPIError, match="exactly one active owner"):
        async with seed.begin() as conn:
            await conn.execute(
                text(
                    "INSERT INTO qrza.workspaces (id, type, name, owner_user_id, created_by,"
                    " status, archived_at) VALUES (:id, 'organization', 'No owner', :me, :me,"
                    " 'archived', now())"
                ),
                {"id": uuid.uuid4(), "me": alice},
            )


@pytest.mark.parametrize(
    ("columns", "values"),
    [
        ("status, archived_at, archived_by", "'archived', now(), :victim"),
        ("currency_locked_at", "now()"),
        ("version", "7"),
        ("created_at", "now() - interval '1 year'"),
        ("updated_at", "now() + interval '1 day'"),
    ],
)
async def test_a_new_workspace_cannot_be_inserted_with_forged_state(
    app_sessions: Sessions, columns: str, values: str
) -> None:
    alice, bilal = await make_user(app_sessions), await make_user(app_sessions)
    workspace = uuid.uuid4()
    with pytest.raises(DBAPIError, match="row-level security"):
        async with tenant_session(app_sessions, TenantContext(user_id=alice)) as s:
            await s.execute(
                text(
                    f"INSERT INTO workspaces (id, type, name, owner_user_id, created_by, {columns})"  # noqa: S608
                    f" VALUES (:id, 'organization', 'Forged', :me, :me, {values})"
                ),
                {"id": workspace, "me": alice, "victim": bilal},
            )
            await s.execute(
                text(
                    "INSERT INTO workspace_members (workspace_id, user_id, role, joined_via)"
                    " VALUES (:ws, :me, 'owner', 'created')"
                ),
                {"ws": workspace, "me": alice},
            )


async def test_token_version_can_only_increase(app_sessions: Sessions) -> None:
    alice = await make_user(app_sessions)
    # token_version is not readable as a column, so the app reads it from its own
    # profile and writes the next value; the guard refuses anything lower.
    sql = "UPDATE users SET token_version = {} WHERE id = :id"
    profile = "SELECT token_version FROM app.current_user_profile()"
    await run(app_sessions, sql.format("2"), user=alice, id=alice)
    assert await run(app_sessions, profile, user=alice) == [(2,)]
    with pytest.raises(DBAPIError, match="token_version can only increase"):
        await run(app_sessions, sql.format("1"), user=alice, id=alice)
    # The UPDATE arm of an upsert fires the same BEFORE UPDATE guards.
    with pytest.raises(DBAPIError, match="token_version can only increase"):
        await run(
            app_sessions,
            "INSERT INTO users (id, display_name) VALUES (:id, 'Alice')"
            " ON CONFLICT (id) DO UPDATE SET token_version = 1",
            user=alice,
            id=alice,
        )


@pytest.mark.parametrize(
    "assignment", ["email_verified_at = now()", "status = 'active'", "email = 'new@example.test'"]
)
async def test_a_user_cannot_set_verification_or_status_on_their_own_row(
    app_sessions: Sessions, assignment: str
) -> None:
    alice = await make_user(app_sessions)
    with pytest.raises(DBAPIError, match="permission denied"):
        await run(
            app_sessions,
            f"UPDATE users SET {assignment} WHERE id = :id",  # noqa: S608
            user=alice,
            id=alice,
        )


async def propose_transfer(
    sessions: Sessions, owner: uuid.UUID, workspace: uuid.UUID, to: uuid.UUID
) -> uuid.UUID:
    transfer = uuid.uuid4()
    await run(
        sessions,
        "INSERT INTO ownership_transfers (id, workspace_id, from_user_id, to_user_id, expires_at)"
        " VALUES (:id, :ws, :me, :to, now() + interval '7 days')",
        user=owner,
        workspace=workspace,
        id=transfer,
        ws=workspace,
        me=owner,
        to=to,
    )
    return transfer


async def test_ownership_cannot_be_offered_to_a_non_member(
    app_sessions: Sessions, seed: AsyncEngine
) -> None:
    alice, bilal, outsider = [await make_user(app_sessions) for _ in range(3)]
    workspace = await make_workspace(app_sessions, alice)
    await add_member(seed, workspace, alice, bilal, "member")
    with pytest.raises(DBAPIError, match="row-level security"):
        await propose_transfer(app_sessions, alice, workspace, outsider)
    await update_member(app_sessions, bilal, workspace, bilal, LEAVE)
    with pytest.raises(DBAPIError, match="row-level security"):
        await propose_transfer(app_sessions, alice, workspace, bilal)


async def test_the_owner_can_only_cancel_a_pending_transfer(
    app_sessions: Sessions, seed: AsyncEngine
) -> None:
    alice, bilal, carol = [await make_user(app_sessions) for _ in range(3)]
    workspace = await make_workspace(app_sessions, alice)
    await add_member(seed, workspace, alice, bilal, "member")
    await add_member(seed, workspace, alice, carol, "member")
    transfer = await propose_transfer(app_sessions, alice, workspace, bilal)
    sql = "UPDATE ownership_transfers SET {} WHERE id = :id RETURNING status"

    async def as_owner(assignments: str) -> list[Row[Any]]:
        return await run(
            app_sessions,
            sql.format(assignments),
            user=alice,
            workspace=workspace,
            id=transfer,
            other=carol,
        )

    for change in ("status = 'accepted'", "status = 'cancelled', to_user_id = :other"):
        with pytest.raises(DBAPIError, match="only cancelling a pending transfer"):
            await as_owner(change)
    assert await as_owner("status = 'cancelled', responded_at = now()") == [("cancelled",)]
    with pytest.raises(DBAPIError, match="only cancelling a pending transfer"):
        await as_owner("status = 'pending', responded_at = NULL")


async def test_the_recipient_cannot_update_a_transfer(
    app_sessions: Sessions, seed: AsyncEngine
) -> None:
    alice, bilal = await make_user(app_sessions), await make_user(app_sessions)
    workspace = await make_workspace(app_sessions, alice)
    await add_member(seed, workspace, alice, bilal, "member")
    transfer = await propose_transfer(app_sessions, alice, workspace, bilal)
    accepted = await run(
        app_sessions,
        "UPDATE ownership_transfers SET status = 'accepted', responded_at = now()"
        " WHERE id = :id RETURNING id",
        user=bilal,
        workspace=workspace,
        id=transfer,
    )
    assert accepted == []
    rows = await run(
        app_sessions,
        "SELECT status FROM ownership_transfers WHERE id = :id",
        user=bilal,
        workspace=workspace,
        id=transfer,
    )
    assert rows == [("pending",)]


async def _session_with_used_tokens(
    app_sessions: Sessions, user: uuid.UUID, used: list[bytes], current: bytes
) -> uuid.UUID:
    session_id = uuid.uuid4()
    await run(
        app_sessions,
        "INSERT INTO auth_sessions (id, user_id, family_id, refresh_token_hash, expires_at)"
        " VALUES (:id, :user_id, :id, :hash, :expires)",
        user=user,
        id=session_id,
        user_id=user,
        hash=hashlib.sha256(current).digest(),
        expires=datetime.now(UTC) + timedelta(days=90),
    )
    for token in used:
        await run(
            app_sessions,
            "INSERT INTO auth_refresh_tokens (token_hash, session_id, user_id, created_at)"
            " VALUES (:hash, :sid, :user_id, now())",
            user=user,
            hash=hashlib.sha256(token).digest(),
            sid=session_id,
            user_id=user,
        )
    return session_id


async def test_refresh_lookup_finds_current_and_every_used_token(app_sessions: Sessions) -> None:
    alice = await make_user(app_sessions)
    first, second, current = (secrets.token_bytes(32) for _ in range(3))
    session_id = await _session_with_used_tokens(app_sessions, alice, [first, second], current)
    lookup = "SELECT id, user_id, is_current FROM app.auth_session_for_refresh(:hash)"
    assert await run(app_sessions, lookup, hash=hashlib.sha256(current).digest()) == [
        (session_id, alice, True)
    ]
    for used in (first, second):
        assert await run(app_sessions, lookup, hash=hashlib.sha256(used).digest()) == [
            (session_id, alice, False)
        ]
    assert await run(app_sessions, lookup, hash=secrets.token_bytes(32)) == []
    other = await make_user(app_sessions)
    assert await run(app_sessions, "SELECT id FROM auth_sessions", user=other) == []
    assert await run(app_sessions, "SELECT token_hash FROM auth_refresh_tokens", user=other) == []
    assert (
        len(await run(app_sessions, "SELECT token_hash FROM auth_refresh_tokens", user=alice)) == 2
    )


async def test_used_refresh_tokens_cannot_be_changed_or_pinned_on_another_session(
    app_sessions: Sessions,
) -> None:
    alice, mallory = await make_user(app_sessions), await make_user(app_sessions)
    used = secrets.token_bytes(32)
    session_id = await _session_with_used_tokens(
        app_sessions, alice, [used], secrets.token_bytes(32)
    )
    for sql in (
        "UPDATE auth_refresh_tokens SET used_at = now()",
        "DELETE FROM auth_refresh_tokens",
    ):
        with pytest.raises(DBAPIError, match="permission denied"):
            await run(app_sessions, sql, user=alice)
    # Mallory's own user id on Alice's session: the composite key refuses it.
    with pytest.raises(DBAPIError) as caught:
        await run(
            app_sessions,
            "INSERT INTO auth_refresh_tokens (token_hash, session_id, user_id, created_at)"
            " VALUES (:hash, :sid, :me, now())",
            user=mallory,
            hash=secrets.token_bytes(32),
            sid=session_id,
            me=mallory,
        )
    assert getattr(caught.value.orig, "sqlstate", None) == "23503"


async def test_the_app_role_cannot_delete(app_sessions: Sessions) -> None:
    alice = await make_user(app_sessions)
    with pytest.raises(DBAPIError, match="permission denied"):
        await run(app_sessions, "DELETE FROM users WHERE id = :id", user=alice, id=alice)
