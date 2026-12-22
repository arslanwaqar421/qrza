"""RateLimit-* headers (API spec 1.4) and the per-user read and write limits
(API spec 1.5), against the real Redis."""

import uuid
from collections.abc import AsyncIterator
from secrets import randbelow

import httpx2
import pytest
from redis.asyncio import Redis

from qrza.core import rate_limit
from qrza.core.config import Settings
from qrza.core.rate_limit import RateRule
from qrza.main import create_app
from qrza.modules.auth.api import dependencies
from qrza.modules.auth.api import routes as auth_routes
from qrza.modules.auth.api.dependencies import READS_PER_USER
from qrza.modules.auth.api.routes import LOGIN_PER_EMAIL_AND_IP, LOGIN_PER_IP

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("one_window")]

PASSWORD = "correct horse battery"  # noqa: S105 - a test password


@pytest.fixture
async def http(db_settings: Settings) -> AsyncIterator[httpx2.AsyncClient]:
    app = create_app(db_settings)
    async with app.router.lifespan_context(app):
        address = f"10.{randbelow(256)}.{randbelow(256)}.{randbelow(254) + 1}"
        transport = httpx2.ASGITransport(app=app, client=(address, 40000))
        async with httpx2.AsyncClient(transport=transport, base_url="http://test") as client:
            yield client


async def signed_in(http: httpx2.AsyncClient) -> dict[str, str]:
    response = await http.post(
        "/api/v1/auth/register",
        json={
            "email": f"user-{uuid.uuid4().hex[:12]}@example.test",
            "password": PASSWORD,
            "display_name": "Ayesha",
        },
    )
    assert response.status_code == 201, response.text
    return {"Authorization": f"Bearer {response.json()['access_token']}"}


def limits(response: httpx2.Response) -> tuple[int, int, int]:
    return (
        int(response.headers["ratelimit-limit"]),
        int(response.headers["ratelimit-remaining"]),
        int(response.headers["ratelimit-reset"]),
    )


async def test_a_signed_in_read_counts_against_the_read_limit(http: httpx2.AsyncClient) -> None:
    auth = await signed_in(http)
    first = await http.get("/api/v1/me", headers=auth)
    second = await http.get("/api/v1/me", headers=auth)
    assert first.status_code == second.status_code == 200
    limit, remaining, reset = limits(first)
    assert (limit, remaining) == (READS_PER_USER, READS_PER_USER - 1)
    assert 1 <= reset <= 60
    assert limits(second)[1] == READS_PER_USER - 2


async def test_a_write_shows_the_tightest_of_its_limits(http: httpx2.AsyncClient) -> None:
    auth = await signed_in(http)
    # Onboarding allows 10 a minute, tighter than the 120 writes a minute.
    response = await http.post("/api/v1/me/onboarding/complete", headers=auth)
    assert response.status_code == 204
    assert limits(response)[:2] == (10, 9)


async def test_reads_and_writes_have_their_own_budgets(
    http: httpx2.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(dependencies, "WRITES_PER_USER", 1)
    auth = await signed_in(http)
    assert (await http.post("/api/v1/me/onboarding/complete", headers=auth)).status_code == 204
    limited = await http.post("/api/v1/me/onboarding/complete", headers=auth)
    assert (limited.status_code, limited.json()["code"]) == (429, "rate_limited")
    assert limits(limited)[:2] == (1, 0)
    # Writes used up, reads still go through.
    read = await http.get("/api/v1/me", headers=auth)
    assert read.status_code == 200
    assert limits(read)[:2] == (READS_PER_USER, READS_PER_USER - 1)


async def test_past_the_read_limit_the_answer_is_429_with_retry_after(
    http: httpx2.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(dependencies, "READS_PER_USER", 2)
    auth = await signed_in(http)
    statuses = [(await http.get("/api/v1/me", headers=auth)).status_code for _ in range(2)]
    limited = await http.get("/api/v1/me", headers=auth)
    assert statuses == [200, 200]
    assert limited.status_code == 429
    assert limited.json()["code"] == "rate_limited"
    assert limits(limited)[:2] == (2, 0)
    assert 1 <= int(limited.headers["retry-after"]) <= 61


async def test_a_public_route_shows_its_own_limit(http: httpx2.AsyncClient) -> None:
    response = await http.post(
        "/api/v1/auth/login", json={"email": "nobody@example.test", "password": "wrong password"}
    )
    assert response.status_code == 401
    limit, remaining, _ = limits(response)
    assert limit <= LOGIN_PER_IP
    assert remaining < limit


async def test_a_login_never_shows_the_per_email_count(
    db_settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The per-email limit made the tightest by far, and the email already tried
    # from elsewhere: the headers still show only this client's own limits.
    monkeypatch.setattr(auth_routes, "LOGIN_PER_EMAIL", 3)
    email = f"user-{uuid.uuid4().hex[:12]}@example.test"
    app = create_app(db_settings)
    async with app.router.lifespan_context(app):

        async def attempt() -> httpx2.Response:
            address = f"10.{randbelow(256)}.{randbelow(256)}.{randbelow(254) + 1}"
            transport = httpx2.ASGITransport(app=app, client=(address, 40000))
            async with httpx2.AsyncClient(transport=transport, base_url="http://test") as http:
                return await http.post(
                    "/api/v1/auth/login", json={"email": email, "password": "wrong password"}
                )

        for _ in range(2):
            assert (await attempt()).status_code == 401
        response = await attempt()
    assert response.status_code == 401
    # Fresh address: its own limits have all but one hit left.
    assert limits(response)[:2] == (LOGIN_PER_EMAIL_AND_IP, LOGIN_PER_EMAIL_AND_IP - 1)


async def test_a_request_without_a_limit_has_no_headers(http: httpx2.AsyncClient) -> None:
    response = await http.get("/health")
    assert "ratelimit-limit" not in response.headers


async def test_a_hidden_limit_never_shows(db_settings: Settings) -> None:
    redis = Redis.from_url(db_settings.redis_url)
    holder = rate_limit._Tightest()
    token = rate_limit._tightest.set(holder)
    try:
        rule = RateRule("hidden:test", uuid.uuid4().hex, 1)
        assert await rate_limit.within_limits(redis, [rule])
        assert not await rate_limit.within_limits(redis, [rule])
        assert rate_limit.tightest() is None
        await rate_limit.enforce(redis, [RateRule("shown:test", uuid.uuid4().hex, 3)])
        shown = rate_limit.tightest()
        assert shown is not None
        assert (shown.limit, shown.remaining) == (3, 2)
    finally:
        rate_limit._tightest.reset(token)
        await redis.aclose()
