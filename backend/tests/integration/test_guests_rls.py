"""Guests in the database (migration 0065): what row-level security and the helper
functions let an external participant reach, whatever the API does."""

import uuid
from dataclasses import dataclass

import pytest
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncEngine

from .helpers import (
    Sessions,
    run,
)
from .test_expenses_api import body
from .test_group_invitations_api import answer, api, invited_token, joined, trip
from .test_groups_api import Api, Team, add, create_group, team
from .test_settlements_api import pay, payment
from .test_workspaces_api import verify

pytestmark = pytest.mark.integration

__all__ = ["api", "team", "trip"]  # fixtures used by name

DEBTS = "SELECT id FROM debts"
SETTLEMENTS = "SELECT id FROM settlements"
UPLOAD = (
    "INSERT INTO files (workspace_id, purpose, content_type, size_bytes)"
    " VALUES (app.current_workspace(), 'expense_receipt', 'image/png', 10)"
)


@dataclass(frozen=True)
class Old:
    """A settled debt between the member and ``other`` in a group ``other`` left."""

    debt: uuid.UUID
    settlement: uuid.UUID


@pytest.fixture
async def old(api: Api, team: Team, trip: str, seed: AsyncEngine) -> Old:
    """``other`` was a member with a settled debt in a second group, left the
    workspace and is back as a guest of ``trip`` alone."""
    group = await create_group(api, team, team.member, "Old")
    await add(api, team, group, team.member, team.other)
    made = await api.ok(
        "POST",
        f"{team.path}/groups/{group}/expenses",
        team.member,
        body(team.member, team.member, team.other),
    )
    [debt] = made["debts"]
    paid = (await pay(api, team, team.other, payment(debt, "150.00"))).json()
    await api.ok("POST", f"{team.path}/leave", team.other)
    await verify(seed, team.other)
    token = await invited_token(api, team, trip, team.member, team.other)
    assert (await answer(api, "accept", team.other, token)).status_code == 200
    return Old(uuid.UUID(debt["id"]), uuid.UUID(paid["id"]))


async def test_a_party_who_is_no_member_sees_only_debts_of_their_group(
    api: Api, team: Team, trip: str, old: Old, app_sessions: Sessions
) -> None:
    guest = team.other.id
    assert await run(app_sessions, DEBTS, user=guest, workspace=team.id) == []
    assert await run(app_sessions, SETTLEMENTS, user=guest, workspace=team.id) == []
    # The member, party to the same debt, still does.
    seen = await run(app_sessions, DEBTS, user=team.member.id, workspace=team.id)
    assert old.debt in {r.id for r in seen}
    # A debt in the guest's own group shows.
    made = await api.ok(
        "POST",
        f"{team.path}/groups/{trip}/expenses",
        team.member,
        body(team.member, team.member, team.other),
    )
    seen = await run(app_sessions, DEBTS, user=guest, workspace=team.id)
    assert [str(r.id) for r in seen] == [made["debts"][0]["id"]]


async def test_a_member_who_left_the_group_still_sees_their_own_debts(
    api: Api, team: Team, trip: str, app_sessions: Sessions
) -> None:
    made = await api.ok(
        "POST",
        f"{team.path}/groups/{trip}/expenses",
        team.member,
        body(team.member, team.member, team.other),
    )
    [debt] = made["debts"]
    await pay(api, team, team.other, payment(debt, "150.00"))
    await api.ok("POST", f"{team.path}/groups/{trip}/leave", team.other)
    seen = await run(app_sessions, DEBTS, user=team.other.id, workspace=team.id)
    assert [str(r.id) for r in seen] == [debt["id"]]


async def test_only_contributors_and_guests_upload(
    api: Api, team: Team, trip: str, app_sessions: Sessions
) -> None:
    async def upload(who: uuid.UUID) -> None:
        await run(app_sessions, UPLOAD, user=who, workspace=team.id)

    for who in (team.outsider.id, team.viewer.id):
        with pytest.raises(DBAPIError, match="row-level security"):
            await upload(who)
    await joined(api, team, trip)
    await upload(team.outsider.id)
    await upload(team.member.id)
    # Each sees their own upload alone, until it is attached to something.
    for person in (team.outsider.id, team.member.id):
        seen = await run(
            app_sessions, "SELECT uploader_id FROM files", user=person, workspace=team.id
        )
        assert [r.uploader_id for r in seen] == [person]
    await api.ok("POST", f"{team.path}/groups/{trip}/leave", team.outsider)
    with pytest.raises(DBAPIError, match="row-level security"):
        await upload(team.outsider.id)


async def test_a_workspaces_currency_is_told_to_members_and_guests_only(
    api: Api, team: Team, trip: str, app_sessions: Sessions
) -> None:
    async def currency(who: uuid.UUID) -> str | None:
        [row] = await run(
            app_sessions, "SELECT app.workspace_currency() AS c", user=who, workspace=team.id
        )
        return row.c

    assert await currency(team.viewer.id) == "PKR"
    assert await currency(team.outsider.id) is None
    await joined(api, team, trip)
    assert await currency(team.outsider.id) == "PKR"
    # Nothing else of the workspace opened with it.
    for table in ("workspaces", "workspace_members", "workspace_invitations"):
        rows = await run(
            app_sessions,
            f"SELECT 1 FROM {table} WHERE {'id' if table == 'workspaces' else 'workspace_id'}"  # noqa: S608
            " = app.current_workspace()",
            user=team.outsider.id,
            workspace=team.id,
        )
        assert rows == [], table


async def test_shared_groups_answer_for_the_caller_alone(
    api: Api, team: Team, trip: str, app_sessions: Sessions
) -> None:
    await joined(api, team, trip)
    query = "SELECT group_id FROM app.my_shared_groups()"
    # With or without a workspace in context.
    for workspace in (None, team.id):
        mine = await run(app_sessions, query, user=team.outsider.id, workspace=workspace)
        assert [str(r.group_id) for r in mine] == [trip]
    assert await run(app_sessions, query, user=team.member.id, workspace=team.id) == []
    assert await run(app_sessions, query, user=None, workspace=team.id) == []
