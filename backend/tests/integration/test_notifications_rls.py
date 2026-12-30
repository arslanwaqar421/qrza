"""Notifications in the database (migration 0017): only triggers write them, and
each user reads, marks and configures only their own."""

import uuid
from dataclasses import dataclass

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncEngine

from qrza.core.db import create_session_factory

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


CONTEXT = "SELECT set_config('app.user_id', :user, true), set_config('app.workspace_id', :ws, true)"
COUNT = "SELECT count(*) FROM qrza.notifications"


async def test_a_change_outside_the_workspace_in_context_is_not_notified(
    app_sessions: Sessions, seed: AsyncEngine, setup: Setup
) -> None:
    """Each producer returns before inserting when the changed row is not in the
    workspace in context, so a notification can never abort the change itself.
    qrza_app has no path to such a change, so it is made as the superuser, which
    row-level security does not hold back, with no or another workspace in context."""
    before = len(await run(app_sessions, SEE, user=setup.member, who=setup.member))
    superuser = create_session_factory(seed)
    for role, ws in (("member", None), ("viewer", setup.other_ws)):
        changed = await run(
            superuser,
            "UPDATE qrza.workspace_members SET role = :role"
            " WHERE workspace_id = :ws AND user_id = :m RETURNING user_id",
            user=setup.owner,
            workspace=ws,
            role=role,
            ws=setup.ws,
            m=setup.member,
        )
        assert [r.user_id for r in changed] == [setup.member]
    assert len(await run(app_sessions, SEE, user=setup.member, who=setup.member)) == before

    # Settlements, ownership transfers and groups check the context before the producer
    # runs, so their producers are tried on stand-in tables, then rolled back.
    async with seed.connect() as conn:
        await conn.begin()
        for sql in (
            "CREATE TEMP TABLE settlements (id uuid, workspace_id uuid, group_id uuid,"
            " payer_user_id uuid, recipient_user_id uuid, amount numeric, currency text,"
            " status text)",
            "CREATE TRIGGER notify AFTER INSERT ON pg_temp.settlements"
            " REFERENCING NEW TABLE AS changed FOR EACH STATEMENT"
            " EXECUTE FUNCTION app.notify_settlement()",
            "CREATE TEMP TABLE transfers (id uuid, workspace_id uuid, from_user_id uuid,"
            " to_user_id uuid, status text)",
            "CREATE TRIGGER notify AFTER INSERT ON pg_temp.transfers"
            " FOR EACH ROW EXECUTE FUNCTION app.notify_ownership_transfer()",
            "CREATE TEMP TABLE added (workspace_id uuid, group_id uuid, user_id uuid)",
            "CREATE TRIGGER notify AFTER INSERT ON pg_temp.added"
            " FOR EACH ROW EXECUTE FUNCTION app.notify_group_added()",
        ):
            await conn.execute(text(sql))
        pay = text(
            "INSERT INTO pg_temp.settlements VALUES"
            " (gen_random_uuid(), :ws, gen_random_uuid(), :payer, :to, 10, 'PKR', 'pending')"
        )
        offer = text(
            "INSERT INTO pg_temp.transfers VALUES (gen_random_uuid(), :ws, :owner, :to, 'pending')"
        )
        add = text("INSERT INTO pg_temp.added VALUES (:ws, gen_random_uuid(), :to)")
        start = await conn.scalar(text(COUNT))
        for context in ("", str(setup.other_ws), str(setup.ws)):
            await conn.execute(text(CONTEXT), {"user": str(setup.member), "ws": context})
            await conn.execute(pay, {"ws": setup.ws, "payer": setup.member, "to": setup.owner})
            await conn.execute(text(CONTEXT), {"user": str(setup.owner), "ws": context})
            await conn.execute(offer, {"ws": setup.ws, "owner": setup.owner, "to": setup.member})
            await conn.execute(add, {"ws": setup.ws, "to": setup.member})
            added = await conn.scalar(text(COUNT)) - start
            # Only the workspace in context produces the notifications.
            assert added == (3 if context == str(setup.ws) else 0), context
        await conn.rollback()
