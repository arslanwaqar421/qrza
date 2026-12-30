"""Google sign-in against the real database and Redis. Google itself is faked:
tokens are signed with keys generated here, and the web flow's code exchange
answers from the test."""

import base64
import hashlib
import uuid
from collections.abc import AsyncIterator
from dataclasses import dataclass
from secrets import randbelow
from typing import Any
from urllib.parse import parse_qs, urlsplit

import httpx2
import pytest
from fastapi import FastAPI
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from qrza.core.config import Settings
from qrza.core.db import TenantContext, tenant_session
from qrza.main import create_app
from qrza.modules.auth.service.google import GoogleSignIn, GoogleWebClient
from tests.google import CLIENT_ID, WEB_CLIENT_ID, FakeGoogleKeys

from .test_email_password_api import CapturingMailer

pytestmark = pytest.mark.integration

PASSWORD = "correct horse battery"  # noqa: S105 - a test password
REDIRECT = "https://admin.qrza.example/auth/google/callback"


class FakeExchange:
    """Google's token endpoint: answers the token the test set, and checks the
    PKCE verifier against the challenge the authorize URL carried."""

    def __init__(self) -> None:
        self.token: str | None = None
        self.challenge: str | None = None
        self.verifiers: list[str] = []

    async def id_token(self, code: str, verifier: str) -> str:
        self.verifiers.append(verifier)
        digest = hashlib.sha256(verifier.encode()).digest()
        assert base64.urlsafe_b64encode(digest).rstrip(b"=").decode() == self.challenge
        assert self.token is not None
        return self.token


@dataclass
class Api:
    app: FastAPI
    http: httpx2.AsyncClient
    keys: FakeGoogleKeys
    exchange: FakeExchange

    async def nonce(self) -> str:
        response = await self.http.post("/api/v1/auth/oauth/nonce")
        assert response.status_code == 200, response.text
        assert response.headers["cache-control"] == "no-store"
        nonce: str = response.json()["nonce"]
        return nonce

    async def sign_in(self, nonce: str | None = None, **claims: Any) -> httpx2.Response:
        nonce = nonce or await self.nonce()
        token = self.keys.id_token(**{"nonce": nonce, **claims})
        return await self.http.post(
            "/api/v1/auth/oauth/google", json={"id_token": token, "nonce": nonce}
        )


def random_ip() -> str:
    return f"10.{randbelow(256)}.{randbelow(256)}.{randbelow(254) + 1}"


def new_subject() -> str:
    return str(uuid.uuid4().int)[:21]


def new_email() -> str:
    return f"g-{uuid.uuid4().hex[:12]}@gmail.example"


@pytest.fixture
async def api(db_settings: Settings) -> AsyncIterator[Api]:
    app = create_app(db_settings)
    keys = FakeGoogleKeys()
    exchange = FakeExchange()
    async with app.router.lifespan_context(app):
        app.state.google = GoogleSignIn(
            [CLIENT_ID],
            keys,
            GoogleWebClient(client_id=WEB_CLIENT_ID, redirect_uri=REDIRECT, exchange=exchange),
        )
        transport = httpx2.ASGITransport(app=app, client=(random_ip(), 40000))
        async with httpx2.AsyncClient(transport=transport, base_url="http://test") as http:
            yield Api(app=app, http=http, keys=keys, exchange=exchange)


async def one(seed: AsyncEngine, sql: str, **params: Any) -> Any:
    async with seed.begin() as conn:
        return (await conn.execute(text(sql), params)).one_or_none()


async def test_a_first_sign_in_creates_a_verified_account(api: Api, seed: AsyncEngine) -> None:
    subject, email = new_subject(), new_email()
    response = await api.sign_in(sub=subject, email=email, name="  Ayesha\x07 Khan ")
    assert response.status_code == 201, response.text
    assert response.headers["cache-control"] == "no-store"
    body = response.json()
    user = body["user"]
    assert user["email"] == email
    assert user["display_name"] == "Ayesha Khan"
    assert user["email_verified_at"] is not None
    assert user["last_active_workspace_id"] is not None
    assert body["refresh_token"]

    row = await one(
        seed,
        "SELECT u.password_hash, i.provider, i.provider_email, w.type"
        " FROM qrza.users u JOIN qrza.auth_identities i ON i.user_id = u.id"
        " JOIN qrza.workspaces w ON w.personal_owner_id = u.id"
        " WHERE u.id = :id AND i.provider_subject = :sub",
        id=user["id"],
        sub=subject,
    )
    assert tuple(row) == (None, "google", email, "personal")

    me = await api.http.get(
        "/api/v1/me", headers={"Authorization": f"Bearer {body['access_token']}"}
    )
    assert me.status_code == 200

    again = await api.sign_in(sub=subject, email=email)
    assert again.status_code == 200
    assert again.json()["user"]["id"] == user["id"]


async def test_creation_is_welcomed_and_a_new_device_later_is_told(api: Api) -> None:
    mailer = CapturingMailer()
    api.app.state.mailer = mailer
    subject, email = new_subject(), new_email()

    assert (await api.sign_in(sub=subject, email=email)).status_code == 201
    assert [m.subject for m in mailer.to(email)] == ["Welcome to QRZA"]

    assert (await api.sign_in(sub=subject, email=email)).status_code == 200
    assert len(mailer.to(email)) == 1

    api.http.headers["User-Agent"] = "okhttp/4.12.0"
    assert (await api.sign_in(sub=subject, email=email)).status_code == 200
    notice = mailer.to(email)[-1]
    assert notice.subject == "New sign-in to your QRZA account"
    assert "Device: QRZA app on Android" in notice.body


async def test_the_account_is_found_by_subject_whatever_the_email_says(api: Api) -> None:
    subject = new_subject()
    first = await api.sign_in(sub=subject, email=new_email())
    assert first.status_code == 201
    later = await api.sign_in(sub=subject, email=new_email(), email_verified=False)
    assert later.status_code == 200
    assert later.json()["user"]["id"] == first.json()["user"]["id"]


async def test_a_password_account_with_the_email_is_never_merged(
    api: Api, seed: AsyncEngine
) -> None:
    email = new_email()
    registered = await api.http.post(
        "/api/v1/auth/register",
        json={"email": email, "password": PASSWORD, "display_name": "Ayesha"},
    )
    assert registered.status_code == 201
    subject = new_subject()
    response = await api.sign_in(sub=subject, email=email.upper())
    assert response.status_code == 409
    assert response.json()["code"] == "account_exists_link_required"
    assert (
        await one(seed, "SELECT 1 FROM qrza.auth_identities WHERE provider_subject = :s", s=subject)
        is None
    )


@pytest.mark.parametrize("claims", [{"email_verified": False}, {"email": None}])
async def test_a_new_account_needs_an_email_google_verified(
    api: Api, claims: dict[str, Any]
) -> None:
    response = await api.sign_in(sub=new_subject(), **{"email": new_email(), **claims})
    assert response.status_code == 403
    assert response.json()["code"] == "email_not_verified"


async def test_a_nonce_is_used_once_and_must_match_the_token(api: Api) -> None:
    nonce = await api.nonce()
    assert (await api.sign_in(nonce, sub=new_subject(), email=new_email())).status_code == 201
    replay = await api.sign_in(nonce, sub=new_subject(), email=new_email())
    assert replay.status_code == 401
    assert replay.json()["code"] == "oauth_failed"

    # A nonce this server never issued.
    assert (await api.sign_in("x" * 43, sub=new_subject())).status_code == 401

    # The token carries another nonce than the one sent; the sent one is used up.
    sent = await api.nonce()
    token = api.keys.id_token(nonce=await api.nonce(), sub=new_subject(), email=new_email())
    mismatch = await api.http.post(
        "/api/v1/auth/oauth/google", json={"id_token": token, "nonce": sent}
    )
    assert mismatch.status_code == 401


@pytest.mark.parametrize(
    "claims",
    [{"aud": "another-app.apps.googleusercontent.com"}, {"iss": "https://evil.example"}],
)
async def test_a_token_failing_a_check_gets_the_same_401(api: Api, claims: dict[str, Any]) -> None:
    response = await api.sign_in(sub=new_subject(), email=new_email(), **claims)
    assert response.status_code == 401
    assert response.json()["code"] == "oauth_failed"


async def test_a_deactivated_account_gets_a_reactivation_ticket_from_google(
    api: Api, seed: AsyncEngine
) -> None:
    subject = new_subject()
    first = await api.sign_in(sub=subject, email=new_email())
    async with seed.begin() as conn:
        await conn.execute(
            text("UPDATE qrza.users SET status = 'deactivated' WHERE id = :id"),
            {"id": first.json()["user"]["id"]},
        )
    response = await api.sign_in(sub=subject)
    assert response.status_code == 409
    body = response.json()
    assert body["code"] == "account_deactivated"
    assert body["reactivation_ticket"]
    assert "access_token" not in body


async def test_an_account_being_deleted_gets_a_cancellation_ticket_from_google(
    api: Api, seed: AsyncEngine
) -> None:
    subject = new_subject()
    first = await api.sign_in(sub=subject, email=new_email())
    async with seed.begin() as conn:
        await conn.execute(
            text("UPDATE qrza.users SET status = 'deletion_requested' WHERE id = :id"),
            {"id": first.json()["user"]["id"]},
        )
    response = await api.sign_in(sub=subject)
    assert response.status_code == 409
    body = response.json()
    assert body["code"] == "account_deletion_requested"
    assert body["deletion_at"]
    back = await api.http.post(
        "/api/v1/auth/cancel-deletion", json={"ticket": body["cancellation_ticket"]}
    )
    assert back.status_code == 200, back.text
    assert back.json()["user"]["id"] == first.json()["user"]["id"]


async def test_only_configured_providers_answer(api: Api) -> None:
    nonce = await api.nonce()
    apple = await api.http.post("/api/v1/auth/oauth/apple", json={"id_token": "x", "nonce": nonce})
    assert apple.status_code == 404
    assert apple.json()["code"] == "oauth_provider_not_found"
    api.app.state.google = None
    off = await api.http.post("/api/v1/auth/oauth/google", json={"id_token": "x", "nonce": nonce})
    assert off.status_code == 404
    assert (await api.http.get("/api/v1/auth/oauth/google/authorize")).status_code == 404


CALLBACK = "/api/v1/auth/oauth/google/callback"
BINDING = "X-OAuth-Binding"


@dataclass
class WebStart:
    state: str
    nonce: str
    binding: str


async def start_web(api: Api, *, email: str | None = None, nonce: str | None = None) -> WebStart:
    """Start the web flow, and have Google answer a token for its nonce (or ``nonce``)."""
    start = await api.http.get("/api/v1/auth/oauth/google/authorize")
    assert start.status_code == 302
    query = parse_qs(urlsplit(start.headers["location"]).query)
    api.exchange.challenge = query["code_challenge"][0]
    api.exchange.token = api.keys.id_token(
        aud=WEB_CLIENT_ID,
        nonce=nonce or query["nonce"][0],
        sub=new_subject(),
        email=email or new_email(),
    )
    return WebStart(query["state"][0], query["nonce"][0], start.headers[BINDING])


async def test_the_web_flow_signs_in_with_pkce_a_binding_and_a_single_use_state(
    api: Api,
) -> None:
    start = await api.http.get("/api/v1/auth/oauth/google/authorize")
    assert start.status_code == 302
    assert start.headers["cache-control"] == "no-store"
    location = start.headers["location"]
    query = parse_qs(urlsplit(location).query)
    assert query["client_id"] == [WEB_CLIENT_ID]
    assert query["redirect_uri"] == [REDIRECT]
    assert query["code_challenge_method"] == ["S256"]
    binding = start.headers[BINDING]
    assert len(binding) >= 43
    assert binding not in location
    (state,) = query["state"]
    api.exchange.challenge = query["code_challenge"][0]
    email = new_email()
    api.exchange.token = api.keys.id_token(
        aud=WEB_CLIENT_ID, nonce=query["nonce"][0], sub=new_subject(), email=email
    )

    callback = {"code": "4/the-code", "state": state}
    done = await api.http.get(CALLBACK, params=callback, headers={BINDING: binding})
    assert done.status_code == 201, done.text
    assert done.headers["cache-control"] == "no-store"
    assert done.json()["user"]["email"] == email
    assert binding not in str(done.request.url)

    again = await api.http.get(CALLBACK, params=callback, headers={BINDING: binding})
    assert again.status_code == 401
    assert len(api.exchange.verifiers) == 1

    unknown = await api.http.get(
        CALLBACK, params={"code": "c", "state": "s" * 43}, headers={BINDING: binding}
    )
    assert unknown.status_code == 401


@pytest.mark.parametrize("given", ["missing", "wrong", "another state's"])
async def test_the_callback_needs_the_binding_of_its_own_state(api: Api, given: str) -> None:
    """Whoever holds a leaked redirect URL (state and code) cannot redeem it; the
    attempt uses up the state, so the real sign-in cannot be raced either."""
    other = await start_web(api)
    web = await start_web(api)
    bindings = {"missing": None, "wrong": "w" * 43, "another state's": other.binding}
    headers = {} if bindings[given] is None else {BINDING: bindings[given]}
    callback = {"code": "4/the-code", "state": web.state}
    refused = await api.http.get(CALLBACK, params=callback, headers=headers)
    assert refused.status_code == 401
    assert refused.json()["code"] == "oauth_failed"
    assert api.exchange.verifiers == []  # never exchanged

    late = await api.http.get(CALLBACK, params=callback, headers={BINDING: web.binding})
    assert late.status_code == 401


async def test_the_web_flow_refuses_a_token_for_another_nonce(api: Api) -> None:
    web = await start_web(api, nonce="z" * 43)
    response = await api.http.get(
        CALLBACK, params={"code": "c", "state": web.state}, headers={BINDING: web.binding}
    )
    assert response.status_code == 401


async def test_the_database_verifies_an_email_by_identity_only_at_sign_up(
    api: Api, app_sessions: async_sessionmaker[AsyncSession]
) -> None:
    """An identity linked to an existing, unverified account does not verify its
    email: only a user created in the same transaction gets that."""
    email = new_email()
    registered = await api.http.post(
        "/api/v1/auth/register",
        json={"email": email, "password": PASSWORD, "display_name": "Ayesha"},
    )
    user_id = uuid.UUID(registered.json()["user"]["id"])
    with pytest.raises(DBAPIError, match="verified only with a verification token"):
        async with tenant_session(app_sessions, TenantContext(user_id=user_id)) as session:
            await session.execute(
                text(
                    "INSERT INTO auth_identities (id, user_id, provider, provider_subject,"
                    " provider_email) VALUES (:id, :u, 'google', :sub, :email)"
                ),
                {"id": uuid.uuid4(), "u": user_id, "sub": new_subject(), "email": email},
            )
            await session.execute(
                text("UPDATE users SET email_verified_at = now() WHERE id = :u"), {"u": user_id}
            )
