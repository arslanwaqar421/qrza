"""Group invitations for people outside the workspace, through the API, against
the real database: inviting, the mail, preview, accepting and rejecting, and what
an external participant can and cannot reach afterwards."""

import uuid
from collections.abc import AsyncIterator
from typing import Any

import httpx2
import pytest
from sqlalchemy.ext.asyncio import AsyncEngine

from qrza.core.config import Settings
from qrza.core.mail import EmailMessage
from qrza.main import create_app
from qrza.modules.groups.api import invitations as invitations_api
from qrza.modules.groups.api.invitations import ANSWER_PER_USER, INVITE_PER_USER

from .test_email_password_api import CapturingMailer, link_token
from .test_expenses_api import body
from .test_groups_api import Api, Person, Team, add, codes, create_group, team
from .test_workspaces_api import API, deactivate, execute, random_ip, verify

pytestmark = pytest.mark.integration

__all__ = ["team"]  # fixture used by name

PRIVATE_NO_STORE = "private, no-store"


@pytest.fixture
async def api(db_settings: Settings) -> AsyncIterator[Api]:
    """The groups test client, with every mail captured instead of queued."""
    app = create_app(db_settings)
    async with app.router.lifespan_context(app):
        app.state.mailer = CapturingMailer()
        transport = httpx2.ASGITransport(app=app, client=(random_ip(), 40000))
        async with httpx2.AsyncClient(transport=transport, base_url="http://test") as http:
            yield Api(app=app, http=http)


def mails(api: Api, who: Person) -> list[EmailMessage]:
    """Group invitation mails to ``who`` (signing up sends a verification mail too)."""
    mailer: CapturingMailer = api.app.state.mailer
    return [m for m in mailer.to(who.email) if "/group-invite#" in m.body]


def invitations_path(team: Team, group: str) -> str:
    return f"{team.path}/groups/{group}/invitations"


async def invite(api: Api, team: Team, group: str, by: Person, email: str) -> httpx2.Response:
    return await api.call("POST", invitations_path(team, group), by, {"email": email})


async def invited_token(api: Api, team: Team, group: str, by: Person, who: Person) -> str:
    """Invite ``who`` and read the token from the mail they got."""
    response = await invite(api, team, group, by, who.email)
    assert response.status_code == 201, response.text
    return link_token(mails(api, who)[-1], "/group-invite")


async def answer(api: Api, action: str, who: Person, token: str) -> httpx2.Response:
    return await api.call("POST", f"/group-invitations/{action}", who, {"token": token})


async def preview(api: Api, token: str) -> httpx2.Response:
    return await api.http.post(f"{API}/group-invitations/preview", json={"token": token})


@pytest.fixture
async def trip(api: Api, team: Team, seed: AsyncEngine) -> str:
    """A group the member made, with the other member in it; the outsider's email
    is verified."""
    group = await create_group(api, team, team.member)
    await add(api, team, group, team.member, team.other)
    await verify(seed, team.outsider)
    return group


async def joined(api: Api, team: Team, group: str) -> None:
    token = await invited_token(api, team, group, team.member, team.outsider)
    assert (await answer(api, "accept", team.outsider, token)).status_code == 200


# ---------------------------------------------------------------- the whole flow


async def test_an_outsider_is_invited_by_mail_and_joins_one_group(
    api: Api, team: Team, trip: str
) -> None:
    created = await invite(api, team, trip, team.member, f"  {team.outsider.email.upper()} ")
    assert created.status_code == 201, created.text
    assert created.headers["cache-control"] == PRIVATE_NO_STORE
    invitation = created.json()
    assert set(invitation) == {"id", "email", "status", "expires_at"}  # never the token
    assert (invitation["email"], invitation["status"]) == (team.outsider.email, "pending")

    (mail,) = mails(api, team.outsider)
    # Nothing a user typed: neither the inviter's display name nor the group's name.
    assert "Member" not in mail.subject
    assert "Member" not in mail.body
    assert "Trip" not in mail.body
    token = link_token(mail, "/group-invite")

    # The token never travels in a query string (access logs keep those).
    in_query = await api.http.get(f"{API}/group-invitations/preview", params={"token": token})
    assert in_query.status_code == 405
    shown = await preview(api, token)
    assert shown.status_code == 200, shown.text
    assert shown.headers["cache-control"] == PRIVATE_NO_STORE
    assert {k: v for k, v in shown.json().items() if k != "expires_at"} == {
        "group_name": "Trip",
        "workspace_name": "Flat 4B",
        "inviter_name": "Member",
    }

    accepted = await answer(api, "accept", team.outsider, token)
    assert accepted.status_code == 200, accepted.text
    assert accepted.headers["cache-control"] == PRIVATE_NO_STORE
    assert accepted.json() == {"workspace_id": team.ws, "group_id": trip}

    participants = f"{team.path}/groups/{trip}/participants"
    listed = await api.ok("GET", participants, team.member)
    roles = {p["user_id"]: p["role"] for p in listed["data"]}
    assert roles == {
        str(team.member.id): "manager",
        str(team.other.id): "member",
        str(team.outsider.id): "external",
    }
    # The external participant sees the same list, names included.
    assert await api.ok("GET", participants, team.outsider) == listed
    group = await api.ok("GET", f"{team.path}/groups/{trip}", team.outsider)
    assert (group["name"], group["is_manager"]) == ("Trip", False)

    # They record an expense shared with a member, and read it back.
    expenses = f"{team.path}/groups/{trip}/expenses"
    recorded = await api.call(
        "POST", expenses, team.outsider, body(team.outsider, team.outsider, team.member)
    )
    assert recorded.status_code == 201, recorded.text
    expense = recorded.json()
    assert {d["debtor_id"] for d in expense["debts"]} == {str(team.member.id)}
    listed_expenses = await api.ok("GET", expenses, team.outsider)
    assert [e["id"] for e in listed_expenses["data"]] == [expense["id"]]
    detail = await api.ok("GET", f"{team.path}/expenses/{expense['id']}", team.outsider)
    assert detail["id"] == expense["id"]
    # The member sees it too.
    assert (await api.call("GET", f"{team.path}/expenses/{expense['id']}", team.member)).is_success

    statuses = await api.ok("GET", invitations_path(team, trip), team.member)
    assert [i["status"] for i in statuses["data"]] == ["accepted"]
    # A used token is gone, for preview and for answering.
    assert codes(await preview(api, token)) == [(410, "invitation_invalid")]
    assert codes(await answer(api, "accept", team.outsider, token)) == [(410, "invitation_invalid")]


async def test_an_external_participant_reaches_nothing_else(
    api: Api, team: Team, trip: str
) -> None:
    await joined(api, team, trip)
    hidden = await create_group(api, team, team.member, "Hidden")
    other_expense = (
        await api.ok(
            "POST",
            f"{team.path}/groups/{hidden}/expenses",
            team.member,
            body(team.member, team.member),
        )
    )["id"]
    me = team.outsider
    for method, path, payload in (
        ("GET", team.path, None),
        ("PATCH", team.path, {"name": "Mine now"}),
        ("GET", f"{team.path}/members", None),
        ("GET", f"{team.path}/invitations", None),
        ("GET", f"{team.path}/groups", None),
        ("GET", f"{team.path}/groups?oversight=true", None),
        ("POST", f"{team.path}/groups", {"name": "Mine"}),
        ("GET", f"{team.path}/groups/{hidden}", None),
        ("GET", f"{team.path}/groups/{hidden}?oversight=true", None),
        ("GET", f"{team.path}/groups/{hidden}/participants", None),
        ("GET", f"{team.path}/groups/{hidden}/expenses", None),
        ("POST", f"{team.path}/groups/{hidden}/expenses", body(me, me)),
        ("GET", f"{team.path}/expenses/{other_expense}", None),
        ("GET", invitations_path(team, trip), None),
        ("POST", invitations_path(team, trip), {"email": "friend@example.test"}),
        ("POST", f"{team.path}/groups/{trip}/participants", {"user_id": str(me.id)}),
        ("GET", f"{team.path}/groups/{trip}/balances", None),
        ("GET", f"{team.path}/expenses", None),
        ("GET", f"{team.path}/debts", None),
        ("GET", f"{team.path}/debts?group_id={hidden}", None),
        ("GET", f"{team.path}/balances/me", None),
        ("GET", f"{team.path}/settlements", None),
        ("GET", f"{team.path}/categories", None),
    ):
        response = await api.call(method, path, me, payload)
        # An expense they cannot see answers as it does to a member who cannot.
        expected = "expense_not_found" if path.endswith(other_expense) else "not_found"
        assert codes(response) == [(404, expected)], (method, path)


# ---------------------------------------------------------------- refusals


async def test_only_the_groups_managers_invite(api: Api, team: Team, trip: str) -> None:
    email = team.outsider.email
    # A participant who doesn't manage it, and members who don't take part.
    assert codes(await invite(api, team, trip, team.other, email)) == [(403, "forbidden")]
    for who in (team.owner, team.admin, team.viewer):
        assert codes(await invite(api, team, trip, who, email)) == [(404, "not_found")]
    # Someone outside the workspace gets the same 404 as for no workspace.
    assert codes(await invite(api, team, trip, team.outsider, email)) == [(404, "not_found")]
    assert mails(api, team.outsider) == []
    # An Owner who takes part manages it.
    await add(api, team, trip, team.member, team.owner)
    assert (await invite(api, team, trip, team.owner, email)).status_code == 201


async def test_invitations_to_members_twice_or_to_bad_places_are_refused(
    api: Api, team: Team, trip: str, seed: AsyncEngine
) -> None:
    # An Owner or Admin who manages the group is told the email is a member's.
    member_email = team.viewer.email.upper()
    await add(api, team, trip, team.member, team.owner)
    assert codes(await invite(api, team, trip, team.owner, member_email)) == [
        (409, "already_workspace_member")
    ]
    assert (await invite(api, team, trip, team.member, team.outsider.email)).status_code == 201
    assert codes(await invite(api, team, trip, team.member, team.outsider.email)) == [
        (409, "invitation_already_pending")
    ]
    # Once past its expiry, the pending one no longer holds the email's place.
    await execute(
        seed,
        "UPDATE qrza.group_invitations SET expires_at = now() - interval '1 minute'"
        " WHERE group_id = :g",
        g=uuid.UUID(trip),
    )
    assert (await invite(api, team, trip, team.member, team.outsider.email)).status_code == 201
    # Nothing the mailer would refuse to deliver to is stored.
    for bad in (
        "not-an-email",
        "a,b@example.test",
        "a;b@example.test",
        "a<b@example.test",
        "a>b@example.test",
        '"a"@example.test',
        "a(b)@example.test",
    ):
        assert codes(await invite(api, team, trip, team.member, bad)) == [
            (422, "validation_failed")
        ], bad
    assert (await api.call("POST", invitations_path(team, trip), team.member, {})).is_client_error

    mine = await api.ok("GET", "/workspaces", team.member)
    (personal,) = [w for w in mine["data"] if w["type"] == "personal"]
    solo = await api.ok("POST", f"/workspaces/{personal['id']}/groups", team.member, {"name": "S"})
    refused = await api.call(
        "POST",
        f"/workspaces/{personal['id']}/groups/{solo['id']}/invitations",
        team.member,
        {"email": "friend@example.test"},
    )
    assert codes(refused) == [(409, "personal_workspace_restricted")]

    await api.ok("POST", f"{team.path}/groups/{trip}/archive", team.member)
    archived = await invite(api, team, trip, team.member, "friend@example.test")
    assert codes(archived) == [(409, "group_archived")]


async def test_only_the_invitee_with_a_verified_email_answers(
    api: Api, team: Team, trip: str, seed: AsyncEngine
) -> None:
    token = await invited_token(api, team, trip, team.member, team.outsider)
    stranger = await api.person("Stranger")
    await verify(seed, stranger)
    assert codes(await answer(api, "accept", stranger, token)) == [
        (403, "invitation_email_mismatch")
    ]
    assert codes(await answer(api, "reject", stranger, token)) == [
        (403, "invitation_email_mismatch")
    ]
    await execute(
        seed, "UPDATE qrza.users SET email_verified_at = NULL WHERE id = :id", id=team.outsider.id
    )
    assert codes(await answer(api, "accept", team.outsider, token)) == [(403, "email_not_verified")]
    await verify(seed, team.outsider)
    # A workspace member never joins as an outsider.
    member_token = await invited_token(api, team, trip, team.member, stranger)
    await api.join(team.ws, team.owner, stranger, "member")
    assert codes(await answer(api, "accept", stranger, member_token)) == [
        (409, "already_workspace_member")
    ]
    # The invitee themselves.
    assert (await answer(api, "accept", team.outsider, token)).status_code == 200


async def test_revoked_expired_rejected_and_unknown_tokens_are_gone(
    api: Api, team: Team, trip: str, seed: AsyncEngine
) -> None:
    revoked = await invited_token(api, team, trip, team.member, team.outsider)
    listed = await api.ok("GET", invitations_path(team, trip), team.member)
    (pending,) = listed["data"]
    revoke = f"{invitations_path(team, trip)}/{pending['id']}"
    assert codes(await api.call("DELETE", revoke, team.other)) == [(403, "forbidden")]
    assert (await api.call("DELETE", revoke, team.member)).status_code == 204
    assert codes(await api.call("DELETE", revoke, team.member)) == [(409, "invitation_not_pending")]
    missing = f"{invitations_path(team, trip)}/{uuid.uuid4()}"
    assert codes(await api.call("DELETE", missing, team.member)) == [(404, "not_found")]

    expired = await invited_token(api, team, trip, team.member, team.outsider)
    await execute(
        seed,
        "UPDATE qrza.group_invitations SET expires_at = now() - interval '1 minute'"
        " WHERE group_id = :g AND status = 'pending'",
        g=uuid.UUID(trip),
    )
    rejected = await invited_token(api, team, trip, team.member, team.outsider)
    assert (await answer(api, "reject", team.outsider, rejected)).status_code == 204

    # Answers are rate limited per user, so accept each and reject one.
    for token in (revoked, expired, rejected, "A" * 43, "not-a-token"):
        assert codes(await preview(api, token)) == [(410, "invitation_invalid")], token
        accepted = await answer(api, "accept", team.outsider, token)
        assert codes(accepted) == [(410, "invitation_invalid")], token
    assert codes(await answer(api, "reject", team.outsider, revoked)) == [
        (410, "invitation_invalid")
    ]
    statuses = await api.ok("GET", invitations_path(team, trip), team.member)
    assert sorted(i["status"] for i in statuses["data"]) == ["expired", "rejected", "revoked"]
    # Nothing joined.
    assert codes(await api.call("GET", f"{team.path}/groups/{trip}", team.outsider)) == [
        (404, "not_found")
    ]


async def test_answering_needs_a_signed_in_caller(api: Api, team: Team, trip: str) -> None:
    token = await invited_token(api, team, trip, team.member, team.outsider)
    response = await api.http.post(f"{API}/group-invitations/accept", json={"token": token})
    assert response.status_code == 401
    too_long: dict[str, Any] = {"token": "A" * 500}
    assert (
        await api.call("POST", "/group-invitations/accept", team.outsider, too_long)
    ).status_code == 422
    extra = {"token": token, "group_id": trip}
    assert (
        await api.call("POST", "/group-invitations/accept", team.outsider, extra)
    ).status_code == 422


async def test_someone_who_left_comes_back_through_a_new_invitation(
    api: Api, team: Team, trip: str
) -> None:
    await joined(api, team, trip)
    leave = f"{team.path}/groups/{trip}/leave"
    assert (await api.call("POST", leave, team.outsider)).status_code == 204
    assert codes(await api.call("GET", f"{team.path}/groups/{trip}", team.outsider)) == [
        (404, "not_found")
    ]
    await joined(api, team, trip)
    assert (await api.call("GET", f"{team.path}/groups/{trip}", team.outsider)).is_success


@pytest.mark.usefixtures("one_window")
async def test_inviting_and_answering_are_rate_limited(api: Api, team: Team, trip: str) -> None:
    for n in range(INVITE_PER_USER):
        assert (await invite(api, team, trip, team.member, f"f{n}@example.test")).status_code == 201
    limited = await invite(api, team, trip, team.member, "late@example.test")
    assert codes(limited) == [(429, "rate_limited")]
    for _ in range(ANSWER_PER_USER):
        refused = await answer(api, "accept", team.outsider, "A" * 43)
        assert refused.status_code == 410
    assert codes(await answer(api, "accept", team.outsider, "A" * 43)) == [(429, "rate_limited")]


async def test_a_member_manager_learns_nothing_about_members_emails(
    api: Api, team: Team, trip: str, seed: AsyncEngine
) -> None:
    # The Member who made the group invites a co-member's email: it is made and
    # mailed like any other, so it says nothing about whose email it is.
    created = await invite(api, team, trip, team.member, team.viewer.email)
    assert created.status_code == 201, created.text
    (mail,) = mails(api, team.viewer)
    token = link_token(mail, "/group-invite")
    # Accepting still refuses a member of the workspace; the invitation stays pending.
    await verify(seed, team.viewer)
    assert codes(await answer(api, "accept", team.viewer, token)) == [
        (409, "already_workspace_member")
    ]
    statuses = await api.ok("GET", invitations_path(team, trip), team.member)
    assert [i["status"] for i in statuses["data"]] == ["pending"]


@pytest.mark.usefixtures("one_window")
async def test_each_user_has_a_daily_invitation_cap(
    api: Api, team: Team, trip: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(invitations_api, "INVITE_PER_USER_DAY", 2)
    assert (await invite(api, team, trip, team.member, "a@example.test")).status_code == 201
    # A refusal gives its hit back.
    assert codes(await invite(api, team, trip, team.member, "a@example.test")) == [
        (409, "invitation_already_pending")
    ]
    assert (await invite(api, team, trip, team.member, "b@example.test")).status_code == 201
    assert codes(await invite(api, team, trip, team.member, "c@example.test")) == [
        (429, "rate_limited")
    ]
    # Another manager of the same workspace still invites.
    await add(api, team, trip, team.member, team.owner)
    assert (await invite(api, team, trip, team.owner, "c@example.test")).status_code == 201


async def test_a_former_member_rejoins_their_group_as_external(
    api: Api, team: Team, trip: str, seed: AsyncEngine
) -> None:
    # team.other took part as a member, then left the workspace.
    assert (await api.call("POST", f"{team.path}/leave", team.other)).status_code == 204
    await verify(seed, team.other)
    token = await invited_token(api, team, trip, team.member, team.other)
    accepted = await answer(api, "accept", team.other, token)
    assert accepted.status_code == 200, accepted.text
    participants = f"{team.path}/groups/{trip}/participants"
    roles = {
        p["user_id"]: p["role"] for p in (await api.ok("GET", participants, team.member))["data"]
    }
    assert roles[str(team.other.id)] == "external"
    assert (await api.call("GET", f"{team.path}/groups/{trip}", team.other)).is_success
    # Only that group: the workspace itself stays closed to them.
    assert codes(await api.call("GET", f"{team.path}/members", team.other)) == [(404, "not_found")]
    statuses = await api.ok("GET", invitations_path(team, trip), team.member)
    assert [i["status"] for i in statuses["data"]] == ["accepted"]


async def test_an_external_with_open_balances_cannot_leave_or_be_removed(
    api: Api, team: Team, trip: str
) -> None:
    await joined(api, team, trip)
    expenses = f"{team.path}/groups/{trip}/expenses"
    recorded = await api.call(
        "POST", expenses, team.outsider, body(team.outsider, team.outsider, team.member)
    )
    assert recorded.status_code == 201, recorded.text
    leave = f"{team.path}/groups/{trip}/leave"
    assert codes(await api.call("POST", leave, team.outsider)) == [(409, "open_balances")]
    remove = f"{team.path}/groups/{trip}/participants/{team.outsider.id}"
    assert codes(await api.call("DELETE", remove, team.member)) == [(409, "open_balances")]
    # Still taking part.
    assert (await api.call("GET", f"{team.path}/groups/{trip}", team.outsider)).is_success


async def test_an_external_participant_with_an_open_debt_cannot_deactivate(
    api: Api, team: Team, trip: str
) -> None:
    """Open balances count in every workspace, members or not: the outsider has no
    membership here, only the group (migration 0052)."""
    await joined(api, team, trip)
    recorded = await api.call(
        "POST",
        f"{team.path}/groups/{trip}/expenses",
        team.outsider,
        body(team.outsider, team.outsider, team.member),
    )
    assert recorded.status_code == 201, recorded.text
    refused = await api.call("POST", "/me/deactivate", team.outsider)
    assert (refused.status_code, refused.json()["code"]) == (409, "open_balances")


async def test_a_group_invitation_to_a_deactivated_person_is_refused(
    api: Api, team: Team, seed: AsyncEngine
) -> None:
    group = await create_group(api, team, team.member)
    await add(api, team, group, team.member, team.owner)
    await deactivate(seed, team.other)
    # A plain Member who manages the group must not learn whose email is whose.
    quiet = await invite(api, team, group, team.member, team.other.email)
    assert quiet.status_code == 201, quiet.text
    refused = await invite(api, team, group, team.owner, team.other.email)
    assert codes(refused) == [(409, "user_deactivated")]
    # Someone with no tie to this workspace is not revealed to be deactivated.
    await deactivate(seed, team.outsider)
    unrelated = await invite(api, team, group, team.owner, team.outsider.email)
    assert unrelated.status_code == 201, unrelated.text
