"""Debts, balances and write-offs through the API, against the real database."""

import uuid
from typing import Any

import pytest

from .test_expenses_api import body, post, trip
from .test_groups_api import Api, Team, add, api, codes, create_group, team
from .test_settlements_api import owing, pay, payment, policy

pytestmark = pytest.mark.integration

__all__ = ["api", "team"]  # fixtures used by name


async def edit(api: Api, team: Team, expense_id: str, json: dict[str, Any]) -> None:
    response = await api.http.put(
        f"/api/v1{team.path}/expenses/{expense_id}",
        json={**json, "reason": "fix the amount"},
        headers={**team.member.headers, "If-Match": '"1"'},
    )
    assert response.status_code == 200, response.text


async def test_people_list_only_their_own_debts(api: Api, team: Team) -> None:
    group, debt = await owing(api, team)
    mine = await api.call("GET", f"{team.path}/debts", team.member)
    assert mine.status_code == 200, mine.text
    assert mine.headers["cache-control"] == "private, no-store"
    [listed] = mine.json()["data"]
    assert listed["id"] == debt["id"]
    assert listed["group_id"] == group
    assert listed["expense_title"] == "Groceries"
    assert listed["debtor"] == {
        "id": str(team.other.id),
        "display_name": "Other",
        "avatar_id": None,
    }
    assert listed["creditor"]["id"] == str(team.member.id)
    assert listed["original"] == {"amount": "150.00", "currency": "PKR"}
    assert listed["outstanding"] == {"amount": "150.00", "currency": "PKR"}
    assert listed["status"] == "open"
    assert [d["id"] for d in (await api.ok("GET", f"{team.path}/debts", team.other))["data"]] == [
        debt["id"]
    ]
    # The owner is in the group but is on neither side of the debt.
    assert (await api.ok("GET", f"{team.path}/debts", team.owner))["data"] == []
    assert (await api.call("GET", f"{team.path}/debts", team.outsider)).status_code == 404


async def test_filters_narrow_the_list(api: Api, team: Team) -> None:
    group, debt = await owing(api, team)
    # A second debt the other way round: the member now owes the other person.
    created = await post(
        api, team, group, team.other, body(team.other, team.other, team.member, amount="40.00")
    )
    [back] = created.json()["debts"]
    path = f"{team.path}/debts"

    async def ids(**params: Any) -> list[str]:
        return [d["id"] for d in (await api.ok("GET", path, team.member, **params))["data"]]

    assert set(await ids()) == {debt["id"], back["id"]}
    assert await ids(role="creditor") == [debt["id"]]
    assert await ids(role="debtor") == [back["id"]]
    assert set(await ids(counterparty_id=str(team.other.id))) == {debt["id"], back["id"]}
    assert await ids(counterparty_id=str(team.owner.id)) == []
    assert await ids(group_id=str(uuid.uuid4())) == []
    assert await ids(status="settled") == []
    paged = await api.ok("GET", path, team.member, limit=1)
    rest = await api.ok("GET", path, team.member, limit=1, cursor=paged["next_cursor"])
    assert [d["id"] for d in paged["data"] + rest["data"]] == await ids()
    assert rest["next_cursor"] is None
    for bad in ({"role": "judge"}, {"status": "lost"}, {"limit": 0}, {"limit": 101}):
        assert (await api.call("GET", path, team.member, **bad)).status_code == 422
    stale = await api.call("GET", path, team.member, cursor="W10")
    assert codes(stale) == [(400, "invalid_cursor")]


async def test_superseded_debts_are_hidden_unless_asked_for(api: Api, team: Team) -> None:
    _, debt = await owing(api, team)
    [shown] = (await api.ok("GET", f"{team.path}/debts", team.member))["data"]
    await edit(
        api, team, shown["expense_id"], body(team.member, team.member, team.other, amount="200.00")
    )
    listed = await api.ok("GET", f"{team.path}/debts", team.member)
    [current] = listed["data"]
    assert current["id"] != debt["id"]
    assert current["outstanding"]["amount"] == "100.00"
    old = await api.ok("GET", f"{team.path}/debts", team.member, status="superseded")
    assert [d["id"] for d in old["data"]] == [debt["id"]]


async def test_a_debt_shows_its_ledger_and_payments(api: Api, team: Team) -> None:
    _, debt = await owing(api, team)
    paid = (await pay(api, team, team.other, payment(debt, "50.00"))).json()
    path = f"{team.path}/debts/{debt['id']}"
    detail = await api.call("GET", path, team.other)
    assert detail.status_code == 200, detail.text
    assert detail.headers["cache-control"] == "private, no-store"
    found = detail.json()
    assert found["status"] == "partially_settled"
    assert found["outstanding"]["amount"] == "100.00"
    assert [(e["entry_type"], e["amount"], e["outstanding_after"]) for e in found["entries"]] == [
        ("origination", "150.00", "150.00"),
        ("settlement", "-50.00", "100.00"),
    ]
    assert found["entries"][1]["settlement_id"] == paid["id"]
    assert [(s["id"], s["amount"], s["status"]) for s in found["settlements"]] == [
        (paid["id"], "50.00", "completed")
    ]
    # Anyone in the group reads it; Owners and Admins outside it need oversight.
    assert (await api.ok("GET", path, team.owner))["id"] == debt["id"]
    assert codes(await api.call("GET", path, team.admin)) == [(404, "debt_not_found")]
    assert (await api.ok("GET", path, team.admin, oversight="true"))["id"] == debt["id"]
    assert codes(await api.call("GET", path, team.viewer, oversight="true")) == [(403, "forbidden")]
    assert codes(await api.call("GET", f"{team.path}/debts/{uuid.uuid4()}", team.member)) == [
        (404, "debt_not_found")
    ]


async def test_debts_never_cross_workspaces(api: Api, team: Team) -> None:
    _, debt = await owing(api, team)
    elsewhere = (await api.ok("POST", "/workspaces", team.outsider, {"name": "Elsewhere"}))["id"]
    crossed = await api.call("GET", f"/workspaces/{elsewhere}/debts/{debt['id']}", team.outsider)
    assert codes(crossed) == [(404, "debt_not_found")]
    switched = {"oversight_enabled": True}
    await api.ok("PATCH", f"/workspaces/{elsewhere}", team.outsider, switched)
    oversight = await api.call(
        "GET", f"/workspaces/{elsewhere}/debts/{debt['id']}", team.outsider, oversight="true"
    )
    assert codes(oversight) == [(404, "debt_not_found")]
    assert (await api.ok("GET", f"/workspaces/{elsewhere}/debts", team.outsider))["data"] == []
    off = await api.call(
        "POST", f"/workspaces/{elsewhere}/debts/{debt['id']}/write-off", team.outsider
    )
    assert codes(off) == [(404, "debt_not_found")]
    assert (
        await api.call("GET", f"{team.path}/debts/{debt['id']}", team.outsider)
    ).status_code == 404


async def test_my_balances_add_up_per_person(api: Api, team: Team) -> None:
    group, _ = await owing(api, team)  # Other owes the member 150.00
    await post(
        api, team, group, team.other, body(team.other, team.other, team.member, amount="40.00")
    )  # the member owes Other 20.00, so net 130.00 with Other
    await post(
        api, team, group, team.owner, body(team.owner, team.owner, team.member, amount="60.00")
    )  # the member owes the owner 30.00
    # Totals add up each person's net, as people see it: owed 130.00, owing 30.00.
    response = await api.call("GET", f"{team.path}/balances/me", team.member)
    assert response.status_code == 200, response.text
    assert response.headers["cache-control"] == "private, no-store"
    found = response.json()
    assert (found["currency"], found["owed_to_me"], found["i_owe"], found["net"]) == (
        "PKR",
        "130.00",
        "30.00",
        "100.00",
    )
    nets = {p["person"]["id"]: p["net"] for p in found["people"]}
    assert nets == {str(team.other.id): "130.00", str(team.owner.id): "-30.00"}
    other = await api.ok("GET", f"{team.path}/balances/me", team.other)
    assert (other["owed_to_me"], other["i_owe"], other["net"]) == ("0.00", "130.00", "-130.00")
    empty = await api.ok("GET", f"{team.path}/balances/me", team.admin)
    assert (empty["owed_to_me"], empty["i_owe"], empty["net"], empty["people"]) == (
        "0.00",
        "0.00",
        "0.00",
        [],
    )


async def test_only_the_owner_writes_a_debt_off(api: Api, team: Team) -> None:
    _, debt = await owing(api, team)
    path = f"{team.path}/debts/{debt['id']}/write-off"
    for who in (team.member, team.other):
        assert codes(await api.call("POST", path, who)) == [(403, "forbidden")]
    # The admin is not in the group: the debt is out of sight altogether.
    assert codes(await api.call("POST", path, team.admin)) == [(404, "debt_not_found")]
    off = await api.call("POST", path, team.owner)
    assert off.status_code == 200, off.text
    assert off.headers["cache-control"] == "private, no-store"
    found = off.json()
    assert found["status"] == "written_off"
    assert found["outstanding"]["amount"] == "0.00"
    assert found["entries"][-1]["entry_type"] == "write_off"
    assert found["entries"][-1]["amount"] == "-150.00"
    assert found["entries"][-1]["actor_id"] == str(team.owner.id)
    assert codes(await api.call("POST", path, team.owner)) == [(409, "debt_not_open")]
    assert codes(await pay(api, team, team.other, payment(debt, "1.00"))) == [
        (409, "debt_not_open")
    ]


async def test_an_admin_with_oversight_still_cannot_write_off(api: Api, team: Team) -> None:
    _, debt = await owing(api, team)
    await api.ok("PATCH", f"{team.path}/members/{team.admin.id}", team.owner, {"role": "admin"})
    response = await api.http.post(
        f"/api/v1{team.path}/debts/{debt['id']}/write-off?oversight=true",
        headers=team.admin.headers,
    )
    assert codes(response) == [(404, "debt_not_found")]
    # Nor does oversight bring a group the Owner is not in into reach.
    flat = await create_group(api, team, team.member, name="Flat")
    await add(api, team, flat, team.member, team.other)
    created = await post(api, team, flat, team.member, body(team.member, team.member, team.other))
    [outside] = created.json()["debts"]
    response = await api.http.post(
        f"/api/v1{team.path}/debts/{outside['id']}/write-off?oversight=true",
        headers=team.owner.headers,
    )
    assert codes(response) == [(404, "debt_not_found")]


async def test_the_owner_outside_the_group_cannot_write_off(api: Api, team: Team) -> None:
    group = await create_group(api, team, team.member, name="Flat")
    await add(api, team, group, team.member, team.other)
    created = await post(api, team, group, team.member, body(team.member, team.member, team.other))
    [debt] = created.json()["debts"]
    response = await api.call("POST", f"{team.path}/debts/{debt['id']}/write-off", team.owner)
    assert codes(response) == [(404, "debt_not_found")]


async def test_the_owner_cannot_write_off_a_debt_they_owe(api: Api, team: Team) -> None:
    group = await trip(api, team)
    created = await post(api, team, group, team.member, body(team.member, team.member, team.owner))
    assert created.status_code == 201, created.text
    [debt] = created.json()["debts"]
    assert debt["debtor_id"] == str(team.owner.id)
    path = f"{team.path}/debts/{debt['id']}/write-off"
    response = await api.call("POST", path, team.owner)
    assert codes(response) == [(403, "forbidden")]
    found = await api.ok("GET", f"{team.path}/debts/{debt['id']}", team.owner)
    assert (found["status"], found["outstanding"]["amount"]) == ("open", "150.00")


async def test_the_owner_writes_off_a_debt_owed_to_them(api: Api, team: Team) -> None:
    group = await trip(api, team)
    created = await post(api, team, group, team.owner, body(team.owner, team.owner, team.member))
    assert created.status_code == 201, created.text
    [debt] = created.json()["debts"]
    assert debt["creditor_id"] == str(team.owner.id)
    off = await api.ok("POST", f"{team.path}/debts/{debt['id']}/write-off", team.owner)
    assert (off["status"], off["outstanding"]["amount"]) == ("written_off", "0.00")


async def test_no_write_off_while_a_payment_is_pending(api: Api, team: Team) -> None:
    await policy(api, team, "recipient_confirmation")
    _, debt = await owing(api, team)
    pending = (await pay(api, team, team.other, payment(debt, "10.00"))).json()
    path = f"{team.path}/debts/{debt['id']}/write-off"
    assert codes(await api.call("POST", path, team.owner)) == [(409, "pending_settlements_exist")]
    await api.ok("POST", f"{team.path}/settlements/{pending['id']}/reject", team.member)
    assert (await api.ok("POST", path, team.owner))["status"] == "written_off"


async def test_a_settled_debt_cannot_be_written_off(api: Api, team: Team) -> None:
    _, debt = await owing(api, team)
    assert (await pay(api, team, team.other, payment(debt, "150.00"))).status_code == 201
    path = f"{team.path}/debts/{debt['id']}/write-off"
    assert codes(await api.call("POST", path, team.owner)) == [(409, "debt_not_open")]
