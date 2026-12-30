"""What a guest (an external participant: in one group by invitation, no member of
its workspace) does there through the API: read balances and debts, pay and be
paid, attach receipts and proof, and find the group again. And that this opens
nothing beyond that one group."""

import uuid
from typing import Any

import pytest
from sqlalchemy.ext.asyncio import AsyncEngine

from .helpers import Sessions
from .test_attachments_api import attach, attach_proof, detach, expense, ready, url_status
from .test_expenses_api import body
from .test_group_invitations_api import answer, api, invited_token, joined, preview, trip
from .test_groups_api import Api, Person, Team, add, codes, create_group, team
from .test_settlements_api import pay, payment, policy
from .test_uploads_api import Fakes, fakes
from .test_workspaces_api import verify

pytestmark = pytest.mark.integration

__all__ = ["api", "fakes", "team", "trip"]  # fixtures used by name

NO_STORE = "private, no-store"


async def record(
    api: Api, team: Team, group: str, payer: Person, *sharing: Person, amount: str = "300.00"
) -> dict[str, Any]:
    """An expense ``payer`` records for ``sharing``."""
    path = f"{team.path}/groups/{group}/expenses"
    recorded: dict[str, Any] = await api.ok(
        "POST", path, payer, body(payer, *sharing, amount=amount)
    )
    return recorded


async def shared(api: Api, who: Person) -> list[dict[str, Any]]:
    listed: list[dict[str, Any]] = (await api.ok("GET", "/me/shared-groups", who))["data"]
    return listed


# ---------------------------------------------------------------- balances and debts


async def test_a_guest_reads_the_groups_balances_and_their_own_debts(
    api: Api, team: Team, trip: str
) -> None:
    await joined(api, team, trip)
    guest = team.outsider
    await record(api, team, trip, team.member, team.member, guest, team.other)

    balances = await api.ok("GET", f"{team.path}/groups/{trip}/balances", guest)
    assert balances["currency"] == "PKR"
    assert {b["display_name"]: b["net"] for b in balances["items"]} == {
        "Member": "200.00",
        "Other": "-100.00",
        "Outsider": "-100.00",
    }
    assert balances == await api.ok("GET", f"{team.path}/groups/{trip}/balances", team.member)

    # Their own debts only, with both people named, for them and for the member.
    [mine] = (await api.ok("GET", f"{team.path}/debts", guest))["data"]
    assert mine["debtor"] == {
        "id": str(guest.id),
        "display_name": "Outsider",
        "avatar_id": None,
    }
    assert mine["creditor"] == {
        "id": str(team.member.id),
        "display_name": "Member",
        "avatar_id": None,
    }
    detail = await api.ok("GET", f"{team.path}/debts/{mine['id']}", guest)
    assert detail["outstanding"] == {"amount": "100.00", "currency": "PKR"}
    owed = (await api.ok("GET", f"{team.path}/debts", team.member, role="creditor"))["data"]
    assert {d["debtor"]["display_name"] for d in owed} == {"Other", "Outsider"}

    me = await api.ok("GET", f"{team.path}/balances/me", guest)
    assert (me["currency"], me["i_owe"], me["owed_to_me"], me["net"]) == (
        "PKR",
        "100.00",
        "0.00",
        "-100.00",
    )
    member = {"id": str(team.member.id), "display_name": "Member", "avatar_id": None}
    assert me["people"] == [{"person": member, "net": "-100.00"}]
    theirs = await api.ok("GET", f"{team.path}/balances/me", team.member)
    assert {p["person"]["display_name"] for p in theirs["people"]} == {"Other", "Outsider"}


async def test_a_guest_picks_a_category_previews_and_reads_an_expenses_history(
    api: Api, team: Team, trip: str
) -> None:
    await joined(api, team, trip)
    guest = team.outsider
    listed = await api.ok("GET", f"{team.path}/categories", guest)
    assert listed == await api.ok("GET", f"{team.path}/categories", team.member)
    assert listed["data"]
    draft = body(guest, guest, team.member)
    split = {k: draft[k] for k in ("amount", "payers", "split")}
    previewed = await api.ok(
        "POST", f"{team.path}/expenses/preview-split", guest, {"group_id": trip, **split}
    )
    assert [d["debtor_id"] for d in previewed["debts"]] == [str(team.member.id)]

    made = await record(api, team, trip, guest, guest, team.member)
    # Members see who added it, though a guest is no co-member of theirs.
    for who in (guest, team.member):
        seen = await api.ok("GET", f"{team.path}/expenses/{made['id']}", who)
        assert seen["created_by"]["display_name"] == "Outsider"
        history = await api.ok("GET", f"{team.path}/expenses/{made['id']}/history", who)
        assert [r["created_by"]["display_name"] for r in history["items"]] == ["Outsider"]


async def test_a_guest_filters_and_searches_only_their_groups_list(
    api: Api, team: Team, trip: str
) -> None:
    await joined(api, team, trip)
    guest = team.outsider
    made = await record(api, team, trip, guest, guest, team.member)
    await record(api, team, trip, team.member, team.member)
    path = f"{team.path}/groups/{trip}/expenses"
    found = await api.ok(
        "GET",
        path,
        guest,
        q="grocer",
        category_id=made["category"]["id"],
        paid_by=str(guest.id),
        involving_me="true",
        status="active",
        to=made["expense_date"],
        **{"from": made["expense_date"]},
    )
    assert [e["id"] for e in found["data"]] == [made["id"]]
    for params in ({}, {"q": "grocer"}, {"paid_by": str(guest.id)}):
        response = await api.call("GET", f"{team.path}/expenses", guest, **params)
        assert response.status_code == 404, params


# ---------------------------------------------------------------- payments


async def test_a_guest_pays_a_member_who_confirms(api: Api, team: Team, trip: str) -> None:
    await policy(api, team, "recipient_confirmation")
    await joined(api, team, trip)
    guest = team.outsider
    [debt] = (await record(api, team, trip, team.member, team.member, guest))["debts"]

    paid = await pay(api, team, guest, payment(debt, "100.00"))
    assert paid.status_code == 201, paid.text
    pending = paid.json()
    assert pending["status"] == "pending"
    assert pending["payer"]["display_name"] == "Outsider"
    assert pending["recipient"]["display_name"] == "Member"
    notices = await api.ok("GET", "/me/notifications", team.member)
    assert notices["data"][0]["category"] == "settlement_pending"
    assert notices["data"][0]["body"].startswith("Outsider says they paid you")

    path = f"{team.path}/settlements/{pending['id']}"
    assert codes(await api.call("POST", f"{path}/confirm", guest)) == [
        (403, "not_settlement_recipient")
    ]
    await api.ok("POST", f"{path}/confirm", team.member)
    told = await api.ok("GET", "/me/notifications", guest)
    assert told["data"][0]["category"] == "settlement_confirmed"
    detail = await api.ok("GET", path, guest)
    assert (detail["status"], len(detail["history"])) == ("completed", 2)

    # They change their mind about the rest, then settle it and leave.
    second = (await pay(api, team, guest, payment(debt, "50.00"))).json()
    cancelled = await api.ok("POST", f"{team.path}/settlements/{second['id']}/cancel", guest)
    assert cancelled["status"] == "cancelled"
    leave = f"{team.path}/groups/{trip}/leave"
    assert codes(await api.call("POST", leave, guest)) == [(409, "open_balances")]
    last = (await pay(api, team, guest, payment(debt, "50.00"))).json()
    await api.ok("POST", f"{team.path}/settlements/{last['id']}/confirm", team.member)
    assert (await api.call("POST", leave, guest)).status_code == 204


async def test_a_guest_who_is_owed_confirms_rejects_and_records(
    api: Api, team: Team, trip: str
) -> None:
    await policy(api, team, "recipient_confirmation")
    await joined(api, team, trip)
    guest = team.outsider
    [debt] = (await record(api, team, trip, guest, guest, team.member))["debts"]
    first = (await pay(api, team, team.member, payment(debt, "50.00"))).json()
    assert first["recipient"]["display_name"] == "Outsider"
    listed = await api.ok("GET", f"{team.path}/settlements", guest, status="pending")
    assert [s["id"] for s in listed["data"]] == [first["id"]]
    rejected = await api.ok(
        "POST", f"{team.path}/settlements/{first['id']}/reject", guest, {"note": "Not seen"}
    )
    assert rejected["status"] == "rejected"
    second = (await pay(api, team, team.member, payment(debt, "50.00"))).json()
    confirmed = await api.ok("POST", f"{team.path}/settlements/{second['id']}/confirm", guest)
    assert confirmed["status"] == "completed"
    # Cash in hand completes at once.
    cash = await pay(api, team, guest, payment(debt, "100.00", method="cash"))
    assert (cash.status_code, cash.json()["status"]) == (201, "completed")
    [settled] = (await api.ok("GET", f"{team.path}/debts", guest, status="settled"))["data"]
    assert settled["id"] == debt["id"]


async def test_a_guest_records_no_payment_between_others_and_writes_nothing_off(
    api: Api, team: Team, trip: str
) -> None:
    await joined(api, team, trip)
    [debt] = (await record(api, team, trip, team.member, team.member, team.other))["debts"]
    refused = await pay(api, team, team.outsider, payment(debt, "10.00"))
    assert codes(refused) == [(403, "forbidden")]
    write_off = await api.call("POST", f"{team.path}/debts/{debt['id']}/write-off", team.outsider)
    assert codes(write_off) == [(404, "not_found")]


async def test_a_guest_attaches_receipts_and_payment_proof(
    api: Api, team: Team, trip: str, fakes: Fakes, app_sessions: Sessions
) -> None:
    await joined(api, team, trip)
    guest = team.outsider
    spent = await expense(api, team, trip, guest, guest, team.member)
    receipt = await ready(api, team, fakes, app_sessions, guest)
    assert (await attach(api, team, guest, spent, receipt)).status_code == 201
    assert await url_status(api, team, team.member, receipt) == 200
    assert (await detach(api, team, guest, spent, receipt)).status_code == 204
    # Someone else's receipt stays where it is.
    members = await ready(api, team, fakes, app_sessions, team.member)
    assert (await attach(api, team, team.member, spent, members)).status_code == 201
    assert codes(await detach(api, team, guest, spent, members)) == [(403, "forbidden")]

    [debt] = (await record(api, team, trip, team.member, team.member, guest))["debts"]
    paid = (await pay(api, team, guest, payment(debt, "150.00"))).json()
    proof = await ready(api, team, fakes, app_sessions, guest, purpose="settlement_proof")
    assert (await attach_proof(api, team, guest, paid["id"], proof)).status_code == 201
    for who in (guest, team.member):
        assert await url_status(api, team, who, proof) == 200
        shown = await api.ok("GET", f"{team.path}/settlements/{paid['id']}", who)
        assert [a["file_id"] for a in shown["attachments"]] == [proof]


# ---------------------------------------------------------------- only that group


async def test_a_returning_member_sees_nothing_of_their_other_groups(
    api: Api, team: Team, trip: str, seed: AsyncEngine
) -> None:
    """``other`` settled a debt in another group as a member, left the workspace and
    came back as a guest of the trip: their old debt and payment stay out of sight."""
    old = await create_group(api, team, team.member, "Old")
    await add(api, team, old, team.member, team.other)
    [debt] = (await record(api, team, old, team.member, team.member, team.other))["debts"]
    paid = (await pay(api, team, team.other, payment(debt, "150.00"))).json()
    await api.ok("POST", f"{team.path}/leave", team.other)
    await verify(seed, team.other)
    token = await invited_token(api, team, trip, team.member, team.other)
    assert (await answer(api, "accept", team.other, token)).status_code == 200

    guest = team.other
    for path in ("debts", f"debts?group_id={old}", "settlements", f"settlements?group_id={old}"):
        assert (await api.ok("GET", f"{team.path}/{path}", guest))["data"] == [], path
    assert (await api.ok("GET", f"{team.path}/balances/me", guest))["people"] == []
    for path in (f"debts/{debt['id']}", f"settlements/{paid['id']}", f"groups/{old}/balances"):
        assert (await api.call("GET", f"{team.path}/{path}", guest)).status_code == 404, path
    assert [g["group_id"] for g in await shared(api, guest)] == [trip]


async def test_someone_who_left_the_group_reaches_nothing(api: Api, team: Team, trip: str) -> None:
    await joined(api, team, trip)
    guest = team.outsider
    assert len(await shared(api, guest)) == 1
    await api.ok("POST", f"{team.path}/groups/{trip}/leave", guest)
    assert await shared(api, guest) == []
    for path in (
        f"groups/{trip}/balances",
        "debts",
        "balances/me",
        "settlements",
        "categories",
    ):
        found = await api.call("GET", f"{team.path}/{path}", guest)
        assert codes(found) == [(404, "not_found")], path
    ask = {"purpose": "expense_receipt", "content_type": "image/png", "size_bytes": 10}
    assert codes(await api.call("POST", f"{team.path}/uploads", guest, ask)) == [(404, "not_found")]


async def test_a_guest_never_reads_with_oversight(api: Api, team: Team, trip: str) -> None:
    await joined(api, team, trip)
    for path in (f"groups/{trip}/balances", "settlements", f"debts/{uuid.uuid4()}"):
        refused = await api.call("GET", f"{team.path}/{path}", team.outsider, oversight="true")
        assert refused.status_code == 403, path


# ---------------------------------------------------------------- shared with me


async def test_shared_groups_lists_a_guests_groups_with_their_balance(
    api: Api, team: Team, trip: str
) -> None:
    assert await shared(api, team.outsider) == []
    await joined(api, team, trip)
    await record(api, team, trip, team.member, team.member, team.outsider)
    response = await api.call("GET", "/me/shared-groups", team.outsider)
    assert response.headers["cache-control"] == NO_STORE
    assert response.json()["next_cursor"] is None
    [found] = response.json()["data"]
    assert {k: v for k, v in found.items() if k != "joined_at"} == {
        "workspace_id": team.ws,
        "workspace_name": "Flat 4B",
        "workspace_status": "active",
        "currency": "PKR",
        "settlement_policy": "automatic",
        "group_id": trip,
        "group_name": "Trip",
        "group_status": "active",
        "shared_by": "Member",
        "net": "-150.00",
    }
    # Members find their groups in the workspace, not here.
    for who in (team.member, team.other, team.owner):
        assert await shared(api, who) == []
    assert (await api.http.get("/api/v1/me/shared-groups")).status_code == 401
    # A guest who becomes a member finds it there too.
    await api.join(team.ws, team.owner, team.outsider, "member")
    assert await shared(api, team.outsider) == []


# ---------------------------------------------------------------- personal workspaces


async def test_a_guest_joins_a_personal_workspaces_group_and_settles_up(
    api: Api, team: Team, seed: AsyncEngine
) -> None:
    host, guest = team.member, team.outsider
    await verify(seed, guest)
    [home] = [
        w for w in (await api.ok("GET", "/workspaces", host))["data"] if w["type"] == "personal"
    ]
    # The same helpers, in the host's personal workspace.
    mine = Team(home["id"], host, host, host, host, host, guest)
    group = await create_group(api, mine, host, "Dinner")
    token = await invited_token(api, mine, group, host, guest)
    # Every personal workspace is called "Personal": the guest is told whose it is.
    shown = (await preview(api, token)).json()
    assert (shown["group_name"], shown["workspace_name"]) == (
        "Dinner",
        "Member's personal workspace",
    )
    assert (await answer(api, "accept", guest, token)).status_code == 200

    [found] = await shared(api, guest)
    assert (found["group_name"], found["workspace_id"]) == ("Dinner", home["id"])
    assert (found["workspace_name"], found["shared_by"]) == (
        "Member's personal workspace",
        "Member",
    )
    [debt] = (await record(api, mine, group, host, host, guest))["debts"]
    assert (await pay(api, mine, guest, payment(debt, "150.00"))).status_code == 201
    assert (await shared(api, guest))[0]["net"] == "0.00"

    # Still nobody else's workspace: no members, no workspace invitations.
    refused = await api.call(
        "POST", f"{mine.path}/invitations", host, {"kind": "link", "role": "member", "max_uses": 1}
    )
    assert refused.status_code == 409
    for path in ("", "/members", "/groups", "/dashboard"):
        closed = await api.call("GET", f"{mine.path}{path}", guest)
        assert codes(closed) == [(404, "not_found")], path
    # The host removes them again.
    removed = await api.call("DELETE", f"{mine.path}/groups/{group}/participants/{guest.id}", host)
    assert removed.status_code == 204
    assert await shared(api, guest) == []


# ---------------------------------------------------------------- activity


async def test_activity_names_a_guest_until_they_leave(api: Api, team: Team) -> None:
    """The people in the group see who a guest is wherever activity is listed."""
    group = await create_group(api, team, team.member, "Trip")
    await add(api, team, group, team.member, team.owner)
    await joined(api, team, group)
    guest = team.outsider
    path = f"{team.path}/groups/{group}/expenses"
    added = await api.ok("POST", path, guest, body(guest, guest, amount="50.00"))
    named = {"id": str(guest.id), "display_name": "Outsider"}
    lists = [
        (team.owner, f"{team.path}/audit-events"),
        (team.owner, f"{team.path}/groups/{group}/activity"),
        (team.member, f"{team.path}/groups/{group}/activity"),
        (guest, f"{team.path}/groups/{group}/activity"),
        (team.member, "/me/activity"),
    ]

    async def actor(who: Person, listed: str) -> dict[str, Any]:
        events = (await api.ok("GET", listed, who))["data"]
        [event] = [e for e in events if e["entity_id"] == added["id"]]
        found: dict[str, Any] = event["actor"]
        return found

    for who, listed in lists:
        assert await actor(who, listed) == named, listed
    # The member's own activity is named to the guest too.
    events = (await api.ok("GET", f"{team.path}/groups/{group}/activity", guest))["data"]
    assert {e["actor"]["display_name"] for e in events} == {"Member", "Outsider"}

    # Once they have left they are no longer shown, as in the rest of the group.
    await api.ok("POST", f"{team.path}/groups/{group}/leave", guest)
    assert await actor(team.owner, f"{team.path}/audit-events") == {**named, "display_name": None}
