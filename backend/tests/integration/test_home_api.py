"""GET /me/home and GET /me/activity: one person's money, groups, waiting payments and
activity across every workspace they are in, and nobody else's."""

import uuid
from typing import Any

import pytest
from sqlalchemy.ext.asyncio import AsyncEngine

from .test_expenses_api import body
from .test_group_invitations_api import answer, api, invited_token, joined, trip
from .test_groups_api import Api, Person, Team, codes, create_group, team
from .test_settlements_api import pay, payment, policy
from .test_workspaces_api import verify

pytestmark = pytest.mark.integration

__all__ = ["api", "team", "trip"]  # fixtures used by name

NO_STORE = "private, no-store"


async def spend(
    api: Api,
    path: str,
    group: str,
    payer: Person,
    *sharing: Person,
    amount: str = "300.00",
    currency: str = "PKR",
) -> dict[str, Any]:
    draft = body(payer, *sharing, amount=amount)
    draft["amount"]["currency"] = currency
    made: dict[str, Any] = await api.ok("POST", f"{path}/groups/{group}/expenses", payer, draft)
    return made


async def home(api: Api, who: Person) -> dict[str, Any]:
    found: dict[str, Any] = await api.ok("GET", "/me/home", who)
    return found


async def second_workspace(
    api: Api, owner: Person, *others: Person, currency: str = "PKR"
) -> tuple[str, str]:
    """Another workspace with everyone in one group: its path and the group's id."""
    made = await api.ok("POST", "/workspaces", owner, {"name": "Office", "base_currency": currency})
    path = f"/workspaces/{made['id']}"
    for person in others:
        await api.join(made["id"], owner, person, "member")
    group = (await api.ok("POST", f"{path}/groups", owner, {"name": "Lunch"}))["id"]
    for person in others:
        await api.ok(
            "POST", f"{path}/groups/{group}/participants", owner, {"user_id": str(person.id)}
        )
    return path, group


async def test_totals_add_up_across_workspaces_and_never_mix_currencies(
    api: Api, team: Team, trip: str
) -> None:
    me, other = team.member, team.other
    await spend(api, team.path, trip, me, me, other)  # other owes me 150
    path, lunch = await second_workspace(api, me, other)
    await spend(api, path, lunch, other, me, other, amount="100.00")  # I owe 50
    dollars, taxi = await second_workspace(api, me, other, currency="USD")
    await spend(api, dollars, taxi, other, me, other, amount="20.00", currency="USD")

    assert (await home(api, me))["totals"] == [
        {"currency": "PKR", "owed_to_me": "150.00", "i_owe": "50.00", "net": "100.00"},
        {"currency": "USD", "owed_to_me": "0.00", "i_owe": "10.00", "net": "-10.00"},
    ]


async def test_groups_of_every_workspace_come_with_my_net_and_the_latest_used_first(
    api: Api, team: Team, trip: str
) -> None:
    me, other = team.member, team.other
    path, lunch = await second_workspace(api, me, other)
    await spend(api, team.path, trip, me, me, other)

    answered = await api.call("GET", "/me/home", me)
    assert answered.headers["cache-control"] == NO_STORE
    groups = answered.json()["groups"]
    assert [(g["group_name"], g["workspace_name"], g["net"]) for g in groups] == [
        ("Trip", "Flat 4B", "150.00"),
        ("Lunch", "Office", "0.00"),
    ]
    first = groups[0]
    assert (first["group_id"], first["workspace_id"]) == (trip, team.ws)
    assert (first["group_status"], first["workspace_status"]) == ("active", "active")
    assert (first["currency"], first["role"], first["shared_by"]) == ("PKR", "member", None)
    assert first["image_id"] is None

    await spend(api, path, lunch, other, me, other, amount="10.00")
    assert [g["group_name"] for g in (await home(api, me))["groups"]] == ["Lunch", "Trip"]


async def test_owners_see_only_the_groups_they_are_in(api: Api, team: Team, trip: str) -> None:
    """Oversight is on in this workspace, and home still leaves the group out."""
    assert (await home(api, team.owner))["groups"] == []
    assert (await home(api, team.outsider))["groups"] == []


async def test_a_guest_finds_their_group_and_who_shared_it(api: Api, team: Team, trip: str) -> None:
    await joined(api, team, trip)
    await spend(api, team.path, trip, team.member, team.member, team.outsider)
    found = await home(api, team.outsider)
    [group] = found["groups"]
    assert (group["group_id"], group["role"]) == (trip, "external")
    assert (group["shared_by"], group["net"]) == ("Member", "-150.00")
    assert found["totals"] == [
        {"currency": "PKR", "owed_to_me": "0.00", "i_owe": "150.00", "net": "-150.00"}
    ]


async def test_a_guest_of_two_groups_in_one_workspace_is_counted_once(
    api: Api, team: Team, trip: str, seed: AsyncEngine
) -> None:
    await joined(api, team, trip)
    second = await create_group(api, team, team.member, "Dinner")
    await verify(seed, team.outsider)
    token = await invited_token(api, team, second, team.member, team.outsider)
    assert (await answer(api, "accept", team.outsider, token)).status_code == 200
    await spend(api, team.path, trip, team.member, team.member, team.outsider)
    found = await home(api, team.outsider)
    assert [g["group_name"] for g in found["groups"]] == ["Trip", "Dinner"]
    assert [t["i_owe"] for t in found["totals"]] == ["150.00"]


async def test_payments_waiting_for_me_come_newest_first_until_answered(
    api: Api, team: Team, trip: str
) -> None:
    await policy(api, team, "recipient_confirmation")
    me, other = team.member, team.other
    [debt] = (await spend(api, team.path, trip, me, me, other))["debts"]
    first = (await pay(api, team, other, payment(debt, "100.00"))).json()
    second = (await pay(api, team, other, payment(debt, "50.00"))).json()

    waiting = (await home(api, me))["waiting"]
    assert [w["settlement_id"] for w in waiting] == [second["id"], first["id"]]
    assert waiting[1]["payer"] == {
        "id": str(other.id),
        "display_name": "Other",
        "avatar_id": None,
    }
    assert waiting[1]["amount"] == {"amount": "100.00", "currency": "PKR"}
    assert (waiting[1]["group_name"], waiting[1]["workspace_id"]) == ("Trip", team.ws)
    # A Viewer is asked too: they confirm what they are paid like anyone else.
    await api.ok("PATCH", f"{team.path}/members/{me.id}", team.owner, {"role": "viewer"})
    assert len((await home(api, me))["waiting"]) == 2
    # Only the person being paid is asked.
    assert (await home(api, other))["waiting"] == []

    await api.ok("POST", f"{team.path}/settlements/{first['id']}/confirm", me)
    assert [w["settlement_id"] for w in (await home(api, me))["waiting"]] == [second["id"]]


async def test_an_archived_group_is_listed_as_archived(api: Api, team: Team, trip: str) -> None:
    """It can only be archived settled, so it has no net and nothing waiting."""
    await api.ok("POST", f"{team.path}/groups/{trip}/archive", team.member)
    found = await home(api, team.member)
    assert found["waiting"] == []
    assert [(g["group_status"], g["net"]) for g in found["groups"]] == [("archived", "0.00")]


async def test_someone_new_has_an_empty_home(api: Api) -> None:
    assert await home(api, await api.person("New")) == {
        "totals": [],
        "waiting": [],
        "groups": [],
    }


async def test_activity_runs_across_workspaces_newest_first_a_page_at_a_time(
    api: Api, team: Team, trip: str
) -> None:
    me, other = team.member, team.other
    path, lunch = await second_workspace(api, me, other)
    await spend(api, team.path, trip, me, me, other)
    await spend(api, path, lunch, other, me, other)
    await spend(api, team.path, trip, other, me, other)

    whole = await api.ok("GET", "/me/activity", me, limit=100)
    assert whole["next_cursor"] is None
    items = whole["data"]
    assert [i["group_name"] for i in items[:3]] == ["Trip", "Lunch", "Trip"]
    assert items[0]["workspace_id"] == team.ws
    assert items[0]["group_id"] == trip
    assert items[0]["actor"]["id"] == str(other.id)
    times = [i["created_at"] for i in items]
    assert times == sorted(times, reverse=True)

    seen, cursor = [], None
    while True:
        page = await api.ok(
            "GET", "/me/activity", me, limit=2, **({"cursor": cursor} if cursor else {})
        )
        assert len(page["data"]) <= 2
        seen += [i["id"] for i in page["data"]]
        cursor = page["next_cursor"]
        if cursor is None:
            break
    assert seen == [i["id"] for i in items]


async def test_activity_leaves_out_groups_i_am_not_in(api: Api, team: Team, trip: str) -> None:
    await spend(api, team.path, trip, team.member, team.member, team.other)
    for stranger in (team.owner, team.outsider):
        assert (await api.ok("GET", "/me/activity", stranger))["data"] == []


async def test_activity_refuses_a_cursor_it_did_not_give_out(api: Api, team: Team) -> None:
    refused = await api.call("GET", "/me/activity", team.member, cursor="nope")
    assert codes(refused) == [(400, "invalid_cursor")]


async def test_both_need_a_sign_in(api: Api) -> None:
    nobody = Person(uuid.uuid4(), "", "", "not-a-token")
    for path in ("/me/home", "/me/activity"):
        assert (await api.call("GET", path, nobody)).status_code == 401
