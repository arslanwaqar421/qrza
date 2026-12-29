"""Refused actions in the audit log (SAD 5.3), against the real database and Redis."""

import uuid
from typing import Any

import pytest
from redis.asyncio import Redis
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from qrza.modules.audit.repo import events as repo
from qrza.modules.audit.service.denials import record_access_denied

from .test_audit_api import activity, log
from .test_expenses_api import body, post, trip
from .test_group_invitations_api import answer, api, invited_token
from .test_groups_api import Api, Person, Team, codes, create_group, set_oversight, team
from .test_payment_accounts_api import MEEZAN_IBAN, added
from .test_workspaces_api import verify

pytestmark = pytest.mark.integration

__all__ = ["api", "team"]  # fixtures used by name

DENIED = "security.access_denied"


async def denied(api: Api, team: Team) -> list[dict[str, Any]]:
    """The workspace's refusal events, oldest first."""
    page = await log(api, team, team.owner, action=DENIED, limit=100)
    return list(reversed(page["data"]))


async def refused(api: Api, team: Team, who: Person, path: str = "/audit-events") -> None:
    response = await api.call("GET", f"{team.path}{path}", who)
    assert codes(response) == [(403, "forbidden")], response.text


async def test_a_role_refusal_is_recorded_for_owners_and_admins(api: Api, team: Team) -> None:
    group = await trip(api, team)
    response = await api.http.get(
        f"/api/v1{team.path}/audit-events?secret=hunter2",
        headers={**team.member.headers, "X-Request-ID": "refused-request-1"},
    )
    assert codes(response) == [(403, "forbidden")]
    assert response.headers["x-request-id"] == "refused-request-1"
    # The route's own limit shows, never the record's (1 and 20 an hour).
    assert response.headers.get("ratelimit-limit") not in ("1", "20")

    [event] = await denied(api, team)
    assert event["actor"] == {"id": str(team.member.id), "display_name": "Member"}
    assert event["actor_type"] == "user"
    assert (event["entity_type"], event["entity_id"]) == ("workspace", team.ws)
    assert event["group_id"] is None
    assert event["summary"] == "Member was refused an action their role does not allow"
    assert event["after"] == {
        "kind": "role",
        "method": "GET",
        "route": "/workspaces/{workspace_id}/audit-events",
        "code": "forbidden",
    }
    assert "hunter2" not in str(event)
    # An Admin reads it too; nobody else does, and no activity list shows it.
    assert (await log(api, team, team.admin, action=DENIED))["data"]
    await refused(api, team, team.viewer)
    seen = await activity(api, team, group, team.member)
    assert DENIED not in [e["action"] for e in seen["data"]]
    for path in (f"{team.path}/dashboard", "/me/home", "/me/activity"):
        found = await api.call("GET", path, team.owner)
        if found.status_code == 200:
            assert DENIED not in found.text, path


async def test_the_event_carries_the_refused_requests_id(
    api: Api, team: Team, seed: AsyncEngine
) -> None:
    response = await api.http.get(
        f"/api/v1{team.path}/audit-events",
        headers={**team.member.headers, "X-Request-ID": "refused-request-2"},
    )
    assert response.status_code == 403
    async with seed.connect() as conn:
        found = await conn.execute(
            text(
                "SELECT request_id FROM qrza.audit_events WHERE workspace_id = :ws"
                " AND action = :action"
            ),
            {"ws": team.id, "action": DENIED},
        )
        assert found.scalar_one() == "refused-request-2"


async def test_oversight_refusals(api: Api, team: Team) -> None:
    group = await trip(api, team)
    path = f"{team.path}/groups/{group}"
    member = await api.call("GET", path, team.member, oversight="true")
    assert member.status_code == 403, member.text
    await set_oversight(api, team.ws, team.owner, False)
    admin = await api.call("GET", path, team.admin, oversight="true")
    assert codes(admin) == [(403, "oversight_disabled")]

    first, second = await denied(api, team)
    assert first["after"]["kind"] == second["after"]["kind"] == "oversight"
    assert first["after"]["route"] == "/workspaces/{workspace_id}/groups/{group_id}"
    assert second["after"]["code"] == "oversight_disabled"
    assert second["summary"] == "Admin was refused access with oversight"
    assert group not in str(first) + str(second)


async def test_refused_reveals(api: Api, team: Team) -> None:
    bank = await added(api, team.member, "meezan", iban=MEEZAN_IBAN)
    reveal = f"{team.path}/users/{team.member.id}/payment-accounts/{bank['id']}/reveal"
    # An Admin who owes them nothing is told nothing, but it is recorded.
    hidden = await api.call("POST", reveal, team.admin)
    assert codes(hidden) == [(404, "not_found")]
    viewer = await api.call("POST", reveal, team.viewer)
    assert codes(viewer) == [(403, "forbidden")]
    # A 404 from the list is not recorded.
    listed = await api.call(
        "GET", f"{team.path}/users/{team.member.id}/payment-accounts", team.admin
    )
    assert listed.status_code == 404

    events = await denied(api, team)
    assert [(e["actor"]["id"], e["after"]["code"]) for e in events] == [
        (str(team.admin.id), "not_found"),
        (str(team.viewer.id), "forbidden"),
    ]
    for event in events:
        assert event["after"]["kind"] == "payment_account"
        assert event["summary"].endswith("was refused access to someone's payment account")
        assert event["entity_id"] == team.ws
        assert str(team.member.id) not in str(event)
        assert bank["id"] not in str(event)


async def test_a_refused_guest_is_named(api: Api, team: Team, seed: AsyncEngine) -> None:
    group = await create_group(api, team, team.member)
    guest = team.outsider
    await verify(seed, guest)
    token = await invited_token(api, team, group, team.member, guest)
    assert (await answer(api, "accept", guest, token)).status_code == 200
    response = await api.call("GET", f"{team.path}/groups/{group}", guest, oversight="true")
    assert response.status_code == 403, response.text
    [event] = await denied(api, team)
    assert event["actor"]["id"] == str(guest.id)
    assert event["summary"] == "Outsider was refused access with oversight"


async def test_what_is_not_recorded(api: Api, team: Team) -> None:
    group = await trip(api, team)
    outsider = await api.call("GET", f"{team.path}/audit-events", team.outsider)
    assert codes(outsider) == [(404, "not_found")]
    created = await post(api, team, group, team.member, body(team.member, team.member))
    assert created.status_code == 201
    missing = await api.call("GET", f"{team.path}/expenses/{uuid.uuid4()}", team.member)
    assert missing.status_code == 404
    invalid = await api.call("POST", f"{team.path}/groups", team.member, {})
    assert invalid.status_code == 422
    assert await denied(api, team) == []


async def test_a_repeat_is_recorded_once_and_leaves_room_for_others(api: Api, team: Team) -> None:
    for _ in range(3):
        await refused(api, team, team.member)
    renamed = await api.call("PATCH", team.path, team.member, {"name": "Mine"})
    assert codes(renamed) == [(403, "forbidden")]
    events = await denied(api, team)
    assert [e["after"]["method"] for e in events] == ["GET", "PATCH"]


async def test_one_user_has_twenty_events_an_hour(api: Api, team: Team) -> None:
    async def record(who: Person, route: str) -> None:
        await record_access_denied(
            api.app.state.session_factory,
            api.app.state.redis,
            user_id=who.id,
            workspace_id=team.id,
            kind="role",
            method="GET",
            route=route,
            code="forbidden",
        )

    # Repeats dropped by the first limit do not use up the second.
    for _ in range(30):
        await record(team.member, "/loop")
    for number in range(25):
        await record(team.member, f"/route-{number}")
    await record(team.viewer, "/loop")
    events = await denied(api, team)
    mine = [e for e in events if e["actor"]["id"] == str(team.member.id)]
    assert len(mine) == 20
    assert len(events) == 21


async def test_without_redis_the_answer_is_the_same_and_nothing_is_written(
    api: Api, team: Team
) -> None:
    before = await api.call("GET", f"{team.path}/audit-events", team.viewer)
    working = api.app.state.redis
    api.app.state.redis = Redis.from_url("redis://127.0.0.1:1/0")
    try:
        after = await api.call("GET", f"{team.path}/audit-events", team.member)
    finally:
        await api.app.state.redis.aclose()
        api.app.state.redis = working
    assert codes(before) == codes(after) == [(403, "forbidden")]
    assert [e["actor"]["id"] for e in await denied(api, team)] == [str(team.viewer.id)]


async def test_a_failed_insert_leaves_the_answer_alone(
    api: Api, team: Team, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def fail(*_: object, **__: object) -> None:
        raise RuntimeError("no")

    with monkeypatch.context() as patched:
        patched.setattr(repo, "insert_event", fail)
        await refused(api, team, team.member)
    assert await denied(api, team) == []
