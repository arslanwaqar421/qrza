"""Notifications in the database (migration 0017): only triggers write them, and
each user reads, marks and configures only their own."""

import uuid
from dataclasses import dataclass

import pytest
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncEngine

from .helpers import Sessions, add_member, make_user, make_workspace, run

pytestmark = pytest.mark.integration

FORGE = (
    "INSERT INTO notifications (user_id, workspace_id, category, title, body)"
    " VALUES (:to, :ws, 'security', 'Password changed', 'Reset it at evil.example')"
)
SEE = "SELECT id FROM notifications WHERE user_id = :who"


@dataclass(frozen=True)
class Setup:
    ws: uuid.UUID
    owner: uuid.UUID
    member: uuid.UUID
    other_ws: uuid.UUID  # the member's own second workspace
    note: uuid.UUID  # the member's notification of a role change by the owner


@pytest.fixture
async def setup(app_sessions: Sessions, seed: AsyncEngine) -> Setup:
    owner, member = await make_user(app_sessions), await make_user(app_sessions)
    ws = await make_workspace(app_sessions, owner)
    await add_member(seed, ws, owner, member, "member")
    await run(
        app_sessions,
        "UPDATE workspace_members SET role = 'viewer' WHERE user_id = :m",
        user=owner,
        workspace=ws,
        m=member,
    )
    [note] = await run(app_sessions, SEE, user=member, who=member)
    return Setup(ws, owner, member, await make_workspace(app_sessions, member), note.id)


def refused(error: pytest.ExceptionInfo[DBAPIError]) -> str | None:
    return getattr(error.value.orig, "sqlstate", None)


async def test_no_one_inserts_a_notification_directly(app_sessions: Sessions, setup: Setup) -> None:
    for actor, target in ((setup.owner, setup.member), (setup.member, setup.member)):
        for ws in (setup.ws, None):
            with pytest.raises(DBAPIError) as error:
                await run(app_sessions, FORGE, user=actor, workspace=ws, to=target, ws=setup.ws)
            assert refused(error) == "42501"
    # Nor through the producers: they are trigger functions nobody may call.
    [granted] = await run(
        app_sessions,
        "SELECT bool_or(has_function_privilege(p.oid, 'EXECUTE')) FROM pg_proc p"
        " WHERE p.pronamespace = 'app'::regnamespace AND p.proname LIKE 'notify\\_%'",
        user=setup.owner,
    )
    assert granted == (False,)


async def test_only_the_recipient_reads_and_marks_a_notification(
    app_sessions: Sessions, setup: Setup
) -> None:
    # The recipient, in any or no workspace.
    for ws in (None, setup.ws, setup.other_ws):
        seen = await run(app_sessions, SEE, user=setup.member, workspace=ws, who=setup.member)
        assert [r.id for r in seen] == [setup.note]
    # The actor, even as Owner with oversight in the workspace, sees and changes nothing.
    for ws in (None, setup.ws):
        assert (
            await run(
                app_sessions,
                "SELECT id FROM notifications",
                user=setup.owner,
                workspace=ws,
                oversight=True,
            )
            == []
        )
        marked = await run(
            app_sessions,
            "UPDATE notifications SET read_at = now() WHERE id = :id RETURNING id",
            user=setup.owner,
            workspace=ws,
            oversight=True,
            id=setup.note,
        )
        assert marked == []
    # Only read_at may change, and only to the recipient's own row.
    with pytest.raises(DBAPIError) as error:
        await run(
            app_sessions,
            "UPDATE notifications SET user_id = :to WHERE id = :id",
            user=setup.member,
            to=setup.owner,
            id=setup.note,
        )
    assert refused(error) == "42501"
    with pytest.raises(DBAPIError) as error:
        await run(app_sessions, "DELETE FROM notifications", user=setup.member)
    assert refused(error) == "42501"
    marked = await run(
        app_sessions,
        "UPDATE notifications SET read_at = now() WHERE id = :id RETURNING id",
        user=setup.member,
        id=setup.note,
    )
    assert [r.id for r in marked] == [setup.note]


async def test_preferences_are_each_users_own(app_sessions: Sessions, setup: Setup) -> None:
    own = (
        "INSERT INTO notification_preferences (user_id, category, channel, enabled)"
        " VALUES (:who, 'role_changed', 'push', false)"
    )
    await run(app_sessions, own, user=setup.member, who=setup.member)
    with pytest.raises(DBAPIError) as error:
        await run(app_sessions, own, user=setup.owner, workspace=setup.ws, who=setup.member)
    assert refused(error) == "42501"
    for ws in (None, setup.ws):
        assert (
            await run(
                app_sessions,
                "SELECT * FROM notification_preferences WHERE user_id = :who",
                user=setup.owner,
                workspace=ws,
                oversight=True,
                who=setup.member,
            )
            == []
        )
        changed = await run(
            app_sessions,
            "UPDATE notification_preferences SET enabled = true WHERE user_id = :who"
            " RETURNING user_id",
            user=setup.owner,
            workspace=ws,
            who=setup.member,
        )
        assert changed == []
    # Mandatory categories cannot be turned off, even directly.
    with pytest.raises(DBAPIError) as error:
        await run(
            app_sessions,
            "INSERT INTO notification_preferences (user_id, category, channel, enabled)"
            " VALUES (:who, 'security', 'email', false)",
            user=setup.member,
            who=setup.member,
        )
    assert refused(error) == "23514"


async def test_notifications_stay_in_their_workspace(
    app_sessions: Sessions, seed: AsyncEngine, setup: Setup
) -> None:
    """A user who acts in another workspace cannot aim a change there at a member
    of this one: role changes only reach members, and the notification is for the
    workspace in context."""
    stranger = await make_user(app_sessions)
    elsewhere = await make_workspace(app_sessions, stranger)
    changed = await run(
        app_sessions,
        "UPDATE workspace_members SET role = 'admin' WHERE user_id = :m RETURNING user_id",
        user=stranger,
        workspace=setup.ws,
        m=setup.member,
    )
    assert changed == []
    with pytest.raises(DBAPIError) as error:
        await run(
            app_sessions, FORGE, user=stranger, workspace=elsewhere, to=setup.member, ws=elsewhere
        )
    assert refused(error) == "42501"
    await add_member(seed, elsewhere, stranger, setup.member, "member")
    await run(
        app_sessions,
        "UPDATE workspace_members SET role = 'viewer' WHERE user_id = :m",
        user=stranger,
        workspace=elsewhere,
        m=setup.member,
    )
    seen = await run(
        app_sessions,
        "SELECT workspace_id FROM notifications WHERE user_id = :who ORDER BY created_at",
        user=setup.member,
        who=setup.member,
    )
    assert [r.workspace_id for r in seen] == [setup.ws, elsewhere]
    assert await run(app_sessions, "SELECT id FROM notifications", user=setup.owner) == []
