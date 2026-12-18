"""Delivery and push devices in the database (migration 0018): the actor sees only
the notifications their own open transaction caused, and each user only their
own devices."""

import uuid
from collections.abc import Sequence
from dataclasses import dataclass

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncEngine

from qrza.core.db import TenantContext, create_session_factory, tenant_session
from qrza.modules.notifications.public import DeliveryHook

from .helpers import (
    Draft,
    Sessions,
    add_member,
    add_participant,
    make_group,
    make_user,
    make_workspace,
    post_expense,
    run,
)

pytestmark = pytest.mark.integration

DEMOTE = "UPDATE workspace_members SET role = :role WHERE user_id = :m"
MINE = "SELECT id, user_id FROM notifications"
CAUSED = "SELECT notification_id, recipient_id FROM app.notifications_caused()"


@dataclass(frozen=True)
class World:
    ws: uuid.UUID
    owner: uuid.UUID
    admin: uuid.UUID
    ali: uuid.UUID
    sara: uuid.UUID
    group: uuid.UUID


@pytest.fixture
async def world(app_sessions: Sessions, seed: AsyncEngine) -> World:
    owner, admin, ali, sara = [await make_user(app_sessions) for _ in range(4)]
    ws = await make_workspace(app_sessions, owner)
    await add_member(seed, ws, owner, admin, "admin")
    for who in (ali, sara):
        await add_member(seed, ws, owner, who, "member")
    group = await make_group(app_sessions, ws, owner)
    for who in (ali, sara):
        await add_participant(app_sessions, owner, ws, group, who)
    return World(ws, owner, admin, ali, sara, group)


class Queue:
    def __init__(self) -> None:
        self.batches: list[list[tuple[uuid.UUID, uuid.UUID]]] = []

    async def enqueue(self, deliveries: Sequence[tuple[uuid.UUID, uuid.UUID]]) -> None:
        self.batches.append(list(deliveries))


async def test_the_actor_sees_only_what_this_transaction_caused(
    app_sessions: Sessions, world: World
) -> None:
    # Earlier notifications: one the admin caused, one the owner caused.
    await run(
        app_sessions, DEMOTE, user=world.admin, workspace=world.ws, role="viewer", m=world.ali
    )
    await run(
        app_sessions, DEMOTE, user=world.owner, workspace=world.ws, role="member", m=world.ali
    )

    context = TenantContext(user_id=world.owner, workspace_id=world.ws, oversight=True)
    async with tenant_session(app_sessions, context) as s:
        assert (await s.execute(text(CAUSED))).all() == []  # nothing written yet
        await s.execute(text(DEMOTE), {"role": "viewer", "m": world.sara})
        seen = (await s.execute(text(MINE))).all()
        caused = (await s.execute(text(CAUSED))).all()
    assert [r.user_id for r in seen] == [world.sara]
    assert caused == [(seen[0].id, world.sara)]

    # Once committed, the actor sees none of them again, even with oversight.
    for ws in (world.ws, None):
        assert await run(app_sessions, MINE, user=world.owner, workspace=ws, oversight=True) == []
        assert await run(app_sessions, CAUSED, user=world.owner, workspace=ws) == []
    # Nor does anyone who caused nothing in their own transaction.
    assert await run(app_sessions, MINE, user=world.admin, workspace=world.ws) == []
    # The recipients see their own, as before.
    assert len(await run(app_sessions, MINE, user=world.ali)) == 2
    # The actor still cannot mark them read.
    async with tenant_session(app_sessions, context) as s:
        await s.execute(text(DEMOTE), {"role": "member", "m": world.sara})
        marked = await s.execute(text("UPDATE notifications SET read_at = now() RETURNING id"))
        assert marked.all() == []


async def test_the_hook_queues_what_a_commit_caused_and_nothing_else(
    app_engine: AsyncEngine, world: World
) -> None:
    queue = Queue()
    sessions = create_session_factory(app_engine, [DeliveryHook(queue)])
    team_draft = Draft(
        amount="300.00",
        payers={world.owner: "300.00"},
        shares={world.owner: "100.00", world.ali: "100.00", world.sara: "100.00"},
        debts=[(world.ali, world.owner, "100.00"), (world.sara, world.owner, "100.00")],
    )

    @dataclass
    class Scope:
        ws: uuid.UUID
        group: uuid.UUID

    # The expense trigger is deferred to commit; the hook fires it first.
    await post_expense(sessions, Scope(world.ws, world.group), world.owner, team_draft)
    [batch] = queue.batches
    assert sorted(r for _, r in batch) == sorted([world.ali, world.sara])
    for note, recipient in batch:
        [row] = await run(
            sessions, "SELECT category FROM notifications WHERE id = :n", user=recipient, n=note
        )
        assert row.category == "expense_added"

    # Reading, writing nothing that notifies, and rolling back queue nothing.
    await run(sessions, "SELECT 1", user=world.owner, workspace=world.ws)
    await run(
        sessions,
        "INSERT INTO notification_preferences (user_id, category, channel, enabled)"
        " VALUES (:me, 'invitation', 'push', false)",
        user=world.owner,
        workspace=world.ws,
        me=world.owner,
    )
    with pytest.raises(RuntimeError):
        async with tenant_session(sessions, TenantContext(world.owner, world.ws)) as s:
            await s.execute(text(DEMOTE), {"role": "viewer", "m": world.ali})
            raise RuntimeError
    assert len(queue.batches) == 1


# ---------------------------------------------------------------- push devices

REGISTER = (
    "INSERT INTO push_devices (user_id, session_id, expo_push_token, platform, app_version)"
    " VALUES (:who, :sid, :token, 'android', '1.0.0') RETURNING id"
)


def token() -> str:
    return f"ExponentPushToken[{uuid.uuid4().hex}]"


async def sign_in(app_sessions: Sessions, who: uuid.UUID) -> uuid.UUID:
    """A live sign-in of ``who``, made as them."""
    sid = uuid.uuid4()
    await run(
        app_sessions,
        "INSERT INTO auth_sessions (id, user_id, family_id, refresh_token_hash, expires_at)"
        " VALUES (:sid, :me, :sid, :hash, now() + interval '1 day')",
        user=who,
        sid=sid,
        me=who,
        hash=uuid.uuid4().bytes * 2,
    )
    return sid


def refused(error: pytest.ExceptionInfo[DBAPIError]) -> str | None:
    return getattr(error.value.orig, "sqlstate", None)


async def test_devices_are_each_users_own(app_sessions: Sessions, world: World) -> None:
    theirs, sid = token(), await sign_in(app_sessions, world.ali)
    [device] = await run(
        app_sessions, REGISTER, user=world.ali, who=world.ali, sid=sid, token=theirs
    )
    with pytest.raises(DBAPIError) as error:
        await run(app_sessions, REGISTER, user=world.sara, who=world.ali, sid=sid, token=token())
    assert refused(error) == "42501"
    for ws in (None, world.ws):
        others = await run(
            app_sessions,
            "SELECT * FROM push_devices",
            user=world.owner,
            workspace=ws,
            oversight=True,
        )
        assert others == []
        touched = await run(
            app_sessions,
            "UPDATE push_devices SET app_version = '9' WHERE id = :id RETURNING id",
            user=world.owner,
            workspace=ws,
            id=device.id,
        )
        assert touched == []
    with pytest.raises(DBAPIError) as error:
        await run(app_sessions, "DELETE FROM push_devices", user=world.ali)
    assert refused(error) == "42501"

    # Presenting a token shows the one row that holds it, and only that row; it
    # can only be taken over, never left with its owner and changed.
    present = "SELECT set_config('app.push_token', :t, true)"
    async with tenant_session(app_sessions, TenantContext(user_id=world.sara)) as s:
        await s.execute(text(present), {"t": token()})
        assert (await s.execute(text("SELECT id FROM push_devices"))).all() == []
        await s.execute(text(present), {"t": theirs})
        assert [r.id for r in await s.execute(text("SELECT id FROM push_devices"))] == [device.id]
    with pytest.raises(DBAPIError) as error:
        async with tenant_session(app_sessions, TenantContext(user_id=world.sara)) as s:
            await s.execute(text(present), {"t": theirs})
            await s.execute(text("UPDATE push_devices SET app_version = '9'"))
    assert refused(error) == "42501"
    # Without a user, a presented token shows nothing.
    async with tenant_session(app_sessions, TenantContext()) as s:
        await s.execute(text(present), {"t": theirs})
        assert (await s.execute(text("SELECT id FROM push_devices"))).all() == []


async def test_revoking_a_sign_in_removes_its_devices(app_sessions: Sessions, world: World) -> None:
    sid, other = await sign_in(app_sessions, world.ali), await sign_in(app_sessions, world.ali)
    for session_id in (sid, other):
        await run(
            app_sessions,
            "INSERT INTO push_devices (user_id, session_id, expo_push_token, platform,"
            " app_version) VALUES (:me, :sid, :t, 'ios', '2.1')",
            user=world.ali,
            me=world.ali,
            sid=session_id,
            t=token(),
        )
    await run(
        app_sessions,
        "UPDATE auth_sessions SET revoked_at = now(), revoked_reason = 'logout' WHERE id = :sid",
        user=world.ali,
        sid=sid,
    )
    rows = await run(
        app_sessions,
        "SELECT expo_push_token IS NULL AS gone, removed_at IS NOT NULL AS removed"
        " FROM push_devices WHERE session_id = :sid",
        user=world.ali,
        sid=sid,
    )
    assert [(r.gone, r.removed) for r in rows] == [(True, True)]
    rows = await run(
        app_sessions,
        "SELECT removed_at IS NULL AS live FROM push_devices WHERE session_id = :sid",
        user=world.ali,
        sid=other,
    )
    assert [r.live for r in rows] == [True]


async def test_a_device_needs_a_sign_in_of_its_own_user(
    app_sessions: Sessions, world: World
) -> None:
    sid = await sign_in(app_sessions, world.sara)
    for session_id, sqlstate in ((None, "23502"), (sid, "23503")):
        with pytest.raises(DBAPIError) as error:
            await run(
                app_sessions,
                REGISTER,
                user=world.ali,
                who=world.ali,
                sid=session_id,
                token=token(),
            )
        assert refused(error) == sqlstate
