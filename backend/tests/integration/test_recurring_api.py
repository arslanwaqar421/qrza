"""Recurring expenses through the API, against the real database."""

import uuid
from datetime import UTC, date, datetime, timedelta
from typing import Any

import httpx2
import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from qrza.modules.recurring.api import routes

from .helpers import FOOD
from .test_expenses_api import body, trip
from .test_groups_api import Api, Person, Team, add, api, codes, create_group, team
from .test_workspaces_api import API

pytestmark = pytest.mark.integration

__all__ = ["api", "team"]  # fixtures used by name

NO_STORE = "private, no-store"


def today() -> date:
    return datetime.now(UTC).date()


def template(payer: Person, *sharing: Person, **extra: Any) -> dict[str, Any]:
    made = body(payer, *sharing, **extra)
    del made["expense_date"]
    return made


def plan(
    tpl: dict[str, Any],
    rule: str = "monthly",
    *,
    interval: int = 1,
    start: date | None = None,
    end: date | None = None,
) -> dict[str, Any]:
    made: dict[str, Any] = {
        "template": tpl,
        "rule": rule,
        "interval": interval,
        "start_date": (start or today()).isoformat(),
    }
    if end is not None:
        made["end_date"] = end.isoformat()
    return made


def listing(team: Team, group: str) -> str:
    return f"{team.path}/groups/{group}/recurring-expenses"


def one(team: Team, recurring_id: str, suffix: str = "") -> str:
    return f"{team.path}/recurring-expenses/{recurring_id}{suffix}"


async def create(
    api: Api, team: Team, group: str, who: Person, json: dict[str, Any]
) -> httpx2.Response:
    return await api.call("POST", listing(team, group), who, json)


async def created(api: Api, team: Team, group: str, who: Person, json: dict[str, Any]) -> Any:
    made = await create(api, team, group, who, json)
    assert made.status_code == 201, made.text
    return made.json()


async def patch(
    api: Api, team: Team, who: Person, recurring_id: str, json: Any, *, tag: str | None = '"1"'
) -> httpx2.Response:
    headers = {**who.headers, **({"If-Match": tag} if tag is not None else {})}
    return await api.http.patch(f"{API}{one(team, recurring_id)}", json=json, headers=headers)


async def act(api: Api, team: Team, who: Person, recurring_id: str, action: str) -> httpx2.Response:
    return await api.call("POST", one(team, recurring_id, f"/{action}"), who)


async def skip(api: Api, team: Team, who: Person, recurring_id: str, day: date) -> httpx2.Response:
    return await api.call("POST", one(team, recurring_id, "/skip"), who, {"date": day.isoformat()})


async def shared(api: Api, team: Team, rule: str = "monthly", **options: Any) -> tuple[str, Any]:
    """The member sets up an expense they pay for themselves and other, in the trip."""
    group = await trip(api, team)
    made = await created(
        api,
        team,
        group,
        team.member,
        plan(template(team.member, team.member, team.other), rule, **options),
    )
    return group, made


async def test_a_member_sets_one_up_and_the_group_reads_it(api: Api, team: Team) -> None:
    group = await trip(api, team)
    made = await create(
        api, team, group, team.member, plan(template(team.member, team.member, team.other))
    )
    assert made.status_code == 201, made.text
    assert made.headers["etag"] == '"1"'
    assert made.headers["cache-control"] == NO_STORE
    found = made.json()
    assert found["created_by"] == str(team.member.id)
    assert (found["rule"], found["interval"], found["status"]) == ("monthly", 1, "active")
    assert found["start_date"] == found["next_occurrence"] == today().isoformat()
    assert found["end_date"] is None
    assert (found["skipped_dates"], found["failure_count"], found["version"]) == ([], 0, 1)
    assert found["template"]["title"] == "Groceries"
    assert found["template"]["category_id"] == str(FOOD)
    assert "expense_date" not in found["template"]

    seen = await api.call("GET", one(team, found["id"]), team.other)
    assert seen.status_code == 200
    assert seen.headers["etag"] == '"1"'
    assert seen.headers["cache-control"] == NO_STORE
    page = await api.call("GET", listing(team, group), team.owner)
    assert page.headers["cache-control"] == NO_STORE
    assert [t["id"] for t in page.json()["data"]] == [found["id"]]
    assert page.json()["next_cursor"] is None

    # Not in the group, outside the workspace, or another workspace: not found.
    assert codes(await api.call("GET", one(team, found["id"]), team.admin)) == [
        (404, "recurring_not_found")
    ]
    assert codes(await api.call("GET", listing(team, group), team.admin)) == [(404, "not_found")]
    assert codes(await api.call("GET", one(team, found["id"]), team.outsider)) == [
        (404, "not_found")
    ]
    elsewhere = (await api.ok("POST", "/workspaces", team.outsider, {"name": "Elsewhere"}))["id"]
    crossed = await api.call(
        "GET", f"/workspaces/{elsewhere}/recurring-expenses/{found['id']}", team.outsider
    )
    assert codes(crossed) == [(404, "recurring_not_found")]
    unknown = await api.call("GET", one(team, str(uuid.uuid4())), team.member)
    assert codes(unknown) == [(404, "recurring_not_found")]


async def test_templates_are_checked_as_creating_the_expense_would(api: Api, team: Team) -> None:
    group = await trip(api, team)
    await add(api, team, group, team.owner, team.viewer)
    viewer = await create(api, team, group, team.viewer, plan(template(team.viewer, team.viewer)))
    assert codes(viewer) == [(403, "forbidden")]
    absent = await create(api, team, group, team.admin, plan(template(team.admin, team.admin)))
    assert codes(absent) == [(404, "not_found")]
    stranger = plan(template(team.owner, team.owner, team.admin))
    usd = plan(template(team.owner, team.owner))
    usd["template"]["amount"]["currency"] = "USD"
    usd["template"]["payers"][0]["amount"] = "300.00"
    category = plan(template(team.owner, team.owner, category_id=str(uuid.uuid4())))
    for refused in (stranger, usd, category):
        assert codes(await create(api, team, group, team.owner, refused)) == [
            (422, "invalid_expense")
        ]

    dated = plan(template(team.owner, team.owner))
    dated["template"]["expense_date"] = today().isoformat()
    bad_bodies = {
        "dated": dated,
        "rule": plan(template(team.owner, team.owner), "hourly"),
        "zero": plan(template(team.owner, team.owner), interval=0),
        "thirteen": plan(template(team.owner, team.owner), interval=13),
        "extra": {**plan(template(team.owner, team.owner)), "workspace_id": team.ws},
    }
    for name, refused in bad_bodies.items():
        assert codes(await create(api, team, group, team.owner, refused)) == [
            (422, "validation_failed")
        ], name
    bad_dates = {
        "past": plan(template(team.owner, team.owner), start=today() - timedelta(days=2)),
        "far": plan(template(team.owner, team.owner), start=today() + timedelta(days=400)),
        "ends first": plan(template(team.owner, team.owner), end=today() - timedelta(days=1)),
    }
    for name, refused in bad_dates.items():
        assert codes(await create(api, team, group, team.owner, refused)) == [
            (422, "invalid_schedule")
        ], name


async def test_only_the_creator_an_owner_or_an_admin_in_the_group_changes_it(
    api: Api, team: Team
) -> None:
    _, made = await shared(api, team)
    rid = made["id"]
    assert codes(await act(api, team, team.other, rid, "pause")) == [(403, "forbidden")]
    assert codes(await patch(api, team, team.other, rid, {"interval": 2})) == [(403, "forbidden")]
    assert codes(await api.call("DELETE", one(team, rid), team.other)) == [(403, "forbidden")]
    assert codes(await act(api, team, team.admin, rid, "pause")) == [(404, "recurring_not_found")]
    assert codes(await act(api, team, team.outsider, rid, "pause")) == [(404, "not_found")]
    paused = await act(api, team, team.owner, rid, "pause")
    assert paused.status_code == 200, paused.text
    assert paused.json()["status"] == "paused"
    assert paused.headers["etag"] == '"2"'
    resumed = await act(api, team, team.member, rid, "resume")
    assert resumed.json()["status"] == "active"
    # What it posts and when stays the creator's: it is posted in their name.
    for owner_change in ({"interval": 2}, {"template": template(team.owner, team.owner)}):
        refused = await patch(api, team, team.owner, rid, owner_change, tag='"3"')
        assert codes(refused) == [(403, "forbidden")]
        assert "creator" in refused.json()["detail"]
    skipped = await skip(api, team, team.owner, rid, today())
    assert skipped.status_code == 200, skipped.text
    assert skipped.json()["next_occurrence"] > today().isoformat()
    assert (await act(api, team, team.owner, rid, "pause")).status_code == 200
    assert (await act(api, team, team.owner, rid, "resume")).status_code == 200
    assert (await api.call("DELETE", one(team, rid), team.owner)).status_code == 204


async def test_changes_need_if_match_and_move_the_next_occurrence(api: Api, team: Team) -> None:
    _, made = await shared(api, team)
    rid = made["id"]
    assert codes(await patch(api, team, team.member, rid, {"interval": 2}, tag=None)) == [
        (428, "precondition_required")
    ]
    for tag in ('"2"', 'W/"1"', "1", '"0"'):
        assert codes(await patch(api, team, team.member, rid, {"interval": 2}, tag=tag)) == [
            (412, "version_conflict")
        ], tag

    start = today() + timedelta(days=10)
    changed = await patch(
        api,
        team,
        team.member,
        rid,
        {
            "rule": "weekly",
            "start_date": start.isoformat(),
            "end_date": (start + timedelta(days=30)).isoformat(),
            "template": template(team.member, team.member, amount="500.00"),
        },
    )
    assert changed.status_code == 200, changed.text
    assert changed.headers["etag"] == '"2"'
    found = changed.json()
    assert (found["rule"], found["version"]) == ("weekly", 2)
    assert found["next_occurrence"] == start.isoformat()
    assert found["template"]["amount"]["amount"] == "500.00"

    cleared = await patch(api, team, team.member, rid, {"end_date": None}, tag='"2"')
    assert cleared.json()["end_date"] is None
    refused = {
        "empty": await patch(api, team, team.member, rid, {}, tag='"3"'),
        "null rule": await patch(api, team, team.member, rid, {"rule": None}, tag='"3"'),
    }
    assert {k: codes(r)[0] for k, r in refused.items()} == dict.fromkeys(
        refused, (422, "validation_failed")
    )
    past = await patch(api, team, team.member, rid, {"start_date": "2020-01-01"}, tag='"3"')
    assert codes(past) == [(422, "invalid_schedule")]
    stranger = await patch(
        api, team, team.member, rid, {"template": template(team.member, team.admin)}, tag='"3"'
    )
    assert codes(stranger) == [(422, "invalid_expense")]


async def test_pause_resume_and_end(api: Api, team: Team) -> None:
    _, made = await shared(api, team)
    rid = made["id"]
    assert (await act(api, team, team.member, rid, "pause")).status_code == 200
    assert codes(await act(api, team, team.member, rid, "pause")) == [(409, "recurring_not_active")]
    resumed = await act(api, team, team.member, rid, "resume")
    assert resumed.json()["next_occurrence"] == today().isoformat()
    assert codes(await act(api, team, team.member, rid, "resume")) == [
        (409, "recurring_not_paused")
    ]
    ended = await api.call("DELETE", one(team, rid), team.member)
    assert ended.status_code == 204
    assert ended.headers["cache-control"] == NO_STORE
    found = (await api.call("GET", one(team, rid), team.member)).json()
    assert (found["status"], found["next_occurrence"]) == ("ended", None)
    assert (await api.call("DELETE", one(team, rid), team.member)).status_code == 204
    for action in ("pause", "resume"):
        assert codes(await act(api, team, team.member, rid, action)) == [(409, "recurring_ended")]
    assert codes(await patch(api, team, team.member, rid, {"interval": 2}, tag='"4"')) == [
        (409, "recurring_ended")
    ]
    assert codes(await skip(api, team, team.member, rid, today())) == [(409, "recurring_ended")]


async def test_skips_name_coming_occurrences(api: Api, team: Team) -> None:
    _, made = await shared(api, team, "weekly", end=today() + timedelta(days=200))
    rid = made["id"]
    week = timedelta(days=7)
    refused = {
        "past": await skip(api, team, team.member, rid, today() - week),
        "off rule": await skip(api, team, team.member, rid, today() + timedelta(days=3)),
        "after end": await skip(api, team, team.member, rid, today() + 30 * week),
    }
    assert {k: codes(r)[0] for k, r in refused.items()} == dict.fromkeys(
        refused, (422, "invalid_skip")
    )
    later = await skip(api, team, team.member, rid, today() + 2 * week)
    assert later.status_code == 200, later.text
    assert later.json()["skipped_dates"] == [(today() + 2 * week).isoformat()]
    assert later.json()["next_occurrence"] == today().isoformat()
    twice = await skip(api, team, team.member, rid, today() + 2 * week)
    assert codes(twice) == [(422, "invalid_skip")]
    # Skipping the next one moves it past every skipped date.
    await skip(api, team, team.member, rid, today() + week)
    now = await skip(api, team, team.member, rid, today())
    assert now.json()["next_occurrence"] == (today() + 3 * week).isoformat()
    assert now.json()["skipped_dates"] == []

    for n in range(4, 28):
        assert (await skip(api, team, team.member, rid, today() + n * week)).status_code == 200
    assert codes(await skip(api, team, team.member, rid, today() + 28 * week)) == [
        (409, "too_many_skips")
    ]


async def test_an_archived_group_lets_templates_stop_but_not_change(api: Api, team: Team) -> None:
    group = await create_group(api, team, team.member, "Solo")
    made = await created(api, team, group, team.member, plan(template(team.member, team.member)))
    other = await created(api, team, group, team.member, plan(template(team.member, team.member)))
    await api.ok("POST", f"{team.path}/groups/{group}/archive", team.member)
    rid = made["id"]
    assert codes(await patch(api, team, team.member, rid, {"interval": 2})) == [
        (409, "group_archived")
    ]
    assert codes(await skip(api, team, team.member, rid, today())) == [(409, "group_archived")]
    assert codes(
        await create(api, team, group, team.member, plan(template(team.member, team.member)))
    ) == [(409, "group_archived")]
    assert (await act(api, team, team.member, rid, "pause")).status_code == 200
    assert codes(await act(api, team, team.member, rid, "resume")) == [(409, "group_archived")]
    assert (await api.call("DELETE", one(team, other["id"]), team.member)).status_code == 204


async def test_one_person_sets_up_at_most_10_in_a_group(api: Api, team: Team) -> None:
    group = await trip(api, team)
    mine = plan(template(team.member, team.member, team.other))
    made = [await created(api, team, group, team.member, mine) for _ in range(10)]
    assert codes(await create(api, team, group, team.member, mine)) == [
        (409, "recurring_creator_limit")
    ]
    # Someone else still can; ending one makes room again.
    await created(api, team, group, team.owner, plan(template(team.owner, team.owner)))
    assert (await api.call("DELETE", one(team, made[0]["id"]), team.member)).status_code == 204
    await created(api, team, group, team.member, mine)


async def seed_running(seed: AsyncEngine, team: Team, group: str, who: Person, n: int) -> None:
    """``n`` templates of ``who`` not due for a month, triggers off (past the caps)."""
    async with seed.begin() as conn:
        await conn.execute(text("SET LOCAL session_replication_role = replica"))
        await conn.execute(
            text(
                "INSERT INTO qrza.recurring_expenses (workspace_id, group_id, created_by,"
                " template, rule, interval_count, start_date, next_occurrence)"
                " SELECT :ws, :g, :by, '{}', 'monthly', 1, d, d"
                " FROM generate_series(1, CAST(:n AS integer)),"
                " (SELECT (now() AT TIME ZONE 'UTC')::date + 30 AS d) day"
            ),
            {"ws": team.id, "g": uuid.UUID(group), "by": who.id, "n": n},
        )


async def test_a_workspace_holds_at_most_200_and_one_person_30_across_groups(
    api: Api, team: Team, seed: AsyncEngine
) -> None:
    group = await trip(api, team)
    elsewhere = await create_group(api, team, team.owner, "Elsewhere")
    await seed_running(seed, team, elsewhere, team.member, 30)
    mine = plan(template(team.member, team.member, team.other))
    assert codes(await create(api, team, group, team.member, mine)) == [
        (409, "recurring_workspace_creator_limit")
    ]
    await seed_running(seed, team, elsewhere, team.other, 170)
    owners = plan(template(team.owner, team.owner))
    assert codes(await create(api, team, group, team.owner, owners)) == [
        (409, "recurring_workspace_limit")
    ]


async def test_writes_are_rate_limited_per_user(
    api: Api, team: Team, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(routes, "CREATE_PER_USER", 1)
    monkeypatch.setattr(routes, "CHANGE_PER_USER", 1)
    group = await trip(api, team)
    made = await created(api, team, group, team.owner, plan(template(team.owner, team.owner)))
    again = await create(api, team, group, team.owner, plan(template(team.owner, team.owner)))
    assert again.status_code == 429
    assert (await act(api, team, team.owner, made["id"], "pause")).status_code == 200
    assert (await act(api, team, team.owner, made["id"], "resume")).status_code == 429


async def test_a_one_off_is_scheduled_for_one_day_and_listed_as_once(api: Api, team: Team) -> None:
    group = await trip(api, team)
    day = today() + timedelta(days=5)
    tpl = template(team.member, team.member, team.other)
    found = await created(api, team, group, team.member, plan(tpl, "once", start=day))
    assert (found["rule"], found["interval"], found["status"]) == ("once", 1, "active")
    assert found["start_date"] == found["next_occurrence"] == day.isoformat()
    assert found["end_date"] is None
    page = await api.call("GET", listing(team, group), team.other)
    assert [(t["id"], t["rule"]) for t in page.json()["data"]] == [(found["id"], "once")]
    # Oldest first, a page at a time by cursor.
    later = await created(api, team, group, team.member, plan(tpl, "once", start=day))
    first = await api.ok("GET", listing(team, group), team.other, limit=1)
    rest = await api.ok(
        "GET", listing(team, group), team.other, limit=1, cursor=first["next_cursor"]
    )
    assert [t["id"] for t in first["data"] + rest["data"]] == [found["id"], later["id"]]
    assert rest["next_cursor"] is None
    bad = await api.call("GET", listing(team, group), team.other, cursor="W10")
    assert codes(bad) == [(400, "invalid_cursor")]

    refused = {
        "interval": plan(tpl, "once", interval=2, start=day),
        "end date": plan(tpl, "once", start=day, end=day),
        "past": plan(tpl, "once", start=today() - timedelta(days=2)),
    }
    for name, body_ in refused.items():
        assert codes(await create(api, team, group, team.member, body_)) == [
            (422, "invalid_schedule")
        ], name

    # Nothing to skip: end it instead.
    assert codes(await skip(api, team, team.member, found["id"], day)) == [(422, "invalid_skip")]


async def test_a_one_off_moves_pauses_and_resumes(api: Api, team: Team) -> None:
    _, made = await shared(api, team, "once", start=today() + timedelta(days=5))
    rid = made["id"]
    later = today() + timedelta(days=9)
    moved = await patch(api, team, team.member, rid, {"start_date": later.isoformat()})
    assert moved.status_code == 200, moved.text
    assert (moved.json()["next_occurrence"], moved.json()["version"]) == (later.isoformat(), 2)
    # Only its creator moves it; it never takes an end date or another interval.
    owner = await patch(api, team, team.owner, rid, {"start_date": today().isoformat()}, tag='"2"')
    assert codes(owner) == [(403, "forbidden")]
    for change in ({"end_date": later.isoformat()}, {"interval": 2}):
        assert codes(await patch(api, team, team.member, rid, change, tag='"2"')) == [
            (422, "invalid_schedule")
        ], change
    # Nor a past date (yesterday in UTC may still be today where the user is).
    before = {"start_date": (today() - timedelta(days=2)).isoformat()}
    past = await patch(api, team, team.member, rid, before, tag='"2"')
    assert codes(past) == [(422, "invalid_schedule")]
    assert "the start date cannot be in the past" in past.text
    assert (await act(api, team, team.member, rid, "pause")).json()["status"] == "paused"
    resumed = (await act(api, team, team.member, rid, "resume")).json()
    assert (resumed["status"], resumed["next_occurrence"]) == ("active", later.isoformat())

    # A monthly one becomes a one-off when it drops its end and interval.
    _, monthly = await shared(api, team, interval=2, end=today() + timedelta(days=90))
    half = {"rule": "once"}
    assert codes(await patch(api, team, team.member, monthly["id"], half)) == [
        (422, "invalid_schedule")
    ]
    whole = {"rule": "once", "interval": 1, "end_date": None}
    turned = await patch(api, team, team.member, monthly["id"], whole)
    assert turned.status_code == 200, turned.text
    found = turned.json()
    assert (found["rule"], found["next_occurrence"]) == ("once", today().isoformat())


async def test_one_offs_count_toward_the_same_limits(api: Api, team: Team) -> None:
    group = await trip(api, team)
    tpl = template(team.member, team.member, team.other)
    for _ in range(9):
        await created(api, team, group, team.member, plan(tpl))
    await created(api, team, group, team.member, plan(tpl, "once"))
    assert codes(await create(api, team, group, team.member, plan(tpl, "once"))) == [
        (409, "recurring_creator_limit")
    ]
