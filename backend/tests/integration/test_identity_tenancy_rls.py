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

from qrza.core.db import TenantContext, apply_tenant_context, tenant_session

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


async def test_a_user_cannot_set_their_own_email(app_sessions: Sessions) -> None:
    alice = await make_user(app_sessions)
    with pytest.raises(DBAPIError, match="permission denied"):
        await run(
            app_sessions,
            "UPDATE users SET email = 'new@example.test' WHERE id = :id",
            user=alice,
            id=alice,
        )


@pytest.mark.parametrize("status", ["deletion_requested", "anonymized"])
async def test_a_user_can_only_deactivate_or_reactivate_their_own_status(
    app_sessions: Sessions, status: str
) -> None:
    """Only active <-> deactivated is writable, and back only with a ticket (0052)."""
    alice = await make_user(app_sessions)
    with pytest.raises(DBAPIError, match="this status change is not allowed"):
        await run(
            app_sessions,
            "UPDATE users SET status = :status WHERE id = :id",
            user=alice,
            id=alice,
            status=status,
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

    for change, refusal in (
        ("status = 'accepted'", "not allowed to change this transfer"),
        ("status = 'declined'", "not allowed to change this transfer"),
        ("status = 'expired'", "not allowed to change this transfer"),
        ("status = 'cancelled', to_user_id = :other", "only the status of a pending transfer"),
    ):
        with pytest.raises(DBAPIError, match=refusal):
            await as_owner(change)
    assert await as_owner("status = 'cancelled', responded_at = NULL") == [("cancelled",)]
    with pytest.raises(DBAPIError, match="only the status of a pending transfer"):
        await as_owner("status = 'pending', responded_at = NULL")


async def respond_to_transfer(
    sessions: Sessions, who: uuid.UUID, workspace: uuid.UUID, transfer: uuid.UUID, status: str
) -> list[Row[Any]]:
    return await run(
        sessions,
        "UPDATE ownership_transfers SET status = :status WHERE id = :id RETURNING status",
        user=who,
        workspace=workspace,
        id=transfer,
        status=status,
    )


HAND_OVER = (
    "UPDATE ownership_transfers SET status = 'accepted' WHERE id = :transfer",
    "UPDATE workspace_members SET role = 'owner' WHERE workspace_id = :ws AND user_id = :to",
    "UPDATE workspace_members SET role = 'admin' WHERE workspace_id = :ws AND user_id = :from",
    "UPDATE workspaces SET owner_user_id = :to WHERE id = :ws",
)


async def hand_over(
    sessions: Sessions, workspace: uuid.UUID, transfer: uuid.UUID, old: uuid.UUID, new: uuid.UUID
) -> None:
    """Accept as ``new`` and swap the roles, in one transaction, as the API does."""
    params = {"transfer": transfer, "ws": workspace, "to": new, "from": old}
    async with tenant_session(sessions, TenantContext(user_id=new, workspace_id=workspace)) as s:
        for statement in HAND_OVER:
            await s.execute(text(statement), params)


async def test_the_target_accepts_and_takes_over_in_one_transaction(
    app_sessions: Sessions, seed: AsyncEngine
) -> None:
    alice, bilal = await make_user(app_sessions), await make_user(app_sessions)
    workspace = await make_workspace(app_sessions, alice)
    await add_member(seed, workspace, alice, bilal, "viewer")
    transfer = await propose_transfer(app_sessions, alice, workspace, bilal)
    await hand_over(app_sessions, workspace, transfer, alice, bilal)
    assert await member_status(app_sessions, bilal, workspace, bilal) == ("owner", "active")
    assert await member_status(app_sessions, bilal, workspace, alice) == ("admin", "active")
    rows = await run(
        app_sessions,
        "SELECT w.owner_user_id, t.status, t.responded_at IS NOT NULL AS stamped"
        " FROM workspaces w JOIN ownership_transfers t ON t.workspace_id = w.id"
        " WHERE w.id = :ws",
        user=bilal,
        workspace=workspace,
        ws=workspace,
    )
    assert [tuple(r) for r in rows] == [(bilal, "accepted", True)]
    # Final: the new Owner cannot move it again, and the former Owner no longer sees it.
    for status in ("declined", "cancelled", "pending"):
        with pytest.raises(DBAPIError, match="only the status of a pending transfer"):
            await respond_to_transfer(app_sessions, bilal, workspace, transfer, status)
    assert await respond_to_transfer(app_sessions, alice, workspace, transfer, "cancelled") == []


async def test_an_acceptance_without_the_hand_over_does_not_commit(
    app_sessions: Sessions, seed: AsyncEngine
) -> None:
    alice, bilal = await make_user(app_sessions), await make_user(app_sessions)
    workspace = await make_workspace(app_sessions, alice)
    await add_member(seed, workspace, alice, bilal, "member")
    transfer = await propose_transfer(app_sessions, alice, workspace, bilal)
    with pytest.raises(DBAPIError, match="hands the workspace over"):
        await respond_to_transfer(app_sessions, bilal, workspace, transfer, "accepted")
    # The target cannot cancel, but can decline, once.
    with pytest.raises(DBAPIError, match="not allowed to change this transfer"):
        await respond_to_transfer(app_sessions, bilal, workspace, transfer, "cancelled")
    assert await respond_to_transfer(app_sessions, bilal, workspace, transfer, "declined") == [
        ("declined",)
    ]
    with pytest.raises(DBAPIError, match="only the status of a pending transfer"):
        await hand_over(app_sessions, workspace, transfer, alice, bilal)
    assert await member_status(app_sessions, alice, workspace, alice) == ("owner", "active")


async def test_ownership_moves_only_with_an_acceptance_in_the_same_transaction(
    app_sessions: Sessions, seed: AsyncEngine
) -> None:
    alice, bilal, carol = [await make_user(app_sessions) for _ in range(3)]
    workspace = await make_workspace(app_sessions, alice)
    await add_member(seed, workspace, alice, bilal, "admin")
    await add_member(seed, workspace, alice, carol, "member")
    # No transfer at all: nobody makes themselves or anyone else Owner.
    with pytest.raises(DBAPIError, match="change this member's role"):
        await update_member(app_sessions, bilal, workspace, bilal, "role = 'owner'")
    with pytest.raises(DBAPIError, match="change this member's role"):
        await update_member(app_sessions, alice, workspace, alice, "role = 'admin'")
    with pytest.raises(DBAPIError, match="only by accepting an ownership transfer"):
        await run(
            app_sessions,
            "UPDATE workspaces SET owner_user_id = :to WHERE id = :ws",
            user=alice,
            workspace=workspace,
            ws=workspace,
            to=bilal,
        )
    transfer = await propose_transfer(app_sessions, alice, workspace, bilal)
    # Pending is not enough: the acceptance must be this transaction's.
    with pytest.raises(DBAPIError, match="change this member's role"):
        await update_member(app_sessions, bilal, workspace, bilal, "role = 'owner'")

    context = TenantContext(user_id=bilal, workspace_id=workspace)
    params = {"transfer": transfer, "ws": workspace, "to": bilal, "from": alice}
    wrong_steps = (
        # The previous Owner becomes Admin, nothing else.
        (HAND_OVER[2].replace("'admin'", "'viewer'"), "change this member's role"),
        # Only the target of the accepted transfer becomes Owner.
        (HAND_OVER[1].replace(":to", ":other"), "change this member's role"),
        # Only to the target of the accepted transfer.
        (HAND_OVER[3].replace(":to", ":other"), "only by accepting an ownership transfer"),
    )
    for statement, refusal in wrong_steps:
        with pytest.raises(DBAPIError, match=refusal):
            async with tenant_session(app_sessions, context) as s:
                await s.execute(text(HAND_OVER[0]), params)
                await s.execute(text(HAND_OVER[1]), params)
                await s.execute(text(statement), {**params, "other": carol})

    # Someone else, switching identity inside the transaction that accepted it,
    # cannot use that acceptance.
    with pytest.raises(DBAPIError, match="change this member's role"):
        async with tenant_session(app_sessions, context) as s:
            await s.execute(text(HAND_OVER[0]), params)
            await apply_tenant_context(s, TenantContext(user_id=carol, workspace_id=workspace))
            await s.execute(
                text(
                    "UPDATE workspace_members SET role = 'owner'"
                    " WHERE workspace_id = :ws AND user_id = :me"
                ),
                {"ws": workspace, "me": carol},
            )
    assert await member_status(app_sessions, alice, workspace, alice) == ("owner", "active")
    assert await member_status(app_sessions, alice, workspace, bilal) == ("admin", "active")


async def test_nobody_but_the_target_accepts_or_declines(
    app_sessions: Sessions, seed: AsyncEngine
) -> None:
    alice, bilal, carol = [await make_user(app_sessions) for _ in range(3)]
    workspace = await make_workspace(app_sessions, alice)
    await add_member(seed, workspace, alice, bilal, "member")
    await add_member(seed, workspace, alice, carol, "admin")
    transfer = await propose_transfer(app_sessions, alice, workspace, bilal)
    # Carol does not even see it.
    for status in ("accepted", "declined", "cancelled"):
        assert await respond_to_transfer(app_sessions, carol, workspace, transfer, status) == []
    with pytest.raises(DBAPIError, match="change this member's role"):
        await hand_over(app_sessions, workspace, transfer, alice, carol)
    # A target who left can no longer accept: leaving ended the offer.
    await update_member(app_sessions, bilal, workspace, bilal, LEAVE)
    with pytest.raises(DBAPIError, match="only the status of a pending transfer"):
        await hand_over(app_sessions, workspace, transfer, alice, bilal)
    rows = await run(
        app_sessions,
        "SELECT status FROM ownership_transfers WHERE id = :id",
        user=alice,
        workspace=workspace,
        id=transfer,
    )
    assert rows == [("cancelled",)]


async def transfer_state(
    sessions: Sessions, owner: uuid.UUID, workspace: uuid.UUID, transfer: uuid.UUID
) -> tuple[str, bool]:
    rows = await run(
        sessions,
        "SELECT status, responded_at IS NOT NULL AS stamped FROM ownership_transfers"
        " WHERE id = :id",
        user=owner,
        workspace=workspace,
        id=transfer,
    )
    return rows[0].status, rows[0].stamped


@pytest.mark.parametrize(("by", "change"), [("bilal", LEAVE), ("alice", REMOVE), ("carol", REMOVE)])
async def test_an_ended_membership_cancels_the_pending_transfer_to_it(
    app_sessions: Sessions, seed: AsyncEngine, by: str, change: str
) -> None:
    alice, bilal, carol, dana = [await make_user(app_sessions) for _ in range(4)]
    people = {"alice": alice, "bilal": bilal, "carol": carol}
    workspace = await make_workspace(app_sessions, alice)
    await add_member(seed, workspace, alice, bilal, "member")
    await add_member(seed, workspace, alice, carol, "admin")
    await add_member(seed, workspace, alice, dana, "member")
    transfer = await propose_transfer(app_sessions, alice, workspace, bilal)
    # Carol, an Admin, cannot see the transfer, yet removing Bilal still ends it.
    await update_member(app_sessions, people[by], workspace, bilal, change)
    assert await transfer_state(app_sessions, alice, workspace, transfer) == ("cancelled", True)
    # The pending slot is free again.
    await propose_transfer(app_sessions, alice, workspace, dana)


async def test_only_the_database_cancels_a_transfer_to_a_former_member(
    app_sessions: Sessions, seed: AsyncEngine
) -> None:
    alice, bilal, carol = [await make_user(app_sessions) for _ in range(3)]
    workspace = await make_workspace(app_sessions, alice)
    await add_member(seed, workspace, alice, bilal, "member")
    await add_member(seed, workspace, alice, carol, "admin")
    transfer = await propose_transfer(app_sessions, alice, workspace, bilal)
    # End Bilal's membership with triggers off, so the offer stays pending.
    async with seed.begin() as conn:
        await conn.execute(text("SET LOCAL session_replication_role = replica"))
        await conn.execute(
            text(
                "UPDATE qrza.workspace_members SET status = 'left', left_at = now()"
                " WHERE workspace_id = :ws AND user_id = :id"
            ),
            {"ws": workspace, "id": bilal},
        )
    # Neither the former target nor an Admin may cancel it as the database would.
    with pytest.raises(DBAPIError, match="not allowed to change this transfer"):
        await respond_to_transfer(app_sessions, bilal, workspace, transfer, "cancelled")
    assert await respond_to_transfer(app_sessions, carol, workspace, transfer, "cancelled") == []
    assert await transfer_state(app_sessions, alice, workspace, transfer) == ("pending", False)


async def test_responded_at_is_stamped_by_the_database(
    app_sessions: Sessions, seed: AsyncEngine
) -> None:
    alice, bilal = await make_user(app_sessions), await make_user(app_sessions)
    workspace = await make_workspace(app_sessions, alice)
    await add_member(seed, workspace, alice, bilal, "member")
    transfer = await propose_transfer(app_sessions, alice, workspace, bilal)
    rows = await run(
        app_sessions,
        "UPDATE ownership_transfers SET status = 'declined',"
        " responded_at = '2000-01-01T00:00:00Z' WHERE id = :id"
        " RETURNING status, responded_at = now() AS stamped_now",
        user=bilal,
        workspace=workspace,
        id=transfer,
    )
    assert [tuple(r) for r in rows] == [("declined", True)]


async def test_offers_are_refused_in_archived_workspaces_and_expire_within_7_days(
    app_sessions: Sessions, seed: AsyncEngine
) -> None:
    alice, bilal = await make_user(app_sessions), await make_user(app_sessions)
    workspace = await make_workspace(app_sessions, alice)
    await add_member(seed, workspace, alice, bilal, "member")
    with pytest.raises(DBAPIError, match="expire within 7 days"):
        await run(
            app_sessions,
            "INSERT INTO ownership_transfers (id, workspace_id, from_user_id, to_user_id,"
            " expires_at) VALUES (gen_random_uuid(), :ws, :me, :to,"
            " now() + interval '7 days 1 second')",
            user=alice,
            workspace=workspace,
            ws=workspace,
            me=alice,
            to=bilal,
        )
    await run(
        app_sessions,
        "UPDATE workspaces SET status = 'archived', archived_at = now(), archived_by = :me"
        " WHERE id = :ws",
        user=alice,
        workspace=workspace,
        ws=workspace,
        me=alice,
    )
    with pytest.raises(DBAPIError, match="workspace is archived"):
        await propose_transfer(app_sessions, alice, workspace, bilal)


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
