"""Every group keeps a manager (migration 0025): a group its manager leaves behind,
by leaving or losing the workspace or by a role change, goes to the workspace
Owner."""

import asyncio
import uuid

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from qrza.core.db import TenantContext, tenant_session

from .helpers import Sessions, run
from .test_groups_api import Api, Person, Team, add, api, codes, create_group, team

pytestmark = pytest.mark.integration

__all__ = ["api", "team"]  # fixtures used by name


async def participants(api: Api, team: Team, group: str, who: Person) -> dict[str, str]:
    listed = await api.ok("GET", f"{team.path}/groups/{group}/participants", who)
    return {p["user_id"]: p["role"] for p in listed["items"]}


async def manages(api: Api, team: Team, group: str, who: Person) -> bool:
    response = await api.call("GET", f"{team.path}/groups/{group}", who)
    return response.status_code == 200 and bool(response.json()["is_manager"])


async def provenance(app_sessions: Sessions, team: Team, group: str) -> tuple[str, uuid.UUID]:
    """How the Owner's participation in ``group`` came about, read as the Owner."""
    [row] = await run(
        app_sessions,
        "SELECT joined_via, added_by FROM group_participants WHERE group_id = :g AND user_id = :o",
        user=team.owner.id,
        workspace=team.id,
        g=uuid.UUID(group),
        o=team.owner.id,
    )
    return row.joined_via, row.added_by


@pytest.mark.parametrize("how", ["leaves", "removed", "demoted"])
async def test_a_group_left_without_a_manager_goes_to_the_owner(
    api: Api, team: Team, app_sessions: Sessions, how: str
) -> None:
    group = await create_group(api, team, team.member)
    await add(api, team, group, team.member, team.other, team.viewer)
    assert (await api.call("GET", f"{team.path}/groups/{group}", team.owner)).status_code == 404

    if how == "leaves":
        assert (await api.call("POST", f"{team.path}/leave", team.member)).status_code == 204
    elif how == "removed":
        path = f"{team.path}/members/{team.member.id}"
        assert (await api.call("DELETE", path, team.admin)).status_code == 204
    else:
        await api.ok(
            "PATCH", f"{team.path}/members/{team.member.id}", team.admin, {"role": "viewer"}
        )

    assert await manages(api, team, group, team.owner)
    people = await participants(api, team, group, team.other)
    assert people[str(team.owner.id)] == "manager"
    # Recorded as a handover to the Owner, not as an addition by whoever caused it.
    assert await provenance(app_sessions, team, group) == ("handover", team.owner.id)
    # The Owner can manage it now: add someone, then hand it on and leave.
    await add(api, team, group, team.owner, team.admin)
    base = f"{team.path}/groups/{group}"
    assert (await api.call("POST", f"{base}/leave", team.owner)).status_code == 204
    assert await manages(api, team, group, team.admin)


async def test_an_admin_demoted_hands_their_group_to_the_owner(api: Api, team: Team) -> None:
    group = await create_group(api, team, team.admin)
    await add(api, team, group, team.admin, team.member)  # not the creator: no manager
    await api.ok("PATCH", f"{team.path}/members/{team.admin.id}", team.owner, {"role": "member"})
    # The Admin created it, so as a Member they still manage it: nothing changes.
    assert str(team.owner.id) not in await participants(api, team, group, team.member)
    await api.ok("PATCH", f"{team.path}/members/{team.admin.id}", team.owner, {"role": "viewer"})
    assert await manages(api, team, group, team.owner)


async def test_a_group_with_another_manager_or_nobody_left_is_not_handed_over(
    api: Api, team: Team
) -> None:
    managed = await create_group(api, team, team.member, "Managed")
    await add(api, team, managed, team.member, team.admin, team.other)
    alone = await create_group(api, team, team.member, "Alone")
    assert (await api.call("POST", f"{team.path}/leave", team.member)).status_code == 204
    assert str(team.owner.id) not in await participants(api, team, managed, team.admin)
    assert await manages(api, team, managed, team.admin)
    # Nobody is left in the other one, so there is nothing to manage.
    listed = await api.ok("GET", f"{team.path}/groups", team.owner)
    assert alone not in [g["id"] for g in listed["items"]]


async def test_an_archived_group_is_handed_over_too(api: Api, team: Team) -> None:
    group = await create_group(api, team, team.member)
    await add(api, team, group, team.member, team.other)
    await api.ok("POST", f"{team.path}/groups/{group}/archive", team.member)
    path = f"{team.path}/members/{team.member.id}"
    assert (await api.call("DELETE", path, team.owner)).status_code == 204
    assert await manages(api, team, group, team.owner)
    assert (await participants(api, team, group, team.other))[str(team.owner.id)] == "manager"


async def test_an_owner_who_had_left_the_group_comes_back_to_manage_it(
    api: Api, team: Team, app_sessions: Sessions
) -> None:
    group = await create_group(api, team, team.member)
    await add(api, team, group, team.member, team.owner, team.other)
    base = f"{team.path}/groups/{group}"
    assert (await api.call("POST", f"{base}/leave", team.owner)).status_code == 204
    assert not await manages(api, team, group, team.owner)
    path = f"{team.path}/members/{team.member.id}"
    assert (await api.call("DELETE", path, team.owner)).status_code == 204
    assert await manages(api, team, group, team.owner)
    # The row made active again keeps its first provenance: participant history
    # does not change (the audit log records the handover itself).
    assert await provenance(app_sessions, team, group) == ("direct", team.member.id)


async def test_handover_participations_are_out_of_reach_outside_the_trigger(
    api: Api, team: Team, app_sessions: Sessions
) -> None:
    """At trigger depth 0 nobody can use the handover policies, not even an Owner
    adding themselves to a group they cannot see."""
    group = await create_group(api, team, team.member)
    await add(api, team, group, team.member, team.other)
    for who, via, by in (
        (team.owner, "direct", team.owner),
        (team.admin, "direct", team.admin),
        (team.owner, "handover", team.owner),
        (team.admin, "handover", team.owner),
    ):
        with pytest.raises(DBAPIError):
            await run(
                app_sessions,
                "INSERT INTO group_participants (workspace_id, group_id, user_id,"
                " participant_type, added_by, joined_via)"
                " VALUES (:ws, :g, :o, 'member', :by, :via)",
                user=who.id,
                workspace=team.id,
                ws=team.id,
                g=uuid.UUID(group),
                o=team.owner.id,
                by=by.id,
                via=via,
            )
    for fn in (
        f"app.group_lacks_manager('{group}')",
        f"app.is_handover_target('{group}', '{team.owner.id}')",
    ):
        rows = await run(app_sessions, f"SELECT {fn} AS v", user=team.owner.id, workspace=team.id)
        assert rows[0].v is False
    rows = await run(
        app_sessions,
        "SELECT count(*) AS n FROM app.groups_to_check_for_handover(:u)",
        user=team.owner.id,
        workspace=team.id,
        u=team.member.id,
    )
    assert rows[0].n == 0


async def test_the_last_manager_still_cannot_just_leave_the_group(api: Api, team: Team) -> None:
    group = await create_group(api, team, team.member)
    await add(api, team, group, team.member, team.other)
    refused = await api.call("POST", f"{team.path}/groups/{group}/leave", team.member)
    assert codes(refused) == [(409, "last_manager")]


async def test_two_managers_losing_the_role_at_once_still_leave_a_manager(
    api: Api, team: Team, app_sessions: Sessions
) -> None:
    """Each change locks the person's groups before it checks them, so the second
    of two changes made at the same time sees the first and hands the group over."""
    group = await create_group(api, team, team.member)
    await add(api, team, group, team.member, team.admin, team.other)
    demote = text(
        "UPDATE workspace_members SET role = 'viewer' WHERE workspace_id = :ws AND user_id = :u"
    )
    context = TenantContext(user_id=team.owner.id, workspace_id=team.id)

    async def demote_member() -> None:
        async with tenant_session(app_sessions, context) as s:
            await s.execute(demote, {"ws": team.id, "u": team.member.id})

    async with tenant_session(app_sessions, context) as s:
        await s.execute(demote, {"ws": team.id, "u": team.admin.id})
        second = asyncio.create_task(demote_member())
        await asyncio.sleep(0.5)
        assert not second.done()  # waits for the first change's group lock
    await asyncio.wait_for(second, timeout=10)

    assert await manages(api, team, group, team.owner)
    assert (await participants(api, team, group, team.other))[str(team.owner.id)] == "manager"


async def test_the_handover_mark_alone_grants_nothing(
    api: Api, team: Team, app_sessions: Sessions
) -> None:
    """The handover rights need both the trigger's mark on the group and a
    trigger: setting the mark from a plain statement grants nothing."""
    group = await create_group(api, team, team.member)
    await add(api, team, group, team.member, team.other)
    rows = await run(
        app_sessions,
        "SELECT set_config('qrza.handover_group', :g, true) AS v,"
        " app.is_handover_target(:gid, :o) AS target",
        user=team.owner.id,
        workspace=team.id,
        g=group,
        gid=uuid.UUID(group),
        o=team.owner.id,
    )
    assert rows[0].target is False  # trigger depth 0, mark or not
