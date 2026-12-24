# ruff: noqa: F811
"""Linking and unlinking Google on a signed-in account, against the real database
and Redis. Google is faked as in the Google sign-in tests. The ``api`` fixture is
imported, so the tests' ``api`` parameters shadow it (hence the file-wide F811)."""

from typing import Any

import httpx2
import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from tests.integration.test_google_sign_in_api import (
    PASSWORD,
    Api,
    api,  # noqa: F401 - the fixture
    new_email,
    new_subject,
    one,
)

pytestmark = pytest.mark.integration


def bearer(body: dict[str, Any]) -> dict[str, str]:
    return {"Authorization": f"Bearer {body['access_token']}"}


async def register(api: Api) -> dict[str, Any]:
    response = await api.http.post(
        "/api/v1/auth/register",
        json={"email": new_email(), "password": PASSWORD, "display_name": "Ayesha"},
    )
    assert response.status_code == 201, response.text
    body: dict[str, Any] = response.json()
    return body


async def link(
    api: Api,
    account: dict[str, Any],
    *,
    provider: str = "google",
    nonce: str | None = None,
    **claims: Any,
) -> httpx2.Response:
    nonce = nonce or await api.nonce()
    token = api.keys.id_token(**{"nonce": nonce, "email": new_email(), **claims})
    return await api.http.post(
        "/api/v1/auth/identities",
        json={"provider": provider, "id_token": token, "nonce": nonce},
        headers=bearer(account),
    )


async def unlink(api: Api, account: dict[str, Any], provider: str = "google") -> httpx2.Response:
    return await api.http.delete(f"/api/v1/auth/identities/{provider}", headers=bearer(account))


async def age_sessions(seed: AsyncEngine, account: dict[str, Any]) -> None:
    async with seed.begin() as conn:
        await conn.execute(
            text(
                "UPDATE qrza.auth_sessions SET created_at = now() - interval '10 minutes'"
                " WHERE user_id = :id"
            ),
            {"id": account["user"]["id"]},
        )


async def test_linking_lets_google_sign_in_reach_the_account(api: Api, seed: AsyncEngine) -> None:
    account = await register(api)
    subject, google_email = new_subject(), new_email()
    response = await link(api, account, sub=subject, email=google_email)
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["provider"] == "google"
    assert body["provider_email"] == google_email
    assert body["linked_at"]

    signed_in = await api.sign_in(sub=subject, email=google_email)
    assert signed_in.status_code == 200
    assert signed_in.json()["user"]["id"] == account["user"]["id"]

    # The account email and its verification are untouched.
    row = await one(
        seed,
        "SELECT email::text, email_verified_at FROM qrza.users WHERE id = :id",
        id=account["user"]["id"],
    )
    assert row[0] == account["user"]["email"]
    assert row[1] is None


async def test_an_unknown_provider_is_not_found(api: Api) -> None:
    account = await register(api)
    response = await link(api, account, provider="apple", sub=new_subject())
    assert response.status_code == 404
    assert response.json()["code"] == "oauth_provider_not_found"
    assert (await unlink(api, account, "apple")).json()["code"] == "oauth_provider_not_found"


async def test_linking_and_unlinking_need_a_recent_sign_in(api: Api, seed: AsyncEngine) -> None:
    account = await register(api)
    subject = new_subject()
    assert (await link(api, account, sub=subject)).status_code == 201
    await age_sessions(seed, account)

    refused = await link(api, account, sub=new_subject())
    assert refused.status_code == 403
    assert refused.json()["code"] == "reauthentication_required"
    refused = await unlink(api, account)
    assert refused.status_code == 403
    assert refused.json()["code"] == "reauthentication_required"


async def test_a_bad_token_or_nonce_is_refused(api: Api) -> None:
    account = await register(api)
    nonce = await api.nonce()
    assert (await link(api, account, nonce=nonce, sub=new_subject())).status_code == 201
    replay = await link(api, account, nonce=nonce, sub=new_subject())
    assert replay.status_code == 401
    assert replay.json()["code"] == "oauth_failed"

    wrong_audience = await link(api, account, sub=new_subject(), aud="other.apps.example")
    assert wrong_audience.status_code == 401
    assert wrong_audience.json()["code"] == "oauth_failed"

    sent = await api.nonce()
    token = api.keys.id_token(nonce=await api.nonce(), sub=new_subject())
    mismatch = await api.http.post(
        "/api/v1/auth/identities",
        json={"provider": "google", "id_token": token, "nonce": sent},
        headers=bearer(account),
    )
    assert mismatch.status_code == 401


async def test_linking_needs_a_signed_in_caller(api: Api) -> None:
    nonce = await api.nonce()
    token = api.keys.id_token(nonce=nonce, sub=new_subject())
    response = await api.http.post(
        "/api/v1/auth/identities", json={"provider": "google", "id_token": token, "nonce": nonce}
    )
    assert response.status_code == 401


async def test_a_subject_linked_to_anyone_is_refused(api: Api) -> None:
    first, second = await register(api), await register(api)
    subject = new_subject()
    assert (await link(api, first, sub=subject)).status_code == 201

    other = await link(api, second, sub=subject)
    assert other.status_code == 409
    assert other.json()["code"] == "identity_already_linked"
    same = await link(api, first, sub=subject)
    assert same.status_code == 409
    assert same.json()["code"] == "identity_already_linked"


async def test_a_second_google_account_is_refused(api: Api) -> None:
    account = await register(api)
    assert (await link(api, account, sub=new_subject())).status_code == 201
    response = await link(api, account, sub=new_subject())
    assert response.status_code == 409
    assert response.json()["code"] == "provider_already_linked"


async def test_unlinking_keeps_the_row_and_closes_google_sign_in(
    api: Api, seed: AsyncEngine
) -> None:
    account = await register(api)
    subject, email = new_subject(), new_email()
    assert (await link(api, account, sub=subject, email=email)).status_code == 201

    assert (await unlink(api, account)).status_code == 204
    row = await one(
        seed,
        "SELECT unlinked_at FROM qrza.auth_identities WHERE provider_subject = :s",
        s=subject,
    )
    assert row is not None
    assert row[0] is not None

    # Google no longer reaches the account. The unlinked row still holds the
    # subject, so no new account can take it either: a plain refusal, not a 500.
    again = await api.sign_in(sub=subject, email=email)
    assert again.status_code == 401
    assert again.json()["code"] == "oauth_failed"

    # The session that unlinked stays signed in.
    me = await api.http.get("/api/v1/me", headers=bearer(account))
    assert me.status_code == 200


async def test_unlinking_nothing_is_not_found(api: Api) -> None:
    account = await register(api)
    response = await unlink(api, account)
    assert response.status_code == 404
    assert response.json()["code"] == "identity_not_found"


async def test_the_last_way_to_sign_in_stays(api: Api) -> None:
    created = await api.sign_in(sub=new_subject(), email=new_email())
    assert created.status_code == 201
    response = await unlink(api, created.json())
    assert response.status_code == 409
    assert response.json()["code"] == "last_sign_in_method"


async def test_a_password_account_may_unlink_google(api: Api) -> None:
    account = await register(api)
    assert (await link(api, account, sub=new_subject())).status_code == 201
    assert (await unlink(api, account)).status_code == 204


async def test_the_same_subject_can_be_linked_again(api: Api, seed: AsyncEngine) -> None:
    account = await register(api)
    subject = new_subject()
    first = await link(api, account, sub=subject, email=new_email())
    assert first.status_code == 201
    assert (await unlink(api, account)).status_code == 204

    new_google_email = new_email()
    again = await link(api, account, sub=subject, email=new_google_email)
    assert again.status_code == 201, again.text
    assert again.json()["provider_email"] == new_google_email
    assert again.json()["linked_at"] >= first.json()["linked_at"]

    count = await one(
        seed,
        "SELECT count(*), count(unlinked_at) FROM qrza.auth_identities WHERE provider_subject = :s",
        s=subject,
    )
    assert tuple(count) == (1, 0)
    signed_in = await api.sign_in(sub=subject, email=new_google_email)
    assert signed_in.json()["user"]["id"] == account["user"]["id"]


async def test_google_sign_in_of_a_deactivated_user_gets_a_ticket(
    api: Api, seed: AsyncEngine
) -> None:
    account = await register(api)
    subject, google_email = new_subject(), new_email()
    assert (await link(api, account, sub=subject, email=google_email)).status_code == 201
    deactivate = await api.http.post("/api/v1/me/deactivate", headers=bearer(account))
    assert deactivate.status_code == 202, deactivate.text

    response = await api.sign_in(sub=subject, email=google_email)
    assert response.status_code == 409, response.text
    body = response.json()
    assert body["code"] == "account_deactivated"
    assert body["reactivation_ticket"]
    assert body["reactivation_expires_at"]
    assert "access_token" not in body

    reactivated = await api.http.post(
        "/api/v1/auth/reactivate", json={"ticket": body["reactivation_ticket"]}
    )
    assert reactivated.status_code == 200, reactivated.text
    assert reactivated.json()["user"]["id"] == account["user"]["id"]
    assert (await api.sign_in(sub=subject, email=google_email)).status_code == 200
