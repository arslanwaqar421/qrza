"""The audit log, group activity and audited oversight, against the real database."""

import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from qrza.core.db import TenantContext, sqlstate, tenant_session

from .test_expenses_api import body, post, trip
from .test_groups_api import Api, Person, Team, add, api, codes, create_group, set_oversight, team
from .test_settlements_api import owing, pay, payment

pytestmark = pytest.mark.integration

__all__ = ["api", "team"]  # fixtures used by name

NO_STORE = "private, no-store"


async def log(api: Api, team: Team, who: Person, **params: Any) -> dict[str, Any]:
    response = await api.call("GET", f"{team.path}/audit-events", who, **params)
    assert response.status_code == 200, response.text
    assert response.headers["cache-control"] == NO_STORE
    found: dict[str, Any] = response.json()
    return found


async def activity(api: Api, team: Team, group: str, who: Person, **params: Any) -> dict[str, Any]:
    response = await api.call("GET", f"{team.path}/groups/{group}/activity", who, **params)
    assert response.status_code == 200, response.text
    assert response.headers["cache-control"] == NO_STORE
    found: dict[str, Any] = response.json()
    return found


def actions(page: dict[str, Any]) -> list[str]:
    return [e["action"] for e in page["data"]]


async def test_the_log_records_who_did_what_newest_first(api: Api, team: Team) -> None:
    group = await trip(api, team)  # created by the owner, member and other added
    created = await post(api, team, group, team.member, body(team.member, team.member, team.other))
    expense = created.json()
    path = f"{team.path}/expenses/{expense['id']}"
    change = body(team.member, team.member, team.other, amount="500.00", reason="Wrong total")
    edited = await api.http.put(
        f"/api/v1{path}", json=change, headers={**team.member.headers, "If-Match": '"1"'}
    )
    assert edited.status_code == 200, edited.text
    await api.ok("PATCH", f"{team.path}/members/{team.viewer.id}", team.owner, {"role": "member"})

    page = await log(api, team, team.owner, limit=5)
    assert actions(page) == [
        "member.role_changed",
        "expense.edited",
        "expense.created",
        "participant.added",
        "participant.added",
    ]
    role, edit, made = page["data"][:3]
    assert role["summary"] == "Owner changed Viewer's role from viewer to member"
    assert (role["before"], role["after"]) == ({"role": "viewer"}, {"role": "member"})
    assert role["actor"] == {"id": str(team.owner.id), "display_name": "Owner"}
    assert (role["actor_type"], role["entity_type"], role["entity_id"]) == (
        "user",
        "member",
        str(team.viewer.id),
    )
    assert role["group_id"] is None
    assert set(role) == {
        "id",
        "actor",
        "actor_type",
        "action",
        "entity_type",
        "entity_id",
        "group_id",
        "summary",
        "before",
        "after",
        "created_at",
    }
    assert edit["summary"] == 'Member edited "Groceries": PKR 300.00 to PKR 500.00'
    assert edit["before"]["amount"] == "300.00"
    assert edit["after"]["amount"] == "500.00"
    assert edit["after"]["reason"] == "Wrong total"
    assert (edit["group_id"], edit["entity_id"]) == (group, expense["id"])
    assert made["summary"] == 'Member added "Groceries" (PKR 300.00)'
    # The next page goes on where this one stopped, by cursor.
    rest = await log(api, team, team.owner, limit=5, cursor=page["next_cursor"])
    ten = await log(api, team, team.owner, limit=10)
    assert actions(page) + actions(rest) == actions(ten)
    assert [e["id"] for e in page["data"] + rest["data"]] == [e["id"] for e in ten["data"]]
    bad = await api.call("GET", f"{team.path}/audit-events", team.owner, cursor="W10")
    assert bad.status_code == 400
    assert bad.json()["code"] == "invalid_cursor"
    # The workspace's own history goes back to the members joining.
    everything = await log(api, team, team.owner, limit=100)
    assert "member.joined" in actions(everything)
    assert "group.created" in actions(everything)


async def test_only_owners_and_admins_read_the_log(api: Api, team: Team) -> None:
    for who in (team.member, team.viewer):
        response = await api.call("GET", f"{team.path}/audit-events", who)
        assert codes(response) == [(403, "forbidden")], who
    outsider = await api.call("GET", f"{team.path}/audit-events", team.outsider)
    assert codes(outsider) == [(404, "not_found")]
    # Nothing of another workspace shows.
    mine = await api.ok("POST", "/workspaces", team.outsider, {"name": "Elsewhere"})
    page = await log(api, team, team.owner, limit=100)
    assert all(e["entity_id"] != mine["id"] for e in page["data"])


async def test_filters_narrow_the_log(api: Api, team: Team) -> None:
    group = await trip(api, team)
    created = await post(api, team, group, team.member, body(team.member, team.member, team.other))
    expense_id = created.json()["id"]
    by_member = await log(api, team, team.owner, actor_id=str(team.member.id))
    # The member's own joining (by invitation link) and the expense they added.
    assert actions(by_member) == ["expense.created", "member.joined"]
    by_entity = await log(api, team, team.owner, entity_type="expense", entity_id=expense_id)
    assert actions(by_entity) == ["expense.created"]
    by_action = await log(api, team, team.owner, action="group.created")
    assert [e["entity_id"] for e in by_action["data"]] == [group]
    in_group = await log(api, team, team.owner, group_id=group)
    assert actions(in_group) == [
        "expense.created",
        "participant.added",
        "participant.added",
        "group.created",
    ]
    later = (datetime.now(UTC) + timedelta(minutes=5)).isoformat()
    assert (await log(api, team, team.owner, **{"from": later}))["data"] == []
    assert len((await log(api, team, team.owner, to=later))["data"]) > 0
    early = (datetime.now(UTC) - timedelta(days=1)).isoformat()
    backwards = await api.call(
        "GET", f"{team.path}/audit-events", team.owner, **{"from": later, "to": early}
    )
    assert codes(backwards) == [(422, "invalid_period")]
    for bad in ({"action": "DROP TABLE"}, {"entity_type": "a.b"}, {"from": "2026-01-01T00:00"}):
        refused = await api.call("GET", f"{team.path}/audit-events", team.owner, **bad)
        assert refused.status_code == 422, bad


async def test_settlements_write_offs_and_invitations_are_recorded(api: Api, team: Team) -> None:
    group, debt = await owing(api, team)
    paid = await pay(api, team, team.other, payment(debt, "50.00"))
    assert paid.status_code == 201, paid.text
    off = await api.call("POST", f"{team.path}/debts/{debt['id']}/write-off", team.owner)
    assert off.status_code == 200, off.text
    invited = await api.ok(
        "POST",
        f"{team.path}/invitations",
        team.owner,
        {"kind": "email", "email": "Friend.Person@example.test", "role": "member"},
    )
    await api.ok("POST", f"{team.path}/invitations/{invited['id']}/revoke", team.owner)

    page = await log(api, team, team.owner, limit=4)
    assert actions(page) == [
        "invitation.revoked",
        "invitation.created",
        "debt.written_off",
        "settlement.recorded",
    ]
    revoked, made, off_event, settled = page["data"]
    assert made["summary"] == "Owner invited f***@example.test as member"
    assert made["after"]["email"] == "f***@example.test"
    assert "friend.person" not in str(page).lower()
    assert revoked["summary"] == "Owner revoked the invitation for f***@example.test"
    assert off_event["summary"] == "Owner wrote off PKR 100.00 owed by Other"
    assert off_event["group_id"] == group
    assert settled["summary"] == "Other recorded a payment of PKR 50.00 from Other to Member"
    assert settled["after"]["status"] == "completed"


async def test_the_group_timeline_is_for_people_who_see_the_group(api: Api, team: Team) -> None:
    group = await trip(api, team)
    created = await post(api, team, group, team.member, body(team.member, team.member, team.other))
    assert created.status_code == 201, created.text
    await api.ok("PATCH", f"{team.path}/members/{team.viewer.id}", team.owner, {"role": "member"})
    elsewhere = await create_group(api, team, team.admin, "Office")

    page = await activity(api, team, group, team.other)
    # Workspace events and other groups stay out.
    assert actions(page) == [
        "expense.created",
        "participant.added",
        "participant.added",
        "group.created",
    ]
    assert set(page["data"][0]) == {
        "id",
        "actor",
        "action",
        "entity_type",
        "entity_id",
        "summary",
        "created_at",
    }
    assert [e["summary"] for e in page["data"][1:]] == [
        "Owner added Other to the group",
        "Owner added Member to the group",
        'Owner created the group "Trip"',
    ]
    one = await activity(api, team, group, team.member, limit=1)
    two = await activity(api, team, group, team.member, limit=1, cursor=one["next_cursor"])
    assert [e["id"] for e in one["data"] + two["data"]] == [e["id"] for e in page["data"][:2]]

    # Not in the group: the same 404 as for no group; an outsider sees nothing.
    for who, code in ((team.admin, "not_found"), (team.viewer, "not_found")):
        missing = await api.call("GET", f"{team.path}/groups/{group}/activity", who)
        assert codes(missing) == [(404, code)]
    unknown = await api.call("GET", f"{team.path}/groups/{uuid.uuid4()}/activity", team.member)
    assert codes(unknown) == [(404, "not_found")]
    outsider = await api.call("GET", f"{team.path}/groups/{group}/activity", team.outsider)
    assert codes(outsider) == [(404, "not_found")]
    # The admin's own group shows only its own events.
    assert actions(await activity(api, team, elsewhere, team.admin)) == ["group.created"]


async def test_oversight_reads_are_audited_and_visible_to_the_group(api: Api, team: Team) -> None:
    group = await trip(api, team)
    await api.ok("GET", f"{team.path}/groups/{group}", team.admin, oversight="true")
    overseen = await activity(api, team, group, team.admin, oversight="true")
    assert actions(overseen)[0] == "oversight.read"
    await api.ok("GET", f"{team.path}/groups", team.admin, oversight="true")

    page = await log(api, team, team.owner, action="oversight.read")
    assert [(e["entity_type"], e["entity_id"]) for e in page["data"]] == [
        ("workspace", team.ws),
        ("group", group),
        ("group", group),
    ]
    assert page["data"][0]["summary"] == "Admin viewed the workspace's groups with oversight"
    assert page["data"][1]["summary"] == "Admin viewed the group Trip with oversight"
    # The group's people see who looked at it, the read of the activity included.
    seen = await activity(api, team, group, team.member)
    assert actions(seen)[:2] == ["oversight.read", "oversight.read"]
    # A read that found nothing is not recorded.
    missing = await api.call(
        "GET", f"{team.path}/groups/{uuid.uuid4()}", team.admin, oversight="true"
    )
    assert codes(missing) == [(404, "not_found")]
    assert len((await log(api, team, team.owner, action="oversight.read"))["data"]) == 3


async def test_oversight_reads_of_one_record_name_its_group_and_the_record(
    api: Api, team: Team
) -> None:
    """Reading an expense, its history or comments, or a debt, with oversight is
    recorded against the group it is in and the record read, so the group's
    people see it and the log says what was looked at."""
    group = await trip(api, team)  # the admin is not in it
    created = await post(api, team, group, team.member, body(team.member, team.member, team.other))
    assert created.status_code == 201, created.text
    expense_id = created.json()["id"]
    base = f"{team.path}/expenses/{expense_id}"
    detail = await api.ok("GET", base, team.admin, oversight="true")
    await api.ok("GET", f"{base}/history", team.admin, oversight="true")
    await api.ok("GET", f"{base}/comments", team.admin, oversight="true")
    debt_id = detail["debts"][0]["id"]
    await api.ok("GET", f"{team.path}/debts/{debt_id}", team.admin, oversight="true")

    page = await log(api, team, team.owner, action="oversight.read")
    in_trip = "in the group Trip with oversight"
    assert [
        (e["group_id"], e["entity_type"], e["entity_id"], e["summary"]) for e in page["data"]
    ] == [
        (group, "debt", debt_id, f"Admin viewed a debt {in_trip}"),
        (group, "expense", expense_id, f"Admin viewed the comments on an expense {in_trip}"),
        (group, "expense", expense_id, f"Admin viewed the history of an expense {in_trip}"),
        (group, "expense", expense_id, f"Admin viewed an expense {in_trip}"),
    ]
    seen = await activity(api, team, group, team.member)
    assert actions(seen)[:4] == ["oversight.read"] * 4
    # Without oversight a participant's own reads record nothing.
    await api.ok("GET", base, team.member)
    assert len((await log(api, team, team.owner, action="oversight.read"))["data"]) == 4


async def test_a_handover_is_recorded_as_one_not_as_an_addition(api: Api, team: Team) -> None:
    """A group left without a manager goes to the Owner (0025); the log says so,
    and does not say that the member who left added the Owner."""
    group = await create_group(api, team, team.member, "Flat")
    await add(api, team, group, team.member, team.other)
    assert (await api.call("POST", f"{team.path}/leave", team.member)).status_code == 204
    events = (await activity(api, team, group, team.owner))["data"]
    handed = [e for e in events if e["action"] == "participant.handed_over"]
    assert len(handed) == 1
    assert handed[0]["entity_id"] == str(team.owner.id)
    # The member who left can no longer see the Owner's name when it is written.
    assert handed[0]["summary"] == (
        "The group had no manager left, so it was handed to the workspace Owner"
    )
    assert not [
        e
        for e in events
        if e["action"] in ("participant.added", "participant.rejoined")
        and e["entity_id"] == str(team.owner.id)
    ]

    # An Owner who had left the group and is made active again: the same.
    again = await create_group(api, team, team.other, "Again")
    await add(api, team, again, team.other, team.owner, team.viewer)
    assert (
        await api.call("POST", f"{team.path}/groups/{again}/leave", team.owner)
    ).status_code == 204
    path = f"{team.path}/members/{team.other.id}"
    assert (await api.call("DELETE", path, team.admin)).status_code == 204
    events = (await activity(api, team, again, team.owner))["data"]
    assert events[0]["action"] == "participant.handed_over"
    assert events[0]["summary"] == (
        "The group had no manager left, so it was handed to Owner, the workspace Owner"
    )


async def test_oversight_needs_the_owners_switch(api: Api, team: Team) -> None:
    group = await trip(api, team)
    await set_oversight(api, team.ws, team.owner, False)
    for path in (f"/groups/{group}", f"/groups/{group}/activity", "/groups", "/expenses"):
        refused = await api.call("GET", f"{team.path}{path}", team.admin, oversight="true")
        assert codes(refused) == [(403, "oversight_disabled")], path
    # Without oversight people read what they take part in, as before.
    assert (await api.call("GET", f"{team.path}/groups/{group}", team.owner)).status_code == 200
    # Only the Owner turns it on; the database refuses an Admin.
    with pytest.raises(DBAPIError) as refused_admin:
        await set_oversight(api, team.ws, team.admin, True)
    assert sqlstate(refused_admin.value) == "42501"
    await set_oversight(api, team.ws, team.owner, True)
    assert (
        await api.call("GET", f"{team.path}/groups/{group}", team.admin, oversight="true")
    ).status_code == 200
    page = await log(api, team, team.admin, action="workspace.oversight_changed")
    assert [e["summary"] for e in page["data"]] == [
        "Owner turned oversight on",
        "Owner turned oversight off",
        "Owner turned oversight on",
    ]


async def test_the_owner_switches_oversight_through_the_api(api: Api, team: Team) -> None:
    path = team.path
    current = await api.ok("GET", path, team.admin)
    assert current["oversight_enabled"] is True
    for who in (team.admin, team.member):
        refused = await api.call("PATCH", path, who, {"oversight_enabled": False})
        assert codes(refused) == [(403, "forbidden")], who
    # An Admin's other changes still go through when the switch is not touched.
    renamed = await api.ok("PATCH", path, team.admin, {"name": "Renamed"})
    assert renamed["oversight_enabled"] is True
    null = await api.call("PATCH", path, team.owner, {"oversight_enabled": None})
    assert null.status_code == 422
    off = await api.ok("PATCH", path, team.owner, {"oversight_enabled": False})
    assert off["oversight_enabled"] is False
    group = await trip(api, team)
    refused = await api.call("GET", f"{path}/groups/{group}", team.admin, oversight="true")
    assert codes(refused) == [(403, "oversight_disabled")]
    page = await log(api, team, team.admin, action="workspace.oversight_changed")
    assert page["data"][0]["summary"] == "Owner turned oversight off"


async def test_the_log_is_no_way_round_oversight(api: Api, team: Team) -> None:
    """Owners and Admins outside a group never read its events in the log; they
    open its activity with oversight, which is audited and shown in the log."""
    private = await create_group(api, team, team.member, "Private")
    await add(api, team, private, team.member, team.other)
    created = await post(
        api, team, private, team.member, body(team.member, team.member, team.other)
    )
    assert created.status_code == 201, created.text
    for who in (team.owner, team.admin):
        page = await log(api, team, who, limit=100)
        assert all(e["group_id"] != private for e in page["data"]), who
        filtered = await log(api, team, who, group_id=private)
        assert filtered["data"] == [], who
        hidden = await api.call("GET", f"{team.path}/groups/{private}/activity", who)
        assert codes(hidden) == [(404, "not_found")], who
    overseen = await activity(api, team, private, team.admin, oversight="true")
    assert "expense.created" in actions(overseen)
    # The read itself shows to every Owner and Admin, though the group's other events do not.
    page = await log(api, team, team.owner, limit=100)
    reads = [e for e in page["data"] if e["group_id"] == private]
    assert [e["action"] for e in reads] == ["oversight.read"]
    assert reads[0]["summary"] == "Admin viewed the group Private with oversight"


async def test_events_carry_the_request_id(api: Api, team: Team) -> None:
    request_id = f"req-{uuid.uuid4().hex}"
    made = await api.http.post(
        f"/api/v1{team.path}/groups",
        json={"name": "Traced"},
        headers={**team.owner.headers, "X-Request-ID": request_id},
    )
    assert made.status_code == 201, made.text
    sessions = api.app.state.session_factory
    async with tenant_session(sessions, TenantContext(team.owner.id, team.id)) as s:
        found = await s.execute(
            text("SELECT request_id FROM audit_events WHERE entity_id = :g"),
            {"g": uuid.UUID(made.json()["id"])},
        )
        assert found.scalar_one() == request_id


def _denied(actor: str = ":me", group: str = "NULL", entity: str = ":ws") -> str:
    return (
        "INSERT INTO audit_events (workspace_id, group_id, actor_user_id, actor_type, action,"  # noqa: S608
        f" entity_type, entity_id, summary) VALUES (:ws, {group}, {actor}, 'user',"
        f" 'security.access_denied', 'workspace', {entity}, 'forged')"
    )


async def test_nobody_changes_deletes_or_forges_events(api: Api, team: Team) -> None:
    group = await create_group(api, team, team.owner)
    sessions = api.app.state.session_factory
    owner = TenantContext(team.owner.id, team.id)
    attempts = {
        "UPDATE audit_events SET summary = 'x'": "42501",
        "DELETE FROM audit_events": "42501",
        "TRUNCATE audit_events": "42501",
        # A direct insert is only an oversight read, with oversight on.
        "INSERT INTO audit_events (workspace_id, actor_user_id, actor_type, action,"
        " entity_type, summary) VALUES (:ws, :me, 'user', 'member.removed', 'member',"
        " 'forged')": "42501",
        "INSERT INTO audit_events (workspace_id, actor_user_id, actor_type, action,"
        " entity_type, summary) VALUES (:ws, :me, 'user', 'oversight.read', 'workspace',"
        " 'forged')": "42501",
        # Nor in someone else's name.
        "INSERT INTO audit_events (workspace_id, actor_user_id, actor_type, action,"
        " entity_type, summary) VALUES (:ws, :other, 'user', 'oversight.read', 'workspace',"
        " 'forged')": "42501",
        # A refused action is only the caller's own, about the workspace as a whole.
        _denied(actor=":other"): "42501",
        _denied(group=":g"): "42501",
        _denied(entity=":other"): "42501",
    }
    outcomes = {}
    for sql, expected in attempts.items():
        try:
            async with tenant_session(sessions, owner) as s:
                await s.execute(
                    text(sql),
                    {"ws": team.id, "me": team.owner.id, "other": team.admin.id, "g": group},
                )
            outcomes[sql] = "ok"
        except DBAPIError as error:
            outcomes[sql] = sqlstate(error) or str(error)
        assert outcomes[sql] == expected, sql
    # With oversight on, the Owner's own oversight read goes in.
    async with tenant_session(sessions, TenantContext(team.owner.id, team.id, oversight=True)) as s:
        await s.execute(
            text(
                "INSERT INTO audit_events (workspace_id, actor_user_id, actor_type, action,"
                " entity_type, summary) VALUES (:ws, :me, 'user', 'oversight.read',"
                " 'workspace', 'Owner looked')"
            ),
            {"ws": team.id, "me": team.owner.id},
        )
    # A member's own refusal goes in; an outsider's never does.
    values = {"ws": team.id, "me": team.viewer.id}
    async with tenant_session(sessions, TenantContext(team.viewer.id, team.id)) as s:
        await s.execute(text(_denied()), values)
    with pytest.raises(DBAPIError) as refused:
        async with tenant_session(sessions, TenantContext(team.outsider.id, team.id)) as s:
            await s.execute(text(_denied()), {"ws": team.id, "me": team.outsider.id})
    assert sqlstate(refused.value) == "42501"


async def test_external_participants_read_their_groups_timeline(api: Api, team: Team) -> None:
    group = await trip(api, team)
    await add(api, team, group, team.owner, team.admin)
    removed = await api.call(
        "DELETE", f"{team.path}/groups/{group}/participants/{team.admin.id}", team.owner
    )
    assert removed.status_code == 204, removed.text
    page = await activity(api, team, group, team.member)
    assert page["data"][0]["summary"] == "Owner removed Admin from the group"
    assert page["data"][0]["action"] == "participant.removed"


async def test_reversals_removals_and_ownership_transfers_are_recorded(
    api: Api, team: Team
) -> None:
    group = await trip(api, team)
    created = await post(api, team, group, team.owner, body(team.owner, team.owner, team.other))
    path = f"/api/v1{team.path}/expenses/{created.json()['id']}"
    reversed_ = await api.http.post(
        f"{path}/reverse",
        json={"reason": "Duplicate"},
        headers={**team.owner.headers, "If-Match": '"1"'},
    )
    assert reversed_.status_code == 200, reversed_.text
    removed = await api.call("DELETE", f"{team.path}/members/{team.viewer.id}", team.owner)
    assert removed.status_code == 204, removed.text
    offered = await api.ok(
        "POST", f"{team.path}/ownership-transfers", team.owner, {"to_user_id": str(team.admin.id)}
    )
    await api.ok("POST", f"{team.path}/ownership-transfers/{offered['id']}/accept", team.admin)

    page = await log(api, team, team.owner, limit=6)  # now an Admin, still in the group
    # Events of one transaction keep the order they were written in.
    assert [e["summary"] for e in page["data"]] == [
        "Owner handed over ownership and is now admin",
        "Admin became the owner of the workspace",
        "Admin accepted ownership of the workspace",
        "Owner offered ownership of the workspace to Admin",
        "Owner removed Viewer from the workspace",  # named, though no longer a member
        'Owner reversed "Groceries"',
    ]
    reversal = next(e for e in page["data"] if e["action"] == "expense.reversed")
    assert reversal["after"]["reason"] == "Duplicate"
    assert reversal["group_id"] == group
