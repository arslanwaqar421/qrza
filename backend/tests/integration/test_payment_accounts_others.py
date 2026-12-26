"""Who else sees a payment account: an external participant who owes its owner
may, a Viewer never may, even one who owes (API spec 3, permission matrix)."""

from typing import Any

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from qrza.core.db import TenantContext, tenant_session

from .test_audit_api import log
from .test_expenses_api import body, post
from .test_group_invitations_api import answer, api, invited_token
from .test_groups_api import Api, Team, add, codes, create_group, team
from .test_payment_accounts_api import ME, MEEZAN_IBAN, added
from .test_settlements_api import demote
from .test_workspaces_api import verify

pytestmark = pytest.mark.integration

__all__ = ["api", "team"]  # fixtures used by name


async def owed_by(api: Api, team: Team, group: str, *debtors: Any) -> None:
    created = await post(api, team, group, team.member, body(team.member, team.member, *debtors))
    assert created.status_code == 201, created.text


async def test_an_external_participant_who_owes_sees_and_reveals(
    api: Api, team: Team, seed: AsyncEngine
) -> None:
    group = await create_group(api, team, team.member)
    await verify(seed, team.outsider)
    token = await invited_token(api, team, group, team.member, team.outsider)
    assert (await answer(api, "accept", team.outsider, token)).status_code == 200
    await owed_by(api, team, group, team.outsider)
    bank = await added(api, team.member, "meezan", iban=MEEZAN_IBAN)
    base = f"{team.path}/users/{team.member.id}/payment-accounts"

    listed = await api.ok("GET", base, team.outsider)
    assert [a["id"] for a in listed["items"]] == [bank["id"]]
    revealed = await api.call("POST", f"{base}/{bank['id']}/reveal", team.outsider)
    assert revealed.status_code == 200, revealed.text
    assert revealed.json()["iban"] == MEEZAN_IBAN
    [event] = (await log(api, team, team.owner, action="payment_account.revealed"))["data"]
    assert event["actor"]["id"] == str(team.outsider.id)
    assert MEEZAN_IBAN not in str(event)


async def test_a_reveal_names_a_guest_on_either_side(
    api: Api, team: Team, seed: AsyncEngine
) -> None:
    """The event belongs to the workspace, not a group: an Owner who shares a group
    with the guest still reads who looked, and at whose account."""
    group = await create_group(api, team, team.member)
    await add(api, team, group, team.member, team.owner)
    guest = team.outsider
    await verify(seed, guest)
    token = await invited_token(api, team, group, team.member, guest)
    assert (await answer(api, "accept", guest, token)).status_code == 200

    await owed_by(api, team, group, guest)
    bank = await added(api, team.member, "meezan", iban=MEEZAN_IBAN)
    reveal = f"{team.path}/users/{team.member.id}/payment-accounts/{bank['id']}/reveal"
    await api.ok("POST", reveal, guest)
    expense = body(guest, team.owner, guest, amount="50.00")
    await api.ok("POST", f"{team.path}/groups/{group}/expenses", guest, expense)
    wallet = await added(api, guest, "jazzcash", account_number="03001234567")
    reveal = f"{team.path}/users/{guest.id}/payment-accounts/{wallet['id']}/reveal"
    await api.ok("POST", reveal, team.owner)

    events = (await log(api, team, team.owner, action="payment_account.revealed"))["data"]
    assert [(e["actor"]["display_name"], e["summary"]) for e in events] == [
        ("Owner", "Owner viewed Outsider's payment account ending 4567"),
        (
            "Outsider",
            f"Outsider viewed Member's payment account ending {MEEZAN_IBAN[-4:]}",
        ),
    ]


async def test_a_viewer_who_owes_still_sees_no_one_elses_accounts(api: Api, team: Team) -> None:
    group = await create_group(api, team, team.member)
    await add(api, team, group, team.member, team.other)
    await owed_by(api, team, group, team.other)
    bank = await added(api, team.member, "meezan", iban=MEEZAN_IBAN)
    await demote(api, team, team.other)  # still owes the member
    base = f"{team.path}/users/{team.member.id}/payment-accounts"
    assert codes(await api.call("GET", base, team.other)) == [(403, "forbidden")]
    refused = await api.call("POST", f"{base}/{bank['id']}/reveal", team.other)
    assert codes(refused) == [(403, "forbidden")]
    assert MEEZAN_IBAN not in refused.text
    # Row-level security keeps the row from a Viewer too, not only the API.
    sessions = api.app.state.session_factory
    as_viewer = TenantContext(user_id=team.other.id, workspace_id=team.id)
    async with tenant_session(sessions, as_viewer) as session:
        seen = await session.execute(
            text("SELECT count(*) FROM payment_accounts WHERE id = :id"), {"id": bank["id"]}
        )
        assert seen.scalar_one() == 0
    # Their own accounts stay theirs to see.
    mine = await added(api, team.other, "jazzcash", account_number="03001234567")
    own = f"{team.path}/users/{team.other.id}/payment-accounts"
    assert [a["id"] for a in (await api.ok("GET", own, team.other))["items"]] == [mine["id"]]
    assert (await api.call("POST", f"{ME}/{mine['id']}/reveal", team.other)).status_code == 200
