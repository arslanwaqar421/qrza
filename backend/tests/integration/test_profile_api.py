"""/api/v1/me (profile, active workspace, onboarding, my workspaces), password
change, the JWK Set, and the verified email needed to create a workspace."""

import base64
import json
import uuid
from typing import Any

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncEngine

from qrza.core.db import sqlstate
from qrza.modules.auth.public import AccountNotActiveError, AuthenticatedUser, deactivate

from .helpers import Sessions, run
from .test_expenses_api import body, trip
from .test_expenses_api import post as post_expense
from .test_groups_api import Api, Person, Team, api, codes, team
from .test_notifications_api import INBOX
from .test_workspaces_api import API, PASSWORD

pytestmark = pytest.mark.integration

__all__ = ["api", "team"]  # fixtures used by name

NEW_PASSWORD = "another horse battery"  # noqa: S105 - a test password


def phone() -> str:
    """A random Pakistani mobile-style number."""
    return f"+92{uuid.uuid4().int % 10**10:010d}"


async def profile(api: Api, who: Person) -> dict[str, Any]:
    return dict(await api.ok("GET", "/me", who))


async def test_patch_me_changes_only_the_fields_sent(api: Api) -> None:
    me = await api.person("Ayesha")
    changed = await api.ok("PATCH", "/me", me, {"display_name": "  Ayesha K  ", "locale": "ur"})
    assert (changed["display_name"], changed["locale"]) == ("Ayesha K", "ur")
    number = phone()
    with_phone = await api.ok("PATCH", "/me", me, {"phone_e164": number})
    assert with_phone["phone_e164"] == number
    assert with_phone["display_name"] == "Ayesha K"
    cleared = await api.ok("PATCH", "/me", me, {"phone_e164": None})
    assert cleared["phone_e164"] is None
    assert (await profile(api, me))["locale"] == "ur"


@pytest.mark.parametrize(
    "body",
    [
        {},
        {"display_name": None},
        {"display_name": ""},
        {"display_name": "x" * 61},
        {"display_name": "bad\u0000name"},
        {"locale": "fr"},
        {"locale": None},
        {"phone_e164": "03001234567"},
        {"phone_e164": "+0123456789"},
        {"email": "new@example.test"},
        {"onboarding_completed_at": "2026-01-01T00:00:00Z"},
    ],
)
async def test_patch_me_refuses_bad_bodies(api: Api, body: dict[str, Any]) -> None:
    me = await api.person("Ayesha")
    response = await api.call("PATCH", "/me", me, body)
    assert response.status_code == 422, response.text


async def test_a_phone_is_display_only_and_not_unique(api: Api) -> None:
    """Until phones are verified, nobody can claim a number first, and setting one
    never tells whether another account has it (migration 0026)."""
    first, second = await api.person("First"), await api.person("Second")
    number = phone()
    await api.ok("PATCH", "/me", first, {"phone_e164": number})
    same = await api.ok("PATCH", "/me", second, {"phone_e164": number})
    assert same["phone_e164"] == number
    assert (await profile(api, first))["phone_e164"] == number


async def test_phone_changes_have_an_hourly_limit(api: Api) -> None:
    me = await api.person("Ayesha")
    for _ in range(5):
        await api.ok("PATCH", "/me", me, {"phone_e164": phone()})
    limited = await api.call("PATCH", "/me", me, {"phone_e164": phone()})
    assert limited.status_code == 429
    # Other fields still change.
    await api.ok("PATCH", "/me", me, {"locale": "ur"})


async def test_active_workspace_only_among_ones_own(api: Api, team: Team) -> None:
    await api.ok("PUT", "/me/active-workspace", team.member, {"workspace_id": team.ws})
    assert (await profile(api, team.member))["last_active_workspace_id"] == team.ws
    for workspace_id in (team.ws, str(uuid.uuid4())):
        refused = await api.call(
            "PUT", "/me/active-workspace", team.outsider, {"workspace_id": workspace_id}
        )
        assert codes(refused) == [(404, "not_found")]
    assert (await profile(api, team.outsider))["last_active_workspace_id"] != team.ws


async def test_the_database_refuses_remembering_a_workspace_not_ones_own(
    team: Team, app_sessions: Sessions
) -> None:
    with pytest.raises(DBAPIError) as refused:
        await run(
            app_sessions,
            "UPDATE users SET last_active_workspace_id = :ws WHERE id = app.current_user_id()",
            user=team.outsider.id,
            ws=team.id,
        )
    assert sqlstate(refused.value) == "42501"


async def test_onboarding_is_stamped_once(api: Api, app_sessions: Sessions) -> None:
    me = await api.person("Ayesha")
    assert (await profile(api, me))["onboarding_completed_at"] is None
    await api.ok("POST", "/me/onboarding/complete", me)
    first = (await profile(api, me))["onboarding_completed_at"]
    assert first is not None
    await api.ok("POST", "/me/onboarding/complete", me)
    assert (await profile(api, me))["onboarding_completed_at"] == first
    # Not even directly: it keeps its first value.
    await run(
        app_sessions,
        "UPDATE users SET onboarding_completed_at = NULL WHERE id = app.current_user_id()",
        user=me.id,
    )
    assert (await profile(api, me))["onboarding_completed_at"] == first


async def test_my_workspaces_have_role_unread_count_and_last_active(api: Api, team: Team) -> None:
    await api.ok("PATCH", f"{team.path}/members/{team.member.id}", team.owner, {"role": "viewer"})
    await api.ok("PUT", "/me/active-workspace", team.member, {"workspace_id": team.ws})
    body = await api.ok("GET", "/me/workspaces", team.member)
    by_type = {w["type"]: w for w in body["data"]}
    assert set(by_type) == {"personal", "organization"}
    shared = by_type["organization"]
    assert (shared["id"], shared["role"], shared["last_active"]) == (team.ws, "viewer", True)
    assert shared["unread_count"] >= 1
    assert shared["unread_more"] is False
    assert by_type["personal"]["role"] == "owner"
    assert by_type["personal"]["last_active"] is False
    assert by_type["personal"]["unread_count"] == 0
    # Another person's view of the same workspace counts only their own.
    owner_view = {w["id"]: w for w in (await api.ok("GET", "/me/workspaces", team.owner))["data"]}
    assert owner_view[team.ws]["role"] == "owner"
    outsider = await api.ok("GET", "/me/workspaces", team.outsider)
    assert team.ws not in {w["id"] for w in outsider["data"]}


async def test_my_workspaces_pages(api: Api, team: Team) -> None:
    first = await api.ok("GET", "/me/workspaces", team.owner, limit=1)
    assert len(first["data"]) == 1
    second = await api.ok("GET", "/me/workspaces", team.owner, limit=1, cursor=first["next_cursor"])
    assert second["next_cursor"] is None
    every = await api.ok("GET", "/me/workspaces", team.owner)
    assert [w["id"] for w in first["data"] + second["data"]] == [w["id"] for w in every["data"]]
    assert first["data"][0]["type"] == "personal"


async def test_creating_a_workspace_needs_a_verified_email(api: Api) -> None:
    unverified = await api.person("New", verified=False)
    refused = await api.call("POST", "/workspaces", unverified, {"name": "Office"})
    assert codes(refused) == [(403, "email_not_verified")]
    mine = await api.ok("GET", "/me/workspaces", unverified)
    assert [w["type"] for w in mine["data"]] == ["personal"]


async def _register(api: Api) -> dict[str, Any]:
    email = f"user-{uuid.uuid4().hex[:12]}@example.test"
    response = await api.http.post(
        f"{API}/auth/register",
        json={"email": email, "password": PASSWORD, "display_name": "Ayesha"},
    )
    assert response.status_code == 201, response.text
    return {"email": email, **response.json()}


async def _login(api: Api, email: str, password: str) -> Any:
    return await api.http.post(f"{API}/auth/login", json={"email": email, "password": password})


def _bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


async def test_changing_the_password_ends_every_other_sign_in(api: Api) -> None:
    account = await _register(api)
    other = (await _login(api, account["email"], PASSWORD)).json()
    change = await api.http.post(
        f"{API}/auth/password/change",
        headers=_bearer(account["access_token"]),
        json={"current_password": PASSWORD, "new_password": NEW_PASSWORD},
    )
    assert change.status_code == 204, change.text
    assert "no-store" in change.headers["cache-control"]
    # Every access token already issued stops working, the caller's too.
    for token in (account["access_token"], other["access_token"]):
        me = await api.http.get(f"{API}/me", headers=_bearer(token))
        assert me.status_code == 401
    # The other sign-in is over; the caller's own refreshes.
    gone = await api.http.post(
        f"{API}/auth/refresh", json={"refresh_token": other["refresh_token"]}
    )
    assert gone.status_code == 401
    kept = await api.http.post(
        f"{API}/auth/refresh", json={"refresh_token": account["refresh_token"]}
    )
    assert kept.status_code == 200, kept.text
    fresh = _bearer(kept.json()["access_token"])
    me = await api.http.get(f"{API}/me", headers=fresh)
    assert me.status_code == 200
    assert (await _login(api, account["email"], PASSWORD)).status_code == 401
    assert (await _login(api, account["email"], NEW_PASSWORD)).status_code == 200
    # The change was recorded as a mandatory security notification, once (signing
    # in again records nothing).
    notes = await api.http.get(f"{API}{INBOX}", headers=fresh)
    assert notes.status_code == 200, notes.text
    [note] = notes.json()["data"]
    assert (note["category"], note["workspace_id"]) == ("security", None)
    assert note["title"] == "Your password was changed"


async def test_a_wrong_current_password_changes_nothing_and_is_limited(api: Api) -> None:
    account = await _register(api)
    headers = _bearer(account["access_token"])
    body = {"current_password": "not the password", "new_password": NEW_PASSWORD}
    for _ in range(5):
        wrong = await api.http.post(f"{API}/auth/password/change", headers=headers, json=body)
        assert codes(wrong) == [(400, "invalid_current_password")]
    limited = await api.http.post(f"{API}/auth/password/change", headers=headers, json=body)
    assert limited.status_code == 429
    assert (await _login(api, account["email"], PASSWORD)).status_code == 200
    me = await api.http.get(f"{API}/me", headers=headers)
    assert me.status_code == 200
    notes = await api.http.get(f"{API}{INBOX}", headers=headers)
    assert notes.json()["data"] == []


@pytest.mark.parametrize(
    "body",
    [
        {"current_password": PASSWORD},
        {"current_password": PASSWORD, "new_password": "short"},
        {"current_password": "", "new_password": NEW_PASSWORD},
        {"current_password": PASSWORD, "new_password": NEW_PASSWORD, "extra": 1},
    ],
)
async def test_password_change_refuses_bad_bodies(api: Api, body: dict[str, Any]) -> None:
    account = await _register(api)
    response = await api.http.post(
        f"{API}/auth/password/change", headers=_bearer(account["access_token"]), json=body
    )
    assert response.status_code == 422


async def test_password_change_needs_a_signed_in_caller(api: Api) -> None:
    response = await api.http.post(
        f"{API}/auth/password/change",
        json={"current_password": PASSWORD, "new_password": NEW_PASSWORD},
    )
    assert response.status_code == 401


def _header(token: str) -> dict[str, Any]:
    head = token.split(".", maxsplit=1)[0]
    return dict(json.loads(base64.urlsafe_b64decode(head + "=" * (-len(head) % 4))))


async def test_jwks_publishes_the_public_key_tokens_name(api: Api) -> None:
    account = await _register(api)
    response = await api.http.get(f"{API}/auth/.well-known/jwks.json")
    assert response.status_code == 200
    assert response.headers["cache-control"] == "public, max-age=300"
    (key,) = response.json()["keys"]
    assert set(key) == {"kty", "crv", "x", "y", "kid", "use", "alg"}
    assert (key["kty"], key["crv"], key["use"], key["alg"]) == ("EC", "P-256", "sig", "ES256")
    assert _header(account["access_token"])["kid"] == key["kid"]


# ---------------------------------------------------------------- deactivation


async def owes(api: Api, team: Team) -> tuple[str, dict[str, Any]]:
    """``team.member`` pays 300.00 shared with ``team.other``: ``other`` owes them 150.00."""
    group = await trip(api, team)
    created = await post_expense(
        api, team, group, team.member, body(team.member, team.member, team.other)
    )
    assert created.status_code == 201, created.text
    [debt] = created.json()["debts"]
    return group, debt


async def test_deactivating_ends_every_session(api: Api) -> None:
    me = await api.person("Ayesha")
    response = await api.call("POST", "/me/deactivate", me)
    assert response.status_code == 202, response.text
    assert response.content == b""
    # The access token is dead, and so is signing in with the same password
    # (it starts reactivation instead).
    assert (await api.call("GET", "/me", me)).status_code == 401
    assert (await api.call("POST", "/me/deactivate", me)).status_code == 401
    login = await api.http.post(f"{API}/auth/login", json={"email": me.email, "password": PASSWORD})
    assert login.status_code == 409
    assert login.json()["code"] == "account_deactivated"


async def test_deactivation_revokes_the_refresh_token_too(api: Api) -> None:
    email = f"user-{uuid.uuid4().hex[:12]}@example.test"
    registered = await api.http.post(
        f"{API}/auth/register", json={"email": email, "password": PASSWORD, "display_name": "A"}
    )
    body_ = registered.json()
    headers = {"Authorization": f"Bearer {body_['access_token']}"}
    assert (await api.http.post(f"{API}/me/deactivate", headers=headers)).status_code == 202
    refreshed = await api.http.post(
        f"{API}/auth/refresh", json={"refresh_token": body_["refresh_token"]}
    )
    assert refreshed.status_code == 401
    assert refreshed.json()["code"] == "invalid_refresh_token"


async def test_an_open_debt_blocks_deactivation_for_both_sides(api: Api, team: Team) -> None:
    await owes(api, team)
    for who in (team.member, team.other):  # creditor and debtor
        refused = await api.call("POST", "/me/deactivate", who)
        assert (refused.status_code, refused.json()["code"]) == (409, "open_balances")
        # Nothing changed: the same token still works.
        assert (await api.call("GET", "/me", who)).status_code == 200
    # Someone with no part in it may leave.
    assert (await api.call("POST", "/me/deactivate", team.viewer)).status_code == 202


async def test_a_partly_settled_debt_blocks_and_a_settled_one_does_not(
    api: Api, team: Team
) -> None:
    _, debt = await owes(api, team)
    paid = await api.http.post(
        f"{API}{team.path}/settlements",
        json={
            "debt_id": debt["id"],
            "amount": {"amount": "100.00", "currency": "PKR"},
            "method": "cash",
        },
        headers={**team.other.headers, "Idempotency-Key": uuid.uuid4().hex},
    )
    assert paid.status_code == 201, paid.text
    assert (await api.call("POST", "/me/deactivate", team.other)).status_code == 409
    rest = await api.http.post(
        f"{API}{team.path}/settlements",
        json={
            "debt_id": debt["id"],
            "amount": {"amount": "50.00", "currency": "PKR"},
            "method": "cash",
        },
        headers={**team.other.headers, "Idempotency-Key": uuid.uuid4().hex},
    )
    assert rest.status_code == 201, rest.text
    assert (await api.call("POST", "/me/deactivate", team.other)).status_code == 202
    assert (await api.call("POST", "/me/deactivate", team.member)).status_code == 202


async def test_a_pending_settlement_blocks_deactivation(api: Api, team: Team) -> None:
    await api.ok("PATCH", team.path, team.owner, {"settlement_policy": "recipient_confirmation"})
    _, debt = await owes(api, team)
    paid = await api.http.post(
        f"{API}{team.path}/settlements",
        json={
            "debt_id": debt["id"],
            "amount": {"amount": "150.00", "currency": "PKR"},
            "method": "cash",
        },
        headers={**team.other.headers, "Idempotency-Key": uuid.uuid4().hex},
    )
    assert paid.status_code == 201, paid.text
    assert paid.json()["status"] == "pending"
    # Even the debt being fully covered, the payment still has to be answered.
    for who in (team.other, team.member):
        refused = await api.call("POST", "/me/deactivate", who)
        assert (refused.status_code, refused.json()["code"]) == (409, "open_balances")
    confirmed = await api.call(
        "POST", f"{team.path}/settlements/{paid.json()['id']}/confirm", team.member
    )
    assert confirmed.status_code == 200, confirmed.text
    assert (await api.call("POST", "/me/deactivate", team.other)).status_code == 202


async def test_the_database_refuses_deactivation_with_open_balances(api: Api, team: Team) -> None:
    """Defence in depth behind the API's own check (migration 0052)."""
    await owes(api, team)
    with pytest.raises(DBAPIError) as refused:
        await run(
            api.app.state.session_factory,
            "UPDATE users SET status = 'deactivated' WHERE id = app.current_user_id()",
            team.other.id,
        )
    assert sqlstate(refused.value) == "23514"


async def test_the_app_cannot_set_other_statuses_or_reactivate_without_a_ticket(
    api: Api,
) -> None:
    me = await api.person("Ayesha")
    sessions = api.app.state.session_factory
    for status in ("deletion_requested", "anonymized"):
        with pytest.raises(DBAPIError) as refused:
            await run(
                sessions,
                "UPDATE users SET status = :status WHERE id = app.current_user_id()",
                me.id,
                status=status,
            )
        assert sqlstate(refused.value) == "42501"
    assert (await api.call("POST", "/me/deactivate", me)).status_code == 202
    with pytest.raises(DBAPIError) as refused:
        await run(
            sessions,
            "UPDATE users SET status = 'active' WHERE id = app.current_user_id()",
            me.id,
        )
    assert sqlstate(refused.value) == "42501"


async def test_deactivating_a_non_active_account_is_a_conflict(api: Api, seed: AsyncEngine) -> None:
    me = await api.person("Ayesha")
    async with seed.begin() as conn:
        await conn.execute(
            text("UPDATE qrza.users SET status = 'deletion_requested' WHERE id = :id"),
            {"id": me.id},
        )
    with pytest.raises(AccountNotActiveError):
        await deactivate(
            api.app.state.session_factory, AuthenticatedUser(user_id=me.id, session_id=uuid.uuid4())
        )
