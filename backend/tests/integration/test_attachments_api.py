"""Attaching files to expenses and settlements through the API, against the real
database, with object storage and the check queue faked (as in the upload tests)."""

import asyncio
import uuid
from typing import Any

import httpx2
import pytest
from sqlalchemy.ext.asyncio import AsyncEngine

from qrza.modules.attachments.api import routes

from .helpers import Sessions
from .test_expenses_api import body, post, trip
from .test_group_invitations_api import answer, api, invited_token
from .test_groups_api import Api, Person, Team, add, codes, create_group, team
from .test_settlements_api import demote, owing, pay, payment, policy
from .test_uploads_api import PNG, Fakes, ask, check, complete, fakes, request_upload
from .test_workspaces_api import verify

pytestmark = pytest.mark.integration

__all__ = ["api", "fakes", "team"]  # fixtures used by name

NO_STORE = "private, no-store"


async def ready(
    api: Api,
    team: Team,
    fakes: Fakes,
    app_sessions: Sessions,
    who: Person,
    *,
    purpose: str = "expense_receipt",
) -> str:
    """A file ``who`` uploaded for ``purpose``, checked and ready."""
    upload = await request_upload(api, team, who, ask(purpose=purpose))
    fakes.storage.put(upload["fields"]["key"], PNG, "image/png")
    assert (await complete(api, team, who, upload["file_id"])).status_code == 202
    request = fakes.queue.queued[-1]
    assert await check(app_sessions, fakes, request) == "ready"
    return str(upload["file_id"])


async def expense(api: Api, team: Team, group: str, who: Person, *sharing: Person) -> str:
    created = await post(api, team, group, who, body(who, *sharing))
    assert created.status_code == 201, created.text
    return str(created.json()["id"])


def expense_path(team: Team, expense_id: str) -> str:
    return f"{team.path}/expenses/{expense_id}/attachments"


async def attach(
    api: Api, team: Team, who: Person, expense_id: str, file_id: str
) -> httpx2.Response:
    return await api.call("POST", expense_path(team, expense_id), who, {"file_id": file_id})


async def detach(
    api: Api, team: Team, who: Person, expense_id: str, file_id: str
) -> httpx2.Response:
    return await api.call("DELETE", f"{expense_path(team, expense_id)}/{file_id}", who)


async def attach_proof(
    api: Api, team: Team, who: Person, settlement_id: str, file_id: str
) -> httpx2.Response:
    path = f"{team.path}/settlements/{settlement_id}/attachments"
    return await api.call("POST", path, who, {"file_id": file_id})


async def url_status(api: Api, team: Team, who: Person, file_id: str) -> int:
    return (await api.call("GET", f"{team.path}/files/{file_id}/url", who)).status_code


async def listed(api: Api, team: Team, who: Person, expense_id: str) -> list[str]:
    found = await api.ok("GET", f"{team.path}/expenses/{expense_id}", who)
    return [a["file_id"] for a in found["attachments"]]


# ---------------------------------------------------------------- expenses


async def test_a_receipt_is_attached_listed_and_downloadable_by_the_group(
    api: Api, team: Team, fakes: Fakes, app_sessions: Sessions
) -> None:
    group = await trip(api, team)  # owner, member, other
    spent = await expense(api, team, group, team.member, team.member, team.other)
    file_id = await ready(api, team, fakes, app_sessions, team.member)
    assert await url_status(api, team, team.other, file_id) == 404

    attached = await attach(api, team, team.member, spent, file_id)
    assert attached.status_code == 201, attached.text
    assert attached.headers["cache-control"] == NO_STORE
    shown = attached.json()
    assert set(shown) == {"file_id", "content_type", "size_bytes", "attached_by", "attached_at"}
    assert (shown["file_id"], shown["content_type"], shown["size_bytes"]) == (
        file_id,
        "image/png",
        len(fakes.storage.objects[f"ws/{team.ws}/{file_id}"].data),  # the clean copy
    )
    assert shown["attached_by"] == str(team.member.id)

    for who in (team.owner, team.member, team.other):
        detail = await api.ok("GET", f"{team.path}/expenses/{spent}", who)
        assert detail["attachments"] == [shown]
        assert await url_status(api, team, who, file_id) == 200
    # Not in the group: neither the expense nor the file.
    for who in (team.admin, team.viewer, team.outsider):
        assert await url_status(api, team, who, file_id) == 404
    # The list keeps its shape: no attachments there.
    page = await api.ok("GET", f"{team.path}/expenses", team.other)
    assert "attachments" not in page["data"][0]


async def test_detaching_takes_the_file_away_from_everyone_but_its_uploader(
    api: Api, team: Team, fakes: Fakes, app_sessions: Sessions
) -> None:
    group = await trip(api, team)
    spent = await expense(api, team, group, team.member, team.member, team.other)
    file_id = await ready(api, team, fakes, app_sessions, team.member)
    assert (await attach(api, team, team.member, spent, file_id)).status_code == 201

    # Someone else on the expense who is no Owner or Admin cannot detach it.
    assert codes(await detach(api, team, team.other, spent, file_id)) == [(403, "forbidden")]
    gone = await detach(api, team, team.owner, spent, file_id)
    assert gone.status_code == 204, gone.text
    assert gone.headers["cache-control"] == NO_STORE

    assert await listed(api, team, team.other, spent) == []
    assert await url_status(api, team, team.other, file_id) == 404
    assert await url_status(api, team, team.owner, file_id) == 404
    assert await url_status(api, team, team.member, file_id) == 200
    again = await detach(api, team, team.owner, spent, file_id)
    assert codes(again) == [(404, "attachment_not_found")]
    # A file is attached once only, even after it was detached.
    reattached = await attach(api, team, team.member, spent, file_id)
    assert codes(reattached) == [(409, "already_attached")]


async def test_who_attached_it_detaches_it(
    api: Api, team: Team, fakes: Fakes, app_sessions: Sessions
) -> None:
    group = await trip(api, team)
    spent = await expense(api, team, group, team.member, team.member, team.other)
    file_id = await ready(api, team, fakes, app_sessions, team.other)
    assert (await attach(api, team, team.other, spent, file_id)).status_code == 201
    assert (await detach(api, team, team.other, spent, file_id)).status_code == 204


async def test_only_people_on_the_expense_attach_their_own_ready_receipts(
    api: Api, team: Team, fakes: Fakes, app_sessions: Sessions
) -> None:
    group = await trip(api, team)
    await add(api, team, group, team.owner, team.viewer)
    spent = await expense(api, team, group, team.member, team.member)
    receipt = await ready(api, team, fakes, app_sessions, team.member)
    owners = await ready(api, team, fakes, app_sessions, team.owner)
    proof = await ready(api, team, fakes, app_sessions, team.member, purpose="settlement_proof")
    waiting = (await request_upload(api, team, team.member, ask()))["file_id"]

    refusals = {
        # In the group but not on the expense, or a Viewer.
        "owner": await attach(api, team, team.owner, spent, owners),
        "viewer": await attach(api, team, team.viewer, spent, receipt),
        # Not in the group, or not in the workspace.
        "admin": await attach(api, team, team.admin, spent, receipt),
        "outsider": await attach(api, team, team.outsider, spent, receipt),
        # Someone else's file, one never checked, one for a payment.
        "theirs": await attach(api, team, team.member, spent, owners),
        "unknown": await attach(api, team, team.member, spent, str(uuid.uuid4())),
        "waiting": await attach(api, team, team.member, spent, waiting),
        "proof": await attach(api, team, team.member, spent, proof),
        "no expense": await attach(api, team, team.member, str(uuid.uuid4()), receipt),
    }
    assert {k: codes(r)[0] for k, r in refusals.items()} == {
        "owner": (403, "forbidden"),
        "viewer": (403, "forbidden"),
        "admin": (404, "expense_not_found"),
        "outsider": (404, "not_found"),
        "theirs": (404, "file_not_found"),
        "unknown": (404, "file_not_found"),
        "waiting": (409, "file_not_ready"),
        "proof": (422, "invalid_file_purpose"),
        "no expense": (404, "expense_not_found"),
    }
    extra = await api.call(
        "POST", expense_path(team, spent), team.member, {"file_id": receipt, "x": 1}
    )
    assert codes(extra) == [(422, "validation_failed")]
    assert await listed(api, team, team.member, spent) == []


async def test_reversed_expenses_and_archived_groups_take_no_changes(
    api: Api, team: Team, fakes: Fakes, app_sessions: Sessions
) -> None:
    group = await trip(api, team)
    spent = await expense(api, team, group, team.owner, team.owner, team.other)
    kept = await ready(api, team, fakes, app_sessions, team.owner)
    assert (await attach(api, team, team.owner, spent, kept)).status_code == 201
    path = f"/api/v1{team.path}/expenses/{spent}/reverse"
    headers = {**team.owner.headers, "If-Match": '"1"'}
    reversed_ = await api.http.post(path, json={"reason": "Duplicate"}, headers=headers)
    assert reversed_.status_code == 200, reversed_.text
    assert [a["file_id"] for a in reversed_.json()["attachments"]] == [kept]

    late = await ready(api, team, fakes, app_sessions, team.owner)
    assert codes(await attach(api, team, team.owner, spent, late)) == [(409, "expense_reversed")]
    assert codes(await detach(api, team, team.owner, spent, kept)) == [(409, "expense_reversed")]

    solo = await create_group(api, team, team.member, "Solo")
    alone = await expense(api, team, solo, team.member, team.member)
    await api.ok("POST", f"{team.path}/groups/{solo}/archive", team.member)
    mine = await ready(api, team, fakes, app_sessions, team.member)
    assert codes(await attach(api, team, team.member, alone, mine)) == [(409, "group_archived")]


async def test_an_expense_takes_ten_files_even_when_attached_at_once(
    api: Api, team: Team, fakes: Fakes, app_sessions: Sessions
) -> None:
    group = await trip(api, team)
    spent = await expense(api, team, group, team.member, team.member, team.other)
    files = [await ready(api, team, fakes, app_sessions, team.member) for _ in range(12)]
    for file_id in files[:9]:
        assert (await attach(api, team, team.member, spent, file_id)).status_code == 201
    raced = await asyncio.gather(*(attach(api, team, team.member, spent, f) for f in files[9:11]))
    assert sorted(r.status_code for r in raced) == [201, 409]
    assert codes(next(r for r in raced if r.status_code == 409)) == [
        (409, "attachment_limit_reached")
    ]
    assert len(await listed(api, team, team.other, spent)) == 10
    # Detaching one frees a place.
    assert (await detach(api, team, team.member, spent, files[0])).status_code == 204
    assert (await attach(api, team, team.member, spent, files[11])).status_code == 201


async def test_files_and_records_of_another_workspace_are_not_found(
    api: Api, team: Team, fakes: Fakes, app_sessions: Sessions
) -> None:
    group = await trip(api, team)
    spent = await expense(api, team, group, team.member, team.member)
    here = await ready(api, team, fakes, app_sessions, team.member)

    mine = (await api.ok("POST", "/workspaces", team.member, {"name": "Mine"}))["id"]
    me = team.member
    elsewhere = Team(mine, me, me, me, me, me, team.outsider)
    solo = await create_group(api, elsewhere, team.member, "Solo")
    there_expense = await expense(api, elsewhere, solo, team.member, team.member)
    there = await ready(api, elsewhere, fakes, app_sessions, team.member)

    assert codes(await attach(api, team, team.member, spent, there)) == [(404, "file_not_found")]
    assert codes(await attach(api, elsewhere, team.member, there_expense, here)) == [
        (404, "file_not_found")
    ]
    assert codes(await attach(api, team, team.member, there_expense, here)) == [
        (404, "expense_not_found")
    ]
    assert (await attach(api, team, team.member, spent, here)).status_code == 201
    assert await url_status(api, elsewhere, team.member, here) == 404


async def test_attaching_and_detaching_are_rate_limited_per_user(
    api: Api, team: Team, fakes: Fakes, app_sessions: Sessions, monkeypatch: pytest.MonkeyPatch
) -> None:
    group = await trip(api, team)
    spent = await expense(api, team, group, team.member, team.member, team.other)
    first, second = [await ready(api, team, fakes, app_sessions, team.member) for _ in range(2)]
    theirs = await ready(api, team, fakes, app_sessions, team.other)
    monkeypatch.setattr(routes, "ATTACHMENT_CHANGES_PER_MINUTE", 1)
    assert (await attach(api, team, team.member, spent, first)).status_code == 201
    assert (await attach(api, team, team.member, spent, second)).status_code == 429
    assert (await detach(api, team, team.member, spent, first)).status_code == 429
    assert (await attach(api, team, team.other, spent, theirs)).status_code == 201


async def test_an_external_participant_sees_and_downloads_the_receipts(
    api: Api, team: Team, fakes: Fakes, app_sessions: Sessions, seed: AsyncEngine
) -> None:
    group = await create_group(api, team, team.member)
    await verify(seed, team.outsider)
    token = await invited_token(api, team, group, team.member, team.outsider)
    assert (await answer(api, "accept", team.outsider, token)).status_code == 200
    spent = await expense(api, team, group, team.member, team.member, team.outsider)
    file_id = await ready(api, team, fakes, app_sessions, team.member)
    assert (await attach(api, team, team.member, spent, file_id)).status_code == 201

    assert await listed(api, team, team.outsider, spent) == [file_id]
    assert await url_status(api, team, team.outsider, file_id) == 200
    # They attach only what they uploaded (see test_guests_api).
    refused = await attach(api, team, team.outsider, spent, file_id)
    assert codes(refused) == [(404, "file_not_found")]


# ---------------------------------------------------------------- settlements


async def paid(api: Api, team: Team) -> tuple[str, dict[str, Any]]:
    """``other`` pays the member back; returns the group and the settlement."""
    group, debt = await owing(api, team)
    made = await pay(api, team, team.other, {"debt_id": debt["id"], **_amount()})
    assert made.status_code == 201, made.text
    return group, made.json()


async def owed(api: Api, team: Team) -> tuple[str, str, dict[str, Any]]:
    """The member pays 300.00 shared with ``other``; returns the group, the
    expense and the debt (``other`` owes the member 150.00)."""
    group = await trip(api, team)
    created = await post(api, team, group, team.member, body(team.member, team.member, team.other))
    assert created.status_code == 201, created.text
    [debt] = created.json()["debts"]
    return group, str(created.json()["id"]), debt


def _amount() -> dict[str, Any]:
    return {"amount": {"amount": "50.00", "currency": "PKR"}, "method": "jazzcash"}


async def test_the_payer_and_the_recipient_attach_proof_the_group_can_see(
    api: Api, team: Team, fakes: Fakes, app_sessions: Sessions
) -> None:
    _, settlement = await paid(api, team)  # owner is in the group, not on the debt
    path = f"{team.path}/settlements/{settlement['id']}"
    proof = await ready(api, team, fakes, app_sessions, team.other, purpose="settlement_proof")
    attached = await attach_proof(api, team, team.other, settlement["id"], proof)
    assert attached.status_code == 201, attached.text
    assert attached.headers["cache-control"] == NO_STORE
    recipient = await ready(api, team, fakes, app_sessions, team.member, purpose="settlement_proof")
    assert (
        await attach_proof(api, team, team.member, settlement["id"], recipient)
    ).status_code == 201

    for who in (team.owner, team.member, team.other):
        detail = await api.ok("GET", path, who)
        assert [a["file_id"] for a in detail["attachments"]] == [proof, recipient]
        assert await url_status(api, team, who, proof) == 200
    for who in (team.admin, team.viewer, team.outsider):
        assert await url_status(api, team, who, proof) == 404
    listed_page = await api.ok("GET", f"{team.path}/settlements", team.member)
    assert "attachments" not in listed_page["data"][0]
    # No detach for proof.
    gone = await api.call("DELETE", f"{path}/attachments/{proof}", team.other)
    assert gone.status_code in (404, 405)


async def test_proof_comes_from_the_two_parties_up_to_three_files(
    api: Api, team: Team, fakes: Fakes, app_sessions: Sessions
) -> None:
    _, settlement = await paid(api, team)
    sid = settlement["id"]
    owners = await ready(api, team, fakes, app_sessions, team.owner, purpose="settlement_proof")
    receipt = await ready(api, team, fakes, app_sessions, team.other)
    refusals = {
        "owner": await attach_proof(api, team, team.owner, sid, owners),
        "admin": await attach_proof(api, team, team.admin, sid, owners),
        "receipt": await attach_proof(api, team, team.other, sid, receipt),
        "no settlement": await attach_proof(api, team, team.other, str(uuid.uuid4()), receipt),
    }
    assert {k: codes(r)[0] for k, r in refusals.items()} == {
        "owner": (403, "forbidden"),
        "admin": (404, "settlement_not_found"),
        "receipt": (422, "invalid_file_purpose"),
        "no settlement": (404, "settlement_not_found"),
    }
    files = [
        await ready(api, team, fakes, app_sessions, team.other, purpose="settlement_proof")
        for _ in range(4)
    ]
    for file_id in files[:3]:
        assert (await attach_proof(api, team, team.other, sid, file_id)).status_code == 201
    over = await attach_proof(api, team, team.other, sid, files[3])
    assert codes(over) == [(409, "attachment_limit_reached")]
    dup = await attach_proof(api, team, team.other, sid, files[0])
    assert codes(dup)[0][0] == 409


async def test_proof_goes_only_on_pending_or_completed_settlements(
    api: Api, team: Team, fakes: Fakes, app_sessions: Sessions
) -> None:
    await policy(api, team, "recipient_confirmation")
    _, debt = await owing(api, team)
    files = [
        await ready(api, team, fakes, app_sessions, team.other, purpose="settlement_proof")
        for _ in range(3)
    ]
    rejected = (await pay(api, team, team.other, {"debt_id": debt["id"], **_amount()})).json()
    assert rejected["status"] == "pending"
    assert (await attach_proof(api, team, team.other, rejected["id"], files[0])).status_code == 201
    path = f"{team.path}/settlements/{rejected['id']}/reject"
    await api.ok("POST", path, team.member, {"note": "Not seen"})
    late = await attach_proof(api, team, team.other, rejected["id"], files[1])
    assert codes(late) == [(409, "settlement_closed")]

    cancelled = (await pay(api, team, team.other, {"debt_id": debt["id"], **_amount()})).json()
    await api.ok("POST", f"{team.path}/settlements/{cancelled['id']}/cancel", team.other)
    late = await attach_proof(api, team, team.other, cancelled["id"], files[1])
    assert codes(late) == [(409, "settlement_closed")]


async def test_a_viewer_on_the_settlement_cannot_attach_proof(
    api: Api, team: Team, fakes: Fakes, app_sessions: Sessions
) -> None:
    _, settlement = await paid(api, team)  # other pays the member
    sid = settlement["id"]
    payers = await ready(api, team, fakes, app_sessions, team.other, purpose="settlement_proof")
    recipients = await ready(
        api, team, fakes, app_sessions, team.member, purpose="settlement_proof"
    )
    await demote(api, team, team.other)
    await demote(api, team, team.member)
    assert codes(await attach_proof(api, team, team.other, sid, payers)) == [(403, "forbidden")]
    refused = await attach_proof(api, team, team.member, sid, recipients)
    assert codes(refused) == [(403, "forbidden")]


async def test_a_member_demoted_to_viewer_cannot_detach_their_own_file(
    api: Api, team: Team, fakes: Fakes, app_sessions: Sessions
) -> None:
    group = await trip(api, team)
    spent = await expense(api, team, group, team.member, team.member, team.other)
    file_id = await ready(api, team, fakes, app_sessions, team.member)
    assert (await attach(api, team, team.member, spent, file_id)).status_code == 201
    await demote(api, team, team.member)
    assert codes(await detach(api, team, team.member, spent, file_id)) == [(403, "forbidden")]
    assert await listed(api, team, team.other, spent) == [file_id]


async def test_leaving_the_group_ends_listing_downloading_and_attaching(
    api: Api, team: Team, fakes: Fakes, app_sessions: Sessions
) -> None:
    group, spent, debt = await owed(api, team)
    receipt = await ready(api, team, fakes, app_sessions, team.member)
    assert (await attach(api, team, team.member, spent, receipt)).status_code == 201
    assert await url_status(api, team, team.other, receipt) == 200
    settled = await pay(api, team, team.other, payment(debt, "150.00"))
    assert settled.json()["status"] == "completed", settled.text
    proof = await ready(api, team, fakes, app_sessions, team.other, purpose="settlement_proof")
    mine = await ready(api, team, fakes, app_sessions, team.other)
    left = await api.call("POST", f"{team.path}/groups/{group}/leave", team.other)
    assert left.status_code == 204, left.text

    seen = await api.call("GET", f"{team.path}/expenses/{spent}", team.other)
    assert seen.status_code == 404
    assert await url_status(api, team, team.other, receipt) == 404
    assert codes(await attach(api, team, team.other, spent, mine)) == [(404, "expense_not_found")]
    # They still see their own payment, but can no longer add proof to it.
    refused = await attach_proof(api, team, team.other, settled.json()["id"], proof)
    assert codes(refused) == [(403, "forbidden")]


async def test_a_guest_never_sees_the_proof_of_other_peoples_payments(
    api: Api, team: Team, fakes: Fakes, app_sessions: Sessions, seed: AsyncEngine
) -> None:
    group, spent, debt = await owed(api, team)  # owner, member and other
    await verify(seed, team.outsider)
    token = await invited_token(api, team, group, team.owner, team.outsider)
    assert (await answer(api, "accept", team.outsider, token)).status_code == 200
    receipt = await ready(api, team, fakes, app_sessions, team.member)
    assert (await attach(api, team, team.member, spent, receipt)).status_code == 201
    made = await pay(api, team, team.other, payment(debt, "50.00"))
    assert made.status_code == 201, made.text
    proof = await ready(api, team, fakes, app_sessions, team.other, purpose="settlement_proof")
    assert (await attach_proof(api, team, team.other, made.json()["id"], proof)).status_code == 201

    assert await url_status(api, team, team.outsider, receipt) == 200
    assert await url_status(api, team, team.outsider, proof) == 404
    # The payment itself is the group's; its proof isn't even listed for them.
    paid = await api.ok("GET", f"{team.path}/settlements/{made.json()['id']}", team.outsider)
    assert paid["attachments"] == []
    assert await url_status(api, team, team.member, proof) == 200


async def test_a_member_turned_external_loses_their_old_uploads(
    api: Api, team: Team, fakes: Fakes, app_sessions: Sessions, seed: AsyncEngine
) -> None:
    file_id = await ready(api, team, fakes, app_sessions, team.other)
    assert await url_status(api, team, team.other, file_id) == 200
    assert (await api.call("POST", f"{team.path}/leave", team.other)).status_code == 204
    group = await create_group(api, team, team.member)
    await verify(seed, team.other)
    token = await invited_token(api, team, group, team.member, team.other)
    assert (await answer(api, "accept", team.other, token)).status_code == 200
    assert await url_status(api, team, team.other, file_id) == 404


async def test_owners_and_admins_download_with_oversight_only(
    api: Api, team: Team, fakes: Fakes, app_sessions: Sessions
) -> None:
    group = await trip(api, team)  # the admin and the viewer are not in it
    spent = await expense(api, team, group, team.member, team.member, team.other)
    file_id = await ready(api, team, fakes, app_sessions, team.member)
    assert (await attach(api, team, team.member, spent, file_id)).status_code == 201
    path = f"{team.path}/files/{file_id}/url"

    assert (await api.call("GET", path, team.admin)).status_code == 404
    shown = await api.call("GET", path, team.admin, oversight="true")
    assert shown.status_code == 200, shown.text
    assert shown.headers["cache-control"] == NO_STORE
    refused = await api.call("GET", path, team.viewer, oversight="true")
    assert codes(refused) == [(403, "forbidden")]
    # Oversight lasts only for that request.
    assert (await api.call("GET", path, team.admin)).status_code == 404
    # The read is recorded against the expense's group and the file.
    events = await api.ok("GET", f"{team.path}/audit-events", team.owner, action="oversight.read")
    [read] = events["data"]
    assert (read["group_id"], read["entity_type"], read["entity_id"]) == (group, "file", file_id)
    assert read["summary"] == "Admin viewed an attachment in the group Trip with oversight"
