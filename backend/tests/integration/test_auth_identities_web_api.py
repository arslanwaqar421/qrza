# ruff: noqa: F811
"""Reading the account's sign-in methods and linking Google through the admin
web's code flow, against the real database and Redis. Google is faked as in the
Google sign-in tests. The ``api`` fixture is imported, so the tests' ``api``
parameters shadow it (hence the file-wide F811)."""

from dataclasses import dataclass
from typing import Any
from urllib.parse import parse_qs, urlsplit

import httpx2
import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from tests.google import WEB_CLIENT_ID
from tests.integration.test_auth_identities_api import (
    age_sessions,
    bearer,
    link,
    register,
    unlink,
)
from tests.integration.test_google_sign_in_api import (
    BINDING,
    CALLBACK,
    REDIRECT,
    Api,
    api,  # noqa: F401 - the fixture
    new_email,
    new_subject,
    start_web,
)

pytestmark = pytest.mark.integration

IDENTITIES = "/api/v1/auth/identities"
AUTHORIZE = f"{IDENTITIES}/google/authorize"
FINISH = f"{IDENTITIES}/google/finish"


@dataclass
class LinkStart:
    state: str
    binding: str
    subject: str
    email: str


async def start_link(api: Api, account: dict[str, Any], subject: str | None = None) -> LinkStart:
    """Start a web link, and have Google answer a token for its nonce."""
    response = await api.http.post(AUTHORIZE, headers=bearer(account))
    assert response.status_code == 200, response.text
    query = parse_qs(urlsplit(response.json()["authorization_url"]).query)
    subject, email = subject or new_subject(), new_email()
    api.exchange.challenge = query["code_challenge"][0]
    api.exchange.token = api.keys.id_token(
        aud=WEB_CLIENT_ID, nonce=query["nonce"][0], sub=subject, email=email
    )
    return LinkStart(query["state"][0], response.headers[BINDING], subject, email)


async def finish(
    api: Api, account: dict[str, Any], state: str, binding: str | None
) -> httpx2.Response:
    headers = bearer(account) | ({} if binding is None else {BINDING: binding})
    return await api.http.post(FINISH, json={"code": "4/the-code", "state": state}, headers=headers)


async def methods(api: Api, account: dict[str, Any]) -> dict[str, Any]:
    response = await api.http.get(IDENTITIES, headers=bearer(account))
    assert response.status_code == 200, response.text
    assert response.headers["cache-control"] == "no-store"
    body: dict[str, Any] = response.json()
    return body


def assert_oauth_failed(response: httpx2.Response) -> None:
    assert response.status_code == 400, response.text
    assert response.json()["code"] == "oauth_failed"


async def test_reading_the_sign_in_methods(api: Api, seed: AsyncEngine) -> None:
    account, other = await register(api), await register(api)
    assert await methods(api, account) == {"items": [], "has_password": True}

    email = new_email()
    assert (await link(api, account, sub=new_subject(), email=email)).status_code == 201
    assert (await link(api, other, sub=new_subject())).status_code == 201
    # Reading needs no recent sign-in.
    await age_sessions(seed, account)
    body = await methods(api, account)
    assert body["has_password"] is True
    (item,) = body["items"]
    assert set(item) == {"provider", "provider_email", "linked_at"}
    assert (item["provider"], item["provider_email"]) == ("google", email)


async def test_an_unlinked_identity_is_not_listed(api: Api) -> None:
    account = await register(api)
    assert (await link(api, account, sub=new_subject())).status_code == 201
    assert (await unlink(api, account)).status_code == 204
    assert await methods(api, account) == {"items": [], "has_password": True}


async def test_a_google_only_account_has_no_password(api: Api) -> None:
    email = new_email()
    created = await api.sign_in(sub=new_subject(), email=email)
    assert created.status_code == 201
    body = await methods(api, created.json())
    assert body["has_password"] is False
    assert [item["provider_email"] for item in body["items"]] == [email]


async def test_reading_needs_a_signed_in_caller(api: Api) -> None:
    assert (await api.http.get(IDENTITIES)).status_code == 401
    assert (await api.http.post(AUTHORIZE)).status_code == 401


async def test_a_web_link_lets_google_sign_in_reach_the_account(api: Api) -> None:
    account = await register(api)
    response = await api.http.post(AUTHORIZE, headers=bearer(account))
    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    assert set(response.json()) == {"authorization_url"}
    url = response.json()["authorization_url"]
    query = parse_qs(urlsplit(url).query)
    assert query["client_id"] == [WEB_CLIENT_ID]
    assert query["redirect_uri"] == [REDIRECT]
    assert query["code_challenge_method"] == ["S256"]
    assert response.headers[BINDING] not in url

    start = await start_link(api, account)
    linked = await finish(api, account, start.state, start.binding)
    assert linked.status_code == 201, linked.text
    assert linked.headers["cache-control"] == "no-store"
    assert linked.json()["provider"] == "google"
    assert linked.json()["provider_email"] == start.email
    assert linked.json()["linked_at"]

    signed_in = await api.sign_in(sub=start.subject, email=start.email)
    assert signed_in.status_code == 200
    assert signed_in.json()["user"]["id"] == account["user"]["id"]

    assert_oauth_failed(await finish(api, account, start.state, start.binding))
    again = await api.http.post(AUTHORIZE, headers=bearer(account))
    assert again.status_code == 409
    assert again.json()["code"] == "provider_already_linked"


async def test_an_old_sign_in_neither_starts_nor_finishes(api: Api, seed: AsyncEngine) -> None:
    account = await register(api)
    start = await start_link(api, account)
    await age_sessions(seed, account)

    for refused in (
        await api.http.post(AUTHORIZE, headers=bearer(account)),
        await finish(api, account, start.state, start.binding),
    ):
        assert refused.status_code == 403
        assert refused.json()["code"] == "reauthentication_required"
    assert api.exchange.verifiers == []

    # The refused finish left the state unused.
    async with seed.begin() as conn:
        await conn.execute(
            text("UPDATE qrza.auth_sessions SET created_at = now() WHERE user_id = :id"),
            {"id": account["user"]["id"]},
        )
    assert (await finish(api, account, start.state, start.binding)).status_code == 201


@pytest.mark.parametrize("binding", [None, "w" * 43])
async def test_finishing_needs_the_binding(api: Api, binding: str | None) -> None:
    account = await register(api)
    start = await start_link(api, account)
    assert_oauth_failed(await finish(api, account, start.state, binding))
    assert api.exchange.verifiers == []
    assert_oauth_failed(await finish(api, account, start.state, start.binding))
    assert (await methods(api, account))["items"] == []


async def test_another_user_cannot_finish_a_link(api: Api) -> None:
    account, other = await register(api), await register(api)
    start = await start_link(api, account)
    assert_oauth_failed(await finish(api, other, start.state, start.binding))
    assert api.exchange.verifiers == []
    assert_oauth_failed(await finish(api, account, start.state, start.binding))
    assert (await methods(api, account))["items"] == []
    assert (await methods(api, other))["items"] == []


async def test_link_and_sign_in_states_do_not_cross(api: Api) -> None:
    account = await register(api)
    start = await start_link(api, account)
    at_callback = await api.http.get(
        CALLBACK, params={"code": "c", "state": start.state}, headers={BINDING: start.binding}
    )
    assert at_callback.status_code == 401
    assert at_callback.json()["code"] == "oauth_failed"

    web = await start_web(api)
    assert_oauth_failed(await finish(api, account, web.state, web.binding))
    assert api.exchange.verifiers == []


async def test_an_unknown_state_or_untrusted_answer_is_refused(api: Api) -> None:
    account = await register(api)
    assert_oauth_failed(await finish(api, account, "s" * 43, "b" * 43))

    start = await start_link(api, account)
    api.exchange.token = api.keys.id_token(aud=WEB_CLIENT_ID, nonce="z" * 43, sub=new_subject())
    assert_oauth_failed(await finish(api, account, start.state, start.binding))


async def test_a_google_account_of_another_user_is_refused(api: Api) -> None:
    first, second = await register(api), await register(api)
    subject = new_subject()
    assert (await link(api, first, sub=subject)).status_code == 201
    start = await start_link(api, second, subject)
    response = await finish(api, second, start.state, start.binding)
    assert response.status_code == 409
    assert response.json()["code"] == "identity_already_linked"


async def test_only_google_with_a_web_client_links(api: Api) -> None:
    account = await register(api)
    body = {"code": "c", "state": "s" * 43}
    for path, sent in (
        (f"{IDENTITIES}/apple/authorize", None),
        (f"{IDENTITIES}/apple/finish", body),
    ):
        response = await api.http.post(path, json=sent, headers=bearer(account))
        assert response.status_code == 404
        assert response.json()["code"] == "oauth_provider_not_found"
    api.app.state.google.web = None
    for path, sent in ((AUTHORIZE, None), (FINISH, body)):
        response = await api.http.post(path, json=sent, headers=bearer(account))
        assert response.status_code == 404
        assert response.json()["code"] == "oauth_provider_not_found"
