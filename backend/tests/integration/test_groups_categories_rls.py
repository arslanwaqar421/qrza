"""Row-level security on groups, participants and categories (DB design 4.1-4.4, 9.2)."""

import hashlib
import secrets
import uuid
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncEngine

from .helpers import Sessions, add_member, make_user, make_workspace, run

pytestmark = pytest.mark.integration

SYSTEM_CATEGORY_COUNT = 12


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


async def set_participant(
    sessions: Sessions,
    by: uuid.UUID,
    workspace: uuid.UUID,
    group: uuid.UUID,
    who: uuid.UUID,
    *,
    status: str,
) -> list[str]:
    removed = "NULL" if status == "active" else "now()"
    rows = await run(
        sessions,
        f"UPDATE group_participants SET status = :status, removed_at = {removed}"  # noqa: S608
        " WHERE group_id = :g AND user_id = :who RETURNING status",
        user=by,
        workspace=workspace,
        status=status,
        g=group,
        who=who,
    )
    return [r.status for r in rows]


async def visible_groups(
    sessions: Sessions, user: uuid.UUID, workspace: uuid.UUID, oversight: bool = False
) -> set[uuid.UUID]:
    rows = await run(
        sessions, "SELECT id FROM groups", user=user, workspace=workspace, oversight=oversight
    )
    return {r.id for r in rows}


async def add_external(
    seed: AsyncEngine, workspace: uuid.UUID, group: uuid.UUID, by: uuid.UUID, who: uuid.UUID
) -> None:
    """Stand-in for group invitation acceptance, which comes with its own feature."""
    async with seed.begin() as conn:
        await conn.execute(
            text(
                "INSERT INTO qrza.group_participants (workspace_id, group_id, user_id,"
                " participant_type, added_by, joined_via)"
                " VALUES (:ws, :g, :who, 'external', :by, 'invitation')"
            ),
            {"ws": workspace, "g": group, "who": who, "by": by},
        )


@pytest.fixture
async def team(app_sessions: Sessions, seed: AsyncEngine) -> dict[str, uuid.UUID]:
    owner = await make_user(app_sessions)
    admin, member, other, viewer, outsider = [await make_user(app_sessions) for _ in range(5)]
    ws = await make_workspace(app_sessions, owner)
    await add_member(seed, ws, owner, admin, "admin")
    await add_member(seed, ws, owner, member, "member")
    await add_member(seed, ws, owner, other, "member")
    await add_member(seed, ws, owner, viewer, "viewer")
    return {
        "ws": ws,
        "owner": owner,
        "admin": admin,
        "member": member,
        "other": other,
        "viewer": viewer,
        "outsider": outsider,
    }


async def test_member_creates_group_and_becomes_its_participant(
    app_sessions: Sessions, team: dict[str, uuid.UUID]
) -> None:
    group = await make_group(app_sessions, team["ws"], team["member"])
    assert group in await visible_groups(app_sessions, team["member"], team["ws"])
    rows = await run(
        app_sessions,
        "SELECT user_id, joined_via FROM group_participants WHERE group_id = :g",
        user=team["member"],
        workspace=team["ws"],
        g=group,
    )
    assert [(r.user_id, r.joined_via) for r in rows] == [(team["member"], "creator")]


@pytest.mark.parametrize("who", ["viewer", "outsider"])
async def test_viewers_and_non_members_cannot_create_groups(
    app_sessions: Sessions, team: dict[str, uuid.UUID], who: str
) -> None:
    with pytest.raises(DBAPIError, match="row-level security"):
        await make_group(app_sessions, team["ws"], team[who])


async def test_group_cannot_be_created_for_someone_else(
    app_sessions: Sessions, team: dict[str, uuid.UUID]
) -> None:
    with pytest.raises(DBAPIError, match="row-level security"):
        await run(
            app_sessions,
            "INSERT INTO groups (id, workspace_id, name, created_by) VALUES (:id, :ws, 'x', :by)",
            user=team["member"],
            workspace=team["ws"],
            id=uuid.uuid4(),
            ws=team["ws"],
            by=team["other"],
        )


async def test_claiming_someone_elses_new_group_is_refused(
    app_sessions: Sessions, team: dict[str, uuid.UUID]
) -> None:
    group = uuid.uuid4()
    await run(
        app_sessions,
        "INSERT INTO groups (id, workspace_id, name, created_by) VALUES (:id, :ws, 'x', :me)",
        user=team["member"],
        workspace=team["ws"],
        id=group,
        ws=team["ws"],
        me=team["member"],
    )
    with pytest.raises(DBAPIError, match="row-level security"):
        await run(
            app_sessions,
            "INSERT INTO group_participants (workspace_id, group_id, user_id, participant_type,"
            " added_by, joined_via) VALUES (:ws, :g, :me, 'member', :me, 'creator')",
            user=team["other"],
            workspace=team["ws"],
            ws=team["ws"],
            g=group,
            me=team["other"],
        )


async def test_groups_are_private_to_participants(
    app_sessions: Sessions, team: dict[str, uuid.UUID]
) -> None:
    group = await make_group(app_sessions, team["ws"], team["member"])
    for who in ("other", "viewer", "owner", "admin", "outsider"):
        assert group not in await visible_groups(app_sessions, team[who], team["ws"]), who
        participants = await run(
            app_sessions,
            "SELECT 1 FROM group_participants WHERE group_id = :g",
            user=team[who],
            workspace=team["ws"],
            g=group,
        )
        assert participants == [], who


async def test_oversight_lets_owner_and_admin_read_but_not_change(
    app_sessions: Sessions, team: dict[str, uuid.UUID]
) -> None:
    group = await make_group(app_sessions, team["ws"], team["member"])
    for who in ("owner", "admin"):
        assert group in await visible_groups(app_sessions, team[who], team["ws"], oversight=True)
        renamed = await run(
            app_sessions,
            "UPDATE groups SET name = 'mine' WHERE id = :g RETURNING id",
            user=team[who],
            workspace=team["ws"],
            oversight=True,
            g=group,
        )
        assert renamed == [], who
        with pytest.raises(DBAPIError, match="row-level security"):
            await add_participant(app_sessions, team[who], team["ws"], group, team[who])
    # Oversight is for Owners and Admins only.
    assert group not in await visible_groups(
        app_sessions, team["other"], team["ws"], oversight=True
    )


async def test_groups_never_cross_workspaces(
    app_sessions: Sessions, team: dict[str, uuid.UUID]
) -> None:
    group = await make_group(app_sessions, team["ws"], team["member"])
    elsewhere = await make_workspace(app_sessions, team["member"])
    assert group not in await visible_groups(app_sessions, team["member"], elsewhere)
    assert group not in await visible_groups(app_sessions, team["member"], None)  # type: ignore[arg-type]
    # A participant row cannot point a group at another workspace.
    with pytest.raises(DBAPIError):
        await run(
            app_sessions,
            "INSERT INTO group_participants (workspace_id, group_id, user_id, participant_type,"
            " added_by, joined_via) VALUES (:ws, :g, :me, 'member', :me, 'creator')",
            user=team["member"],
            workspace=elsewhere,
            ws=elsewhere,
            g=group,
            me=team["member"],
        )


async def test_manager_adds_workspace_members_only(
    app_sessions: Sessions, team: dict[str, uuid.UUID]
) -> None:
    group = await make_group(app_sessions, team["ws"], team["member"])
    await add_participant(app_sessions, team["member"], team["ws"], group, team["other"])
    assert group in await visible_groups(app_sessions, team["other"], team["ws"])
    with pytest.raises(DBAPIError, match="row-level security"):
        await add_participant(app_sessions, team["member"], team["ws"], group, team["outsider"])


async def test_non_manager_cannot_add_people(
    app_sessions: Sessions, team: dict[str, uuid.UUID]
) -> None:
    group = await make_group(app_sessions, team["ws"], team["member"])
    await add_participant(app_sessions, team["member"], team["ws"], group, team["other"])
    with pytest.raises(DBAPIError, match="row-level security"):
        await add_participant(app_sessions, team["other"], team["ws"], group, team["viewer"])


async def test_admin_in_group_is_a_manager(
    app_sessions: Sessions, team: dict[str, uuid.UUID]
) -> None:
    group = await make_group(app_sessions, team["ws"], team["member"])
    await add_participant(app_sessions, team["member"], team["ws"], group, team["admin"])
    await add_participant(app_sessions, team["admin"], team["ws"], group, team["viewer"])
    renamed = await run(
        app_sessions,
        "UPDATE groups SET name = 'Renamed' WHERE id = :g RETURNING name",
        user=team["admin"],
        workspace=team["ws"],
        g=group,
    )
    assert [r.name for r in renamed] == ["Renamed"]


async def test_leaving_and_removal_rules(
    app_sessions: Sessions, team: dict[str, uuid.UUID]
) -> None:
    ws, creator = team["ws"], team["member"]
    group = await make_group(app_sessions, ws, creator)
    for who in ("other", "viewer"):
        await add_participant(app_sessions, creator, ws, group, team[who])

    # A participant cannot remove someone else or rejoin by themselves.
    assert (
        await set_participant(
            app_sessions, team["other"], ws, group, team["viewer"], status="removed"
        )
        == []
    )
    assert await set_participant(
        app_sessions, team["other"], ws, group, team["other"], status="left"
    ) == ["left"]
    assert group not in await visible_groups(app_sessions, team["other"], ws)
    assert (
        await set_participant(
            app_sessions, team["other"], ws, group, team["other"], status="active"
        )
        == []
    )

    # The manager removes, and can bring back a workspace member.
    assert await set_participant(
        app_sessions, creator, ws, group, team["viewer"], status="removed"
    ) == ["removed"]
    assert await set_participant(
        app_sessions, creator, ws, group, team["other"], status="active"
    ) == ["active"]
    # A participant cannot mark themselves removed, nor rewrite history.
    with pytest.raises(DBAPIError, match="not allowed"):
        await set_participant(
            app_sessions, team["other"], ws, group, team["other"], status="removed"
        )
    with pytest.raises(DBAPIError, match="history cannot be changed"):
        await run(
            app_sessions,
            "UPDATE group_participants SET joined_via = 'creator' WHERE group_id = :g"
            " AND user_id = :me",
            user=team["other"],
            workspace=ws,
            g=group,
            me=team["other"],
        )


async def test_manager_cannot_reactivate_someone_who_left_the_workspace(
    app_sessions: Sessions, team: dict[str, uuid.UUID]
) -> None:
    ws, creator = team["ws"], team["member"]
    group = await make_group(app_sessions, ws, creator)
    await add_participant(app_sessions, creator, ws, group, team["other"])
    await set_participant(app_sessions, creator, ws, group, team["other"], status="removed")
    await run(
        app_sessions,
        "UPDATE workspace_members SET status = 'removed', left_at = now()"
        " WHERE workspace_id = :ws AND user_id = :u",
        user=team["owner"],
        workspace=ws,
        ws=ws,
        u=team["other"],
    )
    with pytest.raises(DBAPIError, match="not allowed"):
        await set_participant(app_sessions, creator, ws, group, team["other"], status="active")


async def test_archived_group_is_read_only(
    app_sessions: Sessions, team: dict[str, uuid.UUID]
) -> None:
    ws, creator = team["ws"], team["member"]
    group = await make_group(app_sessions, ws, creator)
    await run(
        app_sessions,
        "UPDATE groups SET status = 'archived', archived_at = now(), archived_by = :me"
        " WHERE id = :g",
        user=creator,
        workspace=ws,
        g=group,
        me=creator,
    )
    with pytest.raises(DBAPIError, match="archived"):
        await add_participant(app_sessions, creator, ws, group, team["other"])
    with pytest.raises(DBAPIError, match="archived"):
        await run(
            app_sessions,
            "UPDATE groups SET name = 'still here' WHERE id = :g",
            user=creator,
            workspace=ws,
            g=group,
        )
    restored = await run(
        app_sessions,
        "UPDATE groups SET status = 'active', archived_at = NULL, archived_by = NULL"
        " WHERE id = :g RETURNING status",
        user=creator,
        workspace=ws,
        g=group,
    )
    assert [r.status for r in restored] == ["active"]


async def test_group_identity_is_immutable(
    app_sessions: Sessions, team: dict[str, uuid.UUID]
) -> None:
    group = await make_group(app_sessions, team["ws"], team["member"])
    with pytest.raises(DBAPIError, match="cannot be changed"):
        await run(
            app_sessions,
            "UPDATE groups SET created_by = :other WHERE id = :g",
            user=team["member"],
            workspace=team["ws"],
            g=group,
            other=team["other"],
        )


async def test_archived_workspace_takes_no_new_groups(
    app_sessions: Sessions, team: dict[str, uuid.UUID]
) -> None:
    await run(
        app_sessions,
        "UPDATE workspaces SET status = 'archived', archived_at = now() WHERE id = :ws",
        user=team["owner"],
        workspace=team["ws"],
        ws=team["ws"],
    )
    with pytest.raises(DBAPIError, match="archived"):
        await make_group(app_sessions, team["ws"], team["member"])


async def test_group_invitations_are_for_managers(
    app_sessions: Sessions, team: dict[str, uuid.UUID]
) -> None:
    ws, creator = team["ws"], team["member"]
    group = await make_group(app_sessions, ws, creator)
    await add_participant(app_sessions, creator, ws, group, team["other"])
    invite = (
        "INSERT INTO group_invitations (id, workspace_id, group_id, invitee_email, token_hash,"
        " expires_at, created_by) VALUES (:id, :ws, :g, 'friend@example.test', :hash, :exp, :me)"
        " RETURNING id"
    )
    params = {
        "ws": ws,
        "g": group,
        "exp": datetime.now(UTC) + timedelta(days=7),
    }
    created = await run(
        app_sessions,
        invite,
        user=creator,
        workspace=ws,
        id=uuid.uuid4(),
        hash=hashlib.sha256(secrets.token_bytes(32)).digest(),
        me=creator,
        **params,
    )
    assert len(created) == 1
    with pytest.raises(DBAPIError, match="row-level security"):
        await run(
            app_sessions,
            invite,
            user=team["other"],
            workspace=ws,
            id=uuid.uuid4(),
            hash=hashlib.sha256(secrets.token_bytes(32)).digest(),
            me=team["other"],
            **params,
        )
    seen = await run(
        app_sessions, "SELECT id FROM group_invitations", user=team["other"], workspace=ws
    )
    assert seen == []


async def test_external_participant_sees_co_participants_and_categories(
    app_sessions: Sessions, seed: AsyncEngine, team: dict[str, uuid.UUID]
) -> None:
    ws, creator, guest = team["ws"], team["member"], team["outsider"]
    group = await make_group(app_sessions, ws, creator)
    await add_external(seed, ws, group, creator, guest)
    profiles = await run(
        app_sessions, "SELECT id FROM users WHERE id = :c", user=guest, workspace=ws, c=creator
    )
    assert [r.id for r in profiles] == [creator]
    # Not everyone in the workspace, only people in a shared group.
    hidden = await run(
        app_sessions,
        "SELECT id FROM users WHERE id = :o",
        user=guest,
        workspace=ws,
        o=team["owner"],
    )
    assert hidden == []
    await run(
        app_sessions,
        "INSERT INTO categories (id, workspace_id, name, icon, color, created_by)"
        " VALUES (:id, :ws, 'Chai', 'cup', '#AA0000', :me)",
        user=team["admin"],
        workspace=ws,
        id=uuid.uuid4(),
        ws=ws,
        me=team["admin"],
    )
    names = {
        r.name
        for r in await run(app_sessions, "SELECT name FROM categories", user=guest, workspace=ws)
    }
    assert "Chai" in names
    assert "Food & Dining" in names
    # An external participant manages nothing.
    with pytest.raises(DBAPIError, match="row-level security"):
        await add_participant(app_sessions, guest, ws, group, team["other"])


async def test_system_categories_are_seeded_and_read_only(
    app_sessions: Sessions, team: dict[str, uuid.UUID]
) -> None:
    rows = await run(
        app_sessions,
        "SELECT id, name FROM categories WHERE workspace_id IS NULL",
        user=team["outsider"],
    )
    assert len(rows) == SYSTEM_CATEGORY_COUNT
    changed = await run(
        app_sessions,
        "UPDATE categories SET name = 'Mine' WHERE workspace_id IS NULL RETURNING id",
        user=team["owner"],
        workspace=team["ws"],
    )
    assert changed == []
    with pytest.raises(DBAPIError, match="row-level security"):
        await run(
            app_sessions,
            "INSERT INTO categories (id, name, icon, color) VALUES (:id, 'Fake', 'x', '#000000')",
            user=team["owner"],
            workspace=team["ws"],
            id=uuid.uuid4(),
        )


async def test_custom_categories_follow_roles_and_workspaces(
    app_sessions: Sessions, team: dict[str, uuid.UUID]
) -> None:
    ws = team["ws"]
    insert = (
        "INSERT INTO categories (id, workspace_id, name, icon, color, created_by)"
        " VALUES (:id, :ws, :name, 'tag', '#123ABC', :me)"
    )
    await run(
        app_sessions,
        insert,
        user=team["owner"],
        workspace=ws,
        id=uuid.uuid4(),
        ws=ws,
        name="Office",
        me=team["owner"],
    )
    with pytest.raises(DBAPIError, match="row-level security"):
        await run(
            app_sessions,
            insert,
            user=team["member"],
            workspace=ws,
            id=uuid.uuid4(),
            ws=ws,
            name="Snacks",
            me=team["member"],
        )
    # Same name as a live category in this workspace is refused.
    with pytest.raises(DBAPIError, match="uq_categories_active_name"):
        await run(
            app_sessions,
            insert,
            user=team["admin"],
            workspace=ws,
            id=uuid.uuid4(),
            ws=ws,
            name="office",
            me=team["admin"],
        )
    visible = {
        r.name
        for r in await run(
            app_sessions, "SELECT name FROM categories", user=team["viewer"], workspace=ws
        )
    }
    assert "Office" in visible
    elsewhere = await make_workspace(app_sessions, team["outsider"])
    other_view = {
        r.name
        for r in await run(
            app_sessions, "SELECT name FROM categories", user=team["outsider"], workspace=elsewhere
        )
    }
    assert "Office" not in other_view
    # Moving a category to another workspace is refused.
    with pytest.raises(DBAPIError):
        await run(
            app_sessions,
            "UPDATE categories SET workspace_id = :other WHERE name = 'Office'",
            user=team["owner"],
            workspace=ws,
            other=elsewhere,
        )
