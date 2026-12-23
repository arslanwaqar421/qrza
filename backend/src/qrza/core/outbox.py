"""The transactional outbox's relay and its consumers' side (SAD 7.1).

Work is written to ``outbox_events`` in the transaction that caused it
(migration 0045). ``relay`` runs in the worker, nudged after each commit that
wrote events and every few seconds by Beat as a safety net: it asks which
recipients have events ready, then for each claims their rows as them (FOR
UPDATE SKIP LOCKED, so relays running at once never take the same row), hands
each to ``publish`` and stamps it published, all in one transaction. A publish
that fails counts an attempt and the rest of that recipient's batch waits,
longer after each failure. An event can still be published twice (a crash
after queueing it, before the commit), so a consumer asks ``already_processed``
before it works and calls ``mark_processed`` once the work is done: a crash
in between leaves the event to the redelivered task.
"""

import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from qrza.core.db import TenantContext, tenant_session
from qrza.core.logging import get_logger

RELAY_TASK = "qrza.relay_outbox"
RELAY_QUEUE = "critical"
RELAY_EVERY_SECONDS = 5
# Per pass: this many recipients, and this many events of each.
RELAY_RECIPIENTS = 100
RELAY_EVENTS_PER_RECIPIENT = 100
# The wait after a failed publish doubles with each attempt, up to this.
RETRY_MAX_SECONDS = 300
LAST_ERROR_MAX_LENGTH = 200

log = get_logger(__name__)


@dataclass(frozen=True, slots=True)
class OutboxEvent:
    id: int
    user_id: uuid.UUID
    workspace_id: uuid.UUID | None
    event_type: str
    aggregate_id: uuid.UUID


Publish = Callable[[OutboxEvent], Awaitable[None]]
Sessions = async_sessionmaker[AsyncSession]


async def _claim(session: AsyncSession, limit: int) -> list[OutboxEvent]:
    rows = await session.execute(
        text(
            "SELECT id, user_id, workspace_id, event_type, aggregate_id FROM outbox_events"
            " WHERE user_id = app.current_user_id() AND published_at IS NULL"
            " AND available_at <= now() ORDER BY id LIMIT :limit FOR UPDATE SKIP LOCKED"
        ),
        {"limit": limit},
    )
    return [
        OutboxEvent(r.id, r.user_id, r.workspace_id, r.event_type, r.aggregate_id) for r in rows
    ]


async def _relay_recipient(sessions: Sessions, user_id: uuid.UUID, publish: Publish) -> int:
    """Publish one recipient's ready events; how many went out."""
    async with tenant_session(sessions, TenantContext(user_id=user_id)) as session:
        events = await _claim(session, RELAY_EVENTS_PER_RECIPIENT)
        published: list[int] = []
        failed: Exception | None = None
        for event in events:
            try:
                await publish(event)
            except Exception as error:  # the broker: the rest waits for a later pass
                # Stop at the first failure rather than try the others: a broker
                # that is down fails every publish alike, each after its own
                # timeout. The recipient's other events wait with it, at most
                # RETRY_MAX_SECONDS.
                failed = error
                break
            published.append(event.id)
        if published:
            await session.execute(
                text(
                    "UPDATE outbox_events SET published_at = now(), attempts = attempts + 1"
                    " WHERE id = ANY(:ids)"
                ),
                {"ids": published},
            )
        if failed is not None:
            waiting = [e.id for e in events[len(published) :]]
            await session.execute(
                text(
                    "UPDATE outbox_events SET attempts = attempts + 1, last_error = :error,"
                    " available_at = now() + make_interval(secs => least(:cap, 2 ^ attempts))"
                    " WHERE id = ANY(:ids)"
                ),
                {
                    "ids": waiting,
                    "error": type(failed).__name__[:LAST_ERROR_MAX_LENGTH],
                    "cap": RETRY_MAX_SECONDS,
                },
            )
            log.warning("outbox_publish_failed", error=type(failed).__name__, waiting=len(waiting))
    return len(published)


async def relay(sessions: Sessions, publish: Publish) -> int:
    """One pass over the events that are ready; how many were published."""
    async with tenant_session(sessions, TenantContext()) as session:
        recipients = list(
            (
                await session.execute(
                    text("SELECT app.outbox_pending_recipients(:limit)"),
                    {"limit": RELAY_RECIPIENTS},
                )
            ).scalars()
        )
    total = 0
    for user_id in recipients:
        total += await _relay_recipient(sessions, user_id, publish)
    return total


async def already_processed(sessions: Sessions, event_id: int, user_id: uuid.UUID) -> bool:
    """Whether the event was processed, as its recipient (False for anyone else)."""
    async with tenant_session(sessions, TenantContext(user_id=user_id)) as session:
        found = await session.scalar(
            text(
                "SELECT processed_at IS NOT NULL FROM outbox_events"
                " WHERE id = :id AND user_id = app.current_user_id()"
            ),
            {"id": event_id},
        )
        return bool(found)


async def mark_processed(sessions: Sessions, event_id: int, user_id: uuid.UUID) -> None:
    """Stamp the event processed, as its recipient, once its work is done; a
    second call (or anyone else's) changes nothing."""
    async with tenant_session(sessions, TenantContext(user_id=user_id)) as session:
        await session.execute(
            text(
                "UPDATE outbox_events SET processed_at = now()"
                " WHERE id = :id AND user_id = app.current_user_id() AND processed_at IS NULL"
            ),
            {"id": event_id},
        )
