"""Sign-up, sign-in, refresh, sign-out and /me against the real database and Redis."""

import asyncio
import uuid
from collections.abc import AsyncIterator
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from secrets import randbelow, token_bytes
from typing import Any

import httpx2
import jwt
import pytest
import structlog
from argon2 import PasswordHasher, Type
from fastapi import FastAPI
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession
from structlog.testing import capture_logs

from qrza.core import rate_limit
from qrza.core.config import Settings
from qrza.core.db import TenantContext, tenant_session
from qrza.core.signing_keys import SigningKeys, generate_signing_keys
from qrza.main import create_app
from qrza.modules.auth.api.routes import LOGIN_PER_EMAIL, LOGIN_PER_EMAIL_AND_IP, REFRESH_PER_IP
from qrza.modules.auth.repo import accounts as accounts_repo
from qrza.modules.auth.repo import sessions as sessions_repo
from qrza.modules.auth.service import tokens
from qrza.modules.auth.service.accounts import REFRESH_GRACE_SECONDS
from qrza.modules.auth.service.passwords import PasswordWork

pytestmark = pytest.mark.integration

PASSWORD = "correct horse battery"  # noqa: S105 - a test password


@dataclass
class Api:
    app: FastAPI
    http: httpx2.AsyncClient

    @property
    def keys(self) -> SigningKeys:
        keys: SigningKeys = self.app.state.signing_keys
        return keys

    async def register(self, email: str | None = None, password: str = PASSWORD) -> Any:
        response = await self.http.post(
            "/api/v1/auth/register",
            json={
                "email": email or new_email(),
                "password": password,
                "display_name": "Ayesha",
            },
        )
        assert response.status_code == 201, response.text
        return response.json()

    async def login(self, email: str, password: str = PASSWORD) -> httpx2.Response:
        return await self.http.post(
            "/api/v1/auth/login", json={"email": email, "password": password}
        )

    async def refresh(self, token: str) -> httpx2.Response:
        return await self.http.post("/api/v1/auth/refresh", json={"refresh_token": token})

    async def me(self, access_token: str) -> httpx2.Response:
        return await self.http.get(
            "/api/v1/me", headers={"Authorization": f"Bearer {access_token}"}
        )

    async def post_authed(self, path: str, access_token: str) -> httpx2.Response:
        return await self.http.post(path, headers={"Authorization": f"Bearer {access_token}"})


def new_email() -> str:
    return f"user-{uuid.uuid4().hex[:12]}@example.test"


def random_ip() -> str:
    # A client address of its own per test, so rate-limit windows never overlap.
    return f"10.{randbelow(256)}.{randbelow(256)}.{randbelow(254) + 1}"


@pytest.fixture
async def api(db_settings: Settings) -> AsyncIterator[Api]:
    app = create_app(db_settings)
    async with app.router.lifespan_context(app):
        transport = httpx2.ASGITransport(app=app, client=(random_ip(), 40000))
        async with httpx2.AsyncClient(transport=transport, base_url="http://test") as http:
            yield Api(app=app, http=http)


async def scalar(seed: AsyncEngine, sql: str, **params: Any) -> Any:
    async with seed.begin() as conn:
        return (await conn.execute(text(sql), params)).scalar_one()


async def execute(seed: AsyncEngine, sql: str, **params: Any) -> None:
    async with seed.begin() as conn:
        await conn.execute(text(sql), params)


def comparable(response: httpx2.Response) -> dict[str, Any]:
    body = dict(response.json())
    body.pop("request_id")
    return body


async def age_used_tokens(seed: AsyncEngine, user_id: str, seconds: int) -> None:
    """Move every used refresh token of the user ``seconds`` into the past."""
    await execute(
        seed,
        "UPDATE qrza.auth_refresh_tokens SET used_at = used_at - make_interval(secs => :s)"
        " WHERE user_id = :u",
        s=seconds,
        u=user_id,
    )


async def token_rows(seed: AsyncEngine, user_id: str) -> tuple[Any, ...]:
    """What the token tables hold for the user: used tokens, current token, revocation."""
    async with seed.begin() as conn:
        used = (
            await conn.execute(
                text(
                    "SELECT token_hash, used_at FROM qrza.auth_refresh_tokens"
                    " WHERE user_id = :u ORDER BY used_at"
                ),
                {"u": user_id},
            )
        ).all()
        sessions = (
            await conn.execute(
                text(
                    "SELECT refresh_token_hash, last_used_at, revoked_at, revoked_reason"
                    " FROM qrza.auth_sessions WHERE user_id = :u ORDER BY created_at"
                ),
                {"u": user_id},
            )
        ).all()
    return tuple(map(tuple, used)), tuple(map(tuple, sessions))


# ---------------------------------------------------------------- register


async def test_register_creates_user_personal_workspace_and_session(
    api: Api, seed: AsyncEngine
) -> None:
    email = new_email()
    response = await api.http.post(
        "/api/v1/auth/register",
        json={"email": f"  {email.upper()} ", "password": PASSWORD, "display_name": " Ayesha "},
    )
    assert response.status_code == 201
    assert response.headers["cache-control"] == "no-store"
    body = response.json()
    assert body["token_type"] == "Bearer"  # noqa: S105
    assert body["expires_in"] == 900
    user = body["user"]
    assert user["email"] == email
    assert user["display_name"] == "Ayesha"
    user_id = uuid.UUID(user["id"])
    workspace = uuid.UUID(user["last_active_workspace_id"])

    async with seed.begin() as conn:
        ws = (
            await conn.execute(
                text(
                    "SELECT type, base_currency, owner_user_id, personal_owner_id"
                    " FROM qrza.workspaces WHERE id = :id"
                ),
                {"id": workspace},
            )
        ).one()
        member = (
            await conn.execute(
                text(
                    "SELECT role, status, joined_via FROM qrza.workspace_members"
                    " WHERE workspace_id = :ws AND user_id = :u"
                ),
                {"ws": workspace, "u": user_id},
            )
        ).one()
        stored = (
            await conn.execute(
                text("SELECT password_hash FROM qrza.users WHERE id = :id"), {"id": user_id}
            )
        ).scalar_one()
        session = (
            await conn.execute(
                text(
                    "SELECT refresh_token_hash, family_id = id AS own_family,"
                    " expires_at - created_at AS lifetime"
                    " FROM qrza.auth_sessions WHERE user_id = :u"
                ),
                {"u": user_id},
            )
        ).one()
    assert tuple(ws) == ("personal", "PKR", user_id, user_id)
    assert tuple(member) == ("owner", "active", "created")
    assert stored.startswith("$argon2id$v=19$m=65536,t=3,p=2$")
    assert session.refresh_token_hash == tokens.refresh_token_hash(body["refresh_token"])
    assert session.own_family
    assert abs(session.lifetime - timedelta(days=30)) < timedelta(minutes=1)

    me = await api.me(body["access_token"])
    assert me.status_code == 200
    assert me.json()["id"] == str(user_id)


@pytest.mark.parametrize("length", [10, 128])
async def test_password_length_bounds_are_inclusive(api: Api, length: int) -> None:
    email = new_email()
    await api.register(email, password="p" * length)
    assert (await api.login(email, "p" * length)).status_code == 200


async def test_duplicate_email_is_a_generic_conflict(api: Api, seed: AsyncEngine) -> None:
    email = new_email()
    await api.register(email)
    response = await api.http.post(
        "/api/v1/auth/register",
        json={"email": email.upper(), "password": "another password", "display_name": "Other"},
    )
    assert response.status_code == 409
    assert response.json()["code"] == "email_unavailable"
    assert email not in response.text
    assert await scalar(seed, "SELECT count(*) FROM qrza.users WHERE email = :e", e=email) == 1


# ---------------------------------------------------------------- login


async def test_login_returns_tokens_for_the_right_password(api: Api) -> None:
    email = new_email()
    registered = await api.register(email)
    response = await api.login(f" {email.upper()}")
    assert response.status_code == 200
    body = response.json()
    assert body["user"]["id"] == registered["user"]["id"]
    assert body["refresh_token"] != registered["refresh_token"]
    assert (await api.me(body["access_token"])).status_code == 200


async def test_wrong_password_and_unknown_email_look_the_same(api: Api) -> None:
    email = new_email()
    await api.register(email)
    wrong = await api.login(email, "not the password")
    unknown = await api.login(new_email(), "not the password")
    assert wrong.status_code == unknown.status_code == 401
    assert comparable(wrong) == comparable(unknown)
    assert comparable(wrong)["code"] == "invalid_credentials"


@pytest.mark.parametrize("status", ["deactivated", "deletion_requested", "anonymized"])
async def test_inactive_users_cannot_log_in_or_use_tokens(
    api: Api, seed: AsyncEngine, status: str
) -> None:
    email = new_email()
    registered = await api.register(email)
    async with seed.begin() as conn:
        if status == "anonymized":  # only the erasing job makes one (0056)
            await conn.execute(text("SET LOCAL session_replication_role = replica"))
        await conn.execute(
            text("UPDATE qrza.users SET status = :s WHERE id = :id"),
            {"s": status, "id": registered["user"]["id"]},
        )
    refused = await api.login(email)
    if status != "anonymized":
        # The right password starts reactivation, or cancelling the deletion, instead.
        assert refused.status_code == 409
        assert (
            refused.json()["code"]
            == {
                "deactivated": "account_deactivated",
                "deletion_requested": "account_deletion_requested",
            }[status]
        )
        wrong = await api.login(email, "not the password")
        assert comparable(wrong) == comparable(await api.login(new_email()))
    else:
        assert refused.status_code == 401
        assert comparable(refused) == comparable(await api.login(new_email()))
    assert (await api.me(registered["access_token"])).status_code == 401
    assert (await api.refresh(registered["refresh_token"])).status_code == 401


async def test_login_rehashes_a_password_hashed_with_old_parameters(
    api: Api, seed: AsyncEngine
) -> None:
    email = new_email()
    registered = await api.register(email)
    weak = PasswordHasher(time_cost=1, memory_cost=8192, parallelism=1, type=Type.ID)
    await execute(
        seed,
        "UPDATE qrza.users SET password_hash = :h WHERE id = :id",
        h=weak.hash(PASSWORD),
        id=registered["user"]["id"],
    )
    assert (await api.login(email)).status_code == 200
    stored = await scalar(
        seed, "SELECT password_hash FROM qrza.users WHERE id = :id", id=registered["user"]["id"]
    )
    assert stored.startswith("$argon2id$v=19$m=65536,t=3,p=2$")
    assert (await api.login(email)).status_code == 200


# ---------------------------------------------------------------- access tokens


def _forged(api: Api, registered: Any, keys: SigningKeys | None = None, **changes: Any) -> str:
    now = datetime.now(UTC)
    claims: dict[str, Any] = {
        "sub": registered["user"]["id"],
        "sid": jwt.decode(registered["access_token"], options={"verify_signature": False})["sid"],
        "tv": 1,
        "jti": str(uuid.uuid4()),
        "iat": now,
        "nbf": now,
        "exp": now + timedelta(minutes=15),
        "iss": "qrza",
        "aud": "qrza-api",
    }
    claims.update(changes)
    return jwt.encode(claims, (keys or api.keys).private_key, algorithm="ES256")


@pytest.mark.parametrize(
    "changes",
    [
        {"exp": datetime.now(UTC) - timedelta(minutes=2)},
        {"aud": "qrza-admin"},
        {"iss": "evil"},
        {"tv": 2},
        {"sid": str(uuid.uuid4())},
    ],
)
async def test_bad_access_tokens_are_refused(api: Api, changes: dict[str, Any]) -> None:
    registered = await api.register()
    assert (await api.me(_forged(api, registered))).status_code == 200  # control
    response = await api.me(_forged(api, registered, **changes))
    assert response.status_code == 401
    assert response.headers["www-authenticate"] == 'Bearer error="invalid_token"'
    assert response.json()["code"] == "unauthenticated"


async def test_tampered_and_foreign_tokens_are_refused(api: Api) -> None:
    registered = await api.register()
    header, payload, signature = registered["access_token"].split(".")
    tampered = f"{header}.{payload[:-2]}{'AA' if payload[-2:] != 'AA' else 'BB'}.{signature}"
    foreign = _forged(api, registered, keys=generate_signing_keys())
    for token in (tampered, foreign, f"{header}.{payload}."):
        assert (await api.me(token)).status_code == 401


async def test_me_returns_only_the_callers_own_profile(api: Api) -> None:
    alice = await api.register()
    bob = await api.register()
    response = await api.me(alice["access_token"])
    profile = response.json()
    assert profile["id"] == alice["user"]["id"]
    assert profile["email"] == alice["user"]["email"]
    assert bob["user"]["id"] not in response.text
    assert bob["user"]["email"] not in response.text
    for hidden in ("password_hash", "token_version", "status"):
        assert hidden not in profile
    assert "argon2" not in response.text


# ---------------------------------------------------------------- refresh


async def test_refresh_rotates_the_token_and_keeps_the_session(api: Api) -> None:
    registered = await api.register()
    first = await api.refresh(registered["refresh_token"])
    assert first.status_code == 200
    rotated = first.json()
    assert rotated["refresh_token"] != registered["refresh_token"]
    assert rotated["refresh_expires_at"] == registered["refresh_expires_at"]

    def sid(token: str) -> str:
        return str(jwt.decode(token, options={"verify_signature": False})["sid"])

    assert sid(rotated["access_token"]) == sid(registered["access_token"])
    assert (await api.me(rotated["access_token"])).status_code == 200
    second = await api.refresh(rotated["refresh_token"])
    assert second.status_code == 200


async def test_reusing_a_rotated_token_revokes_the_family(api: Api, seed: AsyncEngine) -> None:
    registered = await api.register()
    rotated = (await api.refresh(registered["refresh_token"])).json()
    # Past the replay window.
    await age_used_tokens(seed, registered["user"]["id"], REFRESH_GRACE_SECONDS + 1)

    reused = await api.refresh(registered["refresh_token"])
    assert reused.status_code == 401
    assert reused.json()["code"] == "invalid_refresh_token"
    # The thief's or the owner's newer token is dead too, and so is the session.
    assert (await api.refresh(rotated["refresh_token"])).status_code == 401
    assert (await api.me(rotated["access_token"])).status_code == 401
    reason = await scalar(
        seed,
        "SELECT revoked_reason FROM qrza.auth_sessions WHERE user_id = :u",
        u=registered["user"]["id"],
    )
    assert reason == "reuse_detected"
    # They are told why they were signed out, once.
    await api.refresh(registered["refresh_token"])
    notices = await scalar(
        seed,
        "SELECT array_agg(category || ': ' || title) FROM qrza.notifications WHERE user_id = :u",
        u=registered["user"]["id"],
    )
    assert notices == ["security: We signed out one of your devices"]


async def test_concurrent_refreshes_with_one_token_get_the_same_successor(
    api: Api, seed: AsyncEngine
) -> None:
    registered = await api.register()
    responses = await asyncio.gather(*(api.refresh(registered["refresh_token"]) for _ in range(2)))
    assert [r.status_code for r in responses] == [200, 200]
    successors = {r.json()["refresh_token"] for r in responses}
    assert len(successors) == 1
    # The family is still live: both access tokens work and the successor rotates.
    for response in responses:
        assert (await api.me(response.json()["access_token"])).status_code == 200
    used, [(_, _, revoked_at, _)] = await token_rows(seed, registered["user"]["id"])
    assert len(used) == 1
    assert revoked_at is None
    assert (await api.refresh(successors.pop())).status_code == 200


async def test_repeating_a_just_rotated_token_returns_the_same_successor(
    api: Api, seed: AsyncEngine
) -> None:
    """The app lost the response (or was killed before storing it) and tries again."""
    registered = await api.register()
    user_id = registered["user"]["id"]
    first = await api.refresh(registered["refresh_token"])
    assert first.status_code == 200
    before = await token_rows(seed, user_id)
    await asyncio.sleep(1)

    with capture_logs() as entries:
        again = await api.refresh(registered["refresh_token"])
    assert again.status_code == 200
    assert again.json()["refresh_token"] == first.json()["refresh_token"]
    assert again.json()["refresh_expires_at"] == first.json()["refresh_expires_at"]
    assert again.json()["access_token"] != first.json()["access_token"]
    assert (await api.me(again.json()["access_token"])).status_code == 200
    assert [e["event"] for e in entries if e["event"].startswith("refresh")] == [
        "refresh_grace_replay"
    ]
    # Nothing was written to the token tables.
    assert await token_rows(seed, user_id) == before
    assert (await api.refresh(again.json()["refresh_token"])).status_code == 200


async def test_repeating_a_rotated_token_after_the_window_revokes_the_family(
    api: Api, seed: AsyncEngine
) -> None:
    registered = await api.register()
    rotated = (await api.refresh(registered["refresh_token"])).json()
    await age_used_tokens(seed, registered["user"]["id"], REFRESH_GRACE_SECONDS + 1)

    assert (await api.refresh(registered["refresh_token"])).status_code == 401
    assert (await api.refresh(rotated["refresh_token"])).status_code == 401
    assert (await api.me(rotated["access_token"])).status_code == 401
    _, [(_, _, _, reason)] = await token_rows(seed, registered["user"]["id"])
    assert reason == "reuse_detected"


@pytest.mark.parametrize("ending", ["/api/v1/auth/logout", "/api/v1/auth/logout-all"])
async def test_no_replay_after_signing_out(api: Api, seed: AsyncEngine, ending: str) -> None:
    registered = await api.register()
    user_id = registered["user"]["id"]
    rotated = (await api.refresh(registered["refresh_token"])).json()
    assert (await api.post_authed(ending, rotated["access_token"])).status_code == 204
    before = await token_rows(seed, user_id)

    replay = await api.refresh(registered["refresh_token"])
    assert replay.status_code == 401
    assert replay.json()["code"] == "invalid_refresh_token"
    assert "access_token" not in replay.json()
    assert await token_rows(seed, user_id) == before  # nothing issued, reason kept


async def test_no_replay_after_a_reuse_revoke(api: Api, seed: AsyncEngine) -> None:
    registered = await api.register()
    first = (await api.refresh(registered["refresh_token"])).json()
    second = (await api.refresh(first["refresh_token"])).json()
    # The first token's successor was rotated again: presenting it is reuse.
    assert (await api.refresh(registered["refresh_token"])).status_code == 401
    # The second token was rotated moments ago, but the family is revoked now.
    assert (await api.refresh(first["refresh_token"])).status_code == 401
    assert (await api.refresh(second["refresh_token"])).status_code == 401
    _, [(_, _, _, reason)] = await token_rows(seed, registered["user"]["id"])
    assert reason == "reuse_detected"


async def test_a_token_three_rotations_back_revokes_the_family_within_the_window(
    api: Api, seed: AsyncEngine
) -> None:
    registered = await api.register()
    chain = [registered["refresh_token"]]
    for _ in range(3):
        chain.append((await api.refresh(chain[-1])).json()["refresh_token"])

    assert (await api.refresh(chain[0])).status_code == 401
    assert (await api.refresh(chain[-1])).status_code == 401
    _, [(_, _, _, reason)] = await token_rows(seed, registered["user"]["id"])
    assert reason == "reuse_detected"


async def test_a_token_used_two_rotations_ago_still_revokes_the_family(
    api: Api, seed: AsyncEngine
) -> None:
    """A thief rotates the stolen token twice; the victim's copy still trips reuse,
    even within the replay window, because its successor is no longer current."""
    registered = await api.register()
    t1 = (await api.refresh(registered["refresh_token"])).json()
    t2 = (await api.refresh(t1["refresh_token"])).json()

    victim = await api.refresh(registered["refresh_token"])
    assert victim.status_code == 401
    assert victim.json()["code"] == "invalid_refresh_token"
    assert (await api.refresh(t2["refresh_token"])).status_code == 401
    assert (await api.me(t2["access_token"])).status_code == 401
    user_id = registered["user"]["id"]
    assert (
        await scalar(
            seed, "SELECT revoked_reason FROM qrza.auth_sessions WHERE user_id = :u", u=user_id
        )
        == "reuse_detected"
    )
    used = await scalar(
        seed,
        "SELECT array_agg(t.token_hash ORDER BY t.used_at) FROM qrza.auth_refresh_tokens t"
        " JOIN qrza.auth_sessions s ON s.id = t.session_id WHERE s.user_id = :u",
        u=user_id,
    )
    assert used == [
        tokens.refresh_token_hash(registered["refresh_token"]),
        tokens.refresh_token_hash(t1["refresh_token"]),
    ]


async def test_losing_a_rotation_race_replays_the_winners_successor(
    api: Api, seed: AsyncEngine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A request passes the lookup, then another use of the same token rotates it
    before this one can: the loser gets the winner's successor, the family lives."""
    registered = await api.register()
    real_rotate = sessions_repo.rotate
    competitor: list[httpx2.Response] = []

    async def rotate_after_a_competitor(*args: Any, **kwargs: Any) -> bool:
        monkeypatch.setattr(sessions_repo, "rotate", real_rotate)
        competitor.append(await api.refresh(registered["refresh_token"]))
        return await real_rotate(*args, **kwargs)

    monkeypatch.setattr(sessions_repo, "rotate", rotate_after_a_competitor)
    loser = await api.refresh(registered["refresh_token"])

    assert [r.status_code for r in competitor] == [200]
    assert loser.status_code == 200
    assert loser.json()["refresh_token"] == competitor[0].json()["refresh_token"]
    assert (await api.me(loser.json()["access_token"])).status_code == 200
    assert (await api.me(competitor[0].json()["access_token"])).status_code == 200
    used, [(_, _, revoked_at, _)] = await token_rows(seed, registered["user"]["id"])
    assert len(used) == 1
    assert revoked_at is None
    assert (await api.refresh(loser.json()["refresh_token"])).status_code == 200


@pytest.mark.parametrize("token", ["garbage", "A" * 43])
async def test_unknown_refresh_tokens_are_refused(api: Api, token: str) -> None:
    response = await api.refresh(token)
    assert response.status_code == 401
    assert response.json()["code"] == "invalid_refresh_token"


async def test_expired_session_cannot_refresh_or_authenticate(api: Api, seed: AsyncEngine) -> None:
    registered = await api.register()
    await execute(
        seed,
        "UPDATE qrza.auth_sessions SET expires_at = created_at WHERE user_id = :u",
        u=registered["user"]["id"],
    )
    assert (await api.refresh(registered["refresh_token"])).status_code == 401
    assert (await api.me(registered["access_token"])).status_code == 401


# ---------------------------------------------------------------- logout


async def test_logout_ends_only_the_current_session(api: Api) -> None:
    email = new_email()
    phone = await api.register(email)
    laptop = (await api.login(email)).json()

    response = await api.post_authed("/api/v1/auth/logout", phone["access_token"])
    assert response.status_code == 204
    assert (await api.me(phone["access_token"])).status_code == 401
    assert (await api.refresh(phone["refresh_token"])).status_code == 401
    assert (await api.me(laptop["access_token"])).status_code == 200
    assert (await api.refresh(laptop["refresh_token"])).status_code == 200


async def test_logout_all_invalidates_every_token(api: Api, seed: AsyncEngine) -> None:
    email = new_email()
    phone = await api.register(email)
    laptop = (await api.login(email)).json()

    response = await api.post_authed("/api/v1/auth/logout-all", laptop["access_token"])
    assert response.status_code == 204
    for device in (phone, laptop):
        assert (await api.me(device["access_token"])).status_code == 401
        assert (await api.refresh(device["refresh_token"])).status_code == 401
    assert (
        await scalar(
            seed, "SELECT token_version FROM qrza.users WHERE id = :id", id=phone["user"]["id"]
        )
        == 2
    )
    again = await api.login(email)
    assert again.status_code == 200
    assert (await api.me(again.json()["access_token"])).status_code == 200


async def test_logout_needs_a_valid_access_token(api: Api) -> None:
    assert (await api.http.post("/api/v1/auth/logout")).status_code == 401
    assert (await api.post_authed("/api/v1/auth/logout-all", "nope")).status_code == 401


# ---------------------------------------------------------------- rate limits


def client_at(api: Api, ip: str) -> httpx2.AsyncClient:
    transport = httpx2.ASGITransport(app=api.app, client=(ip, 40000))
    return httpx2.AsyncClient(transport=transport, base_url="http://test")


async def login_from(http: httpx2.AsyncClient, email: str, password: str) -> httpx2.Response:
    return await http.post("/api/v1/auth/login", json={"email": email, "password": password})


@pytest.mark.usefixtures("one_window")
async def test_login_is_limited_per_email_and_ip(api: Api) -> None:
    email = new_email()
    await api.register(email)
    for _ in range(LOGIN_PER_EMAIL_AND_IP):
        assert (await api.login(email, "wrong password")).status_code == 401
    limited = await api.login(email)
    assert limited.status_code == 429
    assert limited.json()["code"] == "rate_limited"
    assert 1 <= int(limited.headers["retry-after"]) <= 61
    # A stranger guessing from one address does not lock the owner out elsewhere.
    async with client_at(api, random_ip()) as owner:
        assert (await login_from(owner, email, PASSWORD)).status_code == 200


@pytest.mark.usefixtures("one_window")
async def test_login_is_limited_per_email_across_addresses(api: Api) -> None:
    email = new_email()
    await api.register(email)
    addresses = LOGIN_PER_EMAIL // LOGIN_PER_EMAIL_AND_IP
    for _ in range(addresses):
        async with client_at(api, random_ip()) as guesser:
            for _ in range(LOGIN_PER_EMAIL_AND_IP):
                assert (await login_from(guesser, email, "wrong password")).status_code == 401
    ip = random_ip()
    async with client_at(api, ip) as fresh:
        limited = await login_from(fresh, email, PASSWORD)
    assert limited.status_code == 429
    # The refused attempt gave back the per-address hit it reserved first.
    pair = rate_limit.RateRule("login:email-ip", f"{ip}\n{email}", LOGIN_PER_EMAIL_AND_IP)
    window = int(rate_limit.time.time() // pair.window_seconds)
    assert int(await api.app.state.redis.get(pair.key(window)) or 0) == 0


@pytest.mark.usefixtures("one_window")
async def test_successful_logins_do_not_use_up_the_email_budget(api: Api) -> None:
    email = new_email()
    await api.register(email)
    for _ in range(LOGIN_PER_EMAIL_AND_IP + 2):
        assert (await api.login(email)).status_code == 200
    for _ in range(LOGIN_PER_EMAIL_AND_IP):
        assert (await api.login(email, "wrong password")).status_code == 401
    assert (await api.login(email)).status_code == 429


@pytest.mark.usefixtures("one_window")
async def test_ipv6_clients_are_limited_per_64(api: Api) -> None:
    prefix = ":".join(f"{randbelow(0xFFFF):x}" for _ in range(3))

    def client(suffix: str) -> httpx2.AsyncClient:
        transport = httpx2.ASGITransport(app=api.app, client=(f"2001:{prefix}:{suffix}", 40000))
        return httpx2.AsyncClient(transport=transport, base_url="http://test")

    async with client("1:2:3:4") as first, client("ffff:0:0:9") as neighbour:
        for _ in range(REFRESH_PER_IP):
            response = await first.post("/api/v1/auth/refresh", json={"refresh_token": "x"})
            assert response.status_code == 401
        limited = await neighbour.post("/api/v1/auth/refresh", json={"refresh_token": "x"})
        assert limited.status_code == 429


@pytest.mark.usefixtures("one_window")
async def test_refresh_is_limited_per_ip(api: Api) -> None:
    statuses = [(await api.refresh("not-a-token")).status_code for _ in range(61)]
    assert statuses[:60] == [401] * 60
    assert statuses[60] == 429


async def test_rotation_race_is_decided_by_the_row_lock(api: Api) -> None:
    """Both callers pass the lookup; the second rotation waits for the first, then
    misses, and then sees the first one's successor as a replay."""
    registered = await api.register()
    user_id = uuid.UUID(registered["user"]["id"])
    session_id = uuid.UUID(
        jwt.decode(registered["access_token"], options={"verify_signature": False})["sid"]
    )
    presented = tokens.refresh_token_hash(registered["refresh_token"])
    assert presented is not None
    _, successor = tokens.successor_refresh_token(api.keys, registered["refresh_token"])
    factory = api.app.state.session_factory
    context = TenantContext(user_id=user_id)
    async with tenant_session(factory, context) as first:
        assert await sessions_repo.rotate(first, session_id, presented, successor, None)

        async def second() -> bool:
            async with tenant_session(factory, context) as other:
                return await sessions_repo.rotate(
                    other, session_id, presented, token_bytes(32), None
                )

        waiting = asyncio.create_task(second())
        await asyncio.sleep(0.2)
        assert not waiting.done()  # blocked on the first transaction's row lock
    assert await waiting is False
    async with tenant_session(factory, context) as session:
        assert await sessions_repo.rotated_moments_ago(
            session, session_id, presented, successor, REFRESH_GRACE_SECONDS
        )
        # Not for any other successor.
        assert not await sessions_repo.rotated_moments_ago(
            session, session_id, presented, token_bytes(32), REFRESH_GRACE_SECONDS
        )


# ---------------------------------------------------------------- passwords


async def test_passwords_match_whatever_unicode_form_they_are_typed_in(api: Api) -> None:
    email = new_email()
    await api.register(email, password="cafe\u0301 au lait!")  # noqa: S106 - decomposed accent
    assert (await api.login(email, "caf\u00e9 au lait!")).status_code == 200  # composed


async def test_password_length_counts_the_normalised_password(api: Api) -> None:
    response = await api.http.post(
        "/api/v1/auth/register",
        # Ten code points, but five characters once the accents are composed.
        json={"email": new_email(), "password": "e\u0301" * 5, "display_name": "Ayesha"},
    )
    assert response.status_code == 422
    assert response.json()["errors"][0]["pointer"] == "password"


@pytest.mark.usefixtures("one_window")
async def test_sign_in_gets_503_when_no_hashing_slot_frees_up(api: Api) -> None:
    email = new_email()
    await api.register(email)
    busy = PasswordWork(slots=1, wait_seconds=0.05)
    api.app.state.password_work = busy
    async with busy.slot():
        register = await api.http.post(
            "/api/v1/auth/register",
            json={"email": new_email(), "password": PASSWORD, "display_name": "Ayesha"},
        )
        statuses = [(await api.login(email)).status_code for _ in range(LOGIN_PER_EMAIL_AND_IP + 1)]
    assert register.status_code == 503
    assert register.json()["code"] == "service_unavailable"
    assert register.headers["retry-after"] == "1"
    assert statuses == [503] * (LOGIN_PER_EMAIL_AND_IP + 1)
    # A refused attempt is not a failed one: the email budget is untouched.
    assert (await api.login(email)).status_code == 200


# ---------------------------------------------------------------- logs


async def test_an_unexpected_database_error_logs_no_values(
    api: Api, monkeypatch: pytest.MonkeyPatch
) -> None:
    secret_hash = "$argon2id$v=19$m=65536,t=3,p=2$c2VjcmV0LXNhbHQ$bGVha2VkLWhhc2g"  # noqa: S105
    password = "a password that must stay out of logs"  # noqa: S105
    email = new_email()

    async def broken_lookup(session: AsyncSession, address: str) -> None:
        # The database echoes the value it cannot use in its error message.
        await session.execute(text("SELECT CAST(:value AS integer)"), {"value": secret_hash})

    monkeypatch.setattr(accounts_repo, "find_login", broken_lookup)
    with capture_logs(processors=[structlog.processors.format_exc_info]) as entries:
        response = await api.login(email, password)

    assert response.status_code == 500
    assert response.json()["code"] == "internal_error"
    assert response.json()["request_id"] == response.headers["x-request-id"]
    [error] = [e for e in entries if e["event"] == "unhandled_error"]
    assert error["sqlstate"].startswith("22")  # a data exception
    assert error["error_type"] == "DataError"
    assert any("broken_lookup" in line for line in error["frames"])
    logged = repr(entries)
    for value in (secret_hash, "bGVha2VkLWhhc2g", password, email):
        assert value not in logged


# ---------------------------------------------------------------- deactivation


async def deactivated(api: Api, seed: AsyncEngine) -> tuple[Any, str]:
    """A registered account, deactivated through the API; returns its sign-in and email."""
    account = await api.register()
    email = account["user"]["email"]
    response = await api.post_authed("/api/v1/me/deactivate", account["access_token"])
    assert response.status_code == 202, response.text
    return account, email


async def ticket_for(api: Api, email: str) -> dict[str, Any]:
    response = await api.login(email)
    assert response.status_code == 409, response.text
    body: dict[str, Any] = response.json()
    assert body["code"] == "account_deactivated"
    return body


async def test_a_deactivated_user_with_the_right_password_gets_a_ticket(
    api: Api, seed: AsyncEngine
) -> None:
    account, email = await deactivated(api, seed)
    wrong = await api.login(email, "not the password")
    assert wrong.status_code == 401
    assert wrong.json()["code"] == "invalid_credentials"

    body = await ticket_for(api, email)
    assert len(body["reactivation_ticket"]) >= 20
    expires = datetime.fromisoformat(body["reactivation_expires_at"])
    assert timedelta(minutes=9) < expires - datetime.now(UTC) <= timedelta(minutes=10)
    assert "access_token" not in body
    # The old tokens are dead.
    assert (await api.me(account["access_token"])).status_code == 401
    assert (await api.refresh(account["refresh_token"])).status_code == 401
    rows = await scalar(
        seed,
        "SELECT count(*) FROM qrza.auth_sessions WHERE user_id = :u"
        " AND revoked_reason = 'deactivated'",
        u=account["user"]["id"],
    )
    assert rows == 1
    assert (
        await scalar(seed, "SELECT status FROM qrza.users WHERE id = :u", u=account["user"]["id"])
        == "deactivated"
    )


async def test_reactivating_restores_the_account_with_a_new_session(
    api: Api, seed: AsyncEngine
) -> None:
    account, email = await deactivated(api, seed)
    ticket = (await ticket_for(api, email))["reactivation_ticket"]
    response = await api.http.post("/api/v1/auth/reactivate", json={"ticket": ticket})
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["user"]["id"] == account["user"]["id"]
    assert (await api.me(body["access_token"])).status_code == 200
    # The old session stays dead; the ticket is single use.
    assert (await api.me(account["access_token"])).status_code == 401
    again = await api.http.post("/api/v1/auth/reactivate", json={"ticket": ticket})
    assert again.status_code == 410
    assert again.json()["code"] == "token_invalid"
    assert (await api.login(email)).status_code == 200


async def test_a_new_ticket_retires_the_earlier_one(api: Api, seed: AsyncEngine) -> None:
    _, email = await deactivated(api, seed)
    first = (await ticket_for(api, email))["reactivation_ticket"]
    second = (await ticket_for(api, email))["reactivation_ticket"]
    old = await api.http.post("/api/v1/auth/reactivate", json={"ticket": first})
    assert old.status_code == 410
    fresh = await api.http.post("/api/v1/auth/reactivate", json={"ticket": second})
    assert fresh.status_code == 200


async def test_an_unknown_or_expired_ticket_is_refused(api: Api, seed: AsyncEngine) -> None:
    account, email = await deactivated(api, seed)
    unknown = await api.http.post(
        "/api/v1/auth/reactivate", json={"ticket": tokens.new_single_use_token()[0]}
    )
    assert unknown.status_code == 410
    ticket = (await ticket_for(api, email))["reactivation_ticket"]
    await execute(
        seed,
        "UPDATE qrza.auth_tokens SET expires_at = now() - interval '1 second'"
        " WHERE user_id = :u AND purpose = 'reactivation'",
        u=account["user"]["id"],
    )
    expired = await api.http.post("/api/v1/auth/reactivate", json={"ticket": ticket})
    assert expired.status_code == 410
    assert expired.json()["code"] == "token_invalid"


async def test_a_ticket_of_an_active_user_is_refused(api: Api, seed: AsyncEngine) -> None:
    account, email = await deactivated(api, seed)
    ticket = (await ticket_for(api, email))["reactivation_ticket"]
    await execute(
        seed,
        "UPDATE qrza.users SET status = 'active' WHERE id = :u",
        u=account["user"]["id"],
    )
    response = await api.http.post("/api/v1/auth/reactivate", json={"ticket": ticket})
    assert response.status_code == 410


async def test_a_deactivated_user_cannot_reset_their_password(api: Api, seed: AsyncEngine) -> None:
    account, email = await deactivated(api, seed)
    forgot = await api.http.post("/api/v1/auth/password/forgot", json={"email": email})
    assert forgot.status_code == 202
    live = await scalar(
        seed,
        "SELECT count(*) FROM qrza.auth_tokens WHERE user_id = :u"
        " AND purpose = 'password_reset' AND used_at IS NULL AND expires_at > now()",
        u=account["user"]["id"],
    )
    assert live == 0


async def test_a_malformed_ticket_is_a_validation_error(api: Api) -> None:
    response = await api.http.post("/api/v1/auth/reactivate", json={"ticket": "short"})
    assert response.status_code == 422
