"""The transactional outbox (migration 0045) against the real database: events are
written in the transaction that caused them, the relay publishes each once, and
a consumer processes each once."""

import uuid
from dataclasses import dataclass

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncEngine

from qrza.core.db import TenantContext, create_session_factory, tenant_session
from qrza.core.outbox import OutboxEvent, already_processed, mark_processed, relay
from qrza.modules.notifications.public import DeliveryHook

from .helpers import OutboxQueue as Queue
from .helpers import Sessions, add_member, make_user, make_workspace, run

pytestmark = pytest.mark.integration

DEMOTE = "UPDATE workspace_members SET role = :role WHERE user_id = :m"
EVENTS = (
    "SELECT id, event_type, aggregate_id, workspace_id, published_at, processed_at, attempts,"
    " last_error, available_at > now() AS waiting FROM qrza.outbox_events WHERE user_id = :u"
    " ORDER BY id"
)


@dataclass(frozen=True)
class World:
    ws: uuid.UUID
    owner: uuid.UUID
    ali: uuid.UUID


class Broker:
    """Records what the relay publishes; refuses while ``fail`` is set."""

    def __init__(self) -> None:
        self.published: list[OutboxEvent] = []
        self.fail = False

    async def __call__(self, event: OutboxEvent) -> None:
        if self.fail:
            raise ConnectionError("broker down")
        self.published.append(event)

    def to(self, user: uuid.UUID) -> list[OutboxEvent]:
        return [e for e in self.published if e.user_id == user]


@pytest.fixture
async def world(app_sessions: Sessions, seed: AsyncEngine) -> World:
    # A pass takes the 100 recipients waiting longest: send what other tests left.
    while await relay(app_sessions, Broker()):
        pass
    owner, ali = await make_user(app_sessions), await make_user(app_sessions)
    ws = await make_workspace(app_sessions, owner)
    await add_member(seed, ws, owner, ali, "member")
    return World(ws, owner, ali)


@pytest.fixture
async def queue() -> Queue:
    return await Queue().start()


@pytest.fixture
def sessions(app_engine: AsyncEngine, queue: Queue) -> Sessions:
    return create_session_factory(app_engine, [DeliveryHook(queue)])


async def events(seed: AsyncEngine, user: uuid.UUID) -> list[tuple[object, ...]]:
    async with seed.connect() as conn:
        return [tuple(r) for r in await conn.execute(text(EVENTS), {"u": user})]


async def demote(sessions: Sessions, world: World) -> uuid.UUID:
    """The owner makes Ali a viewer: one role_changed notification for Ali."""
    await run(sessions, DEMOTE, user=world.owner, workspace=world.ws, role="viewer", m=world.ali)
    [(note,)] = await run(
        sessions,
        "SELECT id FROM notifications WHERE category = 'role_changed'",
        user=world.ali,
    )
    return uuid.UUID(str(note))


async def test_an_event_is_written_with_the_change_and_never_without_it(
    sessions: Sessions, seed: AsyncEngine, world: World, queue: Queue
) -> None:
    note = await demote(sessions, world)
    [event] = await events(seed, world.ali)
    assert event[1:] == ("notification.created", note, world.ws, None, None, 0, None, False)
    assert queue.batches == [[(note, world.ali)]]

    # Rolled back: neither the change nor its event stays, and nothing is nudged.
    context = TenantContext(user_id=world.owner, workspace_id=world.ws)
    with pytest.raises(RuntimeError):
        async with tenant_session(sessions, context) as s:
            await s.execute(text(DEMOTE), {"role": "member", "m": world.ali})
            raise RuntimeError("abort")
    assert len(await events(seed, world.ali)) == 1
    assert len(queue.batches) == 1


async def test_the_relay_publishes_each_event_once(
    sessions: Sessions, app_sessions: Sessions, seed: AsyncEngine, world: World
) -> None:
    note = await demote(sessions, world)
    broker = Broker()
    await relay(app_sessions, broker)
    mine = broker.to(world.ali)
    assert [(e.event_type, e.aggregate_id, e.workspace_id) for e in mine] == [
        ("notification.created", note, world.ws)
    ]
    [event] = await events(seed, world.ali)
    assert event[4] is not None  # published_at
    assert event[6] == 1  # attempts

    await relay(app_sessions, broker)
    assert broker.to(world.ali) == mine


async def test_a_failed_publish_waits_and_counts_an_attempt(
    sessions: Sessions, app_sessions: Sessions, seed: AsyncEngine, world: World
) -> None:
    await demote(sessions, world)
    broker = Broker()
    broker.fail = True
    await relay(app_sessions, broker)
    [event] = await events(seed, world.ali)
    assert (event[4], event[6], event[7], event[8]) == (None, 1, "ConnectionError", True)

    # Not ready yet: the next pass leaves it alone, even with the broker back.
    broker.fail = False
    await relay(app_sessions, broker)
    assert broker.to(world.ali) == []

    async with seed.begin() as conn:
        await conn.execute(
            text("UPDATE qrza.outbox_events SET available_at = now() WHERE user_id = :u"),
            {"u": world.ali},
        )
    await relay(app_sessions, broker)
    assert len(broker.to(world.ali)) == 1


async def test_a_consumer_processes_an_event_once_and_only_its_recipient_can(
    sessions: Sessions, app_sessions: Sessions, seed: AsyncEngine, world: World
) -> None:
    await demote(sessions, world)
    [event] = await events(seed, world.ali)
    event_id = int(str(event[0]))
    assert await already_processed(app_sessions, event_id, world.ali) is False
    await mark_processed(app_sessions, event_id, world.owner)  # not theirs: nothing
    assert await already_processed(app_sessions, event_id, world.ali) is False
    assert await already_processed(app_sessions, event_id, world.owner) is False
    await mark_processed(app_sessions, event_id, world.ali)
    [after] = await events(seed, world.ali)
    assert after[5] is not None  # processed_at
    await mark_processed(app_sessions, event_id, world.ali)  # a second time: unchanged
    assert await events(seed, world.ali) == [after]
    assert await already_processed(app_sessions, event_id, world.ali) is True


@pytest.mark.parametrize(
    "change",
    [
        "published_at = NULL",
        "published_at = now() + interval '1 day'",
        "processed_at = now()",  # and once more, below
        "attempts = 0",
    ],
)
async def test_an_event_is_published_and_processed_once(
    sessions: Sessions, app_sessions: Sessions, world: World, change: str
) -> None:
    note = await demote(sessions, world)
    await relay(app_sessions, Broker())
    stamp = "UPDATE outbox_events SET processed_at = now() WHERE aggregate_id = :n"
    await run(app_sessions, stamp, user=world.ali, n=note)
    with pytest.raises(DBAPIError, match=r"once|only go up"):
        await run(
            app_sessions,
            f"UPDATE outbox_events SET {change} WHERE aggregate_id = :n",  # noqa: S608
            user=world.ali,
            n=note,
        )


async def test_an_event_cannot_be_rewritten(
    sessions: Sessions, app_sessions: Sessions, world: World
) -> None:
    note = await demote(sessions, world)
    with pytest.raises(DBAPIError, match="permission denied"):
        await run(
            app_sessions,
            "UPDATE outbox_events SET aggregate_id = gen_random_uuid() WHERE aggregate_id = :n",
            user=world.ali,
            n=note,
        )


async def test_nobody_else_sees_an_event(
    sessions: Sessions, app_sessions: Sessions, world: World
) -> None:
    await demote(sessions, world)
    count = "SELECT count(*) FROM outbox_events"
    assert await run(app_sessions, count, user=world.ali) == [(1,)]
    assert await run(app_sessions, count, user=world.owner) == [(0,)]
    assert await run(app_sessions, count) == [(0,)]
