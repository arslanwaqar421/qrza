"""Push and email delivery of notifications, against the real database: the API
queues what a request caused, and ``deliver`` (the worker's job, run here
directly) sends it to the recipient as their preferences say."""

import uuid
from collections.abc import AsyncIterator, Sequence
from dataclasses import dataclass, field
from typing import Any

import httpx2
import pytest
from sqlalchemy import text as sql
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncEngine
from structlog.testing import capture_logs

from qrza.core.config import Settings
from qrza.core.db import TenantContext, tenant_session
from qrza.core.mail import AppLinks, EmailMessage
from qrza.core.push import PushMessage, PushTicket
from qrza.main import create_app
from qrza.modules.notifications.public import deliver

from .helpers import OutboxQueue as Queue
from .helpers import Sessions, run
from .test_email_password_api import CapturingMailer
from .test_expenses_api import body, post, trip
from .test_group_invitations_api import answer, invited_token
from .test_groups_api import Api, Person, Team, create_group, team
from .test_notifications_api import inbox, matrix
from .test_ownership_transfers_api import offer
from .test_settlements_api import bills, pay_together, policy, together
from .test_workspaces_api import execute, random_ip, verify

pytestmark = pytest.mark.integration

__all__ = ["team"]  # fixtures used by name

LINKS = AppLinks("https://app.qrza.example")


@dataclass
class Push:
    """Answers DeviceNotRegistered for the tokens in ``unknown``."""

    unknown: set[str] = field(default_factory=set)
    sent: list[PushMessage] = field(default_factory=list)

    async def send(self, messages: Sequence[PushMessage]) -> list[PushTicket]:
        self.sent.extend(messages)
        return [
            PushTicket("DeviceNotRegistered" if m.to in self.unknown else None) for m in messages
        ]


@dataclass
class Mail:
    sent: list[EmailMessage] = field(default_factory=list)

    async def send(self, message: EmailMessage) -> None:
        self.sent.append(message)


@pytest.fixture
async def queue() -> Queue:
    return await Queue().start()


@pytest.fixture
async def api(db_settings: Settings, queue: Queue) -> AsyncIterator[Api]:
    """The app with push on, its delivery queue replaced by ``queue``."""
    app = create_app(db_settings.model_copy(update={"push_enabled": True}))
    async with app.router.lifespan_context(app):
        app.state.notification_delivery.queue = queue
        transport = httpx2.ASGITransport(app=app, client=(random_ip(), 40000))
        async with httpx2.AsyncClient(transport=transport, base_url="http://test") as http:
            yield Api(app=app, http=http)


def token() -> str:
    return f"ExponentPushToken[{uuid.uuid4().hex}]"


async def devices(api: Api, who: Person, count: int = 2) -> list[str]:
    tokens = [token() for _ in range(count)]
    for t in tokens:
        await api.ok(
            "POST",
            "/me/push-devices",
            who,
            {"expo_push_token": t, "platform": "ios", "app_version": "1.0"},
        )
    return tokens


async def expense_for(api: Api, team: Team, queue: Queue) -> uuid.UUID:
    """The member adds an expense shared with the other member; the queued id."""
    group = await trip(api, team)
    queue.queued.clear()
    created = await post(api, team, group, team.member, body(team.member, team.member, team.other))
    assert created.status_code == 201, created.text
    [(note, recipient)] = queue.queued
    assert recipient == team.other.id
    return note


async def send(
    sessions: Sessions, note: uuid.UUID, who: Person, **options: Any
) -> tuple[Push, Mail]:
    push: Push = options.pop("push", Push())
    mail = Mail()
    await deliver(sessions, note, who.id, push=push, mailer=mail, links=LINKS, **options)
    return push, mail


async def test_a_request_queues_each_notification_it_caused_once_committed(
    api: Api, team: Team, queue: Queue
) -> None:
    note = await expense_for(api, team, queue)
    [seen] = await inbox(api, team.other)
    assert seen["id"] == str(note)
    # Requests that cause nothing queue nothing.
    await api.ok("GET", f"{team.path}/groups", team.member)
    await api.ok("PUT", "/me/notification-preferences", team.member, matrix())
    assert queue.queued == [(note, team.other.id)]


async def test_a_push_says_when_it_is_about_several_payments(
    api: Api, team: Team, queue: Queue, app_sessions: Sessions
) -> None:
    await devices(api, team.member)
    await policy(api, team, "recipient_confirmation")
    _, debts = await bills(api, team, "300.00", "100.00")
    queue.queued.clear()
    sent = together([(debt, "10.00") for debt in debts])
    assert (await pay_together(api, team, team.other, sent)).status_code == 201
    [(note, recipient)] = queue.queued  # one for both payments
    assert recipient == team.member.id
    push, _ = await send(app_sessions, note, team.member)
    assert push.sent[0].body == "A settlement needs your attention."
    assert push.sent[0].data["count"] == "2"


async def test_push_goes_to_the_recipients_devices_and_mail_only_when_chosen(
    api: Api, team: Team, queue: Queue, app_sessions: Sessions, seed: AsyncEngine
) -> None:
    tokens = await devices(api, team.other)
    await devices(api, team.member)  # the actor's own devices get nothing
    await verify(seed, team.other)
    note = await expense_for(api, team, queue)

    # Defaults: push on, email off for expenses.
    push, mail = await send(app_sessions, note, team.other)
    assert sorted(m.to for m in push.sent) == sorted(tokens)
    message = push.sent[0]
    # Generic text only: no name, title or amount reaches a lock screen.
    assert (message.title, message.body) == ("QRZA", "An expense was added in one of your groups.")
    assert message.data["notification_id"] == str(note)
    assert message.data["category"] == "expense_added"
    assert set(message.data) == {
        "notification_id",
        "category",
        "workspace_id",
        "entity_type",
        "entity_id",
    }
    for text in ("Member", "Groceries", "300"):
        assert all(text not in value for value in (message.title, message.body))
        # Ids are checked below: a random one can hold "300" by chance.
        assert all(text not in v for k, v in message.data.items() if not k.endswith("_id"))
    for key in ("notification_id", "workspace_id", "entity_id"):
        assert str(uuid.UUID(message.data[key])) == message.data[key]
    assert mail.sent == []

    # Email on, push off.
    await api.ok(
        "PUT",
        "/me/notification-preferences",
        team.other,
        matrix(expense_added={"in_app": True, "push": False, "email": True}),
    )
    push, mail = await send(app_sessions, note, team.other)
    assert push.sent == []
    [email] = mail.sent
    assert (email.to, email.subject) == (team.other.email, "QRZA: New expense")
    assert 'Member added "Groceries": PKR 300.00' in email.body
    assert "https://app.qrza.example/notifications" in email.body
    # A retry of the push part sends no second mail; no mailer, no mail.
    assert (await send(app_sessions, note, team.other, email=False))[1].sent == []
    await deliver(app_sessions, note, team.other.id, push=None, mailer=None, links=LINKS)


async def test_no_mail_to_an_unverified_address(
    api: Api, team: Team, queue: Queue, app_sessions: Sessions, seed: AsyncEngine
) -> None:
    await execute(
        seed, "UPDATE qrza.users SET email_verified_at = NULL WHERE id = :id", id=team.other.id
    )
    await api.ok(
        "PUT",
        "/me/notification-preferences",
        team.other,
        matrix(expense_added={"in_app": True, "push": True, "email": True}),
    )
    note = await expense_for(api, team, queue)
    _, mail = await send(app_sessions, note, team.other)
    assert mail.sent == []


async def test_mandatory_categories_always_go_out(
    api: Api, team: Team, queue: Queue, app_sessions: Sessions, seed: AsyncEngine
) -> None:
    everything_off = {"in_app": False, "push": False, "email": False}
    await api.ok(
        "PUT",
        "/me/notification-preferences",
        team.admin,
        matrix(**{c: everything_off for c in ("ownership_transfer", "role_changed")}),
    )
    tokens = await devices(api, team.admin, count=1)
    await verify(seed, team.admin)
    queue.queued.clear()
    await offer(api, team, team.admin)
    [(note, recipient)] = queue.queued
    assert recipient == team.admin.id
    push, mail = await send(app_sessions, note, team.admin)
    assert [m.to for m in push.sent] == tokens
    assert [(m.to, m.subject) for m in mail.sent] == [(team.admin.email, "QRZA: Ownership offered")]


async def test_only_the_recipient_can_be_delivered_to(
    api: Api, team: Team, queue: Queue, app_sessions: Sessions, seed: AsyncEngine
) -> None:
    await devices(api, team.member)
    await verify(seed, team.member)
    note = await expense_for(api, team, queue)
    # Named with someone else as recipient, the notification is not found.
    push, mail = await send(app_sessions, note, team.member)
    assert (push.sent, mail.sent) == ([], [])


async def test_a_device_expo_no_longer_knows_is_removed(
    api: Api, team: Team, queue: Queue, app_sessions: Sessions
) -> None:
    stale, kept = await devices(api, team.other)
    note = await expense_for(api, team, queue)
    push, _ = await send(app_sessions, note, team.other, push=Push(unknown={stale}))
    assert len(push.sent) == 2
    rows = await run(
        app_sessions,
        "SELECT expo_push_token FROM push_devices WHERE removed_at IS NULL",
        user=team.other.id,
    )
    assert [r.expo_push_token for r in rows] == [kept]
    push, _ = await send(app_sessions, note, team.other)
    assert [m.to for m in push.sent] == [kept]


async def test_no_push_to_a_device_whose_sign_in_expired(
    api: Api, team: Team, queue: Queue, app_sessions: Sessions, seed: AsyncEngine
) -> None:
    await devices(api, team.other)
    note = await expense_for(api, team, queue)
    await execute(
        seed,
        "UPDATE qrza.auth_sessions SET expires_at = created_at WHERE user_id = :u",
        u=team.other.id,
    )
    push, _ = await send(app_sessions, note, team.other)
    assert push.sent == []


async def test_an_account_that_is_not_active_gets_nothing(
    api: Api, team: Team, queue: Queue, app_sessions: Sessions, seed: AsyncEngine
) -> None:
    await devices(api, team.admin, count=1)
    await verify(seed, team.admin)
    queue.queued.clear()
    await offer(api, team, team.admin)  # a mandatory category
    [(note, _)] = queue.queued
    await execute(
        seed, "UPDATE qrza.users SET status = 'deactivated' WHERE id = :u", u=team.admin.id
    )
    push, mail = await send(app_sessions, note, team.admin)
    assert (push.sent, mail.sent) == ([], [])


async def test_someone_removed_from_the_workspace_gets_nothing(
    api: Api, team: Team, queue: Queue, app_sessions: Sessions, seed: AsyncEngine
) -> None:
    await devices(api, team.member, count=1)
    await verify(seed, team.member)
    await api.ok("PUT", "/me/notification-preferences", team.member, matrix())  # mail on too
    queue.queued.clear()
    await api.ok("PATCH", f"{team.path}/members/{team.member.id}", team.owner, {"role": "viewer"})
    [(note, recipient)] = queue.queued
    assert recipient == team.member.id
    push, mail = await send(app_sessions, note, team.member)
    assert (len(push.sent), len(mail.sent)) == (1, 1)

    removed = await api.call("DELETE", f"{team.path}/members/{team.member.id}", team.owner)
    assert removed.status_code == 204, removed.text
    # A retry after the removal sends nothing, by either channel.
    push, mail = await send(app_sessions, note, team.member)
    assert (push.sent, mail.sent) == ([], [])


class BrokenMail:
    async def send(self, message: EmailMessage) -> None:
        raise ConnectionError(message.to)


async def test_push_goes_out_when_the_mail_cannot_be_queued(
    api: Api, team: Team, queue: Queue, app_sessions: Sessions, seed: AsyncEngine
) -> None:
    tokens = await devices(api, team.admin, count=1)
    await verify(seed, team.admin)
    queue.queued.clear()
    await offer(api, team, team.admin)
    [(note, _)] = queue.queued
    push = Push()
    with capture_logs() as logs:
        await deliver(
            app_sessions, note, team.admin.id, push=push, mailer=BrokenMail(), links=LINKS
        )
    assert [m.to for m in push.sent] == tokens
    [entry] = [e for e in logs if e["event"] == "notification_mail_enqueue_failed"]
    assert entry["error"] == "ConnectionError"
    assert team.admin.email not in str(logs)


async def test_a_comment_is_queued_and_a_busy_thread_rings_once(
    api: Api, team: Team, queue: Queue, app_sessions: Sessions, seed: AsyncEngine
) -> None:
    tokens = await devices(api, team.other)
    await verify(seed, team.other)
    await api.ok("PUT", "/me/notification-preferences", team.other, matrix())
    group = await trip(api, team)
    created = await post(api, team, group, team.member, body(team.member, team.member, team.other))
    assert created.status_code == 201, created.text
    spent = created.json()["id"]

    async def comment(expense_id: str) -> uuid.UUID:
        queue.queued.clear()
        await api.ok(
            "POST", f"{team.path}/expenses/{expense_id}/comments", team.member, {"body": "Hi"}
        )
        [(note, recipient)] = queue.queued
        assert recipient == team.other.id
        return note

    first = await comment(spent)
    second = await comment(spent)
    # The first goes out even when delivered after the second was made.
    push, mail = await send(app_sessions, first, team.other)
    assert sorted(m.to for m in push.sent) == sorted(tokens)
    assert push.sent[0].data["category"] == "comment"
    assert len(mail.sent) == 1
    # The second, within five minutes of it, stays in the inbox only.
    push, mail = await send(app_sessions, second, team.other)
    assert (push.sent, mail.sent) == ([], [])
    inboxed = [n["id"] for n in await inbox(api, team.other) if n["category"] == "comment"]
    assert sorted(inboxed) == sorted([str(first), str(second)])

    # A comment on another expense is not held back by these.
    again = await post(api, team, group, team.member, body(team.member, team.member, team.other))
    assert again.status_code == 201, again.text
    push, _ = await send(app_sessions, await comment(again.json()["id"]), team.other)
    assert len(push.sent) == len(tokens)

    # Once the earlier one is more than five minutes older, the next goes out.
    await execute(
        seed,
        "UPDATE qrza.notifications SET created_at = created_at - interval '6 minutes'"
        " WHERE id = :n",
        n=first,
    )
    push, mail = await send(app_sessions, second, team.other)
    assert (len(push.sent), len(mail.sent)) == (len(tokens), 1)


async def commented(api: Api, team: Team, queue: Queue, expense_id: str, to: Person) -> uuid.UUID:
    """The member comments on the expense; the notification queued for ``to``."""
    queue.queued.clear()
    await api.ok("POST", f"{team.path}/expenses/{expense_id}/comments", team.member, {"body": "Hi"})
    [note] = [n for n, recipient in queue.queued if recipient == to.id]
    return note


async def test_a_thread_rings_at_most_once_every_five_minutes(
    api: Api, team: Team, queue: Queue, app_sessions: Sessions, seed: AsyncEngine
) -> None:
    tokens = await devices(api, team.other, count=1)
    group = await trip(api, team)
    created = await post(api, team, group, team.member, body(team.member, team.member, team.other))
    assert created.status_code == 201, created.text
    spent = created.json()["id"]
    # Comments at 0, 4 and 8 minutes.
    notes = [await commented(api, team, queue, spent, team.other) for _ in range(3)]
    for note, minutes_ago in zip(notes, (8, 4, 0), strict=True):
        await execute(
            seed,
            "UPDATE qrza.notifications SET created_at = now() - make_interval(mins => :m)"
            " WHERE id = :n",
            m=minutes_ago,
            n=note,
        )
    first, second, third = notes

    push, _ = await send(app_sessions, first, team.other)
    assert [m.to for m in push.sent] == tokens
    # Four minutes after one that rang: held back.
    push, _ = await send(app_sessions, second, team.other)
    assert push.sent == []
    # Eight minutes after the last one that rang; the one held back in between
    # does not count, so this one rings.
    push, _ = await send(app_sessions, third, team.other)
    assert [m.to for m in push.sent] == tokens


async def test_of_two_comments_made_at_the_same_moment_one_rings(
    api: Api, team: Team, queue: Queue, app_sessions: Sessions, seed: AsyncEngine
) -> None:
    tokens = await devices(api, team.other, count=1)
    group = await trip(api, team)
    created = await post(api, team, group, team.member, body(team.member, team.member, team.other))
    assert created.status_code == 201, created.text
    spent = created.json()["id"]
    notes = [await commented(api, team, queue, spent, team.other) for _ in range(2)]
    await execute(
        seed,
        "UPDATE qrza.notifications SET created_at = date_trunc('second', now())"
        " WHERE id = ANY(:ns)",
        ns=notes,
    )
    low, high = sorted(notes)

    push, _ = await send(app_sessions, low, team.other)
    assert [m.to for m in push.sent] == tokens
    push, _ = await send(app_sessions, high, team.other)
    assert push.sent == []
    # Undelivered, neither holds the other back: once the sent mark is gone,
    # the later one rings.
    await execute(seed, "UPDATE qrza.notifications SET sent_at = NULL WHERE id = :n", n=low)
    push, _ = await send(app_sessions, high, team.other)
    assert [m.to for m in push.sent] == tokens


async def test_an_external_participant_is_delivered_to_only_while_in_that_group(
    api: Api, team: Team, queue: Queue, app_sessions: Sessions, seed: AsyncEngine
) -> None:
    api.app.state.mailer = CapturingMailer()  # the invitation mails carry the tokens
    me = team.outsider
    await verify(seed, me)
    tokens = await devices(api, me, count=1)
    spent: dict[str, str] = {}
    for name in ("A", "B"):
        group = await create_group(api, team, team.member, name)
        token = await invited_token(api, team, group, team.member, me)
        accepted = await answer(api, "accept", me, token)
        assert accepted.status_code == 200, accepted.text
        # The outsider pays for themselves alone: on the expense, owing nothing.
        created = await post(api, team, group, team.member, body(me, me))
        assert created.status_code == 201, created.text
        spent[name] = created.json()["id"]
        spent[f"{name}-group"] = group

    in_a = await commented(api, team, queue, spent["A"], me)
    in_b = await commented(api, team, queue, spent["B"], me)
    # The worker runs with no workspace in context, and still reaches them.
    push, _ = await send(app_sessions, in_a, me)
    assert [m.to for m in push.sent] == tokens
    assert push.sent[0].data["entity_id"] == spent["A"]

    removed = await api.call(
        "DELETE", f"{team.path}/groups/{spent['A-group']}/participants/{me.id}", team.member
    )
    assert removed.status_code == 204, removed.text
    # A retry after the removal sends nothing; group B's still goes out.
    push, mail = await send(app_sessions, in_a, me)
    assert (push.sent, mail.sent) == ([], [])
    push, _ = await send(app_sessions, in_b, me)
    assert [m.to for m in push.sent] == tokens
    assert push.sent[0].data["entity_id"] == spent["B"]
    # And the inbox shows group B's alone.
    shown = {n["entity_id"] for n in await inbox(api, me) if n["workspace_id"] == team.ws}
    assert shown == {spent["B"]}


async def test_a_device_moving_to_another_account_tells_the_account_it_left(
    api: Api, queue: Queue, app_sessions: Sessions
) -> None:
    """A token another account registers moves to it (migration 0018); the
    account it moved from gets a mandatory security notice (0025), with fixed
    text that names nobody, delivered to its remaining devices."""
    ali, sara = await api.person("Ali"), await api.person("Sara")
    shared, kept = await devices(api, ali)
    queue.queued.clear()
    payload = {"expo_push_token": shared, "platform": "android", "app_version": "2.0"}
    await api.ok("POST", "/me/push-devices", sara, payload)
    [(note, recipient)] = queue.queued
    assert recipient == ali.id

    [shown] = await inbox(api, ali)
    assert shown["id"] == str(note)
    assert (shown["category"], shown["workspace_id"]) == ("security", None)
    assert "Sara" not in shown["title"] + shown["body"]
    assert await inbox(api, sara) == []

    push, _ = await send(app_sessions, note, ali)
    assert [m.to for m in push.sent] == [kept]
    assert push.sent[0].body == "There is a security update about your account."

    # Registering it again as its holder, or a new token, tells nobody.
    queue.queued.clear()
    await api.ok("POST", "/me/push-devices", sara, payload)
    await api.ok("POST", "/me/push-devices", sara, {**payload, "expo_push_token": token()})
    assert queue.queued == []


async def test_a_security_notice_cannot_be_written_outside_its_trigger(
    api: Api, app_sessions: Sessions
) -> None:
    """Even with the trigger's mark set, a plain statement inserts nothing."""
    ali, sara = await api.person("Ali"), await api.person("Sara")
    with pytest.raises(DBAPIError):
        async with tenant_session(app_sessions, TenantContext(user_id=sara.id)) as session:
            await session.execute(
                sql("SELECT set_config('qrza.security_notice_for', :to, true)"),
                {"to": str(ali.id)},
            )
            await session.execute(
                sql(
                    "INSERT INTO notifications (user_id, category, title, body)"
                    " VALUES (:uid, 'security', 'Hello', 'Hi')"
                ),
                {"uid": ali.id},
            )
    assert await inbox(api, ali) == []
