"""Deleting an account: the request, cancelling it within 30 days, no new debts
meanwhile (migrations 0054 and 0055) and the job that anonymises it (0056)."""

import asyncio
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx2
import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncEngine

from qrza.core.anonymize import anonymize_accounts
from qrza.core.db import sqlstate
from qrza.core.reconciliation import find_mismatches

from .helpers import Sessions, run
from .test_email_password_api import CapturingMailer
from .test_expenses_api import body, trip
from .test_expenses_api import post as post_expense
from .test_groups_api import Api, Person, Team, add, api, codes, create_group, team
from .test_profile_api import owes
from .test_workspaces_api import API, PASSWORD

pytestmark = pytest.mark.integration

__all__ = ["api", "team"]  # fixtures used by name


async def execute(seed: AsyncEngine, sql: str, **params: Any) -> None:
    async with seed.begin() as conn:
        await conn.execute(text(sql), params)


async def rows(seed: AsyncEngine, sql: str, **params: Any) -> list[Any]:
    async with seed.connect() as conn:
        return list((await conn.execute(text(sql), params)).all())


async def request_deletion(api: Api, who: Person) -> httpx2.Response:
    return await api.call("POST", "/me/deletion-request", who)


async def login(api: Api, who: Person, password: str = PASSWORD) -> httpx2.Response:
    return await api.http.post(f"{API}/auth/login", json={"email": who.email, "password": password})


async def ticket(api: Api, who: Person) -> str:
    refused = await login(api, who)
    assert codes(refused) == [(409, "account_deletion_requested")]
    return str(refused.json()["cancellation_ticket"])


async def cancel(api: Api, with_ticket: str) -> httpx2.Response:
    return await api.http.post(f"{API}/auth/cancel-deletion", json={"ticket": with_ticket})


async def waited(seed: AsyncEngine, who: Person, days: int = 31) -> None:
    """The request was made this many days ago."""
    await execute(
        seed,
        "UPDATE qrza.users SET deletion_requested_at = now() - make_interval(days => :d)"
        " WHERE id = :u AND status = 'deletion_requested'",
        d=days,
        u=who.id,
    )


async def set_status(seed: AsyncEngine, who: Person, status: str) -> None:
    await execute(seed, "UPDATE qrza.users SET status = :s WHERE id = :u", s=status, u=who.id)


# ---------------------------------------------------------------- request


async def test_a_request_ends_every_session_mails_and_says_when(api: Api) -> None:
    mailer = CapturingMailer()
    api.app.state.mailer = mailer
    me = await api.person("Ayesha")
    second = (await login(api, me)).json()

    response = await request_deletion(api, me)

    assert response.status_code == 202, response.text
    assert "no-store" in response.headers["cache-control"]
    deletion_at = datetime.fromisoformat(response.json()["deletion_at"])
    left = deletion_at - datetime.now(UTC)
    assert timedelta(days=29, hours=23) < left <= timedelta(days=30)
    for token in (me.token, second["access_token"]):
        gone = await api.http.get(f"{API}/me", headers={"Authorization": f"Bearer {token}"})
        assert gone.status_code == 401
    refreshed = await api.http.post(
        f"{API}/auth/refresh", json={"refresh_token": second["refresh_token"]}
    )
    assert refreshed.status_code == 401
    mail = mailer.to(me.email)[-1]
    assert f"{deletion_at:%d %B %Y}" in mail.body
    assert "http" not in mail.body


async def test_a_failing_mailer_does_not_undo_the_request(api: Api) -> None:
    class Broken:
        async def send(self, message: object) -> None:
            raise RuntimeError("no broker")

    me = await api.person("Ayesha")
    api.app.state.mailer = Broken()
    assert (await request_deletion(api, me)).status_code == 202
    assert codes(await login(api, me)) == [(409, "account_deletion_requested")]


async def test_a_request_needs_a_recent_sign_in(api: Api, seed: AsyncEngine) -> None:
    me = await api.person("Ayesha")
    await execute(
        seed,
        "UPDATE qrza.auth_sessions SET created_at = now() - interval '6 minutes'"
        " WHERE user_id = :u",
        u=me.id,
    )
    assert codes(await request_deletion(api, me)) == [(403, "reauthentication_required")]
    assert (await api.call("GET", "/me", me)).status_code == 200
    fresh = (await login(api, me)).json()["access_token"]
    again = Person(me.id, me.email, me.name, fresh)
    assert (await request_deletion(api, again)).status_code == 202


async def test_open_balances_and_owned_workspaces_block_a_request(api: Api, team: Team) -> None:
    await owes(api, team)
    for who in (team.member, team.other):  # creditor and debtor
        assert codes(await request_deletion(api, who)) == [(409, "member_has_open_balances")]
        assert (await api.call("GET", "/me", who)).status_code == 200
    assert codes(await request_deletion(api, team.owner)) == [(409, "last_owner")]
    await api.ok("POST", f"{team.path}/archive", team.owner)
    assert (await request_deletion(api, team.owner)).status_code == 202


async def test_requests_are_rate_limited_and_need_a_caller(api: Api, team: Team) -> None:
    assert (await api.http.post(f"{API}/me/deletion-request")).status_code == 401
    for _ in range(5):
        assert (await request_deletion(api, team.owner)).status_code == 409
    assert (await request_deletion(api, team.owner)).status_code == 429


# ---------------------------------------------------------------- cancel


async def test_signing_in_offers_to_cancel_and_restores_the_account(api: Api) -> None:
    me = await api.person("Ayesha")
    asked = (await request_deletion(api, me)).json()
    refused = await login(api, me)
    assert "no-store" in refused.headers["cache-control"]
    problem = refused.json()
    assert problem["deletion_at"].replace("+00:00", "Z") == asked["deletion_at"]
    expires = datetime.fromisoformat(problem["cancellation_expires_at"])
    assert timedelta(minutes=9) < expires - datetime.now(UTC) <= timedelta(minutes=10)
    assert "access_token" not in problem
    # A wrong password reveals nothing.
    assert codes(await login(api, me, "not the password")) == [(401, "invalid_credentials")]

    # A cancellation ticket is not a reactivation ticket.
    crossed = await api.http.post(
        f"{API}/auth/reactivate", json={"ticket": problem["cancellation_ticket"]}
    )
    assert codes(crossed) == [(410, "token_invalid")]
    back = await cancel(api, problem["cancellation_ticket"])
    assert back.status_code == 200, back.text
    headers = {"Authorization": f"Bearer {back.json()['access_token']}"}
    shown = await api.http.get(f"{API}/me", headers=headers)
    assert (shown.json()["email"], shown.json()["display_name"]) == (me.email, "Ayesha")
    # Used once, and signing in works as before.
    assert codes(await cancel(api, problem["cancellation_ticket"])) == [(410, "token_invalid")]
    assert (await login(api, me)).status_code == 200


async def test_only_the_latest_unexpired_ticket_in_the_30_days_cancels(
    api: Api, seed: AsyncEngine
) -> None:
    me = await api.person("Ayesha")
    await request_deletion(api, me)
    first, second = await ticket(api, me), await ticket(api, me)
    assert codes(await cancel(api, first)) == [(410, "token_invalid")]
    await waited(seed, me, days=30)
    assert codes(await cancel(api, second)) == [(410, "token_invalid")]
    # Past the 30 days signing in looks like a wrong password.
    assert codes(await login(api, me)) == [(401, "invalid_credentials")]
    await waited(seed, me, days=1)
    assert (await cancel(api, second)).status_code == 200


async def test_the_app_cannot_write_the_statuses_past_the_rules(
    api: Api, team: Team, app_sessions: Sessions
) -> None:
    to = "UPDATE users SET status = '{}' WHERE id = app.current_user_id()"
    await owes(api, team)
    for who in (team.member, team.owner):  # an open balance; an active workspace
        with pytest.raises(DBAPIError) as refused:
            await run(app_sessions, to.format("deletion_requested"), who.id)
        assert sqlstate(refused.value) == "23514"
    await request_deletion(api, team.viewer)
    for status in ("active", "deactivated", "anonymized"):
        with pytest.raises(DBAPIError) as refused:
            await run(app_sessions, to.format(status), team.viewer.id)
        assert sqlstate(refused.value) == "42501"
    with pytest.raises(DBAPIError, match="permission denied"):
        await run(
            app_sessions,
            "UPDATE users SET deletion_requested_at = now() - interval '31 days'"
            " WHERE id = app.current_user_id()",
            team.viewer.id,
        )


# ---------------------------------------------------------------- no new debts


async def edit(api: Api, team: Team, expense: str, revision: int, change: Any) -> httpx2.Response:
    return await api.http.put(
        f"{API}{team.path}/expenses/{expense}",
        json={**change, "reason": "Correction"},
        headers={**team.member.headers, "If-Match": f'"{revision}"'},
    )


async def test_nobody_gets_a_new_debt_with_someone_leaving(
    api: Api, team: Team, seed: AsyncEngine
) -> None:
    group = await trip(api, team)
    # Both paid their own share, so nobody owes anybody.
    even = body(team.member, team.member, team.other)
    even["payers"] = [{"user_id": str(p.id), "amount": "150.00"} for p in (team.member, team.other)]
    created = await post_expense(api, team, group, team.member, even)
    assert created.status_code == 201, created.text
    assert created.json()["debts"] == []
    expense = created.json()["id"]
    owing = body(team.member, team.member, team.other)

    assert (await request_deletion(api, team.other)).status_code == 202

    # Others see the same flag and refusal as for a deactivated account.
    shown = (await api.ok("GET", f"{team.path}/groups/{group}/participants", team.member))["data"]
    assert {p["display_name"]: p["deactivated"] for p in shown}["Other"] is True
    fresh = await post_expense(api, team, group, team.member, owing)
    assert codes(fresh) == [(409, "user_deactivated")]
    # Correcting an expense they are on: not into a debt, but the title is fine.
    assert codes(await edit(api, team, expense, 1, owing)) == [(409, "user_deactivated")]
    retitled = await edit(api, team, expense, 1, {**even, "title": "Lunch"})
    assert retitled.status_code == 200, retitled.text

    # A merely deactivated person can still be corrected into a debt.
    await set_status(seed, team.other, "deactivated")
    assert (await edit(api, team, expense, 2, owing)).status_code == 200


async def test_cancelling_lifts_the_refusal_at_once(api: Api, team: Team) -> None:
    group = await create_group(api, team, team.member)
    await request_deletion(api, team.other)
    who = {"user_id": str(team.other.id)}
    path = f"{team.path}/groups/{group}/participants"
    assert codes(await api.call("POST", path, team.member, who)) == [(409, "user_deactivated")]
    assert (await cancel(api, await ticket(api, team.other))).status_code == 200
    await add(api, team, group, team.member, team.other)


async def test_a_settlement_with_someone_leaving_is_refused(
    api: Api, team: Team, seed: AsyncEngine
) -> None:
    """Only a debt recorded at the same moment as the request can be open here."""
    _, debt = await owes(api, team)
    await set_status(seed, team.other, "deletion_requested")
    paid = await api.http.post(
        f"{API}{team.path}/settlements",
        json={
            "debt_id": debt["id"],
            "amount": {"amount": "150.00", "currency": "PKR"},
            "method": "cash",
        },
        headers={**team.member.headers, "Idempotency-Key": uuid.uuid4().hex},
    )
    assert codes(paid) == [(409, "user_deactivated")]


# ---------------------------------------------------------------- anonymising

PERSONAL_TABLES = (
    "auth_identities",
    "auth_sessions",
    "auth_refresh_tokens",
    "auth_tokens",
    "push_devices",
    "payment_accounts",
    "notifications",
    "notification_preferences",
    "outbox_events",
)


async def personal_rows(seed: AsyncEngine, who: Person) -> dict[str, int]:
    found = {}
    for table in PERSONAL_TABLES:
        [(count,)] = await rows(
            seed,
            f"SELECT count(*) FROM qrza.{table} WHERE user_id = :u",  # noqa: S608
            u=who.id,
        )
        found[table] = count
    return found


async def fill(api: Api, seed: AsyncEngine, team: Team, who: Person) -> None:
    """At least one row for ``who`` in every table that must be emptied, and pending
    and answered invitations to their address."""
    await api.ok("PATCH", "/me", who, {"phone_e164": "+923001234567", "locale": "ur"})
    async with seed.begin() as conn:
        await conn.execute(text("SET LOCAL session_replication_role = replica"))
        await conn.execute(
            text(
                "INSERT INTO qrza.auth_identities (id, user_id, provider, provider_subject,"
                " provider_email) VALUES (gen_random_uuid(), :u, 'google', :sub, :mail)"
            ),
            {"u": who.id, "sub": f"sub-{who.id}", "mail": who.email},
        )
        await conn.execute(
            text(
                "INSERT INTO qrza.auth_refresh_tokens (token_hash, session_id, user_id,"
                " created_at, used_at) SELECT sha256(id::text::bytea), id, user_id, now(), now()"
                " FROM qrza.auth_sessions WHERE user_id = :u LIMIT 1"
            ),
            {"u": who.id},
        )
        await conn.execute(
            text(
                "INSERT INTO qrza.push_devices (id, user_id, session_id, expo_push_token,"
                " platform, app_version) SELECT gen_random_uuid(), user_id, id,"
                " 'ExponentPushToken[' || id || ']', 'android', '1.0'"
                " FROM qrza.auth_sessions WHERE user_id = :u LIMIT 1"
            ),
            {"u": who.id},
        )
        await conn.execute(
            text(
                "INSERT INTO qrza.payment_accounts (user_id, provider_id, account_type,"
                " account_title, account_number_ct, key_id, last4, number_blind_index)"
                " SELECT :u, p.id, 'bank_account', 'Test title',"
                " sha256('a'), 1, '1234', sha256(gen_random_uuid()::text::bytea)"
                " FROM qrza.payment_providers p LIMIT 1"
            ),
            {"u": who.id},
        )
        await conn.execute(
            text(
                "INSERT INTO qrza.notification_preferences (user_id, category, channel, enabled)"
                " VALUES (:u, 'expense_added', 'push', false)"
            ),
            {"u": who.id},
        )
        note = (
            await conn.execute(
                text(
                    "INSERT INTO qrza.notifications (user_id, category, title, body)"
                    " VALUES (:u, 'security', 't', 'b') RETURNING id"
                ),
                {"u": who.id},
            )
        ).scalar_one()
        await conn.execute(
            text(
                "INSERT INTO qrza.outbox_events (user_id, event_type, aggregate_id)"
                " VALUES (:u, 'notification.created', :n)"
            ),
            {"u": who.id, "n": note},
        )
        for status in ("pending", "rejected"):
            await conn.execute(
                text(
                    "INSERT INTO qrza.workspace_invitations (id, workspace_id, kind, email,"
                    " token_hash, role, max_uses, status, expires_at, created_by)"
                    " VALUES (gen_random_uuid(), :ws, 'email', :mail,"
                    " sha256(gen_random_uuid()::text::bytea), 'member', 1, :status,"
                    " now() + interval '5 days', :by)"
                ),
                {"ws": team.id, "mail": who.email.upper(), "status": status, "by": team.owner.id},
            )
        await conn.execute(
            text(
                "INSERT INTO qrza.group_invitations (id, workspace_id, group_id, invitee_email,"
                " token_hash, status, expires_at, created_by)"
                " SELECT gen_random_uuid(), g.workspace_id, g.id, :mail,"
                " sha256(gen_random_uuid()::text::bytea), 'pending', now() + interval '5 days',"
                " :by FROM qrza.groups g WHERE g.workspace_id = :ws LIMIT 1"
            ),
            {"ws": team.id, "mail": who.email, "by": team.owner.id},
        )


async def status_of(seed: AsyncEngine, who: Person) -> str:
    [(status,)] = await rows(seed, "SELECT status FROM qrza.users WHERE id = :u", u=who.id)
    return str(status)


async def settled_expense(api: Api, team: Team) -> tuple[str, str]:
    """``other`` owed ``member`` for an expense and paid them; the group and expense."""
    group, debt = await owes(api, team)
    paid = await api.http.post(
        f"{API}{team.path}/settlements",
        json={
            "debt_id": debt["id"],
            "amount": {"amount": "150.00", "currency": "PKR"},
            "method": "cash",
        },
        headers={**team.other.headers, "Idempotency-Key": uuid.uuid4().hex},
    )
    assert paid.status_code == 201, paid.text
    listed = await api.ok("GET", f"{team.path}/expenses", team.member, group_id=group)
    return group, listed["data"][0]["id"]


def nets(balances: Any) -> dict[str, str]:
    """Each person's net; the list itself is ordered by name."""
    [people] = [value for value in balances.values() if isinstance(value, list)]
    return {person["user_id"]: person["net"] for person in people}


LEDGER = (
    "SELECT 'expense', e.id::text, e.title, e.amount::text, e.created_by::text"
    " FROM qrza.expenses e WHERE e.workspace_id = :ws"
    " UNION ALL SELECT 'debt', d.id::text, d.status, d.outstanding_amount::text,"
    " d.debtor_user_id::text FROM qrza.debts d WHERE d.workspace_id = :ws"
    " UNION ALL SELECT 'settlement', s.id::text, s.status, s.amount::text, s.payer_user_id::text"
    " FROM qrza.settlements s WHERE s.workspace_id = :ws"
    " UNION ALL SELECT 'entry', l.id::text, l.entry_type, l.amount::text, l.actor_user_id::text"
    " FROM qrza.debt_ledger_entries l WHERE l.workspace_id = :ws"
    " UNION ALL SELECT 'member', m.user_id::text, m.role, m.status, ''"
    " FROM qrza.workspace_members m WHERE m.workspace_id = :ws"
    " UNION ALL SELECT 'audit', a.id::text, a.action, a.summary, ''"
    " FROM qrza.audit_events a WHERE a.workspace_id = :ws ORDER BY 1, 2"
)


async def test_a_due_account_is_erased_and_the_ledger_stays(
    api: Api, team: Team, seed: AsyncEngine, app_sessions: Sessions
) -> None:
    group, expense = await settled_expense(api, team)
    leaving = team.other
    await fill(api, seed, team, leaving)
    assert (await request_deletion(api, leaving)).status_code == 202
    await ticket(api, leaving)  # leaves a live token behind
    assert all((await personal_rows(seed, leaving)).values())
    balances = f"{team.path}/groups/{group}/balances"
    balances_before = await api.ok("GET", balances, team.member)
    ledger_before = await rows(seed, LEDGER, ws=team.id)

    # Not due yet, whoever asks.
    outcome = "SELECT app.anonymize_account(:u)"
    assert await run(app_sessions, outcome, u=leaving.id) == [("not_due",)]
    assert await status_of(seed, leaving) == "deletion_requested"

    await waited(seed, leaving)
    done = await anonymize_accounts(app_sessions)

    assert done.erased >= 1 and done.failed == 0
    [row] = await rows(seed, "SELECT * FROM qrza.users WHERE id = :u", u=leaving.id)
    assert (row.status, row.display_name, row.locale) == ("anonymized", "Deleted user", "en")
    for column in (
        "email",
        "email_verified_at",
        "password_hash",
        "phone_e164",
        "last_active_workspace_id",
        "deletion_requested_at",
    ):
        assert getattr(row, column) is None, column
    assert not any((await personal_rows(seed, leaving)).values())
    invitations = await rows(
        seed,
        "SELECT email::text AS email, status FROM qrza.workspace_invitations"
        " WHERE workspace_id = :ws AND kind = 'email'"
        " UNION ALL SELECT invitee_email::text, status FROM qrza.group_invitations"
        " WHERE workspace_id = :ws",
        ws=team.id,
    )
    assert sorted(i.status for i in invitations) == ["expired", "expired", "rejected"]
    assert len({i.email for i in invitations}) == 3
    assert all(i.email.endswith("@deleted.invalid") for i in invitations)

    # The ledger, memberships and audit log are untouched, and add up.
    assert await rows(seed, LEDGER, ws=team.id) == ledger_before
    assert await find_mismatches(app_sessions) == []
    balances_after = await api.ok("GET", balances, team.member)
    assert nets(balances_after) == nets(balances_before)

    # Everyone else sees "Deleted user" (an expense names people by id only).
    for path in (
        f"{team.path}/groups/{group}/participants",
        f"{team.path}/members",
        f"{team.path}/settlements",
    ):
        seen = await api.call("GET", path, team.member)
        assert seen.status_code == 200, seen.text
        assert '"Deleted user"' in seen.text, path
        assert '"Other"' not in seen.text, path
        assert leaving.email not in seen.text, path

    kept = await api.ok("GET", f"{team.path}/expenses/{expense}", team.member)
    assert str(leaving.id) in str(kept)

    # Again, or two at once: nothing more happens.
    version = row.token_version
    await asyncio.gather(anonymize_accounts(app_sessions), anonymize_accounts(app_sessions))
    [(now,)] = await rows(seed, "SELECT token_version FROM qrza.users WHERE id = :u", u=leaving.id)
    assert now == version

    # Final: nobody signs in, and the address makes a new, unrelated account.
    assert codes(await login(api, leaving)) == [(401, "invalid_credentials")]
    with pytest.raises(DBAPIError, match="for good"):
        await set_status(seed, leaving, "active")
    again = await api.http.post(
        f"{API}/auth/register",
        json={"email": leaving.email, "password": PASSWORD, "display_name": "Other"},
    )
    assert again.status_code == 201, again.text
    assert again.json()["user"]["id"] != str(leaving.id)


async def test_only_a_request_30_days_old_is_erased(
    api: Api, seed: AsyncEngine, app_sessions: Sessions
) -> None:
    active, early, cancelled = [await api.person(n) for n in ("Active", "Early", "Cancelled")]
    for who in (early, cancelled):
        await request_deletion(api, who)
    await waited(seed, early, days=29)
    assert (await cancel(api, await ticket(api, cancelled))).status_code == 200
    await anonymize_accounts(app_sessions)
    assert await status_of(seed, active) == "active"
    assert await status_of(seed, early) == "deletion_requested"
    assert await status_of(seed, cancelled) == "active"


async def test_an_open_balance_holds_the_erasure_back(
    api: Api, team: Team, seed: AsyncEngine, app_sessions: Sessions
) -> None:
    await owes(api, team)
    await set_status(seed, team.other, "deletion_requested")
    await waited(seed, team.other)
    done = await anonymize_accounts(app_sessions)
    assert done.held >= 1
    [row] = await rows(
        seed, "SELECT status, email::text FROM qrza.users WHERE id = :u", u=team.other.id
    )
    assert (row.status, row.email) == ("deletion_requested", team.other.email)
    # Once nothing is open any more, a later pass erases it.
    async with seed.begin() as conn:
        await conn.execute(text("SET LOCAL session_replication_role = replica"))
        await conn.execute(
            text(
                "UPDATE qrza.debts SET status = 'written_off', outstanding_amount = 0"
                " WHERE debtor_user_id = :u"
            ),
            {"u": team.other.id},
        )
        # Consistent with its ledger, for the reconciliation tests.
        await conn.execute(
            text(
                "INSERT INTO qrza.debt_ledger_entries (workspace_id, debt_id, entry_type, amount,"
                " outstanding_after, actor_user_id) SELECT workspace_id, id, 'write_off',"
                " -original_amount, 0, :by FROM qrza.debts WHERE debtor_user_id = :u"
            ),
            {"u": team.other.id, "by": team.owner.id},
        )
    await anonymize_accounts(app_sessions)
    assert await status_of(seed, team.other) == "anonymized"
