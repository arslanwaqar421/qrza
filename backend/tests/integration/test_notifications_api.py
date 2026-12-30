"""Notifications and notification preferences through the API, against the real database."""

import uuid
from decimal import Decimal
from typing import Any

import pytest

from qrza.modules.notifications.service import notifications as service

from .test_expenses_api import body, post, trip
from .test_groups_api import Api, Person, Team, add, api, codes, create_group, team
from .test_ownership_transfers_api import offer, respond
from .test_settlements_api import bills, owing, pay, pay_together, payment, policy, together

pytestmark = pytest.mark.integration

__all__ = ["api", "team"]  # fixtures used by name

INBOX = "/me/notifications"
PREFERENCES = "/me/notification-preferences"
CATEGORIES = [
    "expense_added",
    "expense_changed",
    "comment",
    "settlement_pending",
    "settlement_confirmed",
    "settlement_rejected",
    "invitation",
    "role_changed",
    "ownership_transfer",
    "security",
    "recurring_failed",
]


async def everything(api: Api, who: Person, **params: Any) -> list[dict[str, Any]]:
    response = await api.call("GET", INBOX, who, **params)
    assert response.status_code == 200, response.text
    assert response.headers["cache-control"] == "private, no-store"
    return list(response.json()["data"])


async def inbox(api: Api, who: Person, **params: Any) -> list[dict[str, Any]]:
    """The inbox without "added to a group", which setting up any group writes."""
    return [n for n in await everything(api, who, **params) if n["category"] != "invitation"]


async def unread(api: Api, who: Person) -> int:
    found = await api.ok("GET", f"{INBOX}/unread-count", who)
    assert found["more"] is False
    return int(found["count"])


def summary(items: list[dict[str, Any]]) -> list[tuple[str, str]]:
    return [(n["category"], n["body"]) for n in items]


def matrix(**changes: dict[str, bool]) -> dict[str, Any]:
    """The full matrix, everything on, with the given categories changed."""
    return {
        "items": [
            {
                "category": c,
                "channels": changes.get(c, {"in_app": True, "push": True, "email": True}),
            }
            for c in CATEGORIES
        ]
    }


async def test_an_expense_notifies_the_other_participants_not_the_actor(
    api: Api, team: Team
) -> None:
    group = await trip(api, team)  # the owner, member and other
    created = await post(api, team, group, team.member, body(team.member, team.member, team.other))
    assert created.status_code == 201, created.text
    expense = created.json()

    [note] = await inbox(api, team.other)
    assert (note["category"], note["title"]) == ("expense_added", "New expense")
    assert note["body"] == 'Member added "Groceries": PKR 300.00'
    assert (note["entity_type"], note["entity_id"]) == ("expense", expense["id"])
    assert (note["workspace_id"], note["data"]) == (
        team.ws,
        {"group_id": group, "actor_name": "Member"},
    )
    assert note["read_at"] is None
    # The actor, a group member not on the expense and people outside it hear nothing.
    for who in (team.member, team.owner, team.admin, team.outsider):
        assert await inbox(api, who) == []

    # An edit reaches those on the new or the replaced revision (the owner joins it).
    path = f"{team.path}/expenses/{expense['id']}"
    change = body(team.member, team.member, team.owner, amount="500.00", reason="Wrong total")
    edited = await api.http.put(
        f"/api/v1{path}", json=change, headers={**team.member.headers, "If-Match": '"1"'}
    )
    assert edited.status_code == 200, edited.text
    assert summary(await inbox(api, team.owner)) == [
        ("expense_changed", 'Member changed "Groceries": now PKR 500.00')
    ]
    assert [n["category"] for n in await inbox(api, team.other)] == [
        "expense_changed",
        "expense_added",
    ]
    assert await inbox(api, team.member) == []


def own_shares(*people: Person, each: str = "100.00") -> dict[str, Any]:
    """Each of ``people`` pays ``each`` and owes exactly that: nobody owes anybody."""
    total = f"{Decimal(each) * len(people):.2f}"
    return {
        **body(people[0], *people, amount=total),
        "payers": [{"user_id": str(p.id), "amount": each} for p in people],
        "split": {
            "method": "exact",
            "participants": [{"user_id": str(p.id), "amount": each} for p in people],
        },
    }


async def test_people_no_longer_in_the_group_hear_nothing(api: Api, team: Team) -> None:
    group = await trip(api, team)  # created by the owner, with the member and other
    created = await post(
        api, team, group, team.owner, own_shares(team.owner, team.member, team.other)
    )
    assert created.status_code == 201, created.text
    expense = created.json()
    assert [n["category"] for n in await inbox(api, team.member)] == ["expense_added"]
    assert [n["category"] for n in await inbox(api, team.other)] == ["expense_added"]

    base = f"{team.path}/groups/{group}"
    await api.ok("POST", f"{base}/leave", team.other)
    await api.ok("DELETE", f"{base}/participants/{team.member.id}", team.owner)

    # Both were on the revision this edit replaces, but neither is in the group now.
    path = f"/api/v1{team.path}/expenses/{expense['id']}"
    change = {**own_shares(team.owner, each="250.00"), "reason": "Only mine"}
    edited = await api.http.put(
        path, json=change, headers={**team.owner.headers, "If-Match": '"1"'}
    )
    assert edited.status_code == 200, edited.text
    reversed_ = await api.http.post(
        f"{path}/reverse",
        json={"reason": "Duplicate"},
        headers={**team.owner.headers, "If-Match": '"2"'},
    )
    assert reversed_.status_code == 200, reversed_.text
    for who in (team.member, team.other):
        assert [n["category"] for n in await inbox(api, who)] == ["expense_added"]


async def test_settlements_notify_the_other_party(api: Api, team: Team) -> None:
    await policy(api, team, "recipient_confirmation")
    _, debt = await owing(api, team)  # other owes the member 150.00
    first = (await pay(api, team, team.other, payment(debt, "100.00"))).json()
    assert summary(await inbox(api, team.member, unread="true")) == [
        ("settlement_pending", "Other says they paid you PKR 100.00. Confirm or reject it.")
    ]
    await api.ok("POST", f"{team.path}/settlements/{first['id']}/confirm", team.member)
    [confirmed, *_] = await inbox(api, team.other)
    assert (confirmed["category"], confirmed["body"]) == (
        "settlement_confirmed",
        "Member confirmed your payment of PKR 100.00",
    )
    assert (confirmed["entity_type"], confirmed["entity_id"]) == ("settlement", first["id"])
    assert confirmed["data"]["actor_name"] == "Member"

    second = (await pay(api, team, team.other, payment(debt, "50.00"))).json()
    await api.ok("POST", f"{team.path}/settlements/{second['id']}/reject", team.member)
    [rejected, *_] = await inbox(api, team.other)
    assert (rejected["category"], rejected["body"]) == (
        "settlement_rejected",
        "Member rejected your payment of PKR 50.00",
    )
    # Cancelling one's own pending payment tells nobody; the payer never hears
    # about their own actions.
    third = (await pay(api, team, team.other, payment(debt, "50.00"))).json()
    before = len(await inbox(api, team.member))
    await api.ok("POST", f"{team.path}/settlements/{third['id']}/cancel", team.other)
    assert len(await inbox(api, team.member)) == before
    assert {n["category"] for n in await inbox(api, team.other)} == {
        "expense_added",
        "settlement_confirmed",
        "settlement_rejected",
    }


async def test_a_payment_recorded_as_completed_notifies_the_other_party(
    api: Api, team: Team
) -> None:
    _, debt = await owing(api, team)  # automatic policy
    await pay(api, team, team.other, payment(debt, "10.00"))
    [paid] = await inbox(api, team.member)
    assert (paid["category"], paid["body"]) == (
        "settlement_confirmed",
        "Other paid you PKR 10.00",
    )
    await pay(api, team, team.member, payment(debt, "20.00", method="cash"))
    [recorded, *_] = await inbox(api, team.other)
    assert recorded["body"] == "Member recorded your payment of PKR 20.00"


async def test_payments_made_together_are_one_notification(api: Api, team: Team) -> None:
    await policy(api, team, "recipient_confirmation")
    group, debts = await bills(api, team, "300.00", "100.00")
    sent = together([(debts[0], "150.00"), (debts[1], "50.00")])
    ids = [s["id"] for s in (await pay_together(api, team, team.other, sent)).json()["data"]]
    [asked] = await inbox(api, team.member)
    assert summary([asked]) == [
        (
            "settlement_pending",
            "Other says they paid you PKR 200.00 for 2 bills. Confirm or reject it.",
        )
    ]
    assert asked["entity_id"] in ids
    assert asked["data"] == {"group_id": group, "actor_name": "Other", "count": 2}
    before = len(await inbox(api, team.other))
    path = f"{team.path}/settlements/batch/confirm"
    await api.ok("POST", path, team.member, {"settlement_ids": ids})
    [confirmed, *rest] = await inbox(api, team.other)
    assert (len(rest), confirmed["body"]) == (
        before,
        "Member confirmed your payment of PKR 200.00 for 2 bills",
    )


async def test_people_hear_that_someone_added_them_to_a_group(api: Api, team: Team) -> None:
    group = await create_group(api, team, team.member)
    assert await everything(api, team.member) == []  # they made it themselves
    await add(api, team, group, team.member, team.viewer)
    [added] = await everything(api, team.viewer)
    assert (added["category"], added["title"], added["body"]) == (
        "invitation",
        "Added to a group",
        "Member added you to Trip",
    )
    assert (added["entity_type"], added["entity_id"]) == ("group", group)
    # Brought back after being removed: told again.
    person = f"{team.path}/groups/{group}/participants/{team.viewer.id}"
    assert (await api.call("DELETE", person, team.member)).status_code < 300
    assert len(await everything(api, team.viewer)) == 1
    await add(api, team, group, team.member, team.viewer)
    assert len(await everything(api, team.viewer)) == 2


async def test_ownership_transfer_offer_and_answer(api: Api, team: Team) -> None:
    transfer = await offer(api, team, team.admin)
    [offered] = await inbox(api, team.admin)
    assert (offered["category"], offered["body"]) == (
        "ownership_transfer",
        "Owner offered you ownership of Flat 4B",
    )
    assert (offered["entity_type"], offered["entity_id"]) == ("ownership_transfer", transfer["id"])
    assert offered["data"] == {"actor_name": "Owner"}
    assert await inbox(api, team.owner) == []
    assert (await respond(api, team, transfer, "accept", team.admin)).status_code == 200
    # The old Owner hears of the acceptance, not of becoming Admin through it.
    assert summary(await inbox(api, team.owner)) == [
        ("ownership_transfer", "Admin accepted ownership of Flat 4B")
    ]

    declined = await offer(api, team, team.member, by=team.admin)
    assert (await respond(api, team, declined, "decline", team.member)).status_code == 200
    assert summary(await inbox(api, team.admin))[0] == (
        "ownership_transfer",
        "Member declined ownership of Flat 4B",
    )


async def test_a_role_change_notifies_the_member(api: Api, team: Team) -> None:
    await api.ok("PATCH", f"{team.path}/members/{team.member.id}", team.admin, {"role": "viewer"})
    [note] = await inbox(api, team.member)
    assert (note["category"], note["body"]) == (
        "role_changed",
        "Admin made you a Viewer in Flat 4B",
    )
    assert (note["entity_type"], note["entity_id"], note["data"]) == (
        "workspace",
        team.ws,
        {"role": "viewer", "actor_name": "Admin"},
    )
    assert await inbox(api, team.admin) == []


async def test_inbox_filters_pages_and_marks_read(api: Api, team: Team) -> None:
    for role in ("viewer", "member", "viewer"):
        await api.ok("PATCH", f"{team.path}/members/{team.member.id}", team.owner, {"role": role})
    elsewhere = (await api.ok("POST", "/workspaces", team.admin, {"name": "Office"}))["id"]
    await api.join(elsewhere, team.admin, team.member, "member")
    await api.ok(
        "PATCH", f"/workspaces/{elsewhere}/members/{team.member.id}", team.admin, {"role": "viewer"}
    )

    everything = await inbox(api, team.member)
    assert [n["workspace_id"] for n in everything] == [elsewhere, team.ws, team.ws, team.ws]
    assert [n["data"]["role"] for n in everything] == ["viewer", "viewer", "member", "viewer"]
    assert await unread(api, team.member) == 4

    first = await api.ok("GET", INBOX, team.member, limit=3)
    rest = await api.ok("GET", INBOX, team.member, limit=3, cursor=first["next_cursor"])
    assert rest["next_cursor"] is None
    assert [n["id"] for n in first["data"] + rest["data"]] == [n["id"] for n in everything]
    bad = await api.call("GET", INBOX, team.member, cursor=first["next_cursor"][:-2])
    assert bad.status_code == 400
    assert bad.json()["code"] == "invalid_cursor"
    only_here = await inbox(api, team.member, workspace_id=team.ws)
    assert [n["id"] for n in only_here] == [n["id"] for n in everything[1:]]

    newest = everything[0]["id"]
    read = await api.call("POST", f"{INBOX}/{newest}/read", team.member)
    assert (read.status_code, read.headers["cache-control"]) == (204, "private, no-store")
    assert await unread(api, team.member) == 3
    assert newest not in [n["id"] for n in await inbox(api, team.member, unread="true")]
    [marked] = [n for n in await inbox(api, team.member) if n["id"] == newest]
    stamp = marked["read_at"]
    assert stamp is not None
    await api.ok("POST", f"{INBOX}/{newest}/read", team.member)  # read again: unchanged
    [again] = [n for n in await inbox(api, team.member) if n["id"] == newest]
    assert again["read_at"] == stamp

    await api.ok("POST", f"{INBOX}/read-all", team.member, workspace_id=elsewhere)
    assert await unread(api, team.member) == 3
    await api.ok("POST", f"{INBOX}/read-all", team.member, workspace_id=team.ws)
    assert await unread(api, team.member) == 0
    assert await inbox(api, team.member, unread="true") == []


async def test_the_unread_count_stops_at_the_cap(
    api: Api, team: Team, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(service, "UNREAD_COUNT_CAP", 2)
    for role in ("viewer", "member"):
        await api.ok("PATCH", f"{team.path}/members/{team.member.id}", team.owner, {"role": role})
    assert await api.ok("GET", f"{INBOX}/unread-count", team.member) == {
        "count": 2,
        "more": False,
    }
    await api.ok("PATCH", f"{team.path}/members/{team.member.id}", team.owner, {"role": "viewer"})
    assert await api.ok("GET", f"{INBOX}/unread-count", team.member) == {
        "count": 2,
        "more": True,
    }


async def test_someone_elses_notification_is_not_found(api: Api, team: Team) -> None:
    await api.ok("PATCH", f"{team.path}/members/{team.member.id}", team.owner, {"role": "viewer"})
    [note] = await inbox(api, team.member)
    for who in (team.owner, team.outsider):
        refused = await api.call("POST", f"{INBOX}/{note['id']}/read", who)
        assert codes(refused) == [(404, "notification_not_found")]
    unknown = await api.call("POST", f"{INBOX}/{uuid.uuid4()}/read", team.member)
    assert codes(unknown) == [(404, "notification_not_found")]
    await api.ok("POST", f"{INBOX}/read-all", team.owner)
    assert (await inbox(api, team.member))[0]["read_at"] is None
    # Signed out: nothing.
    assert (await api.http.get(f"/api/v1{INBOX}")).status_code == 401


async def test_a_removed_member_sees_nothing_from_that_workspace_until_they_rejoin(
    api: Api, team: Team
) -> None:
    await api.ok("PATCH", f"{team.path}/members/{team.member.id}", team.owner, {"role": "viewer"})
    elsewhere = (await api.ok("POST", "/workspaces", team.admin, {"name": "Office"}))["id"]
    await api.join(elsewhere, team.admin, team.member, "member")
    await api.ok(
        "PATCH", f"/workspaces/{elsewhere}/members/{team.member.id}", team.admin, {"role": "viewer"}
    )
    before = await inbox(api, team.member)
    here = [n["id"] for n in before if n["workspace_id"] == team.ws]
    there = [n["id"] for n in before if n["workspace_id"] == elsewhere]
    assert here and there
    assert await unread(api, team.member) == len(before)

    removed = await api.call("DELETE", f"{team.path}/members/{team.member.id}", team.owner)
    assert removed.status_code == 204, removed.text
    # Only the other workspace's, in the inbox, the count and its filters.
    assert [n["id"] for n in await inbox(api, team.member)] == there
    assert await inbox(api, team.member, workspace_id=team.ws) == []
    assert await unread(api, team.member) == len(there)
    # Nor can they mark one read: it is not theirs to see.
    hidden = await api.call("POST", f"{INBOX}/{here[0]}/read", team.member)
    assert codes(hidden) == [(404, "notification_not_found")]
    await api.ok("POST", f"{INBOX}/read-all", team.member)
    assert await unread(api, team.member) == 0

    # Back in the workspace by a new invitation: they show again, still unread.
    await api.join(team.ws, team.owner, team.member, "member")
    shown = [n for n in await inbox(api, team.member) if n["id"] in here]
    assert [n["id"] for n in shown] == here
    assert all(n["read_at"] is None for n in shown)


async def test_preferences_default_replace_and_keep_mandatory_on(api: Api, team: Team) -> None:
    got = await api.call("GET", PREFERENCES, team.member)
    assert got.headers["cache-control"] == "private, no-store"
    defaults = {p["category"]: p for p in got.json()["items"]}
    assert list(defaults) == CATEGORIES
    for category, p in defaults.items():
        mandatory = category in ("ownership_transfer", "security")
        assert p["mandatory"] is mandatory
        email = mandatory or category == "invitation"
        assert p["channels"] == {"in_app": True, "push": True, "email": email}, category

    off = {"in_app": False, "push": False, "email": False}
    replaced = await api.ok(
        "PUT",
        PREFERENCES,
        team.member,
        matrix(role_changed=off, security=off, expense_added={**off, "push": True}),
    )
    after = {p["category"]: p["channels"] for p in replaced["items"]}
    assert after["role_changed"] == off
    assert after["expense_added"] == {**off, "push": True}
    assert after["security"] == {"in_app": True, "push": True, "email": True}
    assert after["expense_changed"]["email"] is True
    assert await api.ok("GET", PREFERENCES, team.member) == replaced
    # The other person's preferences are untouched.
    theirs = await api.ok("GET", PREFERENCES, team.other)
    assert {p["category"]: p["channels"] for p in theirs["items"]}["role_changed"]["in_app"]

    # A category off for in_app stays out of the inbox and the count.
    await api.ok("PATCH", f"{team.path}/members/{team.member.id}", team.owner, {"role": "viewer"})
    assert await inbox(api, team.member) == []
    assert await unread(api, team.member) == 0
    await api.ok("PUT", PREFERENCES, team.member, matrix())
    assert [n["category"] for n in await inbox(api, team.member)] == ["role_changed"]


async def test_bad_preferences_are_refused(api: Api, team: Team) -> None:
    full = matrix()
    missing = {"items": full["items"][1:]}
    twice = {"items": [*full["items"][1:], full["items"][1]]}
    unknown_category = {"items": [*full["items"][1:], {**full["items"][0], "category": "spam"}]}
    unknown_channel = matrix(invitation={"in_app": True, "push": True, "email": True, "sms": True})
    no_channel = matrix(invitation={"in_app": True, "push": True})
    not_bool = matrix(invitation={"in_app": "yes", "push": True, "email": True})
    extra = {**full, "user_id": str(team.owner.id)}
    for bad in (missing, twice, unknown_category, unknown_channel, no_channel, not_bool, extra, {}):
        response = await api.call("PUT", PREFERENCES, team.member, bad)
        assert response.status_code == 422, (bad, response.text)
