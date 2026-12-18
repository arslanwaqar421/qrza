"""Groups, participants, balances and categories through the API, against the real database."""

import uuid
from collections.abc import AsyncIterator
from dataclasses import dataclass
from datetime import date
from typing import Any

import httpx2
import pytest
from fastapi import FastAPI

from qrza.core.config import Settings
from qrza.core.db import TenantContext, tenant_session
from qrza.core.money import Money
from qrza.main import create_app
from qrza.modules.debts.public import group_balances as ledger_balances
from qrza.modules.expenses.public import ExpenseDraft, Participant, SplitMethod, post_expense

from .helpers import FOOD, Sessions
from .test_workspaces_api import API, PASSWORD, problem, random_ip

pytestmark = pytest.mark.integration


@dataclass(frozen=True)
class Person:
    id: uuid.UUID
    email: str
    name: str
    token: str

    @property
    def headers(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self.token}"}


@dataclass
class Api:
    app: FastAPI
    http: httpx2.AsyncClient

    async def person(self, name: str) -> Person:
        email = f"user-{uuid.uuid4().hex[:12]}@example.test"
        response = await self.http.post(
            f"{API}/auth/register",
            json={"email": email, "password": PASSWORD, "display_name": name},
        )
        assert response.status_code == 201, response.text
        body = response.json()
        return Person(uuid.UUID(body["user"]["id"]), email, name, body["access_token"])

    async def call(
        self, method: str, path: str, who: Person, json: Any = None, **params: Any
    ) -> httpx2.Response:
        return await self.http.request(
            method, f"{API}{path}", headers=who.headers, json=json, params=params or None
        )

    async def ok(self, method: str, path: str, who: Person, json: Any = None, **params: Any) -> Any:
        response = await self.call(method, path, who, json, **params)
        assert response.status_code in (200, 201, 204), response.text
        return response.json() if response.status_code != 204 else None

    async def join(self, ws: str, owner: Person, who: Person, role: str) -> None:
        invited = await self.ok(
            "POST", f"/workspaces/{ws}/invitations", owner, {"kind": "link", "role": role}
        )
        await self.ok("POST", "/invitations/accept", who, {"token": invited["token"]})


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
    other: Person  # a second member
    viewer: Person
    outsider: Person

    @property
    def path(self) -> str:
        return f"/workspaces/{self.ws}"

    @property
    def id(self) -> uuid.UUID:
        return uuid.UUID(self.ws)


@pytest.fixture
async def team(api: Api) -> Team:
    owner = await api.person("Owner")
    ws = (await api.ok("POST", "/workspaces", owner, {"name": "Flat 4B"}))["id"]
    people = {}
    for role, name in (
        ("admin", "Admin"),
        ("member", "Member"),
        ("other", "Other"),
        ("viewer", "Viewer"),
    ):
        people[role] = await api.person(name)
        await api.join(ws, owner, people[role], "member" if role == "other" else role)
    return Team(ws, owner, *people.values(), await api.person("Outsider"))


async def create_group(api: Api, team: Team, who: Person, name: str = "Trip") -> str:
    created = await api.ok("POST", f"{team.path}/groups", who, {"name": name})
    return str(created["id"])


async def add(api: Api, team: Team, group: str, by: Person, *people: Person) -> None:
    for who in people:
        await api.ok(
            "POST", f"{team.path}/groups/{group}/participants", by, {"user_id": str(who.id)}
        )


def codes(*responses: httpx2.Response) -> list[tuple[int, str]]:
    return [(r.status_code, r.json()["code"]) for r in responses]


async def owe(app_sessions: Sessions, team: Team, group: str, debtor: Person) -> None:
    """The owner pays 20.00, shared equally with ``debtor``, who then owes 10.00."""
    pkr = "PKR"
    draft = ExpenseDraft(
        title="Dinner",
        amount=Money(2000, pkr),
        category_id=FOOD,
        expense_date=date(2026, 12, 18),
        split_method=SplitMethod.EXACT,
        payers={team.owner.id: Money(2000, pkr)},
        participants=[
            Participant(team.owner.id, exact=Money(1000, pkr)),
            Participant(debtor.id, exact=Money(1000, pkr)),
        ],
    )
    context = TenantContext(user_id=team.owner.id, workspace_id=team.id)
    async with tenant_session(app_sessions, context) as session:
        await post_expense(session, team.id, uuid.UUID(group), draft)


# ---------------------------------------------------------------- groups


async def test_members_create_groups_and_become_their_manager(api: Api, team: Team) -> None:
    created = await api.call(
        "POST", f"{team.path}/groups", team.member, {"name": "  Hunza trip ", "description": ""}
    )
    assert created.status_code == 201, created.text
    group = created.json()
    assert (group["name"], group["description"], group["status"]) == ("Hunza trip", None, "active")
    assert (group["created_by"], group["is_manager"], group["version"]) == (
        str(team.member.id),
        True,
        1,
    )
    listed = await api.ok("GET", f"{team.path}/groups", team.member)
    assert [g["id"] for g in listed["items"]] == [group["id"]]
    assert listed["next_offset"] is None

    participants = await api.ok(
        "GET", f"{team.path}/groups/{group['id']}/participants", team.member
    )
    assert [(p["user_id"], p["role"], p["status"]) for p in participants["items"]] == [
        (str(team.member.id), "manager", "active")
    ]
    for who in (team.owner, team.admin):
        await create_group(api, team, who)

    viewer = await api.call("POST", f"{team.path}/groups", team.viewer, {"name": "Mine"})
    assert codes(viewer) == [(403, "forbidden")]


async def test_group_input_is_checked(api: Api, team: Team) -> None:
    group = await create_group(api, team, team.member)
    for body in (
        {"name": ""},
        {"name": "   "},
        {"name": "x" * 81},
        {"name": "Trip", "description": "x" * 501},
        {"name": "Bad\x00name"},
        {"name": "Trip", "workspace_id": str(uuid.uuid4())},
        {"name": "Trip", "created_by": str(team.owner.id)},
    ):
        response = await api.call("POST", f"{team.path}/groups", team.member, body)
        assert response.status_code == 422, body
    for body in ({}, {"name": None}, {"status": "archived"}, {"version": 9}, {"name": ""}):
        response = await api.call("PATCH", f"{team.path}/groups/{group}", team.member, body)
        assert response.status_code == 422, body
    for params in ({"limit": 0}, {"limit": 201}, {"offset": -1}):
        response = await api.call("GET", f"{team.path}/groups", team.member, **params)
        assert response.status_code == 422, params


async def test_groups_are_private_to_their_participants(api: Api, team: Team) -> None:
    group = await create_group(api, team, team.member)
    unknown = uuid.uuid4()
    paths = [
        ("GET", "", None),
        ("PATCH", "", {"name": "Mine"}),
        ("POST", "/archive", None),
        ("GET", "/participants", None),
        ("POST", "/participants", {"user_id": str(team.other.id)}),
        ("DELETE", f"/participants/{team.member.id}", None),
        ("POST", "/leave", None),
        ("GET", "/balances", None),
    ]
    # Workspace members who do not take part, Owner and Admin included, get the
    # same answer as for a group that does not exist; outsiders get the
    # workspace's 404.
    for who in (team.owner, team.admin, team.other, team.viewer, team.outsider):
        for method, suffix, body in paths:
            theirs = await api.call(method, f"{team.path}/groups/{group}{suffix}", who, body)
            nothing = await api.call(method, f"{team.path}/groups/{unknown}{suffix}", who, body)
            assert theirs.status_code == nothing.status_code == 404, (who.name, method, suffix)
            assert problem(theirs) == problem(nothing)
        listed = await api.call("GET", f"{team.path}/groups", who)
        if who is team.outsider:
            assert listed.status_code == 404
        else:
            assert listed.json()["items"] == []


async def test_owner_and_admin_read_every_group_with_oversight_only(
    api: Api, team: Team, app_sessions: Sessions
) -> None:
    group = await create_group(api, team, team.member)
    await add(api, team, group, team.member, team.other)
    base = f"{team.path}/groups/{group}"
    for who in (team.owner, team.admin):
        listed = await api.ok("GET", f"{team.path}/groups", who, oversight="true")
        assert [(g["id"], g["is_manager"]) for g in listed["items"]] == [(group, False)]
        assert (await api.ok("GET", base, who, oversight="true"))["id"] == group
        people = await api.ok("GET", f"{base}/participants", who, oversight="true")
        assert {p["user_id"] for p in people["items"]} == {str(team.member.id), str(team.other.id)}
        balances = await api.ok("GET", f"{base}/balances", who, oversight="true")
        assert {b["net"] for b in balances["items"]} == {"0.00"}
        # Oversight is off unless asked for.
        assert (await api.call("GET", base, who)).status_code == 404
        # Oversight never writes, whatever the query says.
        writes = [
            await api.call("PATCH", base, who, {"name": "Mine"}, oversight="true"),
            await api.call("POST", f"{base}/archive", who, oversight="true"),
            await api.call(
                "POST", f"{base}/participants", who, {"user_id": str(who.id)}, oversight="true"
            ),
            await api.call("DELETE", f"{base}/participants/{team.other.id}", who, oversight="true"),
            await api.call("POST", f"{base}/leave", who, oversight="true"),
        ]
        assert [r.status_code for r in writes] == [404] * len(writes)
    for who in (team.member, team.other, team.viewer):
        for path in (f"{team.path}/groups", base, f"{base}/participants", f"{base}/balances"):
            refused = await api.call("GET", path, who, oversight="true")
            assert codes(refused) == [(403, "forbidden")], (who.name, path)
    # Nothing changed.
    still = await api.ok("GET", base, team.member)
    assert (still["name"], still["status"], still["version"]) == ("Trip", "active", 1)
    async with tenant_session(
        app_sessions, TenantContext(user_id=team.member.id, workspace_id=team.id)
    ) as session:
        assert await ledger_balances(session, uuid.UUID(group)) == []


async def test_managers_rename_and_archive_and_others_cannot(api: Api, team: Team) -> None:
    group = await create_group(api, team, team.member)
    await add(api, team, group, team.member, team.admin, team.other, team.viewer)
    base = f"{team.path}/groups/{group}"
    for who in (team.other, team.viewer):
        refused = [
            await api.call("PATCH", base, who, {"name": "Mine"}),
            await api.call("POST", f"{base}/archive", who),
        ]
        assert codes(*refused) == [(403, "forbidden")] * 2
    renamed = await api.ok("PATCH", base, team.member, {"name": "Skardu", "description": "July"})
    assert (renamed["name"], renamed["description"], renamed["version"]) == ("Skardu", "July", 2)
    # An Admin who takes part manages the group too.
    cleared = await api.ok("PATCH", base, team.admin, {"description": None})
    assert (cleared["description"], cleared["version"]) == (None, 3)
    unchanged = await api.ok("PATCH", base, team.admin, {"name": "Skardu"})
    assert unchanged["version"] == 3

    archived = await api.ok("POST", f"{base}/archive", team.admin)
    assert (archived["status"], archived["version"]) == ("archived", 4)
    assert archived["archived_at"] is not None
    again = await api.ok("POST", f"{base}/archive", team.member)
    assert again["version"] == 4


async def test_archived_groups_are_read_only(api: Api, team: Team) -> None:
    group = await create_group(api, team, team.member)
    await add(api, team, group, team.member, team.other)
    base = f"{team.path}/groups/{group}"
    await api.ok("POST", f"{base}/archive", team.member)
    refused = [
        await api.call("PATCH", base, team.member, {"name": "New"}),
        await api.call(
            "POST", f"{base}/participants", team.member, {"user_id": str(team.admin.id)}
        ),
        await api.call("DELETE", f"{base}/participants/{team.other.id}", team.member),
        await api.call("POST", f"{base}/leave", team.other),
    ]
    assert codes(*refused) == [(409, "group_archived")] * len(refused)
    # Reading still works.
    assert (await api.ok("GET", base, team.other))["status"] == "archived"
    assert len((await api.ok("GET", f"{base}/participants", team.other))["items"]) == 2
    assert (await api.ok("GET", f"{base}/balances", team.other))["items"]


async def test_an_archived_workspace_refuses_every_group_write(api: Api, team: Team) -> None:
    group = await create_group(api, team, team.owner)
    await add(api, team, group, team.owner, team.member)
    base = f"{team.path}/groups/{group}"
    await api.ok("POST", f"{team.path}/archive", team.owner)
    refused = [
        await api.call("POST", f"{team.path}/groups", team.owner, {"name": "New"}),
        await api.call("PATCH", base, team.owner, {"name": "New"}),
        await api.call("POST", f"{base}/archive", team.owner),
        await api.call("POST", f"{base}/participants", team.owner, {"user_id": str(team.admin.id)}),
        await api.call("DELETE", f"{base}/participants/{team.member.id}", team.owner),
        await api.call("POST", f"{base}/leave", team.member),
        await api.call("POST", f"{team.path}/categories", team.owner, {"name": "Office"}),
    ]
    assert codes(*refused) == [(409, "workspace_archived")] * len(refused)
    assert (await api.ok("GET", base, team.member))["status"] == "active"
    assert (await api.ok("GET", f"{team.path}/categories", team.member))["items"]


async def test_groups_list_pages(api: Api, team: Team) -> None:
    made = [await create_group(api, team, team.member, f"Group {n}") for n in range(3)]
    first = await api.ok("GET", f"{team.path}/groups", team.member, limit=2)
    assert len(first["items"]) == 2
    assert first["next_offset"] == 2
    rest = await api.ok("GET", f"{team.path}/groups", team.member, limit=2, offset=2)
    assert rest["next_offset"] is None
    seen = [g["id"] for g in first["items"] + rest["items"]]
    assert seen == list(reversed(made))  # newest first


# ---------------------------------------------------------------- participants


async def test_participants_show_names_and_roles_but_no_emails(api: Api, team: Team) -> None:
    group = await create_group(api, team, team.member)
    await add(api, team, group, team.member, team.owner, team.admin, team.other, team.viewer)
    response = await api.call("GET", f"{team.path}/groups/{group}/participants", team.viewer)
    assert response.status_code == 200
    items = response.json()["items"]
    assert {(p["user_id"], p["display_name"], p["role"]) for p in items} == {
        (str(team.member.id), "Member", "manager"),
        (str(team.owner.id), "Owner", "manager"),
        (str(team.admin.id), "Admin", "manager"),
        (str(team.other.id), "Other", "member"),
        (str(team.viewer.id), "Viewer", "viewer"),
    }
    assert set(items[0]) == {"user_id", "display_name", "role", "status", "joined_at"}
    for who in (team.owner, team.admin, team.member, team.other, team.viewer):
        assert who.email not in response.text
    paged = await api.ok(
        "GET", f"{team.path}/groups/{group}/participants", team.viewer, limit=2, offset=4
    )
    assert (len(paged["items"]), paged["next_offset"]) == (1, None)


async def test_only_managers_add_and_only_workspace_members(api: Api, team: Team) -> None:
    group = await create_group(api, team, team.member)
    base = f"{team.path}/groups/{group}/participants"
    added = await api.call("POST", base, team.member, {"user_id": str(team.other.id)})
    assert added.status_code == 201
    assert (added.json()["user_id"], added.json()["role"]) == (str(team.other.id), "member")
    viewer = await api.ok("POST", base, team.member, {"user_id": str(team.viewer.id)})
    assert viewer["role"] == "viewer"

    refused = [
        await api.call("POST", base, team.other, {"user_id": str(team.admin.id)}),
        await api.call("POST", base, team.viewer, {"user_id": str(team.admin.id)}),
    ]
    assert codes(*refused) == [(403, "forbidden")] * 2
    not_members = [
        await api.call("POST", base, team.member, {"user_id": str(team.outsider.id)}),
        await api.call("POST", base, team.member, {"user_id": str(uuid.uuid4())}),
    ]
    assert codes(*not_members) == [(409, "not_workspace_member")] * 2
    twice = await api.call("POST", base, team.member, {"user_id": str(team.other.id)})
    assert codes(twice) == [(409, "already_participant")]
    for body in ({}, {"user_id": "nope"}, {"user_id": str(team.admin.id), "role": "manager"}):
        assert (await api.call("POST", base, team.member, body)).status_code == 422
    # A PATCH of a participant's role does not exist: roles are derived.
    patched = await api.call("PATCH", f"{base}/{team.other.id}", team.member, {"role": "manager"})
    assert patched.status_code == 405


async def test_managers_remove_others_and_can_bring_them_back(api: Api, team: Team) -> None:
    group = await create_group(api, team, team.member)
    await add(api, team, group, team.member, team.other, team.viewer)
    base = f"{team.path}/groups/{group}"
    refused = await api.call("DELETE", f"{base}/participants/{team.viewer.id}", team.other)
    assert codes(refused) == [(403, "forbidden")]
    self_removal = await api.call("DELETE", f"{base}/participants/{team.member.id}", team.member)
    assert codes(self_removal) == [(409, "remove_self")]
    missing = await api.call("DELETE", f"{base}/participants/{team.admin.id}", team.member)
    assert missing.status_code == 404

    removed = await api.call("DELETE", f"{base}/participants/{team.other.id}", team.member)
    assert removed.status_code == 204
    assert (await api.call("GET", base, team.other)).status_code == 404
    people = await api.ok("GET", f"{base}/participants", team.member)
    assert str(team.other.id) not in {p["user_id"] for p in people["items"]}
    again = await api.call("DELETE", f"{base}/participants/{team.other.id}", team.member)
    assert again.status_code == 404

    back = await api.ok(
        "POST", f"{base}/participants", team.member, {"user_id": str(team.other.id)}
    )
    assert back["status"] == "active"
    assert (await api.ok("GET", base, team.other))["id"] == group


async def test_anyone_leaves_and_the_last_manager_too(api: Api, team: Team) -> None:
    group = await create_group(api, team, team.member)
    await add(api, team, group, team.member, team.viewer)
    base = f"{team.path}/groups/{group}"
    assert (await api.call("POST", f"{base}/leave", team.viewer)).status_code == 204
    assert (await api.call("GET", base, team.viewer)).status_code == 404
    assert (await api.call("POST", f"{base}/leave", team.viewer)).status_code == 404
    # The creator is the last participant and manager, and may still leave (for now).
    assert (await api.call("POST", f"{base}/leave", team.member)).status_code == 204
    assert (await api.call("GET", base, team.member)).status_code == 404
    listed = await api.ok("GET", f"{team.path}/groups", team.owner, oversight="true")
    assert [g["id"] for g in listed["items"]] == [group]


async def test_open_balances_block_leaving_and_removal(
    api: Api, team: Team, app_sessions: Sessions
) -> None:
    group = await create_group(api, team, team.owner)
    await add(api, team, group, team.owner, team.member, team.other)
    await owe(app_sessions, team, group, team.member)
    base = f"{team.path}/groups/{group}"
    refused = [
        await api.call("POST", f"{base}/leave", team.member),
        await api.call("POST", f"{base}/leave", team.owner),
        await api.call("DELETE", f"{base}/participants/{team.member.id}", team.owner),
    ]
    assert codes(*refused) == [(409, "open_balances")] * len(refused)
    assert "10.00" not in refused[2].text
    # Someone with nothing owed either way still goes.
    assert (await api.call("POST", f"{base}/leave", team.other)).status_code == 204


async def test_balances_match_the_ledger_and_add_up_to_zero(
    api: Api, team: Team, app_sessions: Sessions
) -> None:
    group = await create_group(api, team, team.owner)
    await add(api, team, group, team.owner, team.member, team.other)
    await owe(app_sessions, team, group, team.member)
    await owe(app_sessions, team, group, team.other)
    response = await api.call("GET", f"{team.path}/groups/{group}/balances", team.other)
    assert response.status_code == 200
    body = response.json()
    assert body["currency"] == "PKR"
    shown = {(b["user_id"], b["display_name"], b["net"]) for b in body["items"]}
    assert shown == {
        (str(team.owner.id), "Owner", "20.00"),
        (str(team.member.id), "Member", "-10.00"),
        (str(team.other.id), "Other", "-10.00"),
    }
    assert sum(int(b["net"].replace(".", "")) for b in body["items"]) == 0
    async with tenant_session(
        app_sessions, TenantContext(user_id=team.other.id, workspace_id=team.id)
    ) as session:
        ledger = {b.user_id: b.net for b in await ledger_balances(session, uuid.UUID(group))}
    assert {str(u): n for u, n in ledger.items()} == {
        str(team.owner.id): 2000,
        str(team.member.id): -1000,
        str(team.other.id): -1000,
    }
    assert set(body["items"][0]) == {"user_id", "display_name", "net"}
    for who in (team.owner, team.member, team.other):
        assert who.email not in response.text


async def test_ids_from_other_workspaces_and_groups_are_not_found(api: Api, team: Team) -> None:
    group = await create_group(api, team, team.owner)
    await add(api, team, group, team.owner, team.member)
    # The owner's other workspace, where they also run a group.
    elsewhere = (await api.ok("POST", "/workspaces", team.owner, {"name": "Office"}))["id"]
    there = (
        await api.ok("POST", f"/workspaces/{elsewhere}/groups", team.owner, {"name": "Lunch"})
    )["id"]
    for ws, other_group in ((elsewhere, group), (team.ws, there)):
        for method, suffix, body in (
            ("GET", "", None),
            ("PATCH", "", {"name": "Mine"}),
            ("GET", "/participants", None),
            ("GET", "/balances", None),
            ("POST", "/archive", None),
        ):
            path = f"/workspaces/{ws}/groups/{other_group}{suffix}"
            assert (await api.call(method, path, team.owner, body)).status_code == 404
            path_oversight = await api.call(method, path, team.owner, body, oversight="true")
            assert path_oversight.status_code == 404
    # A participant of one group is not one of another.
    second = await create_group(api, team, team.owner, "Second")
    missing = await api.call(
        "DELETE", f"{team.path}/groups/{second}/participants/{team.member.id}", team.owner
    )
    assert missing.status_code == 404
    # Someone who is a member elsewhere only is not a member here.
    stranger = await api.call(
        "POST",
        f"/workspaces/{elsewhere}/groups/{there}/participants",
        team.owner,
        {"user_id": str(team.member.id)},
    )
    assert codes(stranger) == [(409, "not_workspace_member")]


# ---------------------------------------------------------------- categories


async def test_categories_list_the_system_set_then_the_workspace_s_own(
    api: Api, team: Team
) -> None:
    listed = await api.ok("GET", f"{team.path}/categories", team.viewer, limit=200)
    assert len(listed["items"]) == 12
    assert all(c["system"] for c in listed["items"])
    assert "Food & Dining" in {c["name"] for c in listed["items"]}
    assert set(listed["items"][0]) == {"id", "name", "icon", "color", "system"}

    created = await api.call(
        "POST",
        f"{team.path}/categories",
        team.member,
        {"name": "  Office supplies ", "icon": "briefcase", "color": "#12ab3c"},
    )
    assert created.status_code == 201, created.text
    body = created.json()
    assert (body["name"], body["icon"], body["color"], body["system"]) == (
        "Office supplies",
        "briefcase",
        "#12AB3C",
        False,
    )
    defaults = await api.ok("POST", f"{team.path}/categories", team.admin, {"name": "x" * 50})
    assert (defaults["icon"], defaults["color"]) == ("tag", "#64748B")
    listed = await api.ok("GET", f"{team.path}/categories", team.viewer, limit=200)
    names = [c["name"] for c in listed["items"]]
    assert names[12:] == ["Office supplies", "x" * 50]
    paged = await api.ok("GET", f"{team.path}/categories", team.viewer, limit=10, offset=10)
    assert (len(paged["items"]), paged["next_offset"]) == (4, None)

    # Another workspace does not see them.
    elsewhere = (await api.ok("POST", "/workspaces", team.owner, {"name": "Office"}))["id"]
    theirs = await api.ok("GET", f"/workspaces/{elsewhere}/categories", team.owner, limit=200)
    assert len(theirs["items"]) == 12
    outsider = await api.call("GET", f"{team.path}/categories", team.outsider)
    assert outsider.status_code == 404


async def test_only_contributors_add_categories_with_unique_names(api: Api, team: Team) -> None:
    path = f"{team.path}/categories"
    viewer = await api.call("POST", path, team.viewer, {"name": "Snacks"})
    assert codes(viewer) == [(403, "forbidden")]
    outsider = await api.call("POST", path, team.outsider, {"name": "Snacks"})
    assert outsider.status_code == 404
    await api.ok("POST", path, team.member, {"name": "Snacks"})
    taken = [
        await api.call("POST", path, team.owner, {"name": "snacks"}),
        await api.call("POST", path, team.owner, {"name": "food & dining"}),
    ]
    assert codes(*taken) == [(409, "category_exists")] * 2
    for body in (
        {"name": ""},
        {"name": "   "},
        {"name": "x" * 51},
        {"name": "Tea", "icon": "Bad Icon"},
        {"name": "Tea", "color": "red"},
        {"name": "Tea", "color": "#12345"},
        {"name": "Tea", "workspace_id": str(uuid.uuid4())},
        {"name": "Tea", "system": True},
    ):
        assert (await api.call("POST", path, team.member, body)).status_code == 422, body
