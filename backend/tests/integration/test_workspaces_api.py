"""Workspaces, members and invitations through the API, against the real database."""

import asyncio
import base64
import hashlib
import uuid
from collections.abc import AsyncIterator
from dataclasses import dataclass
from secrets import randbelow, token_bytes
from typing import Any

import httpx2
import pytest
from fastapi import FastAPI
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncEngine

from qrza.core.config import Settings
from qrza.core.db import TenantContext, sqlstate, tenant_session
from qrza.main import create_app
from qrza.modules.auth.api import dependencies
from qrza.modules.membership.api import routes
from qrza.modules.membership.api.routes import (
    ACCEPT_PER_USER,
    INVITE_PER_USER,
    INVITE_PER_WORKSPACE,
    INVITE_REVOKE_PER_USER,
    LEAVE_PER_USER,
    MEMBER_REMOVE_PER_USER,
    ROLE_CHANGE_PER_USER,
)
from qrza.modules.membership.public import token_hash
from qrza.modules.tenancy.api.routes import (
    WORKSPACE_ARCHIVE_PER_USER,
    WORKSPACE_CREATE_PER_USER,
    WORKSPACE_RESTORE_PER_USER,
    WORKSPACE_UPDATE_PER_USER,
)

from .helpers import (
    Draft,
    Sessions,
    add_participant,
    make_group,
    mark_email_verified,
    post_expense,
)

pytestmark = pytest.mark.integration

PASSWORD = "correct horse battery"  # noqa: S105 - a test password
API = "/api/v1"


@dataclass(frozen=True)
class Person:
    id: uuid.UUID
    email: str
    token: str

    @property
    def headers(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self.token}"}


@dataclass
class Api:
    app: FastAPI
    http: httpx2.AsyncClient

    async def person(self, email: str | None = None, *, verified: bool = True) -> Person:
        email = email or f"user-{uuid.uuid4().hex[:12]}@example.test"
        response = await self.http.post(
            f"{API}/auth/register",
            json={"email": email, "password": PASSWORD, "display_name": "Ayesha"},
        )
        assert response.status_code == 201, response.text
        body = response.json()
        if verified:
            await mark_email_verified(uuid.UUID(body["user"]["id"]))
        return Person(uuid.UUID(body["user"]["id"]), email, body["access_token"])

    async def call(self, method: str, path: str, who: Person, json: Any = None) -> httpx2.Response:
        return await self.http.request(method, f"{API}{path}", headers=who.headers, json=json)

    async def workspace(self, owner: Person, **fields: Any) -> dict[str, Any]:
        response = await self.call("POST", "/workspaces", owner, {"name": "Flat 4B", **fields})
        assert response.status_code == 201, response.text
        return dict(response.json())

    async def invite(self, ws: str, by: Person, **fields: Any) -> httpx2.Response:
        body = {"kind": "link", "role": "member", **fields}
        return await self.call("POST", f"/workspaces/{ws}/invitations", by, body)

    async def accept(self, token: str, who: Person) -> httpx2.Response:
        return await self.call("POST", "/invitations/accept", who, {"token": token})

    async def join(self, ws: str, by: Person, who: Person, role: str) -> None:
        invited = await self.invite(ws, by, role=role, max_uses=1)
        assert invited.status_code == 201, invited.text
        accepted = await self.accept(invited.json()["token"], who)
        assert accepted.status_code == 200, accepted.text


def random_ip() -> str:
    return f"10.{randbelow(256)}.{randbelow(256)}.{randbelow(254) + 1}"


@pytest.fixture
async def api(db_settings: Settings) -> AsyncIterator[Api]:
    app = create_app(db_settings)
    async with app.router.lifespan_context(app):
        transport = httpx2.ASGITransport(app=app, client=(random_ip(), 40000))
        async with httpx2.AsyncClient(transport=transport, base_url="http://test") as http:
            yield Api(app=app, http=http)


@dataclass(frozen=True)
class Team:
    ws: str
    owner: Person
    admin: Person
    member: Person
    viewer: Person
    outsider: Person

    @property
    def id(self) -> uuid.UUID:
        return uuid.UUID(self.ws)


@pytest.fixture
async def team(api: Api) -> Team:
    owner = await api.person()
    ws = (await api.workspace(owner))["id"]
    people = {role: await api.person() for role in ("admin", "member", "viewer")}
    for role, who in people.items():
        await api.join(ws, owner, who, role)
    return Team(ws, owner, people["admin"], people["member"], people["viewer"], await api.person())


async def scalar(seed: AsyncEngine, sql: str, **params: Any) -> Any:
    async with seed.begin() as conn:
        return (await conn.execute(text(sql), params)).scalar_one()


async def execute(seed: AsyncEngine, sql: str, **params: Any) -> None:
    """Seed-only change that skips the guard triggers (session_replication_role)."""
    async with seed.begin() as conn:
        await conn.execute(text("SET LOCAL session_replication_role = replica"))
        await conn.execute(text(sql), params)


async def deactivate(seed: AsyncEngine, who: Person) -> None:
    """Setup only: the person's account is deactivated (as ``POST /me/deactivate`` leaves it)."""
    await execute(seed, "UPDATE qrza.users SET status = 'deactivated' WHERE id = :u", u=who.id)


async def verify(seed: AsyncEngine, *people: Person) -> None:
    """Mark their emails verified, skipping the verification mail and its token."""
    for who in people:
        await execute(
            seed, "UPDATE qrza.users SET email_verified_at = now() WHERE id = :id", id=who.id
        )


async def statuses(api: Api, team: Team) -> dict[str, str]:
    """Every invitation of the team's workspace and its status, as the Owner sees it."""
    listed = await api.call("GET", f"/workspaces/{team.ws}/invitations", team.owner)
    return {i["id"]: i["status"] for i in listed.json()["items"]}


def problem(response: httpx2.Response) -> dict[str, Any]:
    body = dict(response.json())
    for varying in ("request_id", "instance"):
        body.pop(varying)
    return body


@dataclass
class GroupOf:
    ws: uuid.UUID
    group: uuid.UUID


async def owe(app_sessions: Sessions, team: Team) -> None:
    """The member owes the owner 10.00 in a group of the team's workspace."""
    group = await make_group(app_sessions, team.id, team.owner.id)
    await add_participant(app_sessions, team.owner.id, team.id, group, team.member.id)
    draft = Draft(
        amount="20.00",
        payers={team.owner.id: "20.00"},
        shares={team.owner.id: "10.00", team.member.id: "10.00"},
        debts=[(team.member.id, team.owner.id, "10.00")],
    )
    await post_expense(app_sessions, GroupOf(team.id, group), team.owner.id, draft)


# ---------------------------------------------------------------- workspaces


async def test_a_new_user_lists_their_personal_workspace_then_creates_one(api: Api) -> None:
    me = await api.person()
    listed = (await api.call("GET", "/workspaces", me)).json()["data"]
    assert [(w["type"], w["role"]) for w in listed] == [("personal", "owner")]

    created = await api.workspace(
        me, base_currency="usd", settlement_policy="recipient_confirmation"
    )
    assert (created["type"], created["role"], created["status"]) == (
        "organization",
        "owner",
        "active",
    )
    assert (created["base_currency"], created["settlement_policy"]) == (
        "USD",
        "recipient_confirmation",
    )
    listed = (await api.call("GET", "/workspaces", me)).json()["data"]
    assert [w["type"] for w in listed] == ["personal", "organization"]


async def test_create_refuses_bad_input_and_ignores_no_tenancy_fields(api: Api) -> None:
    me = await api.person()
    for body in (
        {"name": "Flat", "base_currency": "XYZ"},
        {"name": "  "},
        {"name": "Flat", "type": "personal"},
        {"name": "Flat", "owner_user_id": str(uuid.uuid4())},
        {"name": "Fl\x00at"},
    ):
        response = await api.call("POST", "/workspaces", me, body)
        assert response.status_code == 422, body
    assert (await api.http.post(f"{API}/workspaces", json={"name": "x"})).status_code == 401


async def test_every_member_reads_the_workspace_with_their_role(api: Api, team: Team) -> None:
    for who, role in (
        (team.owner, "owner"),
        (team.admin, "admin"),
        (team.member, "member"),
        (team.viewer, "viewer"),
    ):
        response = await api.call("GET", f"/workspaces/{team.ws}", who)
        assert response.status_code == 200
        assert response.json()["role"] == role
    listed = (await api.call("GET", "/workspaces", team.viewer)).json()["data"]
    assert {w["id"]: w["role"] for w in listed}[team.ws] == "viewer"


async def test_outsiders_get_the_same_404_as_for_no_workspace(api: Api, team: Team) -> None:
    unknown = str(uuid.uuid4())
    paths = [
        ("GET", "", None),
        ("PATCH", "", {"name": "Mine"}),
        ("POST", "/archive", None),
        ("POST", "/restore", None),
        ("PATCH", "/settings", {"settlement_policy": "automatic"}),
        ("GET", "/dashboard", None),
        ("GET", "/members", None),
        ("GET", "/directory", None),
        ("PATCH", f"/members/{team.member.id}", {"role": "viewer"}),
        ("DELETE", f"/members/{team.member.id}", None),
        ("POST", "/leave", None),
        ("GET", "/invitations", None),
        ("POST", "/invitations", {"kind": "link"}),
        ("POST", "/invitation-links", {}),
    ]
    for method, suffix, body in paths:
        theirs = await api.call(method, f"/workspaces/{team.ws}{suffix}", team.outsider, body)
        nothing = await api.call(method, f"/workspaces/{unknown}{suffix}", team.outsider, body)
        assert theirs.status_code == nothing.status_code == 404, (method, suffix)
        assert problem(theirs) == problem(nothing)


async def test_owner_and_admin_edit_members_and_viewers_cannot(api: Api, team: Team) -> None:
    path = f"/workspaces/{team.ws}"
    renamed = await api.call("PATCH", path, team.admin, {"name": "Flat 4C"})
    assert renamed.status_code == 200
    assert renamed.json()["name"] == "Flat 4C"
    assert renamed.json()["version"] == 2
    policy = await api.call(
        "PATCH", path, team.owner, {"settlement_policy": "recipient_confirmation"}
    )
    assert policy.json()["settlement_policy"] == "recipient_confirmation"
    cleared = await api.call("PATCH", path, team.owner, {"description": "Rent"})
    assert cleared.json()["description"] == "Rent"
    cleared = await api.call("PATCH", path, team.owner, {"description": None})
    assert cleared.json()["description"] is None
    for who in (team.member, team.viewer):
        response = await api.call("PATCH", path, who, {"name": "Mine"})
        assert response.status_code == 403
        assert response.json()["code"] == "forbidden"
    for body in ({}, {"name": None}, {"status": "archived"}, {"type": "personal"}):
        assert (await api.call("PATCH", path, team.owner, body)).status_code == 422, body


async def test_currency_changes_until_the_first_expense(
    api: Api, team: Team, app_sessions: Sessions
) -> None:
    path = f"/workspaces/{team.ws}"
    changed = await api.call("PATCH", path, team.owner, {"base_currency": "AED"})
    assert changed.json()["base_currency"] == "AED"
    await api.call("PATCH", path, team.owner, {"base_currency": "PKR"})
    await owe(app_sessions, team)
    locked = await api.call("PATCH", path, team.admin, {"base_currency": "USD"})
    assert locked.status_code == 409
    assert locked.json()["code"] == "currency_locked"
    # Sending the same currency changes nothing, so it is fine.
    same = await api.call("PATCH", path, team.owner, {"base_currency": "PKR", "name": "Flat"})
    assert same.status_code == 200


async def test_settings_change_policy_currency_and_oversight(
    api: Api, team: Team, app_sessions: Sessions
) -> None:
    path = f"/workspaces/{team.ws}/settings"
    before = (await api.call("GET", f"/workspaces/{team.ws}", team.viewer)).json()
    assert before["currency_locked"] is False

    policy = await api.call(
        "PATCH", path, team.admin, {"settlement_policy": "recipient_confirmation"}
    )
    assert policy.status_code == 200, policy.text
    assert policy.json()["settlement_policy"] == "recipient_confirmation"
    currency = await api.call("PATCH", path, team.admin, {"base_currency": "usd"})
    assert currency.json()["base_currency"] == "USD"
    await api.call("PATCH", path, team.owner, {"base_currency": "PKR"})

    # Only the Owner turns oversight on or off.
    refused = await api.call("PATCH", path, team.admin, {"oversight_enabled": True})
    assert (refused.status_code, refused.json()["code"]) == (403, "forbidden")
    on = await api.call("PATCH", path, team.owner, {"oversight_enabled": True})
    assert on.json()["oversight_enabled"] is True
    for who in (team.member, team.viewer):
        response = await api.call("PATCH", path, who, {"settlement_policy": "automatic"})
        assert (response.status_code, response.json()["code"]) == (403, "forbidden")

    # The first expense locks the currency, and every member can see that.
    await owe(app_sessions, team)
    for who in (team.owner, team.admin, team.member, team.viewer):
        read = (await api.call("GET", f"/workspaces/{team.ws}", who)).json()
        assert read["currency_locked"] is True
    listed = (await api.call("GET", "/workspaces", team.admin)).json()["data"]
    assert {w["id"]: w["currency_locked"] for w in listed}[team.ws] is True
    locked = await api.call("PATCH", path, team.owner, {"base_currency": "USD"})
    assert (locked.status_code, locked.json()["code"]) == (409, "currency_locked")
    # The policy still changes; it applies to payments recorded afterwards.
    after = await api.call("PATCH", path, team.owner, {"settlement_policy": "automatic"})
    assert after.json()["settlement_policy"] == "automatic"

    for body in (
        {},
        {"name": "Flat"},
        {"settlement_policy": None},
        {"base_currency": "XYZ"},
        {"oversight_enabled": None},
        {"settlement_policy": "whenever"},
    ):
        response = await api.call("PATCH", path, team.owner, body)
        assert response.status_code == 422, body


async def test_settings_of_an_archived_workspace_cannot_change(api: Api, team: Team) -> None:
    assert (await api.call("POST", f"/workspaces/{team.ws}/archive", team.owner)).status_code == 200
    response = await api.call(
        "PATCH", f"/workspaces/{team.ws}/settings", team.owner, {"settlement_policy": "automatic"}
    )
    assert (response.status_code, response.json()["code"]) == (409, "workspace_archived")


async def test_the_dashboard_shows_what_each_member_owes_and_is_owed(
    api: Api, team: Team, app_sessions: Sessions
) -> None:
    path = f"/workspaces/{team.ws}/dashboard"
    empty = await api.call("GET", path, team.viewer)
    assert empty.status_code == 200, empty.text
    assert empty.headers["cache-control"] == "private, no-store"
    assert empty.json() == {
        "currency": "PKR",
        "outstanding": {"owed_to_me": "0.00", "i_owe": "0.00", "net": "0.00"},
        "pending_to_confirm": 0,
        "pending_awaiting": 0,
        "recent_activity": [],
    }

    await api.call(
        "PATCH",
        f"/workspaces/{team.ws}/settings",
        team.owner,
        {"settlement_policy": "recipient_confirmation", "oversight_enabled": True},
    )
    await owe(app_sessions, team)
    [debt] = (await api.call("GET", f"/workspaces/{team.ws}/debts", team.member)).json()["data"]
    paid = await api.http.post(
        f"{API}/workspaces/{team.ws}/settlements",
        json={
            "debt_id": debt["id"],
            "amount": {"amount": "4.00", "currency": "PKR"},
            "method": "jazzcash",
        },
        headers={**team.member.headers, "Idempotency-Key": uuid.uuid4().hex},
    )
    assert paid.status_code == 201, paid.text
    assert paid.json()["status"] == "pending"

    owner = (await api.call("GET", path, team.owner)).json()
    assert owner["outstanding"] == {"owed_to_me": "10.00", "i_owe": "0.00", "net": "10.00"}
    assert (owner["pending_to_confirm"], owner["pending_awaiting"]) == (1, 0)
    actions = [a["action"] for a in owner["recent_activity"]]
    assert "expense.created" in actions
    assert "settlement.recorded" in actions
    assert len(actions) <= 10

    member = (await api.call("GET", path, team.member)).json()
    assert member["outstanding"] == {"owed_to_me": "0.00", "i_owe": "10.00", "net": "-10.00"}
    assert (member["pending_to_confirm"], member["pending_awaiting"]) == (0, 1)
    assert member["recent_activity"] == owner["recent_activity"]

    # Not in the group: nothing of it, even with oversight on.
    admin = (await api.call("GET", path, team.admin)).json()
    assert admin["outstanding"]["net"] == "0.00"
    assert (admin["pending_to_confirm"], admin["pending_awaiting"], admin["recent_activity"]) == (
        0,
        0,
        [],
    )


async def test_the_dashboard_finds_pending_payments_by_index(seed: AsyncEngine) -> None:
    async with seed.connect() as conn:
        rows = await conn.execute(
            text(
                "SELECT indexname, indexdef FROM pg_indexes WHERE schemaname = 'qrza'"
                " AND indexname LIKE 'ix\\_settlements\\_%\\_pending'"
            )
        )
        found = {row.indexname: row.indexdef for row in rows}
        assert (
            "(workspace_id, payer_user_id) WHERE (status = 'pending'::text)"
            in (found["ix_settlements_payer_pending"])
        )
        assert (
            "(workspace_id, recipient_user_id) WHERE (status = 'pending'::text)"
            in (found["ix_settlements_recipient_pending"])
        )
        # On an empty table either partial index serves; what matters is no scan of
        # every settlement of the workspace.
        await conn.execute(text("SET LOCAL enable_seqscan = off"))
        for column in ("payer_user_id", "recipient_user_id"):
            plan = "\n".join(
                (
                    await conn.execute(
                        text(
                            "EXPLAIN SELECT count(*) FROM qrza.settlements s"  # noqa: S608
                            f" WHERE s.workspace_id = :ws AND s.{column} = :me"
                            " AND s.status = 'pending'"
                        ),
                        {"ws": uuid.uuid4(), "me": uuid.uuid4()},
                    )
                ).scalars()
            )
            assert "_pending on settlements" in plan, plan


async def test_only_the_owner_archives_and_archived_workspaces_are_read_only(
    api: Api, team: Team
) -> None:
    path = f"/workspaces/{team.ws}"
    for who in (team.admin, team.member, team.viewer):
        assert (await api.call("POST", f"{path}/archive", who)).status_code == 403
    archived = await api.call("POST", f"{path}/archive", team.owner)
    assert archived.status_code == 200
    assert archived.json()["status"] == "archived"
    assert archived.json()["archived_at"] is not None
    again = await api.call("POST", f"{path}/archive", team.owner)
    assert again.status_code == 200

    # Reading still works.
    assert (await api.call("GET", path, team.viewer)).status_code == 200
    assert (await api.call("GET", f"{path}/members", team.viewer)).status_code == 200
    refused = [
        await api.call("PATCH", path, team.owner, {"name": "New"}),
        await api.invite(team.ws, team.owner),
        await api.call("PATCH", f"{path}/members/{team.member.id}", team.owner, {"role": "viewer"}),
        await api.call("DELETE", f"{path}/members/{team.viewer.id}", team.owner),
        await api.call("POST", f"{path}/leave", team.member),
    ]
    assert [(r.status_code, r.json()["code"]) for r in refused] == [
        (409, "workspace_archived")
    ] * len(refused)


async def test_only_the_owner_restores_and_writes_work_again(api: Api, team: Team) -> None:
    path = f"/workspaces/{team.ws}"
    group = (await api.call("POST", f"{path}/groups", team.owner, {"name": "Trip"})).json()["id"]
    assert (await api.call("POST", f"{path}/groups/{group}/archive", team.owner)).status_code == 200
    archived = (await api.call("POST", f"{path}/archive", team.owner)).json()

    for who in (team.admin, team.member, team.viewer):
        refused = await api.call("POST", f"{path}/restore", who)
        assert (refused.status_code, refused.json()["code"]) == (403, "forbidden")
    assert (await api.call("PATCH", path, team.owner, {"name": "New"})).status_code == 409

    restored = await api.call("POST", f"{path}/restore", team.owner)
    assert restored.status_code == 200, restored.text
    body = restored.json()
    assert (body["status"], body["archived_at"]) == ("active", None)
    assert body["version"] == archived["version"] + 1

    again = await api.call("POST", f"{path}/restore", team.owner)
    assert (again.status_code, again.json()["version"]) == (200, body["version"])

    assert (await api.call("PATCH", path, team.owner, {"name": "New"})).status_code == 200
    assert (await api.invite(team.ws, team.owner)).status_code == 201
    kept = await api.call("GET", f"{path}/groups/{group}", team.owner)
    assert kept.json()["status"] == "archived"

    events = await api.call("GET", f"{path}/audit-events?action=workspace.restored", team.owner)
    assert [e["action"] for e in events.json()["data"]] == ["workspace.restored"]


async def test_restoring_a_personal_workspace_changes_nothing(api: Api) -> None:
    me = await api.person()
    [personal] = (await api.call("GET", "/workspaces", me)).json()["data"]
    restored = await api.call("POST", f"/workspaces/{personal['id']}/restore", me)
    assert (restored.status_code, restored.json()["version"]) == (200, personal["version"])


async def test_a_personal_workspace_cannot_be_archived_or_shared(api: Api) -> None:
    me = await api.person()
    [personal] = (await api.call("GET", "/workspaces", me)).json()["data"]
    archived = await api.call("POST", f"/workspaces/{personal['id']}/archive", me)
    assert (archived.status_code, archived.json()["code"]) == (409, "personal_workspace")
    invited = await api.invite(personal["id"], me)
    assert (invited.status_code, invited.json()["code"]) == (409, "personal_workspace")


async def test_the_workspace_list_is_paged(api: Api) -> None:
    owner = await api.person()
    made = [(await api.workspace(owner, name=f"Flat {n}"))["id"] for n in range(2)]
    everything = (await api.call("GET", "/workspaces", owner)).json()
    assert (len(everything["data"]), everything["next_cursor"]) == (3, None)
    first = (await api.call("GET", "/workspaces?limit=2", owner)).json()
    rest = (
        await api.call("GET", f"/workspaces?limit=2&cursor={first['next_cursor']}", owner)
    ).json()
    assert rest["next_cursor"] is None
    paged = [w["id"] for w in first["data"] + rest["data"]]
    assert paged == [w["id"] for w in everything["data"]]
    assert paged[1:] == made
    for query in ("limit=0", "limit=101", "limit=x"):
        response = await api.call("GET", f"/workspaces?{query}", owner)
        assert (response.status_code, response.json()["code"]) == (422, "validation_failed")
    response = await api.call("GET", "/workspaces?cursor=W10", owner)
    assert (response.status_code, response.json()["code"]) == (400, "invalid_cursor")


@pytest.mark.usefixtures("one_window")
async def test_workspace_writes_are_rate_limited(api: Api, team: Team) -> None:
    creator = await api.person()
    for _ in range(WORKSPACE_CREATE_PER_USER):
        assert (await api.call("POST", "/workspaces", creator, {"name": "Flat"})).status_code == 201
    limited = await api.call("POST", "/workspaces", creator, {"name": "Flat"})
    assert (limited.status_code, limited.json()["code"]) == (429, "rate_limited")
    assert "retry-after" in limited.headers
    # Refused attempts count too.
    path = f"/workspaces/{team.ws}"
    for _ in range(WORKSPACE_UPDATE_PER_USER):
        assert (await api.call("PATCH", path, team.viewer, {"name": "X"})).status_code == 403
    assert (await api.call("PATCH", path, team.viewer, {"name": "X"})).status_code == 429
    for _ in range(WORKSPACE_ARCHIVE_PER_USER):
        assert (await api.call("POST", f"{path}/archive", team.member)).status_code == 403
    assert (await api.call("POST", f"{path}/archive", team.member)).status_code == 429
    for _ in range(WORKSPACE_RESTORE_PER_USER):
        assert (await api.call("POST", f"{path}/restore", team.member)).status_code == 403
    assert (await api.call("POST", f"{path}/restore", team.member)).status_code == 429
    # Per user: someone else is not held back.
    renamed = await api.call("PATCH", path, team.owner, {"name": "Flat 5C"})
    assert renamed.status_code == 200


# ---------------------------------------------------------------- members


async def test_the_member_list_is_paged(api: Api, team: Team) -> None:
    path = f"/workspaces/{team.ws}/members"
    everything = (await api.call("GET", path, team.viewer)).json()
    assert (len(everything["data"]), everything["next_cursor"]) == (4, None)
    first = (await api.call("GET", f"{path}?limit=3", team.viewer)).json()
    assert len(first["data"]) == 3
    rest = (
        await api.call("GET", f"{path}?limit=3&cursor={first['next_cursor']}", team.viewer)
    ).json()
    assert (len(rest["data"]), rest["next_cursor"]) == (1, None)
    assert [m["id"] for m in first["data"] + rest["data"]] == [m["id"] for m in everything["data"]]
    for query in ("limit=0", "limit=101", "limit=x"):
        response = await api.call("GET", f"{path}?{query}", team.viewer)
        assert (response.status_code, response.json()["code"]) == (422, "validation_failed")
    response = await api.call("GET", f"{path}?cursor=W10", team.viewer)
    assert (response.status_code, response.json()["code"]) == (400, "invalid_cursor")


@pytest.mark.usefixtures("one_window")
async def test_membership_writes_are_rate_limited(
    api: Api, team: Team, monkeypatch: pytest.MonkeyPatch
) -> None:
    # More writes than the per-user budget for all writes: lift it, so each
    # route's own limit is what refuses.
    monkeypatch.setattr(dependencies, "WRITES_PER_USER", 1000)
    ws = f"/workspaces/{team.ws}"
    member = f"{ws}/members/{team.member.id}"
    invitation = (await api.invite(team.ws, team.owner)).json()
    revoke = f"{ws}/invitations/{invitation['id']}/revoke"
    # Refused attempts count against the caller like any other.
    for method, path, body, per_minute in (
        ("PATCH", member, {"role": "viewer"}, ROLE_CHANGE_PER_USER),
        ("DELETE", member, None, MEMBER_REMOVE_PER_USER),
        ("POST", revoke, None, INVITE_REVOKE_PER_USER),
    ):
        for _ in range(per_minute):
            assert (await api.call(method, path, team.viewer, body)).status_code == 403
        limited = await api.call(method, path, team.viewer, body)
        assert (limited.status_code, limited.json()["code"]) == (429, "rate_limited")
        assert "retry-after" in limited.headers
    for _ in range(LEAVE_PER_USER):
        assert (await api.call("POST", f"{ws}/leave", team.owner)).status_code == 409
    assert (await api.call("POST", f"{ws}/leave", team.owner)).status_code == 429
    # Per user: the Owner still revokes, and the member still leaves.
    assert (await api.call("POST", revoke, team.admin)).status_code == 200
    assert (await api.call("POST", f"{ws}/leave", team.member)).status_code == 204


async def test_members_list_names_and_roles_but_no_emails(api: Api, team: Team) -> None:
    response = await api.call("GET", f"/workspaces/{team.ws}/members", team.viewer)
    assert response.status_code == 200
    items = response.json()["data"]
    assert {(m["id"], m["role"]) for m in items} == {
        (str(team.owner.id), "owner"),
        (str(team.admin.id), "admin"),
        (str(team.member.id), "member"),
        (str(team.viewer.id), "viewer"),
    }
    assert set(items[0]) == {
        "id",
        "display_name",
        "role",
        "status",
        "joined_at",
        "deactivated",
        "avatar_id",
    }
    assert team.member.email not in response.text


async def name(seed: AsyncEngine, who: Person, display_name: str) -> None:
    await execute(
        seed, "UPDATE qrza.users SET display_name = :n WHERE id = :id", n=display_name, id=who.id
    )


async def test_members_are_searched_by_name_and_filtered_by_role(
    api: Api, team: Team, seed: AsyncEngine
) -> None:
    for who, display_name in (
        (team.owner, "Ayesha Khan"),
        (team.admin, "Bilal Ahmed"),
        (team.member, "Sana 100%_done"),
        (team.viewer, "Khalid"),
    ):
        await name(seed, who, display_name)
    path = f"/workspaces/{team.ws}/members"

    async def ids(query: str) -> set[str]:
        response = await api.call("GET", f"{path}?{query}", team.viewer)
        assert response.status_code == 200, response.text
        return {m["id"] for m in response.json()["data"]}

    assert await ids("q=khan") == {str(team.owner.id)}
    assert await ids("q=KHA") == {str(team.owner.id), str(team.viewer.id)}
    # LIKE wildcards are plain characters.
    assert await ids("q=%25_") == {str(team.member.id)}
    assert await ids("q=_") == {str(team.member.id)}
    assert await ids("role=admin") == {str(team.admin.id)}
    assert await ids("q=kha&role=viewer") == {str(team.viewer.id)}
    assert await ids("q=nobody") == set()
    # Never by email.
    assert await ids(f"q={team.member.email.split('@')[0]}") == set()
    for query in (
        "q=",
        "q=%20%20",
        "q=%00",
        "q=ab%07c",
        "q=%E2%80%AE",
        f"q={'x' * 81}",
        "role=external",
    ):
        response = await api.call("GET", f"{path}?{query}", team.viewer)
        assert (response.status_code, response.json()["code"]) == (422, "validation_failed")


async def test_the_directory_lists_names_and_roles_for_every_member(
    api: Api, team: Team, seed: AsyncEngine
) -> None:
    await name(seed, team.admin, "Bilal Ahmed")
    path = f"/workspaces/{team.ws}/directory"
    response = await api.call("GET", path, team.viewer)
    assert response.status_code == 200, response.text
    body = response.json()
    assert {(p["id"], p["role"]) for p in body["data"]} == {
        (str(team.owner.id), "owner"),
        (str(team.admin.id), "admin"),
        (str(team.member.id), "member"),
        (str(team.viewer.id), "viewer"),
    }
    assert set(body["data"][0]) == {"id", "display_name", "role", "avatar_id"}
    refused = await api.call("GET", f"{path}?q=%00", team.viewer)
    assert (refused.status_code, refused.json()["code"]) == (422, "validation_failed")
    assert team.member.email not in response.text
    found = (await api.call("GET", f"{path}?q=bilal", team.member)).json()["data"]
    assert [p["id"] for p in found] == [str(team.admin.id)]
    page = (await api.call("GET", f"{path}?limit=3", team.member)).json()
    assert len(page["data"]) == 3
    more = (await api.call("GET", f"{path}?cursor={page['next_cursor']}", team.member)).json()
    assert [p["id"] for p in page["data"] + more["data"]] == [p["id"] for p in body["data"]]
    # Someone who left is no longer offered.
    assert (await api.call("POST", f"/workspaces/{team.ws}/leave", team.viewer)).status_code == 204
    left = (await api.call("GET", path, team.member)).json()["data"]
    assert str(team.viewer.id) not in {p["id"] for p in left}


async def test_role_changes_follow_the_matrix(api: Api, team: Team) -> None:
    second_admin = await api.person()
    await api.join(team.ws, team.owner, second_admin, "admin")

    async def set_role(by: Person, target: Person, role: str) -> int:
        response = await api.call(
            "PATCH", f"/workspaces/{team.ws}/members/{target.id}", by, {"role": role}
        )
        return response.status_code

    # Admin: only between member and viewer, and only on members and viewers.
    assert await set_role(team.admin, team.member, "viewer") == 200
    assert await set_role(team.admin, team.member, "member") == 200
    assert await set_role(team.admin, team.member, "admin") == 403
    assert await set_role(team.admin, second_admin, "member") == 403
    assert await set_role(team.admin, team.owner, "viewer") == 403
    assert await set_role(team.admin, team.admin, "member") == 403
    # Members and viewers change nothing.
    assert await set_role(team.member, team.viewer, "member") == 403
    assert await set_role(team.viewer, team.viewer, "member") == 403
    # Owner: any role but owner, on anyone but the Owner.
    assert await set_role(team.owner, team.member, "admin") == 200
    assert await set_role(team.owner, second_admin, "viewer") == 200
    assert await set_role(team.owner, team.owner, "admin") == 403
    assert await set_role(team.owner, team.member, "owner") == 422
    assert await set_role(team.owner, team.outsider, "member") == 404

    members = (await api.call("GET", f"/workspaces/{team.ws}/members", team.owner)).json()
    roles = {m["id"]: m["role"] for m in members["data"]}
    assert roles[str(team.member.id)] == "admin"
    assert roles[str(second_admin.id)] == "viewer"


async def test_removal_follows_the_matrix(api: Api, team: Team) -> None:
    second_admin = await api.person()
    await api.join(team.ws, team.owner, second_admin, "admin")

    async def remove(by: Person, target: Person) -> httpx2.Response:
        return await api.call("DELETE", f"/workspaces/{team.ws}/members/{target.id}", by)

    assert (await remove(team.member, team.viewer)).status_code == 403
    assert (await remove(team.admin, second_admin)).status_code == 403
    owner_removed = await remove(team.admin, team.owner)
    assert (owner_removed.status_code, owner_removed.json()["code"]) == (
        409,
        "owner_cannot_leave",
    )
    self_removed = await remove(team.owner, team.owner)
    assert self_removed.json()["code"] == "owner_cannot_leave"
    assert (await remove(team.admin, team.viewer)).status_code == 204
    assert (await remove(team.owner, second_admin)).status_code == 204
    assert (await remove(team.owner, second_admin)).status_code == 404
    # A removed person is an outsider now.
    assert (await api.call("GET", f"/workspaces/{team.ws}", team.viewer)).status_code == 404
    listed = (await api.call("GET", "/workspaces", team.viewer)).json()["data"]
    assert team.ws not in {w["id"] for w in listed}


async def test_anyone_but_the_owner_leaves(api: Api, team: Team) -> None:
    owner_left = await api.call("POST", f"/workspaces/{team.ws}/leave", team.owner)
    assert (owner_left.status_code, owner_left.json()["code"]) == (409, "owner_cannot_leave")
    for who in (team.admin, team.member, team.viewer):
        assert (await api.call("POST", f"/workspaces/{team.ws}/leave", who)).status_code == 204
        assert (await api.call("GET", f"/workspaces/{team.ws}", who)).status_code == 404
    members = (await api.call("GET", f"/workspaces/{team.ws}/members", team.owner)).json()
    assert [m["id"] for m in members["data"]] == [str(team.owner.id)]


async def test_open_balances_block_leaving_and_removal(
    api: Api, team: Team, app_sessions: Sessions
) -> None:
    await owe(app_sessions, team)
    left = await api.call("POST", f"/workspaces/{team.ws}/leave", team.member)
    assert (left.status_code, left.json()["code"]) == (409, "open_balances")
    removed = await api.call(
        "DELETE", f"/workspaces/{team.ws}/members/{team.member.id}", team.owner
    )
    assert (removed.status_code, removed.json()["code"]) == (409, "open_balances")
    assert "10.00" not in removed.text
    # Someone with no balance still goes.
    assert (await api.call("POST", f"/workspaces/{team.ws}/leave", team.viewer)).status_code == 204


async def test_tenancy_ids_come_only_from_the_path(api: Api, team: Team) -> None:
    """B's owner names A's member or invitation inside B's own workspace: not found."""
    other = await api.person()
    theirs = (await api.workspace(other))["id"]
    invitation = (await api.invite(team.ws, team.owner)).json()["id"]
    for method, path, body in (
        ("PATCH", f"/workspaces/{theirs}/members/{team.member.id}", {"role": "viewer"}),
        ("DELETE", f"/workspaces/{theirs}/members/{team.member.id}", None),
        ("POST", f"/workspaces/{theirs}/invitations/{invitation}/revoke", None),
    ):
        assert (await api.call(method, path, other, body)).status_code == 404, path
    member = await api.call("GET", f"/workspaces/{team.ws}/members", team.owner)
    assert len(member.json()["data"]) == 4


# ---------------------------------------------------------------- invitations


async def test_the_token_is_shown_once_and_only_its_hash_is_stored(
    api: Api, team: Team, seed: AsyncEngine
) -> None:
    created = await api.invite(team.ws, team.admin, role="viewer", max_uses=3)
    assert created.status_code == 201
    assert created.headers["cache-control"] == "no-store"
    body = created.json()
    token = body["token"]
    assert len(token) == 43
    assert (body["kind"], body["role"], body["max_uses"], body["use_count"], body["status"]) == (
        "link",
        "viewer",
        3,
        0,
        "pending",
    )
    assert body["created_by"] == str(team.admin.id)

    stored = await scalar(
        seed,
        "SELECT token_hash FROM qrza.workspace_invitations WHERE id = :id",
        id=uuid.UUID(body["id"]),
    )
    assert bytes(stored) == hashlib.sha256(base64.urlsafe_b64decode(token + "=")).digest()
    raw = await scalar(
        seed,
        "SELECT count(*) FROM qrza.workspace_invitations i WHERE i::text LIKE '%' || :token || '%'",
        token=token,
    )
    assert raw == 0

    listed = await api.call("GET", f"/workspaces/{team.ws}/invitations", team.owner)
    assert listed.status_code == 200
    [shown] = [i for i in listed.json()["items"] if i["id"] == body["id"]]
    assert "token" not in shown
    assert "token_hash" not in shown
    assert token not in listed.text


async def test_only_owner_and_admin_manage_invitations(api: Api, team: Team) -> None:
    path = f"/workspaces/{team.ws}/invitations"
    for who in (team.member, team.viewer):
        assert (await api.invite(team.ws, who)).status_code == 403
        assert (await api.call("GET", path, who)).status_code == 403
    invitation = (await api.invite(team.ws, team.owner)).json()["id"]
    for who in (team.member, team.viewer):
        response = await api.call("POST", f"{path}/{invitation}/revoke", who)
        assert response.status_code == 403
    # Only the Owner invites Admins.
    assert (await api.invite(team.ws, team.admin, role="admin", max_uses=1)).status_code == 403
    assert (await api.invite(team.ws, team.owner, role="admin", max_uses=1)).status_code == 201


async def test_invitation_input_is_checked(api: Api, team: Team) -> None:
    for body in (
        {"kind": "email"},
        {"kind": "email", "email": "not-an-email"},
        {"kind": "email", "email": "a@example.test", "max_uses": 2},
        {"kind": "link", "email": "a@example.test"},
        {"kind": "link", "role": "owner"},
        {"kind": "link", "expires_in_days": 31},
        {"kind": "link", "expires_in_days": 0},
        {"kind": "link", "max_uses": 0},
        {"kind": "link", "workspace_id": str(uuid.uuid4())},
        {"kind": "link", "created_by": str(team.member.id)},
    ):
        response = await api.call("POST", f"/workspaces/{team.ws}/invitations", team.owner, body)
        assert response.status_code == 422, body


async def test_an_invitation_can_last_the_longest_documented_expiry(
    api: Api, team: Team, seed: AsyncEngine
) -> None:
    created = await api.invite(team.ws, team.owner, expires_in_days=30)
    assert created.status_code == 201, created.text
    # Counted from the database's clock, the one its 30-day check uses.
    exact = await scalar(
        seed,
        "SELECT expires_at = created_at + interval '30 days'"
        " FROM qrza.workspace_invitations WHERE id = :id",
        id=uuid.UUID(created.json()["id"]),
    )
    assert exact is True
    one_day = await api.invite(team.ws, team.owner, expires_in_days=1)
    assert one_day.status_code == 201, one_day.text


async def test_an_admin_link_invitation_is_single_use(api: Api, team: Team) -> None:
    for fields in ({}, {"max_uses": None}, {"max_uses": 2}, {"max_uses": 1000}):
        response = await api.invite(team.ws, team.owner, role="admin", **fields)
        assert response.status_code == 422, fields
        assert [e["pointer"] for e in response.json()["errors"]] == ["max_uses"], fields
    single = await api.invite(team.ws, team.owner, role="admin", max_uses=1)
    assert (single.status_code, single.json()["max_uses"]) == (201, 1)
    # Other roles may still have unlimited links.
    assert (await api.invite(team.ws, team.owner, role="member")).status_code == 201


async def test_a_failed_create_gives_back_the_workspace_budget(
    api: Api, team: Team, monkeypatch: pytest.MonkeyPatch
) -> None:
    refunded: list[object] = []

    async def broken(*_: object) -> None:
        raise RuntimeError("boom")

    async def record(_: object, reservation: object) -> None:
        refunded.append(reservation)

    monkeypatch.setattr(routes.invitations, "create_invitation", broken)
    monkeypatch.setattr(routes, "refund", record)
    assert (await api.invite(team.ws, team.owner)).status_code == 500
    # The hourly and the daily budget both.
    assert len(refunded) == 2


async def test_revoke_only_pending_invitations(api: Api, team: Team) -> None:
    invitation = (await api.invite(team.ws, team.owner)).json()
    path = f"/workspaces/{team.ws}/invitations/{invitation['id']}/revoke"
    revoked = await api.call("POST", path, team.admin)
    assert (revoked.status_code, revoked.json()["status"]) == (200, "revoked")
    again = await api.call("POST", path, team.admin)
    assert (again.status_code, again.json()["code"]) == (409, "invitation_not_pending")
    unknown = f"/workspaces/{team.ws}/invitations/{uuid.uuid4()}/revoke"
    assert (await api.call("POST", unknown, team.owner)).status_code == 404


async def test_an_email_invitation_is_only_for_its_email(
    api: Api, team: Team, seed: AsyncEngine
) -> None:
    guest = await api.person(f"Guest-{uuid.uuid4().hex[:8]}@Example.test")
    await verify(seed, guest, team.outsider)
    created = await api.invite(team.ws, team.owner, kind="email", email=guest.email.upper())
    assert created.status_code == 201
    assert created.json()["max_uses"] == 1
    token = created.json()["token"]

    wrong = await api.accept(token, team.outsider)
    assert (wrong.status_code, wrong.json()["code"]) == (404, "invitation_invalid")
    right = await api.accept(token, guest)
    assert right.status_code == 200
    assert (right.json()["id"], right.json()["role"]) == (team.ws, "member")
    listed = await api.call("GET", f"/workspaces/{team.ws}/invitations", team.owner)
    [shown] = [i for i in listed.json()["items"] if i["id"] == created.json()["id"]]
    assert (shown["status"], shown["use_count"]) == ("accepted", 1)


async def test_invitation_links_are_shareable_with_a_role_expiry_and_use_limit(
    api: Api, team: Team, seed: AsyncEngine
) -> None:
    path = f"/workspaces/{team.ws}/invitation-links"
    created = await api.call(
        "POST", path, team.admin, {"role": "viewer", "expires_in_days": 3, "max_uses": 2}
    )
    assert created.status_code == 201, created.text
    assert created.headers["cache-control"] == "no-store"
    link = created.json()
    assert (link["kind"], link["role"], link["max_uses"], link["email"]) == (
        "link",
        "viewer",
        2,
        None,
    )
    first, second, third = [await api.person() for _ in range(3)]
    await verify(seed, first, second, third)
    for who in (first, second):
        joined = await api.accept(link["token"], who)
        assert (joined.status_code, joined.json()["role"]) == (200, "viewer")
    used_up = await api.accept(link["token"], third)
    assert (used_up.status_code, used_up.json()["code"]) == (404, "invitation_invalid")

    unlimited = (await api.call("POST", path, team.owner, {})).json()
    assert (unlimited["role"], unlimited["max_uses"], unlimited["status"]) == (
        "member",
        None,
        "pending",
    )
    # Only the Owner makes an Admin link, and it is for one person.
    assert (
        await api.call("POST", path, team.admin, {"role": "admin", "max_uses": 1})
    ).status_code == 403
    for body in (
        {"role": "admin"},
        {"role": "owner"},
        {"expires_in_days": 31},
        {"max_uses": 0},
        {"kind": "email", "email": "x@example.test"},
    ):
        assert (await api.call("POST", path, team.owner, body)).status_code == 422, body
    for who in (team.member, team.viewer):
        refused = await api.call("POST", path, who, {})
        assert (refused.status_code, refused.json()["code"]) == (403, "forbidden")


async def preview(api: Api, token: str) -> httpx2.Response:
    return await api.http.post(f"{API}/invitations/preview", json={"token": token})


async def test_a_token_previews_its_workspace_inviter_and_role_without_signing_in(
    api: Api, team: Team, seed: AsyncEngine
) -> None:
    await name(seed, team.admin, "Bilal Ahmed")
    link = (
        await api.call(
            "POST", f"/workspaces/{team.ws}/invitation-links", team.admin, {"role": "viewer"}
        )
    ).json()
    shown = await preview(api, link["token"])
    assert shown.status_code == 200, shown.text
    assert shown.headers["cache-control"] == "no-store"
    body = shown.json()
    assert {k: body[k] for k in ("workspace_name", "inviter_name", "role", "kind")} == {
        "workspace_name": "Flat 4B",
        "inviter_name": "Bilal Ahmed",
        "role": "viewer",
        "kind": "link",
    }
    assert set(body) == {"workspace_name", "inviter_name", "role", "kind", "expires_at"}
    # Nothing for a token that can no longer be used, all alike.
    await api.call("POST", f"/workspaces/{team.ws}/invitations/{link['id']}/revoke", team.owner)
    expired = (await api.invite(team.ws, team.owner)).json()
    await execute(
        seed,
        "UPDATE qrza.workspace_invitations SET expires_at = now() - interval '1 minute'"
        " WHERE id = :id",
        id=uuid.UUID(expired["id"]),
    )
    # An Admin who is demoted no longer invites: their link stops previewing too.
    demoted = (await api.invite(team.ws, team.admin)).json()
    await api.call(
        "PATCH", f"/workspaces/{team.ws}/members/{team.admin.id}", team.owner, {"role": "member"}
    )
    answers = [
        await preview(api, token)
        for token in (
            link["token"],
            expired["token"],
            demoted["token"],
            base64.urlsafe_b64encode(b"\x00" * 32).rstrip(b"=").decode(),
            "not a token",
        )
    ]
    assert {(r.status_code, r.json()["code"]) for r in answers} == {(404, "invitation_invalid")}
    assert len({str(problem(r)) for r in answers}) == 1
    # Never in a query string.
    assert (
        await api.http.get(f"{API}/invitations/preview?token={link['token']}")
    ).status_code == 405


async def test_rejecting_an_email_invitation_ends_it_and_a_link_stays_usable(
    api: Api, team: Team, seed: AsyncEngine
) -> None:
    guest = await api.person(f"guest-{uuid.uuid4().hex[:8]}@example.test")
    await verify(seed, guest, team.outsider)
    email = (await api.invite(team.ws, team.owner, kind="email", email=guest.email)).json()
    reject = f"{API}/invitations/reject"

    # Someone else cannot decline it for them.
    other = await api.http.post(
        reject, json={"token": email["token"]}, headers=team.outsider.headers
    )
    assert (other.status_code, other.json()["code"]) == (404, "invitation_invalid")
    declined = await api.http.post(reject, json={"token": email["token"]}, headers=guest.headers)
    assert declined.status_code == 204, declined.text
    listed = (await api.call("GET", f"/workspaces/{team.ws}/invitations", team.owner)).json()
    [shown] = [i for i in listed["items"] if i["id"] == email["id"]]
    assert (shown["status"], shown["use_count"]) == ("rejected", 0)
    refused = await api.accept(email["token"], guest)
    assert (refused.status_code, refused.json()["code"]) == (404, "invitation_invalid")
    again = await api.http.post(reject, json={"token": email["token"]}, headers=guest.headers)
    assert again.status_code == 404
    assert (await preview(api, email["token"])).status_code == 404
    events = (await api.call("GET", f"/workspaces/{team.ws}/audit-events", team.owner)).json()
    assert "invitation.rejected" in [e["action"] for e in events["data"]]

    # A shared link is declined by one person only: it still works for others.
    link = (await api.invite(team.ws, team.owner, max_uses=1)).json()
    assert (
        await api.http.post(reject, json={"token": link["token"]}, headers=guest.headers)
    ).status_code == 204
    assert (await api.accept(link["token"], team.outsider)).status_code == 200

    unverified = await api.person(verified=False)
    answer = await api.http.post(reject, json={"token": "not a token"}, headers=unverified.headers)
    assert (answer.status_code, answer.json()["code"]) == (403, "email_unverified")
    assert (await api.http.post(reject, json={"token": email["token"]})).status_code == 401


async def test_declining_in_the_database_counts_no_use_and_stamps_the_invitee(
    app_sessions: Sessions, api: Api, team: Team, seed: AsyncEngine
) -> None:
    guest = await api.person(f"guest-{uuid.uuid4().hex[:8]}@example.test")
    await verify(seed, guest)
    email = (await api.invite(team.ws, team.owner, kind="email", email=guest.email)).json()
    hashed = token_hash(email["token"])
    assert hashed is not None
    context = TenantContext(user_id=guest.id, workspace_id=team.id)
    async with tenant_session(app_sessions, context) as s:
        await s.execute(
            text("SELECT set_config('app.invitation_token_hash', :h, true)"), {"h": hashed.hex()}
        )
        await s.execute(
            text(
                "UPDATE workspace_invitations SET status = 'rejected', use_count = 1,"
                " responded_by = NULL WHERE id = :id"
            ),
            {"id": uuid.UUID(email["id"])},
        )
    row = await scalar(
        seed,
        "SELECT status || ':' || use_count || ':' || responded_by::text"
        " FROM qrza.workspace_invitations WHERE id = :id",
        id=uuid.UUID(email["id"]),
    )
    assert row == f"rejected:0:{guest.id}"


async def test_accepting_twice_joins_once(api: Api, team: Team, seed: AsyncEngine) -> None:
    guest = await api.person()
    invitation = (await api.invite(team.ws, team.owner, max_uses=5)).json()
    for _ in range(2):
        response = await api.accept(invitation["token"], guest)
        assert response.status_code == 200
        assert response.json()["role"] == "member"
    rows = await scalar(
        seed,
        "SELECT count(*) FROM qrza.workspace_members WHERE workspace_id = :ws AND user_id = :u",
        ws=team.id,
        u=guest.id,
    )
    assert rows == 1
    uses = await scalar(
        seed,
        "SELECT use_count FROM qrza.workspace_invitations WHERE id = :id",
        id=uuid.UUID(invitation["id"]),
    )
    assert uses == 1
    # A member accepting an exhausted or revoked token of their workspace is fine too.
    await verify(seed, guest)
    single = (await api.invite(team.ws, team.owner, kind="email", email=guest.email)).json()
    assert (await api.accept(single["token"], guest)).status_code == 200


async def test_every_unusable_token_gets_the_same_answer(
    api: Api, team: Team, seed: AsyncEngine
) -> None:
    guest = await api.person()
    await verify(seed, guest)
    expired = (await api.invite(team.ws, team.owner)).json()
    await execute(
        seed,
        "UPDATE qrza.workspace_invitations SET expires_at = now() - interval '1 minute'"
        " WHERE id = :id",
        id=uuid.UUID(expired["id"]),
    )
    revoked = (await api.invite(team.ws, team.owner)).json()
    await api.call("POST", f"/workspaces/{team.ws}/invitations/{revoked['id']}/revoke", team.owner)
    exhausted = (await api.invite(team.ws, team.owner, max_uses=1)).json()
    assert (await api.accept(exhausted["token"], await api.person())).status_code == 200
    someone_else = (
        await api.invite(team.ws, team.owner, kind="email", email="someone@example.test")
    ).json()
    tokens = [
        expired["token"],
        revoked["token"],
        exhausted["token"],
        someone_else["token"],
        base64.urlsafe_b64encode(b"\x00" * 32).rstrip(b"=").decode(),
        "not a token",
    ]
    answers = [await api.accept(token, guest) for token in tokens]
    assert {r.status_code for r in answers} == {404}
    assert len({str(problem(r)) for r in answers}) == 1
    assert (await api.call("GET", f"/workspaces/{team.ws}", guest)).status_code == 404
    # Someone whose own email is unverified gets one other answer, for all of them.
    unverified = await api.person(verified=False)
    answers = [await api.accept(token, unverified) for token in tokens]
    assert {(r.status_code, r.json()["code"]) for r in answers} == {(403, "email_unverified")}
    assert len({str(problem(r)) for r in answers}) == 1


async def test_an_unverified_account_cannot_claim_an_email_invitation(
    api: Api, team: Team, seed: AsyncEngine
) -> None:
    email = f"boss-{uuid.uuid4().hex[:8]}@example.test"
    invitation = (
        await api.invite(team.ws, team.owner, kind="email", email=email, role="admin")
    ).json()
    # Anyone can register the invited address before its owner does.
    squatter = await api.person(email, verified=False)
    refused = await api.accept(invitation["token"], squatter)
    assert (refused.status_code, refused.json()["code"]) == (403, "email_unverified")
    assert (await api.call("GET", f"/workspaces/{team.ws}", squatter)).status_code == 404
    assert (await statuses(api, team))[invitation["id"]] == "pending"
    # A link invitation needs no verified email.
    link = (await api.invite(team.ws, team.owner, role="viewer")).json()
    assert (await api.accept(link["token"], await api.person())).status_code == 200
    # Once the address is verified, the email invitation works.
    await verify(seed, squatter)
    accepted = await api.accept(invitation["token"], squatter)
    assert (accepted.status_code, accepted.json()["role"]) == (200, "admin")


async def test_a_single_use_link_accepted_at_once_admits_exactly_one(
    api: Api, team: Team, seed: AsyncEngine
) -> None:
    first, second = await api.person(), await api.person()
    await verify(seed, first, second)
    invitation = (await api.invite(team.ws, team.owner, max_uses=1)).json()
    answers = await asyncio.gather(
        api.accept(invitation["token"], first), api.accept(invitation["token"], second)
    )
    assert sorted(r.status_code for r in answers) == [200, 404]
    joined = await scalar(
        seed,
        "SELECT count(*) FROM qrza.workspace_members WHERE workspace_id = :ws"
        " AND user_id IN (:a, :b)",
        ws=team.id,
        a=first.id,
        b=second.id,
    )
    assert joined == 1
    state = await scalar(
        seed,
        "SELECT status || ':' || use_count FROM qrza.workspace_invitations WHERE id = :id",
        id=uuid.UUID(invitation["id"]),
    )
    assert state == "exhausted:1"


async def test_someone_who_left_can_rejoin_by_invitation(api: Api, team: Team) -> None:
    assert (await api.call("POST", f"/workspaces/{team.ws}/leave", team.member)).status_code == 204
    invitation = (await api.invite(team.ws, team.admin, role="viewer")).json()
    rejoined = await api.accept(invitation["token"], team.member)
    assert (rejoined.status_code, rejoined.json()["role"]) == (200, "viewer")
    members = (await api.call("GET", f"/workspaces/{team.ws}/members", team.owner)).json()
    roles = {m["id"]: m["role"] for m in members["data"]}
    assert roles[str(team.member.id)] == "viewer"


def garbage_token() -> str:
    return base64.urlsafe_b64encode(token_bytes(32)).rstrip(b"=").decode()


async def test_removing_someone_keeps_shared_links_but_not_for_them(
    api: Api, team: Team, seed: AsyncEngine
) -> None:
    """The link they joined through stays for everyone else; their own pending
    email invitations are revoked, and neither brings them back."""
    guest = await api.person()
    await verify(seed, guest)
    joined = (await api.invite(team.ws, team.owner, max_uses=5)).json()
    other = (await api.invite(team.ws, team.owner, max_uses=5)).json()
    to_guest = (await api.invite(team.ws, team.owner, kind="email", email=guest.email)).json()
    to_someone = (
        await api.invite(team.ws, team.owner, kind="email", email="someone@example.test")
    ).json()
    assert (await api.accept(joined["token"], guest)).status_code == 200
    recorded = await scalar(
        seed,
        "SELECT joined_via_invitation_id FROM qrza.workspace_members"
        " WHERE workspace_id = :ws AND user_id = :u",
        ws=team.id,
        u=guest.id,
    )
    assert recorded == uuid.UUID(joined["id"])

    path = f"/workspaces/{team.ws}/members/{guest.id}"
    assert (await api.call("DELETE", path, team.owner)).status_code == 204
    shown = await statuses(api, team)
    assert [shown[i["id"]] for i in (joined, to_guest, other, to_someone)] == [
        "pending",
        "revoked",
        "pending",
        "pending",
    ]

    # Neither brings them back, and the answer is the one every other unusable
    # token gets.
    garbage = await api.accept(garbage_token(), guest)
    for token in (joined["token"], to_guest["token"]):
        refused = await api.accept(token, guest)
        assert (refused.status_code, refused.json()["code"]) == (404, "invitation_invalid")
        assert problem(refused) == problem(garbage)
    # The links, the one they joined through included, still work for others.
    for link in (joined, other):
        newcomer = await api.person()
        await verify(seed, newcomer)
        assert (await api.accept(link["token"], newcomer)).status_code == 200


async def test_a_removed_members_forwarded_link_still_works_for_other_accounts(
    api: Api, team: Team, seed: AsyncEngine
) -> None:
    """Intended since migration 0025: removing someone no longer revokes the
    shared link they joined through, because everyone else still uses it. So a
    copy they forward (or keep) works for any other account, a second account of
    their own included; only their removed account is refused. Revoking the link
    is the Owner's or Admin's way to stop it."""
    guest = await api.person()
    await verify(seed, guest)
    link = (await api.invite(team.ws, team.owner, max_uses=5)).json()
    assert (await api.accept(link["token"], guest)).status_code == 200
    path = f"/workspaces/{team.ws}/members/{guest.id}"
    assert (await api.call("DELETE", path, team.owner)).status_code == 204

    refused = await api.accept(link["token"], guest)
    assert (refused.status_code, refused.json()["code"]) == (404, "invitation_invalid")
    forwarded_to = await api.person()
    await verify(seed, forwarded_to)
    assert (await api.accept(link["token"], forwarded_to)).status_code == 200
    assert (await api.call("GET", f"/workspaces/{team.ws}", forwarded_to)).status_code == 200

    revoke = f"/workspaces/{team.ws}/invitations/{link['id']}/revoke"
    assert (await api.call("POST", revoke, team.owner)).status_code in (200, 204)
    late = await api.person()
    await verify(seed, late)
    refused = await api.accept(link["token"], late)
    assert (refused.status_code, refused.json()["code"]) == (404, "invitation_invalid")


async def test_an_admin_removing_someone_revokes_their_admin_invitations_too(
    api: Api, team: Team, seed: AsyncEngine
) -> None:
    """By hand only the Owner revokes an Admin invitation; a removal by an Admin
    still revokes the ones that would bring the removed person back."""
    guest = await api.person()
    await verify(seed, guest)
    await api.join(team.ws, team.owner, guest, "member")
    for_admin = (
        await api.invite(team.ws, team.owner, kind="email", email=guest.email, role="admin")
    ).json()
    path = f"/workspaces/{team.ws}/members/{guest.id}"
    assert (await api.call("DELETE", path, team.admin)).status_code == 204
    assert (await statuses(api, team))[for_admin["id"]] == "revoked"
    refused = await api.accept(for_admin["token"], guest)
    assert (refused.status_code, refused.json()["code"]) == (404, "invitation_invalid")


async def test_a_removed_member_needs_an_invitation_made_after_the_removal(
    api: Api, team: Team, seed: AsyncEngine
) -> None:
    guest = await api.person()
    await verify(seed, guest)
    older = (await api.invite(team.ws, team.owner, max_uses=5)).json()
    joined = (await api.invite(team.ws, team.owner, max_uses=5)).json()
    assert (await api.accept(joined["token"], guest)).status_code == 200
    path = f"/workspaces/{team.ws}/members/{guest.id}"
    assert (await api.call("DELETE", path, team.owner)).status_code == 204

    # A link made before the removal, that they never used, stays pending and
    # works for everyone else, but not for them.
    garbage = await api.accept(garbage_token(), guest)
    refused = await api.accept(older["token"], guest)
    assert (refused.status_code, refused.json()["code"]) == (404, "invitation_invalid")
    assert problem(refused) == problem(garbage)
    assert (await statuses(api, team))[older["id"]] == "pending"
    assert (await api.accept(older["token"], await api.person())).status_code == 200

    # An invitation made after the removal does.
    fresh = (await api.invite(team.ws, team.owner, role="viewer", max_uses=5)).json()
    back = await api.accept(fresh["token"], guest)
    assert (back.status_code, back.json()["role"]) == (200, "viewer")

    # Leaving afterwards does not make the removal forgotten: the older link still
    # does not let them back, while the one made after the removal does.
    assert (await api.call("POST", f"/workspaces/{team.ws}/leave", guest)).status_code == 204
    refused = await api.accept(older["token"], guest)
    assert (refused.status_code, refused.json()["code"]) == (404, "invitation_invalid")
    again = await api.accept(fresh["token"], guest)
    assert (again.status_code, again.json()["role"]) == (200, "viewer")

    # Removed again: the link they came back with stays for others, but is older
    # than that removal, so it does not bring them back.
    assert (await api.call("DELETE", path, team.owner)).status_code == 204
    assert (await statuses(api, team))[fresh["id"]] == "pending"
    latest = (await api.invite(team.ws, team.owner, max_uses=5)).json()
    refused = await api.accept(fresh["token"], guest)
    assert (refused.status_code, refused.json()["code"]) == (404, "invitation_invalid")
    assert (await api.accept(latest["token"], guest)).status_code == 200


async def test_someone_who_left_can_rejoin_with_a_pending_link(
    api: Api, team: Team, seed: AsyncEngine
) -> None:
    guest = await api.person()
    await verify(seed, guest)
    link = (await api.invite(team.ws, team.owner, max_uses=5)).json()
    assert (await api.accept(link["token"], guest)).status_code == 200
    assert (await api.call("POST", f"/workspaces/{team.ws}/leave", guest)).status_code == 204
    back = await api.accept(link["token"], guest)
    assert (back.status_code, back.json()["role"]) == (200, "member")


async def test_removing_or_demoting_an_admin_revokes_their_invitations(
    api: Api, team: Team, seed: AsyncEngine
) -> None:
    second_admin = await api.person()
    await api.join(team.ws, team.owner, second_admin, "admin")
    await verify(seed, team.admin, second_admin)
    theirs = (await api.invite(team.ws, team.admin, max_uses=5)).json()
    others = (await api.invite(team.ws, second_admin, max_uses=5)).json()
    owners = (await api.invite(team.ws, team.owner, max_uses=5)).json()

    path = f"/workspaces/{team.ws}/members"
    assert (await api.call("DELETE", f"{path}/{team.admin.id}", team.owner)).status_code == 204
    demoted = await api.call("PATCH", f"{path}/{second_admin.id}", team.owner, {"role": "member"})
    assert demoted.status_code == 200
    shown = await statuses(api, team)
    assert (shown[theirs["id"]], shown[others["id"]], shown[owners["id"]]) == (
        "revoked",
        "revoked",
        "pending",
    )
    # The removed Admin cannot come back through the link they made.
    back = await api.accept(theirs["token"], team.admin)
    assert (back.status_code, back.json()["code"]) == (404, "invitation_invalid")
    assert (await api.call("GET", f"/workspaces/{team.ws}", team.admin)).status_code == 404


async def test_an_admin_who_leaves_loses_their_pending_invitations(api: Api, team: Team) -> None:
    made = [
        (await api.invite(team.ws, team.admin, role=r)).json()["id"] for r in ("member", "viewer")
    ]
    assert (await api.call("POST", f"/workspaces/{team.ws}/leave", team.admin)).status_code == 204
    shown = await statuses(api, team)
    assert [shown[i] for i in made] == ["revoked", "revoked"]


async def test_an_invitation_from_a_former_manager_cannot_be_accepted(
    api: Api, team: Team, seed: AsyncEngine
) -> None:
    """Even if it is still pending (here forced back), the database refuses it."""
    link = (await api.invite(team.ws, team.admin, max_uses=5)).json()
    assert (await api.call("POST", f"/workspaces/{team.ws}/leave", team.admin)).status_code == 204
    await execute(
        seed,
        "UPDATE qrza.workspace_invitations SET status = 'pending' WHERE id = :id",
        id=uuid.UUID(link["id"]),
    )
    guest = await api.person()
    await verify(seed, guest, team.admin)
    for who in (guest, team.admin):
        refused = await api.accept(link["token"], who)
        assert (refused.status_code, refused.json()["code"]) == (404, "invitation_invalid")
    assert (await api.call("GET", f"/workspaces/{team.ws}", guest)).status_code == 404


async def test_only_the_owner_revokes_an_admin_invitation(
    api: Api, team: Team, app_sessions: Sessions
) -> None:
    invitation = (await api.invite(team.ws, team.owner, role="admin", max_uses=1)).json()
    path = f"/workspaces/{team.ws}/invitations/{invitation['id']}/revoke"
    refused = await api.call("POST", path, team.admin)
    assert (refused.status_code, refused.json()["code"]) == (403, "forbidden")
    with pytest.raises(DBAPIError, match="only the owner can revoke") as caught:
        async with tenant_session(
            app_sessions, TenantContext(user_id=team.admin.id, workspace_id=team.id)
        ) as s:
            await s.execute(
                text("UPDATE workspace_invitations SET status = 'revoked' WHERE id = :id"),
                {"id": uuid.UUID(invitation["id"])},
            )
    assert sqlstate(caught.value) == "42501"
    assert (await statuses(api, team))[invitation["id"]] == "pending"
    revoked = await api.call("POST", path, team.owner)
    assert (revoked.status_code, revoked.json()["status"]) == (200, "revoked")


@pytest.mark.usefixtures("one_window")
async def test_creating_invitations_is_rate_limited(api: Api) -> None:
    owner = await api.person()
    ws = (await api.workspace(owner))["id"]
    admins = [await api.person() for _ in range(3)]
    for admin in admins:
        await api.join(ws, owner, admin, "admin")
    viewer = await api.person()
    await api.join(ws, owner, viewer, "viewer")
    made = len(admins) + 1
    # Refused attempts count against the caller, never against the workspace.
    for _ in range(INVITE_PER_USER):
        assert (await api.invite(ws, viewer)).status_code == 403
    assert (await api.invite(ws, viewer)).status_code == 429
    # Per user, per minute.
    while made < INVITE_PER_USER:
        assert (await api.invite(ws, owner)).status_code == 201
        made += 1
    limited = await api.invite(ws, owner)
    assert (limited.status_code, limited.json()["code"]) == (429, "rate_limited")
    assert "retry-after" in limited.headers
    # Per workspace, per hour, whoever creates them.
    for admin in admins:
        while made < INVITE_PER_WORKSPACE:
            response = await api.invite(ws, admin)
            if response.status_code == 429:
                break
            assert response.status_code == 201
            made += 1
    assert made == INVITE_PER_WORKSPACE
    refused = await api.invite(ws, admins[-1])
    assert (refused.status_code, refused.json()["code"]) == (429, "rate_limited")
    # Another workspace has its own budget.
    other = await api.person()
    assert (await api.invite((await api.workspace(other))["id"], other)).status_code == 201


@pytest.mark.usefixtures("one_window")
async def test_a_workspace_sends_at_most_its_daily_invitations(
    api: Api, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(routes, "INVITE_PER_WORKSPACE_DAY", 3)
    owner = await api.person()
    ws = (await api.workspace(owner))["id"]
    viewer = await api.person()
    await api.join(ws, owner, viewer, "viewer")  # sends the first invitation
    # Refusals do not spend the daily budget either.
    assert (await api.invite(ws, viewer)).status_code == 403
    assert [(await api.invite(ws, owner)).status_code for _ in range(2)] == [201, 201]
    refused = await api.invite(ws, owner)
    assert (refused.status_code, refused.json()["code"]) == (429, "rate_limited")
    assert "retry-after" in refused.headers
    shown = (refused.headers["ratelimit-limit"], refused.headers["ratelimit-remaining"])
    assert shown == ("3", "0")


@pytest.mark.usefixtures("one_window")
async def test_accepting_is_rate_limited_per_user(api: Api, seed: AsyncEngine) -> None:
    me = await api.person()
    await verify(seed, me)
    garbage = "x" * 43
    for _ in range(ACCEPT_PER_USER):
        assert (await api.accept(garbage, me)).status_code == 404
    limited = await api.accept(garbage, me)
    assert limited.status_code == 429
    assert "retry-after" in limited.headers
    assert (await api.http.post(f"{API}/invitations/accept", json={"token": "x"})).status_code == (
        401
    )


# ---------------------------------------------------------------- database


async def test_the_database_makes_the_inviter_the_creator(
    team: Team, app_sessions: Sessions
) -> None:
    async with tenant_session(
        app_sessions, TenantContext(user_id=team.admin.id, workspace_id=team.id)
    ) as s:
        created_by = (
            await s.execute(
                text(
                    "INSERT INTO workspace_invitations (id, workspace_id, kind, token_hash, role,"
                    " expires_at, created_by, use_count, status) VALUES (gen_random_uuid(), :ws,"
                    " 'link', :hash, 'member', now() + interval '1 day', :other, 0, 'pending')"
                    " RETURNING created_by"
                ),
                {"ws": team.id, "hash": token_bytes(32), "other": team.owner.id},
            )
        ).scalar_one()
    assert created_by == team.admin.id


async def invitee_run(
    sessions: Sessions, who: uuid.UUID, ws: uuid.UUID, presented: bytes | None, *sql: str
) -> list[Any]:
    """Run statements as an invitee in ws, presenting a token hash, in one transaction."""
    results: list[Any] = []
    async with tenant_session(sessions, TenantContext(user_id=who, workspace_id=ws)) as s:
        if presented is not None:
            await s.execute(
                text("SELECT set_config('app.invitation_token_hash', :h, true)"),
                {"h": presented.hex()},
            )
        for statement in sql:
            result = await s.execute(text(statement), {"ws": ws, "me": who})
            results.append(result.all() if result.returns_rows else result.rowcount)
    return results


def hashed(token: str) -> bytes:
    return hashlib.sha256(base64.urlsafe_b64decode(token + "=")).digest()


JOIN = (
    "INSERT INTO workspace_members (workspace_id, user_id, role, joined_via, invited_by)"
    " SELECT :ws, :me, i.role, 'link_invitation', i.created_by"
    " FROM workspace_invitations i WHERE i.workspace_id = :ws"
)
RECORD = "UPDATE workspace_invitations SET use_count = use_count + 1 WHERE workspace_id = :ws"


async def test_an_invitee_sees_only_the_invitation_they_present(
    api: Api, team: Team, app_sessions: Sessions
) -> None:
    guest = await api.person()
    link = (await api.invite(team.ws, team.owner)).json()
    for_someone = (
        await api.invite(team.ws, team.owner, kind="email", email="someone@example.test")
    ).json()
    count = "SELECT count(*) FROM workspace_invitations"
    assert await invitee_run(app_sessions, guest.id, team.id, None, count) == [[(0,)]]
    seen = await invitee_run(app_sessions, guest.id, team.id, hashed(link["token"]), count)
    assert seen == [[(1,)]]
    other = await invitee_run(app_sessions, guest.id, team.id, hashed(for_someone["token"]), count)
    assert other == [[(0,)]]


async def test_clients_cannot_set_the_invitation_joined_through_or_the_removal_time(
    api: Api, team: Team, app_sessions: Sessions, seed: AsyncEngine
) -> None:
    guest = await api.person()
    link = (await api.invite(team.ws, team.owner, max_uses=5)).json()
    decoy = (await api.invite(team.ws, team.owner, max_uses=5)).json()
    history = (
        "SELECT joined_via_invitation_id, removed_at FROM qrza.workspace_members"
        " WHERE workspace_id = :ws AND user_id = :u"
    )

    async def recorded(who: Person) -> tuple[Any, Any]:
        async with seed.begin() as conn:
            row = (await conn.execute(text(history), {"ws": team.id, "u": who.id})).one()
        return row.joined_via_invitation_id, row.removed_at

    # Joining with made-up values: the database records the invitation accepted.
    forged_join = JOIN.replace(
        "joined_via, invited_by)", "joined_via, invited_by, joined_via_invitation_id, removed_at)"
    ).replace("i.created_by", f"i.created_by, '{decoy['id']}'::uuid, now()")
    await invitee_run(app_sessions, guest.id, team.id, hashed(link["token"]), RECORD, forged_join)
    assert await recorded(guest) == (uuid.UUID(link["id"]), None)

    # The Owner cannot rewrite them later (the change is ignored), nor can the
    # member themselves (refused).
    forge = text(
        "UPDATE workspace_members SET joined_via_invitation_id = :decoy, removed_at = now()"
        " WHERE workspace_id = :ws AND user_id = :u"
    )
    values = {"decoy": uuid.UUID(decoy["id"]), "ws": team.id, "u": guest.id}
    async with tenant_session(
        app_sessions, TenantContext(user_id=team.owner.id, workspace_id=team.id)
    ) as s:
        await s.execute(forge, values)
    assert await recorded(guest) == (uuid.UUID(link["id"]), None)
    with pytest.raises(DBAPIError) as caught:
        async with tenant_session(
            app_sessions, TenantContext(user_id=guest.id, workspace_id=team.id)
        ) as s:
            await s.execute(forge, values)
    assert sqlstate(caught.value) == "42501"
    assert await recorded(guest) == (uuid.UUID(link["id"]), None)

    # Removal stamps removed_at; nobody can clear it.
    path = f"/workspaces/{team.ws}/members/{guest.id}"
    assert (await api.call("DELETE", path, team.owner)).status_code == 204
    _, removed_at = await recorded(guest)
    assert removed_at is not None
    async with tenant_session(
        app_sessions, TenantContext(user_id=team.owner.id, workspace_id=team.id)
    ) as s:
        await s.execute(
            text(
                "UPDATE workspace_members SET removed_at = NULL, joined_via_invitation_id = NULL"
                " WHERE workspace_id = :ws AND user_id = :u"
            ),
            {"ws": team.id, "u": guest.id},
        )
    assert await recorded(guest) == (uuid.UUID(link["id"]), removed_at)


async def test_joining_needs_an_acceptance_recorded_in_the_same_transaction(
    api: Api, team: Team, app_sessions: Sessions, seed: AsyncEngine
) -> None:
    guest = await api.person()
    link = (await api.invite(team.ws, team.owner, role="viewer", max_uses=5)).json()
    presented = hashed(link["token"])
    # Joining without counting a use.
    with pytest.raises(DBAPIError) as caught:
        await invitee_run(app_sessions, guest.id, team.id, presented, JOIN)
    assert sqlstate(caught.value) == "42501"
    # Counting a use, then joining with a role the invitation does not grant.
    upgrade = JOIN.replace("i.role", "'admin'")
    with pytest.raises(DBAPIError) as caught:
        await invitee_run(app_sessions, guest.id, team.id, presented, RECORD, upgrade)
    assert sqlstate(caught.value) == "42501"
    # Rewriting the invitation while accepting it.
    with pytest.raises(DBAPIError, match="cannot be rewritten"):
        await invitee_run(
            app_sessions,
            guest.id,
            team.id,
            presented,
            "UPDATE workspace_invitations SET role = 'admin' WHERE workspace_id = :ws",
        )
    # Without the token nothing can be touched at all.
    assert await invitee_run(app_sessions, guest.id, team.id, None, RECORD) == [0]
    # The real thing, and the database stamped who and when, whatever was sent.
    await invitee_run(
        app_sessions,
        guest.id,
        team.id,
        presented,
        "UPDATE workspace_invitations SET use_count = 99, status = 'revoked'"
        " WHERE workspace_id = :ws",
        JOIN,
    )
    state = await scalar(
        seed,
        "SELECT status || ':' || use_count || ':' || (responded_by = :me)"
        " FROM qrza.workspace_invitations WHERE id = :id",
        id=uuid.UUID(link["id"]),
        me=guest.id,
    )
    assert state == "pending:1:true"
    assert (await api.call("GET", f"/workspaces/{team.ws}", guest)).json()["role"] == "viewer"


async def rows(api: Api, path: str, who: Person) -> list[dict[str, Any]]:
    response = await api.call("GET", path, who)
    assert response.status_code == 200, response.text
    data: list[dict[str, Any]] = response.json()["data"]
    return data


async def test_members_show_who_is_deactivated_and_a_search_or_the_picker_leaves_them_out(
    api: Api, team: Team, seed: AsyncEngine
) -> None:
    await name(seed, team.member, "Zeeshan Khan")
    await deactivate(seed, team.member)
    path = f"/workspaces/{team.ws}"
    listing = await rows(api, f"{path}/members", team.viewer)
    # History keeps the name; the listing flags the person.
    assert (str(team.member.id), "Zeeshan Khan", True) in {
        (m["id"], m["display_name"], m["deactivated"]) for m in listing
    }
    assert [m["deactivated"] for m in listing].count(True) == 1
    searched = await rows(api, f"{path}/members?q=Zeeshan", team.viewer)
    assert searched == []
    await name(seed, team.admin, "Bilal Ahmed")
    assert len(await rows(api, f"{path}/members?q=Bilal", team.viewer)) == 1
    picker = await rows(api, f"{path}/directory", team.viewer)
    assert str(team.member.id) not in {p["id"] for p in picker}
    assert len(picker) == len(listing) - 1
