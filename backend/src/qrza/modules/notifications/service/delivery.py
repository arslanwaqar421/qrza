"""Push and email delivery of notifications.

The notify_* triggers write notifications in the actor's transaction, where
row-level security hides other users' rows. ``DeliveryHook`` runs last before
that transaction commits and asks the database which notifications it caused
(``app.notifications_caused``: only this transaction's, and only their ids and
recipients), which also writes one ``notification.created`` outbox event per
notification in that same transaction (migration 0045). Once it has committed,
the hook nudges the outbox relay (at most once a second), which queues one
``qrza.deliver_notification`` task per event with just the ids; Beat runs the
relay every few seconds too, so a lost nudge only delays delivery.

The worker runs ``deliver`` as the recipient: it reads the notification, their
preferences, devices and, for email, their own profile, all through the same
row-level security as the API. An account that is not active gets nothing, nor
does anyone no longer an active member of the notification's workspace or, for
an external participant, of the group it is about (a retry can come an hour
later, and checks again); otherwise mandatory categories always go out, push
only to devices whose sign-in is live and with generic text (the ids in its data
let the app fetch the details after sign-in), email only to a verified address.
Once a push reached a device or a mail was queued, the notification's
``sent_at`` is set. A ``comment`` notification goes out by push and email only
when no earlier one to the recipient about the same expense was sent in the five
minutes before it (a busy thread rings at most once every five minutes; the
inbox keeps every row). A device Expo reports as no longer registered is removed.
Tokens and message text are never logged.
"""

import uuid
from collections.abc import Sequence
from typing import Protocol

from anyio import to_thread
from celery import Celery
from redis import Redis
from redis.exceptions import RedisError
from sqlalchemy.ext.asyncio import AsyncSession

from qrza.core.db import AfterCommit, TenantContext, tenant_session
from qrza.core.logging import get_logger
from qrza.core.mail import AppLinks, EmailMessage, Mailer
from qrza.core.outbox import RELAY_EVERY_SECONDS, RELAY_QUEUE, RELAY_TASK
from qrza.core.push import DEVICE_NOT_REGISTERED, PushError, PushMessage, PushSender
from qrza.modules.auth.public import get_own_profile
from qrza.modules.notifications.domain.model import MAX_PUSH_DEVICES, enabled
from qrza.modules.notifications.repo import devices
from qrza.modules.notifications.repo import notifications as repo
from qrza.modules.notifications.repo.notifications import NotificationRow
from qrza.modules.notifications.service.notifications import Sessions

DELIVER_TASK = "qrza.deliver_notification"
DELIVERY_QUEUE = "notifications"

# Categories sent out at most once per entity in this many seconds (counting
# only the ones actually sent).
QUIET_CATEGORIES = frozenset({"comment"})
QUIET_SECONDS = 300

# Commits that wrote events within this many seconds of a nudge send no other:
# the relay pass that nudge starts, or Beat's next one, takes their events too.
NUDGE_QUIET_SECONDS = 1
_NUDGE_MARK = "qrza:outbox:nudged"

log = get_logger(__name__)


class DeliveryQueue(Protocol):
    async def enqueue(self) -> None:
        """Told, after a commit, that the outbox holds new events."""


class CeleryDeliveryQueue:
    """Nudges the outbox relay; the events themselves are already committed.

    At most one nudge per ``NUDGE_QUIET_SECONDS`` (a Redis mark set with NX), so
    a burst of commits queues one relay task, not one each. If Redis cannot be
    asked, it nudges anyway. A nudge left unrun for ``RELAY_EVERY_SECONDS``
    expires: by then Beat has queued a pass of its own.
    """

    def __init__(self, celery: Celery, marks: Redis) -> None:
        self._celery = celery
        self._marks = marks

    async def enqueue(self) -> None:
        # Redis and the broker are network calls, so they run off the event loop.
        await to_thread.run_sync(self._nudge)

    def _nudge(self) -> None:
        try:
            if not self._marks.set(_NUDGE_MARK, "1", nx=True, ex=NUDGE_QUIET_SECONDS):
                return
        except (RedisError, OSError) as error:
            log.warning("outbox_nudge_mark_failed", error=type(error).__name__)
        self._celery.send_task(RELAY_TASK, queue=RELAY_QUEUE, expires=RELAY_EVERY_SECONDS)


class DeliveryHook:
    """The session factory's commit hook (``qrza.core.db.CommitHook``)."""

    def __init__(self, queue: DeliveryQueue) -> None:
        self.queue = queue

    async def __call__(self, session: AsyncSession, context: TenantContext) -> AfterCommit | None:
        # Notifications are only written with a user in context: most with a
        # workspace too, security notices (a device that moved) without one.
        if context.user_id is None:
            return None
        caused = await repo.caused(session)
        if not caused:
            return None

        async def enqueue() -> None:
            try:
                await self.queue.enqueue()
            except Exception as error:  # the events are committed: Beat's relay sends them
                log.warning("outbox_nudge_failed", error=type(error).__name__, count=len(caused))

        return enqueue


# What a push says: never a name, an amount, a comment or a description (a lock
# screen shows it to anyone holding the phone), only what kind of thing happened.
# The app reads the notification itself after sign-in, from the ids in ``data``.
PUSH_TITLE = "QRZA"
PUSH_BODIES: dict[str, str] = {
    "expense_added": "An expense was added in one of your groups.",
    "expense_changed": "An expense in one of your groups changed.",
    "comment": "There is a new comment on an expense.",
    "settlement_pending": "A settlement needs your attention.",
    "settlement_confirmed": "A settlement was confirmed.",
    "settlement_rejected": "A settlement was rejected.",
    "invitation": "You were added to a group.",
    "role_changed": "Your role in a workspace changed.",
    "ownership_transfer": "There is an update about a workspace's ownership.",
    "security": "There is a security update about your account.",
    "recurring_failed": "A scheduled expense could not be added.",
}
PUSH_FALLBACK_BODY = "You have a new notification."


def _push(note: NotificationRow, token: str) -> PushMessage:
    data = {"notification_id": str(note.id), "category": note.category}
    if note.workspace_id is not None:
        data["workspace_id"] = str(note.workspace_id)
    if note.entity_type is not None and note.entity_id is not None:
        data["entity_type"] = note.entity_type
        data["entity_id"] = str(note.entity_id)
    # Several payments made together open the list of them, not the first alone.
    if isinstance(count := note.data.get("count"), int) and count > 1:
        data["count"] = str(count)
    body = PUSH_BODIES.get(note.category, PUSH_FALLBACK_BODY)
    return PushMessage(to=token, title=PUSH_TITLE, body=body, data=data)


def _email(note: NotificationRow, to: str, links: AppLinks) -> EmailMessage:
    body = (
        f"{note.title}\n\n{note.body}\n\n"
        f"Open QRZA to see it: {links.notifications()}\n\n"
        "You can choose which notifications reach you by email in the app's settings.\n"
    )
    return EmailMessage(to=to, subject=f"QRZA: {note.title}", body=body)


async def deliver(
    sessions: Sessions,
    notification_id: uuid.UUID,
    user_id: uuid.UUID,
    *,
    push: PushSender | None,
    mailer: Mailer | None,
    links: AppLinks,
    email: bool = True,
) -> None:
    """Send one notification to its recipient ``user_id`` by push and email, as
    their preferences say; nothing at all unless their account is active.
    ``push`` or ``mailer`` None: that channel is off. ``email`` False skips mail
    (a retry of the push part). Push goes first; a failure to queue the mail is
    logged and does not undo it. A push failure (``PushError``) is raised once
    the mail is queued, a transient one (``PushTransientError``) for the caller
    to retry."""
    profile = await get_own_profile(sessions, user_id)
    if profile is None or profile.status != "active":
        return
    async with tenant_session(sessions, TenantContext(user_id=user_id)) as session:
        note = await repo.own(session, notification_id)
        if note is None:
            return
        if note.category in QUIET_CATEGORIES and await repo.has_recent_sent_like(
            session, note, QUIET_SECONDS
        ):
            return
        stored = await repo.preferences(session)
        targets = (
            await devices.targets(session, MAX_PUSH_DEVICES)
            if push is not None and enabled(stored, note.category, "push")
            else []
        )
    failed: PushError | None = None
    sent = False
    if push is not None and targets:
        try:
            sent = await _send_push(sessions, user_id, push, note, targets)
        except PushError as error:
            failed = error
    if (
        email
        and mailer is not None
        and profile.email is not None
        and profile.email_verified_at is not None
        and enabled(stored, note.category, "email")
    ):
        try:
            await mailer.send(_email(note, profile.email, links))
            sent = True
        except Exception as error:  # the push stands; addresses and text stay out of logs
            log.error(
                "notification_mail_enqueue_failed",
                error=type(error).__name__,
                notification_id=str(note.id),
            )
    if sent:
        async with tenant_session(sessions, TenantContext(user_id=user_id)) as session:
            await repo.mark_sent(session, note.id)
    if failed is not None:
        raise failed


async def _send_push(
    sessions: Sessions,
    user_id: uuid.UUID,
    push: PushSender,
    note: NotificationRow,
    targets: Sequence[devices.Target],
) -> bool:
    """Push to ``targets``; whether any device took it."""
    tickets = await push.send([_push(note, t.token) for t in targets])
    gone = [
        t
        for t, ticket in zip(targets, tickets, strict=True)
        if ticket.error == DEVICE_NOT_REGISTERED
    ]
    if gone:
        async with tenant_session(sessions, TenantContext(user_id=user_id)) as session:
            await devices.remove_targets(session, gone)
    refused = sorted({t.error for t in tickets if t.error and t.error != DEVICE_NOT_REGISTERED})
    if refused:
        log.warning("push_tickets_refused", errors=refused, notification_id=str(note.id))
    return any(t.error is None for t in tickets)
