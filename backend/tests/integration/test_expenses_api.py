"""Expenses through the API, against the real database."""

import asyncio
import uuid
from datetime import UTC, date, datetime, timedelta
from typing import Any

import httpx2
import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from qrza.modules.expenses.api import routes

from .helpers import FOOD
from .test_groups_api import Api, Person, Team, add, api, codes, create_group, team
from .test_workspaces_api import deactivate

pytestmark = pytest.mark.integration

__all__ = ["api", "team"]  # fixtures used by name


def body(payer: Person, *sharing: Person, amount: str = "300.00", **extra: Any) -> dict[str, Any]:
    """``payer`` pays ``amount``, split equally among ``sharing``."""
    return {
        "title": "Groceries",
        "amount": {"amount": amount, "currency": "PKR"},
        "category_id": str(FOOD),
        "expense_date": datetime.now(UTC).date().isoformat(),
        "payers": [{"user_id": str(payer.id), "amount": amount}],
        "split": {
            "method": "equal",
            "participants": [{"user_id": str(p.id)} for p in sharing],
        },
        **extra,
    }


async def trip(api: Api, team: Team) -> str:
    """A group with the owner, member and other in it."""
    group = await create_group(api, team, team.owner)
    await add(api, team, group, team.owner, team.member, team.other)
    return group


async def post(api: Api, team: Team, group: str, who: Person, json: Any) -> httpx2.Response:
    return await api.call("POST", f"{team.path}/groups/{group}/expenses", who, json)


async def test_a_member_records_an_expense_and_everyone_in_the_group_sees_it(
    api: Api, team: Team
) -> None:
    group = await trip(api, team)
    created = await post(api, team, group, team.member, body(team.member, team.member, team.other))
    assert created.status_code == 201, created.text
    assert created.headers["etag"] == '"1"'
    expense = created.json()
    assert expense["amount"] == {"amount": "300.00", "currency": "PKR"}
    assert expense["status"] == "active"
    assert expense["revision_no"] == 1
    assert expense["category"]["id"] == str(FOOD)
    assert expense["created_by"] == {"id": str(team.member.id), "display_name": "Member"}
    assert expense["my_share"] == "150.00"
    assert expense["my_net"] == "150.00"
    assert {s["user_id"]: s["share"] for s in expense["splits"]} == {
        str(team.member.id): "150.00",
        str(team.other.id): "150.00",
    }
    [debt] = expense["debts"]
    assert (debt["debtor_id"], debt["creditor_id"]) == (str(team.other.id), str(team.member.id))
    assert debt["outstanding"] == "150.00"
    assert expense["has_completed_settlements"] is False

    seen = await api.ok("GET", f"{team.path}/expenses/{expense['id']}", team.other)
    assert seen["my_net"] == "-150.00"
    listed = await api.ok("GET", f"{team.path}/groups/{group}/expenses", team.owner)
    assert [e["id"] for e in listed["data"]] == [expense["id"]]
    assert listed["data"][0]["my_share"] == "0.00"
    assert listed["data"][0]["paid_by"] == {"id": str(team.member.id), "display_name": "Member"}
    assert listed["data"][0]["payer_count"] == 1
    mine = await api.ok("GET", f"{team.path}/expenses", team.other, involving_me="true")
    assert [e["id"] for e in mine["data"]] == [expense["id"]]
    paid = await api.ok("GET", f"{team.path}/expenses", team.owner, paid_by=str(team.owner.id))
    assert paid["data"] == []


async def test_people_outside_the_group_or_workspace_cannot_see_or_add_expenses(
    api: Api, team: Team
) -> None:
    group = await trip(api, team)
    expense = (await post(api, team, group, team.owner, body(team.owner, team.owner))).json()
    path = f"{team.path}/expenses/{expense['id']}"

    # The admin is in the workspace but not the group; without oversight it is hidden.
    assert codes(await api.call("GET", path, team.admin))[0][0] == 404
    assert (await api.ok("GET", f"{team.path}/expenses", team.admin))["data"] == []
    overseen = await api.ok("GET", path, team.admin, oversight="true")
    assert overseen["id"] == expense["id"]
    assert codes(await api.call("GET", path, team.member, oversight="true")) == [(403, "forbidden")]

    # An outsider gets the same 404 as for a workspace that does not exist.
    assert (await api.call("GET", path, team.outsider)).status_code == 404
    assert (
        await post(api, team, group, team.outsider, body(team.owner, team.owner))
    ).status_code == 404
    other_ws = (await api.ok("POST", "/workspaces", team.outsider, {"name": "Elsewhere"}))["id"]
    crossed = await api.call(
        "GET", f"/workspaces/{other_ws}/expenses/{expense['id']}", team.outsider
    )
    assert codes(crossed) == [(404, "expense_not_found")]


async def test_viewers_and_people_not_in_the_split_are_refused(api: Api, team: Team) -> None:
    group = await trip(api, team)
    await add(api, team, group, team.owner, team.viewer)
    refused = await post(api, team, group, team.viewer, body(team.viewer, team.viewer))
    assert refused.status_code == 403
    # Someone who is not an active participant cannot pay or share.
    stranger = await post(api, team, group, team.owner, body(team.owner, team.owner, team.admin))
    assert codes(stranger) == [(422, "invalid_expense")]


async def test_bad_bodies_are_refused_before_the_database(api: Api, team: Team) -> None:
    group = await trip(api, team)
    as_number = body(team.owner, team.owner)
    as_number["amount"]["amount"] = 300
    too_far = body(team.owner, team.owner)
    too_far["expense_date"] = (datetime.now(UTC).date() + timedelta(days=3)).isoformat()
    payers_off = body(team.owner, team.owner)
    payers_off["payers"][0]["amount"] = "200.00"
    extra = body(team.owner, team.owner, workspace_id=str(uuid.uuid4()))
    duplicate = body(team.owner, team.owner, team.owner)
    for bad in (as_number, too_far, payers_off, extra, duplicate):
        response = await post(api, team, group, team.owner, bad)
        assert response.status_code == 422, (bad, response.text)


async def test_edits_need_the_current_revision_and_move_the_debts(api: Api, team: Team) -> None:
    group = await trip(api, team)
    created = await post(api, team, group, team.member, body(team.member, team.member, team.other))
    path = f"{team.path}/expenses/{created.json()['id']}"
    change = body(team.member, team.member, team.other, amount="500.00", reason="Wrong total")

    assert codes(await api.call("PUT", path, team.member, change)) == [
        (428, "precondition_required")
    ]
    stale = await api.http.put(
        f"/api/v1{path}", json=change, headers={**team.member.headers, "If-Match": '"7"'}
    )
    assert codes(stale) == [(412, "version_conflict")]
    # Only the creator (or an Owner/Admin) edits.
    by_other = await api.http.put(
        f"/api/v1{path}", json=change, headers={**team.other.headers, "If-Match": '"1"'}
    )
    assert by_other.status_code == 403

    edited = await api.http.put(
        f"/api/v1{path}", json=change, headers={**team.member.headers, "If-Match": '"1"'}
    )
    assert edited.status_code == 200, edited.text
    assert edited.headers["etag"] == '"2"'
    [debt] = edited.json()["debts"]
    assert debt["outstanding"] == "250.00"

    history = await api.ok("GET", f"{path}/history", team.other)
    assert [r["revision_no"] for r in history["items"]] == [1, 2]
    assert history["items"][-1]["reason"] == "Wrong total"


async def test_reversing_clears_the_debts_and_freezes_the_expense(api: Api, team: Team) -> None:
    group = await trip(api, team)
    created = await post(api, team, group, team.owner, body(team.owner, team.owner, team.other))
    path = f"{team.path}/expenses/{created.json()['id']}"
    headers = {**team.owner.headers, "If-Match": '"1"'}

    no_reason = await api.http.post(f"/api/v1{path}/reverse", json={}, headers=headers)
    assert no_reason.status_code == 422
    reversed_ = await api.http.post(
        f"/api/v1{path}/reverse", json={"reason": "Duplicate"}, headers=headers
    )
    assert reversed_.status_code == 200, reversed_.text
    assert reversed_.json()["status"] == "reversed"
    assert reversed_.json()["debts"] == []

    again = await api.http.put(
        f"/api/v1{path}",
        json=body(team.owner, team.owner, reason="x"),
        headers={**team.owner.headers, "If-Match": '"2"'},
    )
    assert codes(again) == [(409, "expense_reversed")]
    active = await api.ok("GET", f"{team.path}/expenses", team.owner, status="active")
    assert active["data"] == []


async def test_writes_are_rate_limited_per_user(
    api: Api, team: Team, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(routes, "EXPENSE_CREATE_PER_USER", 1)
    monkeypatch.setattr(routes, "EXPENSE_CHANGE_PER_USER", 1)
    group = await trip(api, team)
    created = await post(api, team, group, team.owner, body(team.owner, team.owner, team.other))
    assert created.status_code == 201, created.text
    limited = await post(api, team, group, team.owner, body(team.owner, team.owner, team.other))
    assert limited.status_code == 429
    # The limit is the user's: someone else still records one.
    assert (
        await post(api, team, group, team.member, body(team.member, team.member))
    ).status_code == 201

    path = f"/api/v1{team.path}/expenses/{created.json()['id']}"
    edited = await api.http.put(
        path,
        json=body(team.owner, team.owner, team.member, reason="Wrong people"),
        headers={**team.owner.headers, "If-Match": '"1"'},
    )
    assert edited.status_code == 200, edited.text
    # Edits and reversals share one limit.
    reversed_ = await api.http.post(
        f"{path}/reverse",
        json={"reason": "Duplicate"},
        headers={**team.owner.headers, "If-Match": '"2"'},
    )
    assert reversed_.status_code == 429
    again = await api.http.put(
        path,
        json=body(team.owner, team.owner, reason="Only me"),
        headers={**team.owner.headers, "If-Match": '"2"'},
    )
    assert again.status_code == 429


async def test_preview_matches_what_the_expense_would_record(api: Api, team: Team) -> None:
    group = await trip(api, team)
    preview = {
        "group_id": group,
        "amount": {"amount": "100.00", "currency": "PKR"},
        "payers": [{"user_id": str(team.owner.id), "amount": "100.00"}],
        "split": {
            "method": "equal",
            "participants": [{"user_id": str(p.id)} for p in (team.owner, team.member, team.other)],
        },
    }
    shown = await api.ok("POST", f"{team.path}/expenses/preview-split", team.member, preview)
    assert sorted(s["share"] for s in shown["shares"]) == ["33.33", "33.33", "33.34"]
    assert len(shown["debts"]) == 2
    hidden = await api.call("POST", f"{team.path}/expenses/preview-split", team.admin, preview)
    assert hidden.status_code == 404


async def test_the_list_is_paged_newest_first(api: Api, team: Team, seed: AsyncEngine) -> None:
    group = await trip(api, team)
    ids = []
    for day in (3, 1, 2):
        dated = body(team.owner, team.owner)
        dated["expense_date"] = (datetime.now(UTC).date() - timedelta(days=day)).isoformat()
        ids.append((day, (await post(api, team, group, team.owner, dated)).json()["id"]))
    first = await api.ok("GET", f"{team.path}/expenses", team.owner, limit=2)
    cursor = first["next_cursor"]
    second = await api.ok("GET", f"{team.path}/expenses", team.owner, limit=2, cursor=cursor)
    newest = [i for _, i in sorted(ids)]
    assert [e["id"] for e in first["data"]] == newest[:2]
    assert [e["id"] for e in second["data"]] == newest[2:]
    assert second["next_cursor"] is None
    # The same cursor pages the group's own list, and the default page holds all three.
    in_group = await api.ok(
        "GET", f"{team.path}/groups/{group}/expenses", team.owner, limit=2, cursor=cursor
    )
    assert [e["id"] for e in in_group["data"]] == newest[2:]
    every = await api.ok("GET", f"{team.path}/expenses", team.owner)
    assert [e["id"] for e in every["data"]] == newest
    # A cursor this list did not give out is a 400; a limit past 100 is a 422.
    for bad in ("x", cursor + "x", "W10", "a" * 600, "eyJhIjoxfQ"):
        response = await api.call("GET", f"{team.path}/expenses", team.owner, cursor=bad)
        assert codes(response) == [(400, "invalid_cursor")], bad
    response = await api.call("GET", f"{team.path}/expenses", team.owner, limit=101)
    assert response.status_code == 422
    async with seed.connect() as conn:
        count = await conn.scalar(
            text("SELECT count(*) FROM expenses WHERE group_id = :g"), {"g": uuid.UUID(group)}
        )
    assert count == 3


async def test_if_match_compares_strongly_and_refuses_malformed_tags(api: Api, team: Team) -> None:
    group = await trip(api, team)
    created = await post(api, team, group, team.owner, body(team.owner, team.owner))
    path = f"/api/v1{team.path}/expenses/{created.json()['id']}"
    change = body(team.owner, team.owner, reason="Fix")
    for tag in ('W/"1"', "1", '"0"', '"1", "2"'):
        response = await api.http.put(
            path, json=change, headers={**team.owner.headers, "If-Match": tag}
        )
        assert codes(response) == [(412, "version_conflict")], tag


async def test_admins_outside_the_group_neither_edit_nor_read_without_oversight(
    api: Api, team: Team
) -> None:
    group = await trip(api, team)
    created = await post(api, team, group, team.owner, body(team.owner, team.owner))
    path = f"{team.path}/expenses/{created.json()['id']}"
    edited = await api.http.put(
        f"/api/v1{path}",
        json=body(team.owner, team.owner, reason="x"),
        headers={**team.admin.headers, "If-Match": '"1"'},
    )
    assert codes(edited) == [(404, "expense_not_found")]
    assert codes(await api.call("GET", f"{path}/history", team.admin)) == [
        (404, "expense_not_found")
    ]
    history = await api.ok("GET", f"{path}/history", team.admin, oversight="true")
    assert [r["revision_no"] for r in history["items"]] == [1]


async def test_expenses_in_an_archived_group_cannot_be_edited(api: Api, team: Team) -> None:
    group = await trip(api, team)
    # Nobody owes anything, so the group can be archived.
    created = await post(api, team, group, team.owner, body(team.owner, team.owner))
    await api.ok("POST", f"{team.path}/groups/{group}/archive", team.owner)
    edited = await api.http.put(
        f"/api/v1{team.path}/expenses/{created.json()['id']}",
        json=body(team.owner, team.owner, reason="x"),
        headers={**team.owner.headers, "If-Match": '"1"'},
    )
    assert codes(edited) == [(409, "group_archived")]


async def test_text_keeps_joiners_and_line_breaks_but_refuses_bidi_controls(
    api: Api, team: Team
) -> None:
    group = await trip(api, team)
    urdu = "\u0645\u06cc\u200c\u0631\u06cc \u062e\u0631\u06cc\u062f\u0627\u0631\u06cc"
    family = "\U0001f468\u200d\U0001f469\u200d\U0001f467"
    kept = await post(
        api,
        team,
        group,
        team.owner,
        body(team.owner, team.owner, title=f"{urdu} {family}", description="Milk\r\nEggs\rBread"),
    )
    assert kept.status_code == 201, kept.text
    assert kept.json()["title"] == f"{urdu} {family}"
    assert kept.json()["description"] == "Milk\nEggs\nBread"
    for title in ("Rent\u202etxt.exe", "Rent\u2066x\u2069", "Rent\nDue", "Rent\ue000"):
        refused = await post(
            api, team, group, team.owner, body(team.owner, team.owner, title=title)
        )
        assert refused.status_code == 422, title


async def test_expense_dates_stay_between_2000_and_tomorrow_anywhere(api: Api, team: Team) -> None:
    group = await trip(api, team)
    # Today in the furthest-ahead time zone (UTC+14).
    furthest = (datetime.now(UTC) + timedelta(hours=14)).date()
    for day, wanted in (
        (furthest + timedelta(days=1), 201),
        (furthest + timedelta(days=2), 422),
        (date(2000, 1, 1), 201),
        (date(1999, 12, 31), 422),
    ):
        dated = body(team.owner, team.owner)
        dated["expense_date"] = day.isoformat()
        response = await post(api, team, group, team.owner, dated)
        assert response.status_code == wanted, (day, response.text)


async def test_a_reversed_expense_shows_what_it_was_but_nobody_owes(api: Api, team: Team) -> None:
    group = await trip(api, team)
    created = await post(api, team, group, team.owner, body(team.owner, team.owner, team.other))
    expense_id = created.json()["id"]
    path = f"/api/v1{team.path}/expenses/{expense_id}"
    reversed_ = await api.http.post(
        f"{path}/reverse",
        json={"reason": "Duplicate"},
        headers={**team.owner.headers, "If-Match": '"1"'},
    )
    assert reversed_.status_code == 200, reversed_.text

    for who in (team.owner, team.other):
        shown = await api.ok("GET", f"{team.path}/expenses/{expense_id}", who)
        assert shown["status"] == "reversed"
        assert shown["revision_no"] == 2
        assert shown["amount"] == {"amount": "300.00", "currency": "PKR"}
        assert shown["payers"] == [{"user_id": str(team.owner.id), "amount": "300.00"}]
        assert len(shown["splits"]) == 2
        assert shown["debts"] == []
        assert (shown["my_share"], shown["my_net"]) == ("0.00", "0.00")
    [item] = (await api.ok("GET", f"{team.path}/groups/{group}/expenses", team.other))["data"]
    assert (item["status"], item["amount"]["amount"]) == ("reversed", "300.00")
    assert (item["my_share"], item["my_net"]) == ("0.00", "0.00")
    # Who had paid stays on show.
    assert (item["paid_by"]["display_name"], item["payer_count"]) == ("Owner", 1)


async def test_a_list_names_who_paid_most_and_how_many_paid(api: Api, team: Team) -> None:
    group = await trip(api, team)
    shared = body(team.member, team.member, team.other)
    shared["payers"] = [
        {"user_id": str(team.member.id), "amount": "100.00"},
        {"user_id": str(team.other.id), "amount": "200.00"},
    ]
    assert (await post(api, team, group, team.member, shared)).status_code == 201
    [item] = (await api.ok("GET", f"{team.path}/groups/{group}/expenses", team.owner))["data"]
    assert (item["paid_by"]["display_name"], item["payer_count"]) == ("Other", 2)


async def test_preview_refuses_another_currency_and_people_outside_the_group(
    api: Api, team: Team
) -> None:
    group = await trip(api, team)

    def preview(currency: str, *sharing: Person) -> dict[str, Any]:
        return {
            "group_id": group,
            "amount": {"amount": "100.00", "currency": currency},
            "payers": [{"user_id": str(team.owner.id), "amount": "100.00"}],
            "split": {"method": "equal", "participants": [{"user_id": str(p.id)} for p in sharing]},
        }

    url = f"{team.path}/expenses/preview-split"
    other_currency = await api.call("POST", url, team.owner, preview("USD", team.owner))
    assert codes(other_currency) == [(422, "invalid_expense")]
    outsider = await api.call("POST", url, team.owner, preview("PKR", team.owner, team.admin))
    assert codes(outsider) == [(422, "invalid_expense")]


async def test_expense_reads_are_not_cached(api: Api, team: Team) -> None:
    group = await trip(api, team)
    created = await post(api, team, group, team.owner, body(team.owner, team.owner))
    path = f"{team.path}/expenses/{created.json()['id']}"
    for url in (
        path,
        f"{path}/history",
        f"{team.path}/expenses",
        f"{team.path}/groups/{group}/expenses",
    ):
        response = await api.call("GET", url, team.owner)
        assert response.status_code == 200, url
        assert response.headers["cache-control"] == "private, no-store", url


# ---------------------------------------------------------------- Idempotency-Key


async def keyed(
    api: Api, team: Team, group: str, who: Person, json: Any, *, key: str
) -> httpx2.Response:
    return await api.http.post(
        f"/api/v1{team.path}/groups/{group}/expenses",
        json=json,
        headers={**who.headers, "Idempotency-Key": key},
    )


async def test_the_same_key_replays_and_another_body_or_group_is_refused(
    api: Api, team: Team
) -> None:
    group = await trip(api, team)
    key = uuid.uuid4().hex
    json = body(team.member, team.member, team.other)
    first = await keyed(api, team, group, team.member, json, key=key)
    assert first.status_code == 201, first.text
    assert "idempotent-replayed" not in first.headers
    replay = await keyed(api, team, group, team.member, json, key=key)
    assert replay.status_code == 201, replay.text
    assert replay.headers["idempotent-replayed"] == "true"
    assert replay.json()["id"] == first.json()["id"]
    assert replay.json()["debts"] == first.json()["debts"]
    listed = await api.ok("GET", f"{team.path}/groups/{group}/expenses", team.member)
    assert [e["id"] for e in listed["data"]] == [first.json()["id"]]

    # A replay answers with the expense as it stands now.
    path = f"{team.path}/expenses/{first.json()['id']}"
    change = body(team.member, team.member, team.other, amount="500.00")
    edited = await api.http.put(
        f"/api/v1{path}", json=change, headers={**team.member.headers, "If-Match": '"1"'}
    )
    assert edited.status_code == 200, edited.text
    again = await keyed(api, team, group, team.member, json, key=key)
    assert again.status_code == 201, again.text
    assert (again.json()["revision_no"], again.headers["etag"]) == (2, '"2"')
    [debt] = again.json()["debts"]
    assert debt["outstanding"] == "250.00"

    different = await keyed(api, team, group, team.member, {**json, "title": "Rent"}, key=key)
    assert codes(different) == [(409, "idempotency_key_reused")]
    second_group = await trip(api, team)
    elsewhere = await keyed(api, team, second_group, team.member, json, key=key)
    assert codes(elsewhere) == [(409, "idempotency_key_reused")]
    assert (await api.ok("GET", f"{team.path}/groups/{second_group}/expenses", team.member))[
        "data"
    ] == []
    # Keys are per user: another person's same key is their own.
    theirs = await keyed(api, team, group, team.other, body(team.other, team.other), key=key)
    assert theirs.status_code == 201, theirs.text
    assert "idempotent-replayed" not in theirs.headers

    for bad in ("short", "x" * 129, "has spaces in it!!"):
        refused = await keyed(api, team, group, team.member, json, key=bad)
        assert codes(refused) == [(422, "invalid_idempotency_key")]
    # The key is optional.
    plain = await post(api, team, group, team.member, json)
    assert plain.status_code == 201, plain.text
    assert "idempotent-replayed" not in plain.headers


async def test_an_expense_key_is_per_workspace(api: Api, team: Team) -> None:
    group = await trip(api, team)
    key = uuid.uuid4().hex
    first = await keyed(api, team, group, team.member, body(team.member, team.member), key=key)
    assert first.status_code == 201, first.text
    ws2 = (await api.ok("POST", "/workspaces", team.member, {"name": "Second"}))["id"]
    second_team = Team(
        ws2, team.member, team.admin, team.member, team.other, team.viewer, team.outsider
    )
    group2 = await create_group(api, second_team, team.member)
    again = await keyed(
        api, second_team, group2, team.member, body(team.member, team.member), key=key
    )
    assert again.status_code == 201, again.text
    assert "idempotent-replayed" not in again.headers
    assert again.json()["id"] != first.json()["id"]


async def test_racing_requests_with_one_key_record_one_expense(
    api: Api, team: Team, seed: AsyncEngine
) -> None:
    group = await trip(api, team)
    json = body(team.member, team.member, team.other)
    raced_key = uuid.uuid4().hex
    raced = await asyncio.gather(
        *(keyed(api, team, group, team.member, json, key=raced_key) for _ in range(3))
    )
    assert [r.status_code for r in raced] == [201] * 3, [r.text for r in raced]
    assert len({r.json()["id"] for r in raced}) == 1

    # All three in flight at once: they queue on the key and the first one wins.
    key = uuid.uuid4().hex
    async with seed.connect() as held:
        transaction = await held.begin()
        await held.execute(
            text("SELECT pg_advisory_xact_lock(hashtextextended(:k, 0))"),
            {"k": f"qrza.expense-key:{team.ws}:{team.member.id}:{key}"},
        )
        tasks = [
            asyncio.create_task(keyed(api, team, group, team.member, json, key=key))
            for _ in range(3)
        ]
        async with seed.connect() as watcher:
            for _ in range(100):
                waiting = await watcher.scalar(
                    text(
                        "SELECT count(*) FROM pg_locks WHERE locktype = 'advisory' AND NOT granted"
                    )
                )
                if waiting >= 3:
                    break
                await asyncio.sleep(0.05)
        assert waiting >= 3
        await transaction.rollback()
    queued = await asyncio.gather(*tasks)
    assert [r.status_code for r in queued] == [201] * 3, [r.text for r in queued]
    assert len({r.json()["id"] for r in queued}) == 1
    assert sorted(r.headers.get("idempotent-replayed", "") for r in queued) == ["", "true", "true"]
    listed = await api.ok("GET", f"{team.path}/groups/{group}/expenses", team.member)
    assert len(listed["data"]) == 2


async def test_a_key_used_in_a_group_you_left_is_still_taken(api: Api, team: Team) -> None:
    """The earlier expense is hidden once you leave its group, so the database's
    unique key is what refuses the reuse."""
    group = await trip(api, team)
    key = uuid.uuid4().hex
    json = body(team.member, team.member)  # nobody owes anything, so leaving is allowed
    first = await keyed(api, team, group, team.member, json, key=key)
    assert first.status_code == 201, first.text
    await api.ok("POST", f"{team.path}/groups/{group}/leave", team.member)
    elsewhere = await create_group(api, team, team.member)
    reused = await keyed(api, team, elsewhere, team.member, json, key=key)
    assert codes(reused) == [(409, "idempotency_key_reused")]


async def test_an_archived_category_stays_on_its_expenses_but_cannot_be_picked(
    api: Api, team: Team
) -> None:
    group = await trip(api, team)
    path = f"{team.path}/categories"
    old = await api.ok("POST", path, team.owner, {"name": "Old"})
    other = await api.ok("POST", path, team.owner, {"name": "Spare"})
    json = body(team.member, team.member, team.other, category_id=old["id"])
    created = await post(api, team, group, team.member, json)
    assert created.status_code == 201, created.text
    expense = created.json()
    for category in (old, other):
        await api.ok("POST", f"{path}/{category['id']}/archive", team.owner)

    # Nothing new may pick it.
    refused = await post(api, team, group, team.member, json)
    assert refused.status_code == 422, refused.text
    assert "unknown category" in refused.text

    # The expense keeps it, in the detail and the list.
    detail = await api.ok("GET", f"{team.path}/expenses/{expense['id']}", team.other)
    assert (detail["category"]["id"], detail["category"]["name"]) == (old["id"], "Old")
    listed = await api.ok("GET", f"{team.path}/groups/{group}/expenses", team.other)
    assert [(e["category"]["id"], e["category"]["name"]) for e in listed["data"]] == [
        (old["id"], "Old")
    ]

    # Editing with the category left alone works, again and again.
    edit_path = f"/api/v1{team.path}/expenses/{expense['id']}"
    for revision in (1, 2):
        total = f"{300 + revision}.00"
        change = {
            **json,
            "amount": {"amount": total, "currency": "PKR"},
            "payers": [{"user_id": str(team.member.id), "amount": total}],
        }
        edited = await api.http.put(
            edit_path, json=change, headers={**team.member.headers, "If-Match": f'"{revision}"'}
        )
        assert edited.status_code == 200, edited.text
        assert edited.json()["category"]["id"] == old["id"]

    # Switching to another archived category is refused; to an active one is not,
    # and then the old one cannot be picked back.
    switch = {**json, "category_id": other["id"]}
    refused = await api.http.put(
        edit_path, json=switch, headers={**team.member.headers, "If-Match": '"3"'}
    )
    assert refused.status_code == 422, refused.text
    assert "unknown category" in refused.text
    active = {**json, "category_id": str(FOOD)}
    moved = await api.http.put(
        edit_path, json=active, headers={**team.member.headers, "If-Match": '"3"'}
    )
    assert moved.status_code == 200, moved.text
    back = await api.http.put(
        edit_path, json=json, headers={**team.member.headers, "If-Match": '"4"'}
    )
    assert back.status_code == 422, back.text


async def test_a_deactivated_person_cannot_be_newly_put_on_an_expense(
    api: Api, team: Team, seed: AsyncEngine
) -> None:
    group = await trip(api, team)
    created = await post(api, team, group, team.member, body(team.member, team.member, team.other))
    path = f"{team.path}/expenses/{created.json()['id']}"
    await deactivate(seed, team.other)

    # New: as a participant or as a payer.
    as_participant = await post(
        api, team, group, team.member, body(team.member, team.member, team.other)
    )
    as_payer = await post(api, team, group, team.member, body(team.other, team.member))
    assert codes(as_participant, as_payer) == [(409, "user_deactivated")] * 2

    # Already on the expense: it can still be corrected, and they stay on it.
    change = body(team.member, team.member, team.other, amount="500.00", reason="Wrong total")
    edited = await api.http.put(
        f"/api/v1{path}", json=change, headers={**team.member.headers, "If-Match": '"1"'}
    )
    assert edited.status_code == 200, edited.text
    # Adding them anew to another expense that lacks them is refused.
    lacking = await post(api, team, group, team.member, body(team.member, team.member))
    add_them = body(team.member, team.member, team.other, reason="Add Other")
    refused = await api.http.put(
        f"/api/v1{team.path}/expenses/{lacking.json()['id']}",
        json=add_them,
        headers={**team.member.headers, "If-Match": '"1"'},
    )
    assert codes(refused) == [(409, "user_deactivated")]


# ---------------------------------------------------------------- filters and search


async def matching(api: Api, path: str, who: Person, **params: Any) -> set[str]:
    listed = await api.ok("GET", path, who, **params)
    return {e["title"] for e in listed["data"]}


def ago(days: int) -> str:
    return (datetime.now(UTC).date() - timedelta(days=days)).isoformat()


async def test_the_group_list_filters_and_combines_them(api: Api, team: Team) -> None:
    group = await trip(api, team)
    made = await api.ok("POST", f"{team.path}/categories", team.owner, {"name": "Boat hire"})
    rent = made["id"]
    for title, payer, sharing, days, category in (
        ("Old", team.owner, team.owner, 3, str(FOOD)),
        ("Mid", team.member, team.other, 2, rent),
        ("New", team.member, team.member, 1, str(FOOD)),
    ):
        json = body(payer, sharing, title=title, category_id=category)
        json["expense_date"] = ago(days)
        assert (await post(api, team, group, payer, json)).status_code == 201
    path = f"{team.path}/groups/{group}/expenses"
    who = team.owner

    assert await matching(api, path, who) == {"Old", "Mid", "New"}
    assert await matching(api, path, who, category_id=rent) == {"Mid"}
    assert await matching(api, path, who, paid_by=str(team.member.id)) == {"Mid", "New"}
    assert await matching(api, path, who, involving_me="true") == {"Old"}
    assert await matching(api, path, team.other, involving_me="true") == {"Mid"}
    assert await matching(api, path, who, **{"from": ago(2)}) == {"Mid", "New"}
    assert await matching(api, path, who, to=ago(2)) == {"Old", "Mid"}
    assert await matching(api, path, who, **{"from": ago(2)}, to=ago(2)) == {"Mid"}
    assert await matching(api, path, who, **{"from": ago(1)}, to=ago(3)) == set()
    assert await matching(api, path, who, status="active") == {"Old", "Mid", "New"}
    assert await matching(api, path, who, status="reversed") == set()
    assert await matching(
        api, path, who, paid_by=str(team.member.id), category_id=str(FOOD), q="ne"
    ) == {"New"}
    assert await matching(api, path, who, paid_by=str(team.owner.id), category_id=rent) == set()

    # Paging with a filter returns every match once.
    first = await api.ok("GET", path, who, paid_by=str(team.member.id), limit=1)
    second = await api.ok(
        "GET", path, who, paid_by=str(team.member.id), limit=1, cursor=first["next_cursor"]
    )
    assert [e["title"] for e in first["data"] + second["data"]] == ["New", "Mid"]
    assert second["next_cursor"] is None


async def test_both_lists_search_titles_and_descriptions(api: Api, team: Team) -> None:
    group = await trip(api, team)
    for title, description in (
        ("Dinner at Kolachi", None),
        ("Fuel", "Drive to HUNZA"),
        ("100% juice", None),
        ("1000 rupees", None),
        ("snake_case", None),
        ("snakeXcase", None),
        ("back\\slash", None),
    ):
        json = body(team.owner, team.owner, title=title, description=description)
        assert (await post(api, team, group, team.owner, json)).status_code == 201

    for path in (f"{team.path}/groups/{group}/expenses", f"{team.path}/expenses"):
        for q, found in (
            ("  kolACHI ", {"Dinner at Kolachi"}),
            ("hunza", {"Fuel"}),
            ("0%", {"100% juice"}),
            ("e_c", {"snake_case"}),
            ("\\", {"back\\slash"}),
            ("' OR 1=1 --", set()),
            ("x" * 120, set()),
        ):
            assert await matching(api, path, team.owner, q=q) == found, q
        for bad in ("", "   ", "x" * 121, "a\x00b"):
            response = await api.call("GET", path, team.owner, q=bad)
            assert response.status_code == 422, repr(bad)

    # A group the caller is not in gives up nothing to a search or a filter.
    workspace = f"{team.path}/expenses"
    assert await matching(api, workspace, team.admin, q="fuel") == set()
    assert await matching(api, workspace, team.admin, paid_by=str(team.owner.id)) == set()
    hidden = await api.call("GET", f"{team.path}/groups/{group}/expenses", team.admin, q="fuel")
    assert hidden.status_code == 404
    overseen = await matching(
        api, f"{team.path}/groups/{group}/expenses", team.admin, q="fuel", oversight="true"
    )
    assert overseen == {"Fuel"}


async def test_a_reversed_expense_is_found_by_what_it_was(api: Api, team: Team) -> None:
    group = await trip(api, team)
    json = body(team.owner, team.owner, title="Hotel", description="Two nights")
    expense_id = (await post(api, team, group, team.owner, json)).json()["id"]
    reversed_ = await api.http.post(
        f"/api/v1{team.path}/expenses/{expense_id}/reverse",
        json={"reason": "Duplicate"},
        headers={**team.owner.headers, "If-Match": '"1"'},
    )
    assert reversed_.status_code == 200, reversed_.text
    path = f"{team.path}/groups/{group}/expenses"
    assert await matching(api, path, team.owner, q="hotel") == {"Hotel"}
    assert await matching(api, path, team.owner, q="nights", status="reversed") == {"Hotel"}
    assert await matching(api, path, team.owner, q="nights", status="active") == set()
