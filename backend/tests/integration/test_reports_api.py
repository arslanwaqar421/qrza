"""Personal, group and workspace reports through the API, against the real database."""

import sys
import uuid
from datetime import date, timedelta
from typing import Any

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

from qrza.modules.reporting.api import routes
from qrza.modules.reporting.domain.reports import today
from qrza.modules.reporting.repo import reports as repo

from .helpers import FOOD
from .test_expenses_api import body, post, trip
from .test_groups_api import Api, Person, Team, add, api, codes, create_group, team
from .test_settlements_api import pay, payment

pytestmark = pytest.mark.integration

__all__ = ["api", "fresh_dates", "team"]  # fixtures used by name

OTHER = uuid.uuid5(uuid.UUID("6f1d3c52-6b0e-4a43-9a51-6a2b8f0c4e11"), "Other")
TODAY = today()  # in Asia/Karachi, as the reports take it
EARLIER = TODAY - timedelta(days=40)  # always an earlier calendar month


@pytest.fixture(autouse=True)
def fresh_dates(request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch) -> None:
    """The dates above as of this test: the suite may have started before midnight."""
    now = today()
    dates = {"TODAY": now, "EARLIER": now - timedelta(days=40)}
    for module in (sys.modules[__name__], request.module):
        for name, value in dates.items():
            monkeypatch.setattr(module, name, value)


def month(day: date) -> str:
    return day.strftime("%Y-%m")


def expense(
    payers: dict[Person, str], sharing: list[Person], amount: str, day: date, category: uuid.UUID
) -> dict[str, Any]:
    return {
        **body(next(iter(payers)), *sharing, amount=amount),
        "payers": [{"user_id": str(p.id), "amount": a} for p, a in payers.items()],
        "expense_date": day.isoformat(),
        "category_id": str(category),
    }


async def created(api: Api, team: Team, group: str, who: Person, json: Any) -> dict[str, Any]:
    response = await post(api, team, group, who, json)
    assert response.status_code == 201, response.text
    result: dict[str, Any] = response.json()
    return result


async def scenario(api: Api, team: Team) -> str:
    """In a group of the owner, member and other:

    - today, food: 300.00 paid 200.00 by the member and 100.00 by other, shared by
      all three (the owner owes the member 100.00);
    - earlier, other: 90.00 paid by the member, shared with other (other owes
      45.00, then pays 20.00 of it);
    - today, food: 500.00 paid by other, then reversed (does not count);
    - earlier, other: 60.00 paid by other, shared with the member, edited to 80.00
      (the member owes 40.00).
    """
    group = await trip(api, team)
    m, o, owner = team.member, team.other, team.owner
    await created(
        api,
        team,
        group,
        m,
        expense({m: "200.00", o: "100.00"}, [m, o, owner], "300.00", TODAY, FOOD),
    )
    second = await created(
        api, team, group, m, expense({m: "90.00"}, [m, o], "90.00", EARLIER, OTHER)
    )
    gone = await created(api, team, group, o, expense({o: "500.00"}, [m, o], "500.00", TODAY, FOOD))
    edited = await created(
        api, team, group, o, expense({o: "60.00"}, [m, o], "60.00", EARLIER, OTHER)
    )
    headers = {**o.headers, "If-Match": '"1"'}
    reversed_ = await api.http.post(
        f"/api/v1{team.path}/expenses/{gone['id']}/reverse",
        json={"reason": "Duplicate"},
        headers=headers,
    )
    assert reversed_.status_code == 200, reversed_.text
    changed = await api.http.put(
        f"/api/v1{team.path}/expenses/{edited['id']}",
        json={**expense({o: "80.00"}, [m, o], "80.00", EARLIER, OTHER), "reason": "Wrong total"},
        headers=headers,
    )
    assert changed.status_code == 200, changed.text
    [debt] = second["debts"]
    paid = await pay(api, team, o, payment(debt, "20.00"))
    assert paid.status_code == 201, paid.text
    return group


async def report(api: Api, team: Team, who: Person, path: str, **params: Any) -> Any:
    response = await api.call("GET", f"{team.path}/reports/{path}", who, **params)
    assert response.status_code == 200, response.text
    assert response.headers["cache-control"] == "private, no-store"
    return response.json()


def paid_share(paid: str, share: str, net: str) -> dict[str, str]:
    return {"paid": paid, "share": share, "net": net}


async def test_personal_report_counts_current_revisions_and_payments(api: Api, team: Team) -> None:
    await scenario(api, team)
    mine = await report(api, team, team.member, "personal")
    assert mine["from"] == (TODAY - timedelta(days=365)).isoformat()
    assert mine["to"] == TODAY.isoformat()
    assert mine["currency"] == "PKR"
    assert mine["totals"] == paid_share("290.00", "185.00", "105.00")
    assert mine["by_month"] == [
        {"month": month(EARLIER), **paid_share("90.00", "85.00", "5.00")},
        {"month": month(TODAY), **paid_share("200.00", "100.00", "100.00")},
    ]
    assert mine["by_category"] == [
        {
            "category": {"id": str(FOOD), "name": "Food & Dining"},
            **paid_share("200.00", "100.00", "100.00"),
        },
        {"category": {"id": str(OTHER), "name": "Other"}, **paid_share("90.00", "85.00", "5.00")},
    ]
    assert mine["settled"] == {"paid": "0.00", "received": "20.00"}
    # The owner owes 100.00; other owes 25.00 and is owed 40.00, so 15.00 net.
    assert mine["outstanding"] == {"owed_to_me": "100.00", "i_owe": "15.00", "net": "85.00"}
    balances = await api.ok("GET", f"{team.path}/balances/me", team.member)
    assert (balances["owed_to_me"], balances["i_owe"]) == ("100.00", "15.00")

    theirs = await report(api, team, team.other, "personal")
    assert theirs["totals"] == paid_share("180.00", "185.00", "-5.00")
    assert theirs["settled"] == {"paid": "20.00", "received": "0.00"}
    assert theirs["outstanding"] == {"owed_to_me": "15.00", "i_owe": "0.00", "net": "15.00"}

    # Someone in no group has nothing to report.
    empty = await report(api, team, team.viewer, "personal")
    assert empty["totals"] == paid_share("0.00", "0.00", "0.00")
    assert (empty["by_month"], empty["by_category"]) == ([], [])


async def test_reports_keep_to_the_period(api: Api, team: Team) -> None:
    group = await scenario(api, team)
    since = {"from": TODAY.replace(day=1).isoformat(), "to": TODAY.isoformat()}
    mine = await report(api, team, team.member, "personal", **since)
    assert mine["totals"] == paid_share("200.00", "100.00", "100.00")
    assert [m["month"] for m in mine["by_month"]] == [month(TODAY)]
    before = {"from": EARLIER.isoformat(), "to": EARLIER.isoformat()}
    assert (await report(api, team, team.member, "personal", **before))["settled"][
        "received"
    ] == "0.00"
    shown = await report(api, team, team.member, f"groups/{group}", **before)
    assert shown["totals"] == {"expense_count": 2, "amount": "170.00"}


async def test_group_report_adds_up_per_person_and_category(api: Api, team: Team) -> None:
    group = await scenario(api, team)
    found = await report(api, team, team.other, f"groups/{group}")
    assert found["group_id"] == group
    assert found["totals"] == {"expense_count": 3, "amount": "470.00"}
    assert found["by_month"] == [
        {"month": month(EARLIER), "expense_count": 2, "amount": "170.00"},
        {"month": month(TODAY), "expense_count": 1, "amount": "300.00"},
    ]
    assert found["by_category"] == [
        {
            "category": {"id": str(FOOD), "name": "Food & Dining"},
            "expense_count": 1,
            "amount": "300.00",
        },
        {"category": {"id": str(OTHER), "name": "Other"}, "expense_count": 2, "amount": "170.00"},
    ]
    assert found["people"] == [
        {
            "person": {"id": str(team.member.id), "display_name": "Member"},
            **paid_share("290.00", "185.00", "105.00"),
        },
        {
            "person": {"id": str(team.other.id), "display_name": "Other"},
            **paid_share("180.00", "185.00", "-5.00"),
        },
        {
            "person": {"id": str(team.owner.id), "display_name": "Owner"},
            **paid_share("0.00", "100.00", "-100.00"),
        },
    ]


async def test_group_report_is_only_for_those_who_can_open_the_group(api: Api, team: Team) -> None:
    group = await scenario(api, team)
    path = f"{team.path}/reports/groups/{group}"
    for who in (team.admin, team.viewer):
        assert codes(await api.call("GET", path, who)) == [(404, "not_found")]
    assert (await api.call("GET", path, team.outsider)).status_code == 404
    assert (await report(api, team, team.admin, f"groups/{group}", oversight="true"))["totals"][
        "expense_count"
    ] == 3
    assert codes(await api.call("GET", path, team.member, oversight="true")) == [(403, "forbidden")]
    alone = await create_group(api, team, team.admin, "Admin only")
    assert codes(await api.call("GET", f"{team.path}/reports/groups/{alone}", team.member)) == [
        (404, "not_found")
    ]
    missing = f"{team.path}/reports/groups/{uuid.uuid4()}"
    assert codes(await api.call("GET", missing, team.owner, oversight="true")) == [
        (404, "not_found")
    ]


async def test_workspace_report_is_for_owners_and_admins_and_their_groups(
    api: Api, team: Team
) -> None:
    await scenario(api, team)
    hidden = await create_group(api, team, team.admin, "Private")
    await add(api, team, hidden, team.admin, team.member)
    await created(
        api,
        team,
        hidden,
        team.admin,
        expense({team.admin: "1000.00"}, [team.admin, team.member], "1000.00", TODAY, FOOD),
    )

    for who in (team.member, team.viewer):
        assert codes(await api.call("GET", f"{team.path}/reports/workspace", who)) == [
            (403, "forbidden")
        ]
    # The owner is not in the admin's group: it stays out without oversight.
    seen = await report(api, team, team.owner, "workspace")
    assert seen["totals"] == {"expense_count": 3, "amount": "470.00"}
    assert seen["by_month"] == [
        {"month": month(EARLIER), "expense_count": 2, "amount": "170.00"},
        {"month": month(TODAY), "expense_count": 1, "amount": "300.00"},
    ]
    assert [c["amount"] for c in seen["by_category"]] == ["300.00", "170.00"]
    assert seen["open_balances"] == "165.00"  # 100.00 + 25.00 + 40.00
    everything = await report(api, team, team.owner, "workspace", oversight="true")
    assert everything["totals"] == {"expense_count": 4, "amount": "1470.00"}
    assert everything["open_balances"] == "665.00"
    theirs = await report(api, team, team.admin, "workspace")
    assert theirs["totals"] == {"expense_count": 1, "amount": "1000.00"}
    assert theirs["open_balances"] == "500.00"


async def test_reports_never_cross_workspaces(api: Api, team: Team) -> None:
    group = await scenario(api, team)
    elsewhere = (await api.ok("POST", "/workspaces", team.outsider, {"name": "Elsewhere"}))["id"]
    base = f"/workspaces/{elsewhere}/reports"
    switched = {"oversight_enabled": True}
    await api.ok("PATCH", f"/workspaces/{elsewhere}", team.outsider, switched)
    own = await api.ok("GET", f"{base}/workspace", team.outsider, oversight="true")
    assert own["totals"] == {"expense_count": 0, "amount": "0.00"}
    assert (own["by_month"], own["by_category"], own["open_balances"]) == ([], [], "0.00")
    personal = await api.ok("GET", f"{base}/personal", team.outsider)
    assert personal["outstanding"]["net"] == "0.00"
    crossed = await api.call("GET", f"{base}/groups/{group}", team.outsider, oversight="true")
    assert codes(crossed) == [(404, "not_found")]
    for path in ("personal", "workspace", f"groups/{group}"):
        assert (
            await api.call("GET", f"{team.path}/reports/{path}", team.outsider)
        ).status_code == 404
        assert (await api.call("GET", f"{base}/{path}", team.member)).status_code == 404


async def test_report_dates_are_checked(api: Api, team: Team) -> None:
    path = f"{team.path}/reports/personal"
    backwards = await api.call(
        "GET", path, team.member, **{"from": "2026-03-02", "to": "2026-03-01"}
    )
    too_long = await api.call(
        "GET", path, team.member, **{"from": "2024-12-31", "to": "2026-01-01"}
    )
    assert codes(backwards, too_long) == [(422, "invalid_period"), (422, "invalid_period")]
    for longest in (
        {"from": "2024-01-01", "to": "2024-12-31"},
        {"from": "2025-01-01", "to": "2026-01-01"},
    ):
        assert (await api.call("GET", path, team.member, **longest)).status_code == 200
    for bad in ({"from": "yesterday"}, {"to": "2026-02-30"}):
        assert (await api.call("GET", path, team.member, **bad)).status_code == 422
    workspace = await api.call(
        "GET",
        f"{team.path}/reports/workspace",
        team.owner,
        **{"from": "2026-05-01", "to": "2026-04-01"},
    )
    assert codes(workspace) == [(422, "invalid_period")]


async def test_a_viewer_reads_the_report_of_their_own_group(api: Api, team: Team) -> None:
    group = await scenario(api, team)
    await add(api, team, group, team.owner, team.viewer)
    found = await report(api, team, team.viewer, f"groups/{group}")
    assert found["totals"] == {"expense_count": 3, "amount": "470.00"}
    assert len(found["people"]) == 3


async def test_a_written_off_debt_is_no_longer_outstanding(api: Api, team: Team) -> None:
    group = await trip(api, team)
    [debt] = (await created_expense(api, team, group))["debts"]
    before = await report(api, team, team.owner, "personal")
    assert before["outstanding"] == {"owed_to_me": "150.00", "i_owe": "0.00", "net": "150.00"}
    assert (await report(api, team, team.owner, "workspace"))["open_balances"] == "150.00"

    await api.ok("POST", f"{team.path}/debts/{debt['id']}/write-off", team.owner)
    after = await report(api, team, team.owner, "personal")
    assert after["outstanding"] == {"owed_to_me": "0.00", "i_owe": "0.00", "net": "0.00"}
    assert after["totals"] == before["totals"]  # the expense itself still counts
    theirs = await report(api, team, team.member, "personal")
    assert theirs["outstanding"]["i_owe"] == "0.00"
    assert (await report(api, team, team.owner, "workspace"))["open_balances"] == "0.00"


async def created_expense(api: Api, team: Team, group: str) -> dict[str, Any]:
    """The owner pays 300.00 shared with the member, who owes 150.00."""
    o, m = team.owner, team.member
    return await created(api, team, group, o, expense({o: "300.00"}, [o, m], "300.00", TODAY, FOOD))


async def test_dates_at_the_ends_of_the_calendar_are_refused(api: Api, team: Team) -> None:
    group = await trip(api, team)
    paths = ("personal", "workspace", f"groups/{group}")
    for dates in (
        {"from": "9999-12-01", "to": "9999-12-31"},
        {"to": "9999-12-31"},
        {"from": "9999-12-31"},
        {"from": "0001-01-01", "to": "0001-01-02"},
        {"to": "0001-01-02"},
    ):
        for path in paths:
            response = await api.call("GET", f"{team.path}/reports/{path}", team.owner, **dates)
            assert codes(response) == [(422, "invalid_period")], (path, dates)
    late = {"from": "9999-12-01", "to": "9999-12-20"}
    for path in paths:
        assert (await report(api, team, team.owner, path, **late))["to"] == "9999-12-20"


@pytest.mark.usefixtures("one_window")
async def test_reports_are_rate_limited_per_user(
    api: Api, team: Team, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(routes, "REPORTS_PER_USER", 2)
    assert (await api.call("GET", f"{team.path}/reports/personal", team.owner)).status_code == 200
    assert (await api.call("GET", f"{team.path}/reports/workspace", team.owner)).status_code == 200
    limited = await api.call("GET", f"{team.path}/reports/personal", team.owner)
    assert codes(limited) == [(429, "rate_limited")]
    assert (await api.call("GET", f"{team.path}/reports/personal", team.member)).status_code == 200


async def test_a_removed_member_gets_404_on_every_report(api: Api, team: Team) -> None:
    group = await scenario(api, team)
    await add(api, team, group, team.owner, team.admin)
    paths = ("personal", "workspace", f"groups/{group}")
    for path in paths:
        assert (await report(api, team, team.admin, path))["currency"] == "PKR"
    removed = await api.call("DELETE", f"{team.path}/members/{team.admin.id}", team.owner)
    assert removed.status_code == 204, removed.text
    for path in paths:
        for params in ({}, {"oversight": "true"}):
            response = await api.call("GET", f"{team.path}/reports/{path}", team.admin, **params)
            assert codes(response) == [(404, "not_found")], (path, params)


async def test_leaving_a_group_with_an_open_balance_keeps_it_outstanding_only(
    api: Api, team: Team, seed: AsyncEngine
) -> None:
    group = await scenario(api, team)
    before = await report(api, team, team.member, "personal")
    # The API refuses leaving with an open balance, so build that state
    # directly, skipping the triggers.
    async with seed.begin() as conn:
        await conn.execute(text("SET LOCAL session_replication_role = replica"))
        await conn.execute(
            text(
                "UPDATE qrza.group_participants SET status = 'left', removed_at = now()"
                " WHERE group_id = :g AND user_id = :u"
            ),
            {"g": uuid.UUID(group), "u": team.member.id},
        )
    assert (await api.call("GET", f"{team.path}/groups/{group}", team.member)).status_code == 404

    after = await report(api, team, team.member, "personal")
    # Still owed and owing, exactly as before and as /balances/me says ...
    assert after["outstanding"] == before["outstanding"]
    assert after["outstanding"] == {"owed_to_me": "100.00", "i_owe": "15.00", "net": "85.00"}
    balances = await api.ok("GET", f"{team.path}/balances/me", team.member)
    assert (balances["owed_to_me"], balances["i_owe"]) == ("100.00", "15.00")
    # ... but nothing paid or shared in a group they can no longer open.
    assert after["totals"] == paid_share("0.00", "0.00", "0.00")
    assert (after["by_month"], after["by_category"]) == ([], [])
    assert codes(await api.call("GET", f"{team.path}/reports/groups/{group}", team.member)) == [
        (404, "not_found")
    ]


async def test_a_viewer_cannot_ask_for_oversight(api: Api, team: Team) -> None:
    group = await scenario(api, team)
    for params in ({}, {"oversight": "true"}):
        response = await api.call("GET", f"{team.path}/reports/workspace", team.viewer, **params)
        assert codes(response) == [(403, "forbidden")], params
    oversight = await api.call(
        "GET", f"{team.path}/reports/groups/{group}", team.viewer, oversight="true"
    )
    assert codes(oversight) == [(403, "forbidden")]
    # Even in a group of their own.
    await add(api, team, group, team.owner, team.viewer)
    oversight = await api.call(
        "GET", f"{team.path}/reports/groups/{group}", team.viewer, oversight="true"
    )
    assert codes(oversight) == [(403, "forbidden")]


async def test_former_members_keep_their_figures_but_lose_their_name(api: Api, team: Team) -> None:
    group = await trip(api, team)
    await add(api, team, group, team.owner, team.admin)
    a, m = team.admin, team.member
    # The admin pays 100.00 for themselves alone (no debt), so they may leave.
    await created(api, team, group, a, expense({a: "100.00"}, [a], "100.00", TODAY, FOOD))
    await created(api, team, group, m, expense({m: "40.00"}, [m], "40.00", TODAY, FOOD))
    left = await api.call("POST", f"{team.path}/leave", a)
    assert left.status_code == 204, left.text

    found = await report(api, team, team.member, f"groups/{group}")
    assert found["totals"] == {"expense_count": 2, "amount": "140.00"}
    people = {p["person"]["id"]: p for p in found["people"]}
    assert people[str(a.id)] == {
        "person": {"id": str(a.id), "display_name": None},
        **paid_share("100.00", "100.00", "0.00"),
    }
    assert people[str(m.id)]["person"]["display_name"] == "Member"
    assert "Admin" not in str(found)


async def test_report_statements_have_a_time_limit(
    api: Api, team: Team, monkeypatch: pytest.MonkeyPatch
) -> None:
    seen: list[str] = []
    spent = repo.spent

    async def watched(session: AsyncSession, *args: Any, **kwargs: Any) -> Any:
        seen.append((await session.execute(text("SHOW statement_timeout"))).scalar_one())
        return await spent(session, *args, **kwargs)

    monkeypatch.setattr(repo, "spent", watched)
    await report(api, team, team.owner, "workspace")
    assert seen == ["15s"]


async def test_a_report_that_runs_out_of_time_answers_503(
    api: Api, team: Team, monkeypatch: pytest.MonkeyPatch
) -> None:
    group = await trip(api, team)

    async def slow(session: AsyncSession, *args: Any, **kwargs: Any) -> Any:
        await session.execute(text("SELECT pg_sleep(2)"))
        raise AssertionError("the statement should have been cancelled")

    monkeypatch.setattr(repo, "STATEMENT_TIMEOUT_MS", 100)
    monkeypatch.setattr(repo, "spent", slow)
    monkeypatch.setattr(repo, "my_paid_share", slow)
    for path, params in (
        ("workspace", {}),
        ("workspace", {"oversight": "true"}),
        (f"groups/{group}", {}),
        ("personal", {}),
    ):
        response = await api.call("GET", f"{team.path}/reports/{path}", team.owner, **params)
        assert codes(response) == [(503, "report_timeout")], (path, params)
    # The connection is fine afterwards, with no limit left behind.
    monkeypatch.undo()
    assert (await report(api, team, team.owner, "workspace"))["open_balances"] == "0.00"
