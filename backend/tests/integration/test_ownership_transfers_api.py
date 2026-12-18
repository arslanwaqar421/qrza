"""Workspace ownership transfer through the API, against the real database."""

import uuid
from typing import Any

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from qrza.modules.membership.api import routes

from .test_groups_api import Api, Person, Team, api, codes, team
from .test_settlements_api import owing

pytestmark = pytest.mark.integration

__all__ = ["api", "team"]  # fixtures used by name


def transfers(ws: Team) -> str:
    return f"{ws.path}/ownership-transfers"


async def offer(client: Api, ws: Team, to: Person, by: Person | None = None) -> Any:
    response = await client.call("POST", transfers(ws), by or ws.owner, {"to_user_id": str(to.id)})
    assert response.status_code == 201, response.text
    return response.json()


async def respond(client: Api, ws: Team, transfer: Any, action: str, who: Person) -> Any:
    return await client.call("POST", f"{transfers(ws)}/{transfer['id']}/{action}", who)


async def roles(client: Api, ws: Team, who: Person) -> dict[str, str]:
    members = await client.ok("GET", f"{ws.path}/members", who)
    return {m["id"]: m["role"] for m in members["items"]}


async def pending(client: Api, ws: Team, who: Person) -> Any:
    response = await client.call("GET", f"{transfers(ws)}/pending", who)
    assert response.status_code == 200, response.text
    assert response.headers["cache-control"] == "private, no-store"
    return response.json()["transfer"]


async def test_accepting_hands_ownership_over(api: Api, team: Team) -> None:
    offered = await api.call(
        "POST", transfers(team), team.owner, {"to_user_id": str(team.viewer.id)}
    )
    assert offered.status_code == 201, offered.text
    assert offered.headers["cache-control"] == "private, no-store"
    transfer = offered.json()
    assert transfer["workspace_id"] == team.ws
    assert transfer["from_user"] == {"id": str(team.owner.id), "display_name": "Owner"}
    assert transfer["to_user"] == {"id": str(team.viewer.id), "display_name": "Viewer"}
    assert (transfer["status"], transfer["responded_at"]) == ("pending", None)

    # Only the Owner and the target see the offer.
    for who in (team.owner, team.viewer):
        assert (await pending(api, team, who))["id"] == transfer["id"]
    for who in (team.admin, team.member):
        assert await pending(api, team, who) is None

    accepted = await respond(api, team, transfer, "accept", team.viewer)
    assert accepted.status_code == 200, accepted.text
    assert accepted.headers["cache-control"] == "private, no-store"
    body = accepted.json()
    assert body["status"] == "accepted"
    assert body["responded_at"] is not None

    expected = {str(team.viewer.id): "owner", str(team.owner.id): "admin"}
    found = await roles(api, team, team.member)
    assert {k: found[k] for k in expected} == expected
    assert list(found.values()).count("owner") == 1
    for who, role in ((team.viewer, "owner"), (team.owner, "admin")):
        assert (await api.ok("GET", team.path, who))["role"] == role
    assert await pending(api, team, team.viewer) is None

    # Replays after the end change nothing.
    for action in ("accept", "decline"):
        replay = await respond(api, team, transfer, action, team.viewer)
        assert codes(replay) == [(409, "transfer_not_pending")]
    gone = await respond(api, team, transfer, "cancel", team.owner)
    assert codes(gone) == [(404, "transfer_not_found")]

    # Owner-only actions follow the new Owner.
    refused = await api.call("POST", f"{team.path}/archive", team.owner)
    assert codes(refused) == [(403, "forbidden")]
    again = await api.call("POST", transfers(team), team.owner, {"to_user_id": str(team.admin.id)})
    assert codes(again) == [(403, "forbidden")]
    archived = await api.ok("POST", f"{team.path}/archive", team.viewer)
    assert archived["status"] == "archived"


async def test_the_new_owner_writes_off_and_the_former_one_cannot(api: Api, team: Team) -> None:
    _, debt = await owing(api, team)  # other owes member
    transfer = await offer(api, team, team.member)
    assert (await respond(api, team, transfer, "accept", team.member)).status_code == 200
    path = f"{team.path}/debts/{debt['id']}/write-off"
    assert codes(await api.call("POST", path, team.owner)) == [(403, "forbidden")]
    off = await api.ok("POST", path, team.member)
    assert off["status"] == "written_off"


async def test_the_target_declines_and_the_owner_cancels(api: Api, team: Team) -> None:
    before = await roles(api, team, team.owner)
    transfer = await offer(api, team, team.member)
    declined = await respond(api, team, transfer, "decline", team.member)
    assert declined.status_code == 200, declined.text
    assert declined.headers["cache-control"] == "private, no-store"
    assert declined.json()["status"] == "declined"
    assert declined.json()["responded_at"] is not None
    for action, who in (("decline", team.member), ("accept", team.member), ("cancel", team.owner)):
        assert codes(await respond(api, team, transfer, action, who)) == [
            (409, "transfer_not_pending")
        ]

    second = await offer(api, team, team.member)
    cancelled = await respond(api, team, second, "cancel", team.owner)
    assert cancelled.status_code == 200, cancelled.text
    assert cancelled.json()["status"] == "cancelled"
    for action in ("accept", "decline"):
        assert codes(await respond(api, team, second, action, team.member)) == [
            (409, "transfer_not_pending")
        ]
    assert await pending(api, team, team.owner) is None
    assert await roles(api, team, team.owner) == before


async def test_only_one_offer_is_pending(api: Api, team: Team) -> None:
    await offer(api, team, team.admin)
    response = await api.call(
        "POST", transfers(team), team.owner, {"to_user_id": str(team.member.id)}
    )
    assert codes(response) == [(409, "transfer_already_pending")]


async def test_only_the_owner_offers(api: Api, team: Team) -> None:
    for who in (team.admin, team.member, team.viewer):
        response = await api.call("POST", transfers(team), who, {"to_user_id": str(team.other.id)})
        assert codes(response) == [(403, "forbidden")]


async def test_ownership_goes_only_to_another_active_member(api: Api, team: Team) -> None:
    await api.ok("POST", f"{team.path}/leave", team.other)
    for target in (team.owner.id, team.outsider.id, team.other.id, uuid.uuid4()):
        response = await api.call("POST", transfers(team), team.owner, {"to_user_id": str(target)})
        assert codes(response) == [(422, "invalid_transfer_target")]
    for body in ({}, {"to_user_id": "nope"}, {"to_user_id": str(team.member.id), "status": "x"}):
        response = await api.call("POST", transfers(team), team.owner, body)
        assert response.status_code == 422, response.text
    assert await pending(api, team, team.owner) is None


async def test_only_the_target_accepts_or_declines(api: Api, team: Team) -> None:
    transfer = await offer(api, team, team.member)
    # The Owner sees it but is not its target.
    for action in ("accept", "decline"):
        assert codes(await respond(api, team, transfer, action, team.owner)) == [(403, "forbidden")]
    # The target cannot withdraw the Owner's offer.
    assert codes(await respond(api, team, transfer, "cancel", team.member)) == [(403, "forbidden")]
    # Anyone else does not see it at all.
    for who in (team.admin, team.other, team.viewer):
        for action in ("accept", "decline", "cancel"):
            assert codes(await respond(api, team, transfer, action, who)) == [
                (404, "transfer_not_found")
            ]
    assert (await pending(api, team, team.member))["status"] == "pending"


async def test_leaving_ends_the_offer_to_the_target(api: Api, team: Team) -> None:
    transfer = await offer(api, team, team.member)
    await api.ok("POST", f"{team.path}/leave", team.member)
    for action in ("accept", "decline"):
        assert codes(await respond(api, team, transfer, action, team.member)) == [
            (404, "not_found")
        ]
    # The offer ended with the membership and no longer holds the pending slot.
    assert await pending(api, team, team.owner) is None
    assert codes(await respond(api, team, transfer, "cancel", team.owner)) == [
        (409, "transfer_not_pending")
    ]
    assert (await offer(api, team, team.admin))["status"] == "pending"
    assert (await roles(api, team, team.owner))[str(team.owner.id)] == "owner"


@pytest.mark.parametrize("remover", ["owner", "admin"])
async def test_removal_ends_the_offer_to_the_target(api: Api, team: Team, remover: str) -> None:
    transfer = await offer(api, team, team.member)
    by = getattr(team, remover)
    removed = await api.call("DELETE", f"{team.path}/members/{team.member.id}", by)
    assert removed.status_code == 204, removed.text
    assert await pending(api, team, team.owner) is None
    assert codes(await respond(api, team, transfer, "cancel", team.owner)) == [
        (409, "transfer_not_pending")
    ]
    assert (await offer(api, team, team.other))["status"] == "pending"


async def test_a_pending_offer_to_a_former_member_does_not_block_a_new_one(
    api: Api, team: Team, seed: AsyncEngine
) -> None:
    transfer = await offer(api, team, team.member)
    # A membership ended without the database's own clean-up (triggers off for
    # this one superuser transaction), leaving the offer pending.
    async with seed.begin() as conn:
        await conn.execute(text("SET LOCAL session_replication_role = replica"))
        await conn.execute(
            text(
                "UPDATE qrza.workspace_members SET status = 'left', left_at = now()"
                " WHERE workspace_id = :ws AND user_id = :id"
            ),
            {"ws": team.id, "id": team.member.id},
        )
    assert (await pending(api, team, team.owner))["id"] == transfer["id"]
    fresh = await offer(api, team, team.admin)
    assert (await pending(api, team, team.owner))["id"] == fresh["id"]
    async with seed.begin() as conn:
        status = await conn.scalar(
            text("SELECT status FROM qrza.ownership_transfers WHERE id = :id"),
            {"id": uuid.UUID(transfer["id"])},
        )
    assert status == "cancelled"


async def test_transfer_writes_are_rate_limited_per_user(
    api: Api, team: Team, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(routes, "TRANSFER_WRITES_PER_USER", 1)
    transfer = await offer(api, team, team.member)
    again = await api.call("POST", transfers(team), team.owner, {"to_user_id": str(team.admin.id)})
    assert again.status_code == 429
    assert (await respond(api, team, transfer, "decline", team.member)).status_code == 200
    assert (await respond(api, team, transfer, "decline", team.member)).status_code == 429


async def test_outsiders_and_other_workspaces_get_404(api: Api, team: Team) -> None:
    transfer = await offer(api, team, team.member)
    outsider = team.outsider
    for method, path, body in (
        ("GET", f"{transfers(team)}/pending", None),
        ("POST", transfers(team), {"to_user_id": str(outsider.id)}),
        ("POST", f"{transfers(team)}/{transfer['id']}/accept", None),
        ("POST", f"{transfers(team)}/{transfer['id']}/cancel", None),
    ):
        assert codes(await api.call(method, path, outsider, body)) == [(404, "not_found")]
    # The same transfer named under the outsider's own workspace does not exist there.
    elsewhere = (await api.ok("POST", "/workspaces", outsider, {"name": "Mine"}))["id"]
    for action in ("accept", "decline", "cancel"):
        response = await api.call(
            "POST",
            f"/workspaces/{elsewhere}/ownership-transfers/{transfer['id']}/{action}",
            outsider,
        )
        assert codes(response) == [(404, "transfer_not_found")]


async def test_personal_and_archived_workspaces_refuse_offers(api: Api, team: Team) -> None:
    listed = await api.ok("GET", "/workspaces", team.owner)
    personal = next(w for w in listed["items"] if w["type"] == "personal")
    response = await api.call(
        "POST",
        f"/workspaces/{personal['id']}/ownership-transfers",
        team.owner,
        {"to_user_id": str(team.member.id)},
    )
    assert codes(response) == [(409, "personal_workspace_restricted")]

    transfer = await offer(api, team, team.member)
    await api.ok("POST", f"{team.path}/archive", team.owner)
    assert codes(await respond(api, team, transfer, "accept", team.member)) == [
        (409, "workspace_archived")
    ]
    assert (await respond(api, team, transfer, "cancel", team.owner)).status_code == 200
    response = await api.call(
        "POST", transfers(team), team.owner, {"to_user_id": str(team.member.id)}
    )
    assert codes(response) == [(409, "workspace_archived")]


async def test_an_archived_workspace_still_lets_the_target_decline(api: Api, team: Team) -> None:
    transfer = await offer(api, team, team.member)
    await api.ok("POST", f"{team.path}/archive", team.owner)
    assert codes(await respond(api, team, transfer, "accept", team.member)) == [
        (409, "workspace_archived")
    ]
    declined = await respond(api, team, transfer, "decline", team.member)
    assert declined.status_code == 200, declined.text
    assert declined.json()["status"] == "declined"
    assert (await roles(api, team, team.owner))[str(team.owner.id)] == "owner"
