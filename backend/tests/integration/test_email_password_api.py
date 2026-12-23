"""Email verification and password reset against the real database and Redis.

Mails are captured instead of queued: each test reads the token from the link in
the mail it was sent, as a person would.
"""

import asyncio
import uuid
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass, field
from types import SimpleNamespace
from typing import Any
from urllib.parse import parse_qs, urlsplit

import httpx2
import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncEngine
from structlog.testing import capture_logs

from qrza.core import rate_limit
from qrza.core.config import Settings
from qrza.core.db import TenantContext, tenant_session
from qrza.core.mail import DisabledMailer, EmailMessage
from qrza.main import create_app
from qrza.modules.auth.api.routes import (
    EMAIL_FLOW_PER_EMAIL,
    EMAIL_FLOW_PER_EMAIL_HOURLY,
    EMAIL_FLOW_PER_IP,
)
from qrza.modules.auth.domain.errors import BreachedPasswordError
from qrza.modules.auth.service import tokens
from qrza.modules.auth.service.breached import NoBreachCheck

from .helpers import Sessions, make_user, run
from .test_auth_api import PASSWORD, Api, execute, new_email, random_ip, scalar

pytestmark = pytest.mark.integration

NEW_PASSWORD = "a brand new passphrase"  # noqa: S105 - a test password


@dataclass
class CapturingMailer:
    sent: list[EmailMessage] = field(default_factory=list)

    async def send(self, message: EmailMessage) -> None:
        self.sent.append(message)

    def to(self, address: str) -> list[EmailMessage]:
        return [m for m in self.sent if m.to == address]


@dataclass
class MailApi(Api):
    mailer: CapturingMailer = field(default_factory=CapturingMailer)

    def client(self, ip: str | None = None) -> httpx2.AsyncClient:
        transport = httpx2.ASGITransport(app=self.app, client=(ip or random_ip(), 40000))
        return httpx2.AsyncClient(transport=transport, base_url="http://test")

    async def verify(self, token: str) -> httpx2.Response:
        return await self.http.post("/api/v1/auth/email/verify", json={"token": token})

    async def resend(self, access_token: str) -> httpx2.Response:
        return await self.post_authed("/api/v1/auth/email/resend-verification", access_token)

    async def forgot(self, email: str, http: httpx2.AsyncClient | None = None) -> httpx2.Response:
        return await (http or self.http).post("/api/v1/auth/password/forgot", json={"email": email})

    async def reset(self, token: str, password: str = NEW_PASSWORD) -> httpx2.Response:
        return await self.http.post(
            "/api/v1/auth/password/reset", json={"token": token, "new_password": password}
        )


@pytest.fixture
async def api(db_settings: Settings) -> AsyncIterator[MailApi]:
    app = create_app(db_settings)
    async with app.router.lifespan_context(app):
        # No SMTP host in the test settings: the app itself queues nothing.
        assert isinstance(app.state.mailer, DisabledMailer)
        mailer = CapturingMailer()
        app.state.mailer = mailer
        transport = httpx2.ASGITransport(app=app, client=(random_ip(), 40000))
        async with httpx2.AsyncClient(transport=transport, base_url="http://test") as http:
            yield MailApi(app=app, http=http, mailer=mailer)


def link_token(message: EmailMessage, path: str) -> str:
    """The token of the one link in a mail, checking the link's shape."""
    links = [word for word in message.body.split() if word.startswith("http")]
    assert len(links) == 1, message.body
    parts = urlsplit(links[0])
    assert f"{parts.scheme}://{parts.netloc}" == "http://localhost:3000"
    assert parts.path == path
    # In the fragment, which never reaches a server or a Referer header.
    assert parts.query == ""
    (token,) = parse_qs(parts.fragment)["token"]
    assert len(token) == 43
    return token


def verification_token(api: MailApi, email: str) -> str:
    return link_token(api.mailer.to(email)[-1], "/verify-email")


def reset_token(api: MailApi, email: str) -> str:
    return link_token(api.mailer.to(email)[-1], "/reset-password")


def assert_token_invalid(response: httpx2.Response) -> None:
    assert response.status_code == 410, response.text
    assert response.json()["code"] == "token_invalid"


async def verified_at(api: MailApi, access_token: str) -> Any:
    response = await api.me(access_token)
    assert response.status_code == 200
    return response.json()["email_verified_at"]


# ---------------------------------------------------------------- verification


async def test_register_mails_a_link_that_verifies_the_email(api: MailApi) -> None:
    email = new_email()
    registered = await api.register(email)
    (mail,) = api.mailer.sent
    assert mail.to == email
    assert "Ayesha" not in mail.body  # nothing the user typed goes into a mail
    token = link_token(mail, "/verify-email")
    assert await verified_at(api, registered["access_token"]) is None

    response = await api.verify(token)
    assert response.status_code == 204
    assert await verified_at(api, registered["access_token"]) is not None
    assert_token_invalid(await api.verify(token))


async def test_an_expired_verification_token_is_refused(api: MailApi, seed: AsyncEngine) -> None:
    registered = await api.register()
    token = verification_token(api, registered["user"]["email"])
    lifetime = await scalar(
        seed,
        "SELECT expires_at - created_at FROM qrza.auth_tokens WHERE user_id = :u",
        u=registered["user"]["id"],
    )
    assert lifetime.total_seconds() == 24 * 3600
    await execute(
        seed,
        "UPDATE qrza.auth_tokens SET expires_at = now() - interval '1 second' WHERE user_id = :u",
        u=registered["user"]["id"],
    )
    assert_token_invalid(await api.verify(token))
    assert await verified_at(api, registered["access_token"]) is None


async def test_resend_replaces_the_earlier_link(api: MailApi) -> None:
    email = new_email()
    registered = await api.register(email)
    first = verification_token(api, email)

    response = await api.resend(registered["access_token"])
    assert response.status_code == 202
    assert response.content == b""
    second = verification_token(api, email)
    assert second != first
    assert_token_invalid(await api.verify(first))
    assert (await api.verify(second)).status_code == 204

    # Already verified: still 202, and no mail.
    assert (await api.resend(registered["access_token"])).status_code == 202
    assert len(api.mailer.to(email)) == 2


async def test_resend_needs_a_signed_in_user(api: MailApi) -> None:
    response = await api.http.post("/api/v1/auth/email/resend-verification")
    assert response.status_code == 401
    assert api.mailer.sent == []


async def test_a_verification_token_verifies_only_the_address_it_was_sent_to(
    api: MailApi, seed: AsyncEngine
) -> None:
    registered = await api.register()
    token = verification_token(api, registered["user"]["email"])
    # There is no email change flow yet: stand in for one.
    await execute(
        seed,
        "UPDATE qrza.users SET email = 'changed-' || email WHERE id = :u",
        u=registered["user"]["id"],
    )
    assert_token_invalid(await api.verify(token))


@pytest.mark.parametrize("token", ["short", "x" * 129, "a" * 42 + "!", "a b" * 10])
async def test_malformed_tokens_are_validation_errors(api: MailApi, token: str) -> None:
    for path in ("/api/v1/auth/email/verify", "/api/v1/auth/password/reset"):
        body: dict[str, str] = {"token": token}
        if path.endswith("reset"):
            body["new_password"] = NEW_PASSWORD
        response = await api.http.post(path, json=body)
        assert response.status_code == 422, response.text


async def test_unknown_tokens_are_refused_alike(api: MailApi) -> None:
    unknown, _ = tokens.new_single_use_token()
    for response in (
        await api.verify(unknown),
        await api.reset(unknown),
        await api.verify("A" * 40),
    ):
        assert_token_invalid(response)


async def test_a_mail_that_cannot_be_queued_does_not_fail_sign_up(api: MailApi) -> None:
    class BrokenMailer:
        async def send(self, message: EmailMessage) -> None:
            raise ConnectionError("broker down")

    api.app.state.mailer = BrokenMailer()
    response = await api.http.post(
        "/api/v1/auth/register",
        json={"email": new_email(), "password": PASSWORD, "display_name": "Ayesha"},
    )
    assert response.status_code == 201


# ---------------------------------------------------------------- password reset


async def test_forgot_answers_the_same_whoever_asks(
    api: MailApi, app_sessions: Sessions, seed: AsyncEngine
) -> None:
    known = new_email()
    await api.register(known)
    oauth_only = await make_user(app_sessions)  # no password
    oauth_email = await scalar(seed, "SELECT email FROM qrza.users WHERE id = :u", u=oauth_only)
    api.mailer.sent.clear()

    responses = [await api.forgot(email) for email in (new_email(), known, oauth_email)]
    for response in responses:
        assert response.status_code == 202
        assert response.content == b""
        assert "content-type" not in response.headers
    assert [m.to for m in api.mailer.sent] == [known]
    lifetime = await scalar(
        seed,
        "SELECT t.expires_at - t.created_at FROM qrza.auth_tokens t JOIN qrza.users u"
        " ON u.id = t.user_id WHERE u.email = :e AND t.purpose = 'password_reset'",
        e=known,
    )
    assert lifetime.total_seconds() == 30 * 60


async def test_reset_sets_the_password_and_signs_out_everywhere(
    api: MailApi, seed: AsyncEngine
) -> None:
    email = new_email()
    phone = await api.register(email)
    laptop = (await api.login(email)).json()
    assert (await api.forgot(f"  {email.upper()} ")).status_code == 202
    token = reset_token(api, email)

    response = await api.reset(token)
    assert response.status_code == 204
    user = phone["user"]["id"]
    assert await scalar(seed, "SELECT token_version FROM qrza.users WHERE id = :u", u=user) == 2
    reasons = await scalar(
        seed,
        "SELECT array_agg(DISTINCT coalesce(revoked_reason, 'live')) FROM qrza.auth_sessions"
        " WHERE user_id = :u",
        u=user,
    )
    assert reasons == ["password_change"]
    for device in (phone, laptop):
        stale = await api.me(device["access_token"])
        assert stale.status_code == 401
        assert stale.json()["code"] == "unauthenticated"
        assert (await api.refresh(device["refresh_token"])).status_code == 401
    assert (await api.login(email)).status_code == 401
    again = await api.login(email, NEW_PASSWORD)
    assert again.status_code == 200
    assert (await api.me(again.json()["access_token"])).status_code == 200

    assert_token_invalid(await api.reset(token, "yet another passphrase"))


async def test_a_new_reset_link_replaces_the_earlier_one(api: MailApi) -> None:
    email = new_email()
    await api.register(email)
    await api.forgot(email)
    first = reset_token(api, email)
    await api.forgot(email)
    second = reset_token(api, email)
    assert_token_invalid(await api.reset(first))
    assert (await api.reset(second)).status_code == 204


async def test_an_expired_reset_token_is_refused(api: MailApi, seed: AsyncEngine) -> None:
    email = new_email()
    await api.register(email)
    await api.forgot(email)
    token = reset_token(api, email)
    await execute(
        seed,
        "UPDATE qrza.auth_tokens t SET expires_at = now() - interval '1 second' FROM qrza.users u"
        " WHERE u.id = t.user_id AND u.email = :e AND t.purpose = 'password_reset'",
        e=email,
    )
    assert_token_invalid(await api.reset(token))
    assert (await api.login(email)).status_code == 200


async def test_tokens_work_only_for_their_own_purpose(api: MailApi) -> None:
    email = new_email()
    registered = await api.register(email)
    verification = verification_token(api, email)
    await api.forgot(email)
    reset = reset_token(api, email)

    assert_token_invalid(await api.reset(verification))
    assert_token_invalid(await api.verify(reset))
    # Neither was used up by the wrong door.
    assert (await api.verify(verification)).status_code == 204
    assert (await api.reset(reset)).status_code == 204
    assert (await api.me(registered["access_token"])).status_code == 401


async def test_a_too_short_password_is_refused_and_keeps_the_token(api: MailApi) -> None:
    email = new_email()
    await api.register(email)
    await api.forgot(email)
    token = reset_token(api, email)

    response = await api.reset(token, "short")
    assert response.status_code == 422
    assert response.json()["errors"][0]["pointer"] == "new_password"
    assert (await api.reset(token)).status_code == 204


async def test_concurrent_resets_with_one_token_let_only_one_through(api: MailApi) -> None:
    email = new_email()
    await api.register(email)
    await api.forgot(email)
    token = reset_token(api, email)

    statuses = sorted(
        r.status_code
        for r in await asyncio.gather(
            *(api.reset(token, f"concurrent passphrase {n}") for n in range(EMAIL_FLOW_PER_IP))
        )
    )
    assert statuses == [204] + [410] * (EMAIL_FLOW_PER_IP - 1)


async def test_inactive_accounts_get_no_reset(api: MailApi, seed: AsyncEngine) -> None:
    email = new_email()
    await api.register(email)
    await api.forgot(email)
    token = reset_token(api, email)
    await execute(seed, "UPDATE qrza.users SET status = 'deactivated' WHERE email = :e", e=email)
    assert_token_invalid(await api.reset(token))
    api.mailer.sent.clear()
    assert (await api.forgot(email)).status_code == 202
    assert api.mailer.sent == []


async def test_tokens_never_reach_the_logs(api: MailApi) -> None:
    email = new_email()
    with capture_logs() as logs:
        await api.register(email)
        verification = verification_token(api, email)
        await api.verify(verification)
        await api.forgot(email)
        reset = reset_token(api, email)
        await api.reset(reset)
        await api.reset(reset)
    assert logs
    for token in (verification, reset):
        assert token not in repr(logs)


# ---------------------------------------------------------------- rate limits


@pytest.mark.usefixtures("one_window")
async def test_forgot_is_limited_per_ip(api: MailApi) -> None:
    statuses = [(await api.forgot(new_email())).status_code for _ in range(EMAIL_FLOW_PER_IP + 1)]
    assert statuses == [202] * EMAIL_FLOW_PER_IP + [429]


@pytest.mark.usefixtures("one_window")
async def test_forgot_is_limited_per_email_without_saying_so(api: MailApi) -> None:
    email = new_email()
    await api.register(email)
    api.mailer.sent.clear()
    statuses = []
    for _ in range(EMAIL_FLOW_PER_EMAIL + 1):
        async with api.client() as http:  # a new address each time
            statuses.append((await api.forgot(email, http)).status_code)
    # Over the address's limit the answer is the same 202, but no mail goes out:
    # nobody can tell from outside, or lock its owner out with 429s.
    assert statuses == [202] * (EMAIL_FLOW_PER_EMAIL + 1)
    assert len(api.mailer.to(email)) == EMAIL_FLOW_PER_EMAIL


@pytest.mark.usefixtures("one_window")
async def test_reset_is_limited_per_ip(api: MailApi) -> None:
    unknown, _ = tokens.new_single_use_token()
    statuses = [(await api.reset(unknown)).status_code for _ in range(EMAIL_FLOW_PER_IP + 1)]
    assert statuses == [410] * EMAIL_FLOW_PER_IP + [429]
    assert (await api.reset(unknown)).json()["code"] == "rate_limited"


@pytest.mark.usefixtures("one_window")
async def test_resend_is_limited_per_user(api: MailApi) -> None:
    registered = await api.register()
    statuses = []
    for _ in range(EMAIL_FLOW_PER_EMAIL + 1):
        async with api.client() as http:
            response = await http.post(
                "/api/v1/auth/email/resend-verification",
                headers={"Authorization": f"Bearer {registered['access_token']}"},
            )
            statuses.append(response.status_code)
    assert statuses == [202] * EMAIL_FLOW_PER_EMAIL + [429]


@pytest.fixture
def minutes_pass(monkeypatch: pytest.MonkeyPatch) -> Callable[[], None]:
    """A rate-limit clock at the start of an hour; each call moves it a minute on,
    so the per-minute windows reset while the hourly one keeps counting."""
    clock = [(rate_limit.time.time() // 3600 + 1) * 3600]
    monkeypatch.setattr(rate_limit, "time", SimpleNamespace(time=lambda: clock[0]))

    def tick() -> None:
        clock[0] += 61

    return tick


async def test_resend_is_limited_per_user_per_hour(
    minutes_pass: Callable[[], None], api: MailApi
) -> None:
    registered = await api.register()
    statuses = []
    for _ in range(EMAIL_FLOW_PER_EMAIL_HOURLY + 1):
        minutes_pass()
        async with api.client() as http:
            response = await http.post(
                "/api/v1/auth/email/resend-verification",
                headers={"Authorization": f"Bearer {registered['access_token']}"},
            )
            statuses.append(response.status_code)
    assert statuses == [202] * EMAIL_FLOW_PER_EMAIL_HOURLY + [429]


async def test_forgot_is_limited_per_email_per_hour(
    minutes_pass: Callable[[], None], api: MailApi
) -> None:
    email = new_email()
    await api.register(email)
    api.mailer.sent.clear()
    statuses = []
    for _ in range(EMAIL_FLOW_PER_EMAIL_HOURLY + 1):
        minutes_pass()
        async with api.client() as http:
            # Counted by the normalised address, however it is written.
            statuses.append((await api.forgot(f"  {email.upper()} ", http)).status_code)
    assert statuses == [202] * (EMAIL_FLOW_PER_EMAIL_HOURLY + 1)
    assert len(api.mailer.to(email)) == EMAIL_FLOW_PER_EMAIL_HOURLY


# ---------------------------------------------------------------- concurrency


async def test_concurrent_resends_leave_one_live_token(
    api: MailApi, app_sessions: Sessions
) -> None:
    registered = await api.register()
    responses = await asyncio.gather(*(api.resend(registered["access_token"]) for _ in range(4)))
    assert [r.status_code for r in responses] == [202] * 4
    live = await run(
        app_sessions,
        "SELECT count(*) FROM auth_tokens WHERE user_id = app.current_user_id()"
        " AND purpose = 'email_verification' AND used_at IS NULL AND expires_at > now()",
        user=uuid.UUID(registered["user"]["id"]),
    )
    assert live[0][0] == 1


# ---------------------------------------------------------------- database rules


async def test_the_app_cannot_verify_an_email_without_a_token(app_sessions: Sessions) -> None:
    alice = await make_user(app_sessions)
    with pytest.raises(DBAPIError, match="verified only with a verification token"):
        await run(
            app_sessions,
            "UPDATE users SET email_verified_at = now() WHERE id = :id",
            user=alice,
            id=alice,
        )


async def test_a_token_minted_in_the_same_transaction_cannot_verify(
    app_sessions: Sessions,
) -> None:
    alice = await make_user(app_sessions)
    email = f"{alice}@example.test"
    insert = (
        "INSERT INTO auth_tokens (id, user_id, purpose, token_hash, email)"
        " VALUES (gen_random_uuid(), :me, 'email_verification', :hash, :email)"
    )
    redeem = "UPDATE auth_tokens SET used_at = now() WHERE token_hash = :hash"
    verify = "UPDATE users SET email_verified_at = now() WHERE id = :me"

    # Minted, redeemed and used to verify all in one transaction: refused.
    _, fresh = tokens.new_single_use_token()
    with pytest.raises(DBAPIError, match="verified only with a verification token"):
        async with tenant_session(app_sessions, TenantContext(user_id=alice)) as session:
            for sql in (insert, redeem, verify):
                await session.execute(text(sql), {"me": alice, "hash": fresh, "email": email})

    # The same steps with the token issued by an earlier transaction go through.
    _, earlier = tokens.new_single_use_token()
    await run(app_sessions, insert, user=alice, me=alice, hash=earlier, email=email)
    async with tenant_session(app_sessions, TenantContext(user_id=alice)) as session:
        for sql in (redeem, verify):
            await session.execute(text(sql), {"me": alice, "hash": earlier})
    rows = await run(
        app_sessions, "SELECT email_verified_at FROM app.current_user_profile()", user=alice
    )
    assert rows[0][0] is not None


async def test_only_known_token_purposes_can_be_issued(app_sessions: Sessions) -> None:
    alice = await make_user(app_sessions)
    _, token_hash = tokens.new_single_use_token()
    with pytest.raises(DBAPIError, match="no token of purpose account_link can be issued"):
        await run(
            app_sessions,
            "INSERT INTO auth_tokens (id, user_id, purpose, token_hash, expires_at)"
            " VALUES (gen_random_uuid(), :me, 'account_link', :hash, now() + interval '1 year')",
            user=alice,
            me=alice,
            hash=token_hash,
        )


async def test_a_token_cannot_be_extended_reused_or_rewritten(app_sessions: Sessions) -> None:
    alice = await make_user(app_sessions)
    _, token_hash = tokens.new_single_use_token()
    rows = await run(
        app_sessions,
        "INSERT INTO auth_tokens (id, user_id, purpose, token_hash, expires_at, used_at)"
        " VALUES (gen_random_uuid(), :me, 'password_reset', :hash,"
        " now() + interval '30 days', now()) RETURNING expires_at - created_at, used_at",
        user=alice,
        me=alice,
        hash=token_hash,
    )
    # The database chose the lifetime and ignored used_at.
    assert rows[0][0].total_seconds() == 30 * 60
    assert rows[0][1] is None

    where = " WHERE token_hash = :hash"
    use = "UPDATE auth_tokens SET used_at = now() WHERE token_hash = :hash"
    unuse = "UPDATE auth_tokens SET used_at = NULL WHERE token_hash = :hash"
    for assignment, message in (
        ("expires_at = expires_at + interval '1 day'", "only be brought forward"),
        ("purpose = 'email_verification'", "cannot be rewritten"),
    ):
        sql = f"UPDATE auth_tokens SET {assignment}{where}"  # noqa: S608
        with pytest.raises(DBAPIError, match=message):
            await run(app_sessions, sql, user=alice, hash=token_hash)

    await run(app_sessions, use, user=alice, hash=token_hash)
    with pytest.raises(DBAPIError, match="used once"):
        await run(app_sessions, unuse, user=alice, hash=token_hash)


@dataclass
class RefusingBreaches:
    """Refuses one password as breached and records every check."""

    breached: str
    checked: list[str] = field(default_factory=list)

    async def check(self, password: str) -> None:
        self.checked.append(password)
        if password == self.breached:
            raise BreachedPasswordError


BREACHED = "password1234"


def refuse(api: MailApi) -> RefusingBreaches:
    # The test settings have no network, so the app checks nothing by itself.
    assert isinstance(api.app.state.breached_passwords, NoBreachCheck)
    breaches = RefusingBreaches(BREACHED)
    api.app.state.breached_passwords = breaches
    return breaches


def assert_breached(response: httpx2.Response) -> None:
    assert response.status_code == 422
    assert response.json()["code"] == "password_breached"
    assert BREACHED not in response.text


async def test_sign_up_refuses_a_breached_password_and_creates_no_account(
    api: MailApi, seed: AsyncEngine
) -> None:
    breaches = refuse(api)
    email = new_email()
    response = await api.http.post(
        "/api/v1/auth/register",
        json={"email": email, "password": BREACHED, "display_name": "Ayesha"},
    )
    assert_breached(response)
    assert await scalar(seed, "SELECT count(*) FROM qrza.users WHERE email = :e", e=email) == 0
    assert api.mailer.to(email) == []
    assert (await api.register(email))["user"]["email"] == email
    assert breaches.checked == [BREACHED, PASSWORD]


async def test_reset_refuses_a_breached_password_and_the_link_still_works(api: MailApi) -> None:
    breaches = refuse(api)
    email = new_email()
    await api.register(email)
    assert (await api.forgot(email)).status_code == 202
    token = reset_token(api, email)
    assert_breached(await api.reset(token, BREACHED))
    assert (await api.login(email)).status_code == 200
    assert (await api.reset(token)).status_code == 204
    assert (await api.login(email, NEW_PASSWORD)).status_code == 200
    assert breaches.checked[-2:] == [BREACHED, NEW_PASSWORD]


async def test_reset_with_an_invalid_token_makes_no_breach_lookup(api: MailApi) -> None:
    breaches = refuse(api)
    # Well formed but unknown.
    assert_token_invalid(await api.reset("x" * 43, BREACHED))
    assert breaches.checked == []
    # Already used.
    email = new_email()
    await api.register(email)
    assert (await api.forgot(email)).status_code == 202
    token = reset_token(api, email)
    assert (await api.reset(token)).status_code == 204
    breaches.checked.clear()
    assert_token_invalid(await api.reset(token, BREACHED))
    assert breaches.checked == []


async def test_change_refuses_a_breached_password_and_keeps_the_old_one(api: MailApi) -> None:
    refuse(api)
    email = new_email()
    signed_in = await api.register(email)
    headers = {"Authorization": f"Bearer {signed_in['access_token']}"}
    response = await api.http.post(
        "/api/v1/auth/password/change",
        json={"current_password": PASSWORD, "new_password": BREACHED},
        headers=headers,
    )
    assert_breached(response)
    assert (await api.login(email)).status_code == 200
    changed = await api.http.post(
        "/api/v1/auth/password/change",
        json={"current_password": PASSWORD, "new_password": NEW_PASSWORD},
        headers=headers,
    )
    assert changed.status_code == 204
