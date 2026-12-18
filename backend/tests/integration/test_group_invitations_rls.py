"""Group invitations in the database (migration 0016): only the transaction that
accepted a matching invitation adds its invitee as an external participant."""

import hashlib
import secrets
import uuid
from dataclasses import dataclass

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

from qrza.core.db import TenantContext, tenant_session

from .helpers import Sessions, add_member, make_group, make_user, make_workspace, run

pytestmark = pytest.mark.integration

ADD_EXTERNAL = (
    "INSERT INTO group_participants (workspace_id, group_id, user_id, participant_type,"
    " added_by, joined_via) VALUES (:ws, :g, :who, 'external', :by, 'invitation')"
)
ACCEPT = (
    "UPDATE group_invitations SET status = 'accepted'"
    " WHERE id = :id AND token_hash = app.presented_group_invitation_hash()"
)


@dataclass(frozen=True)
class Invited:
    ws: uuid.UUID
    group: uuid.UUID
    creator: uuid.UUID  # a member who made the group and manages it
    invitee: uuid.UUID  # outside the workspace, with a verified email
    stranger: uuid.UUID  # outside too, verified, with another email
    invitation: uuid.UUID
    token_hash: bytes


async def verified(seed: AsyncEngine, *people: uuid.UUID) -> None:
    async with seed.begin() as conn:
        await conn.execute(text("SET LOCAL session_replication_role = replica"))
        for who in people:
            await conn.execute(
                text("UPDATE qrza.users SET email_verified_at = now() WHERE id = :id"),
                {"id": who},
            )


async def present(s: AsyncSession, token_hash: bytes) -> None:
    await s.execute(
        text("SELECT set_config('app.group_invitation_token_hash', :h, true)"),
        {"h": token_hash.hex()},
    )


@pytest.fixture
async def invited(app_sessions: Sessions, seed: AsyncEngine) -> Invited:
    owner, creator, invitee, stranger = [await make_user(app_sessions) for _ in range(4)]
    ws = await make_workspace(app_sessions, owner)
    await add_member(seed, ws, owner, creator, "member")
    group = await make_group(app_sessions, ws, creator)
    await verified(seed, invitee, stranger)
    invitation, token_hash = uuid.uuid4(), hashlib.sha256(secrets.token_bytes(32)).digest()
    await run(
        app_sessions,
        "INSERT INTO group_invitations (id, workspace_id, group_id, invitee_email, token_hash,"
        " expires_at, created_by) VALUES (:id, :ws, :g, :email, :hash, now(), :me)",
        user=creator,
        workspace=ws,
        id=invitation,
        ws=ws,
        g=group,
        email=f"{invitee}@example.test",
        hash=token_hash,
        me=creator,
    )
    return Invited(ws, group, creator, invitee, stranger, invitation, token_hash)


async def try_join(
    sessions: Sessions, t: Invited, who: uuid.UUID, *, present_hash: bool, accept: bool
) -> int:
    """In one transaction as ``who``: optionally present the token and accept, then
    add ``who`` as an external participant. Returns the rows the accept changed;
    raises if the insert is refused."""
    async with tenant_session(sessions, TenantContext(user_id=who, workspace_id=t.ws)) as s:
        changed = 0
        if present_hash:
            await present(s, t.token_hash)
        if accept:
            result = await s.execute(text(ACCEPT), {"id": t.invitation})
            changed = int(getattr(result, "rowcount", 0))
        await s.execute(text(ADD_EXTERNAL), {"ws": t.ws, "g": t.group, "who": who, "by": t.creator})
    return changed


async def participants(sessions: Sessions, t: Invited) -> dict[uuid.UUID, str]:
    rows = await run(
        sessions,
        "SELECT user_id, participant_type FROM group_participants WHERE group_id = :g",
        user=t.creator,
        workspace=t.ws,
        g=t.group,
    )
    return {r.user_id: r.participant_type for r in rows}


async def test_an_external_participant_needs_an_invitation_accepted_in_the_same_transaction(
    app_sessions: Sessions, invited: Invited
) -> None:
    t = invited
    for present_hash in (False, True):
        with pytest.raises(DBAPIError, match="row-level security"):
            await try_join(app_sessions, t, t.invitee, present_hash=present_hash, accept=False)
    # The group's manager cannot add an outsider either, invitation or not.
    with pytest.raises(DBAPIError, match="row-level security"):
        await run(
            app_sessions,
            ADD_EXTERNAL,
            user=t.creator,
            workspace=t.ws,
            ws=t.ws,
            g=t.group,
            who=t.invitee,
            by=t.creator,
        )
    # Accepting in one transaction does not let a later one join.
    async with tenant_session(
        app_sessions, TenantContext(user_id=t.invitee, workspace_id=t.ws)
    ) as s:
        await present(s, t.token_hash)
        accepted = await s.execute(text(ACCEPT), {"id": t.invitation})
        assert getattr(accepted, "rowcount", 0) == 1
    with pytest.raises(DBAPIError, match="row-level security"):
        await try_join(app_sessions, t, t.invitee, present_hash=True, accept=False)
    assert t.invitee not in await participants(app_sessions, t)


async def test_accepting_and_joining_in_one_transaction_works_once(
    app_sessions: Sessions, invited: Invited
) -> None:
    t = invited
    assert await try_join(app_sessions, t, t.invitee, present_hash=True, accept=True) == 1
    assert (await participants(app_sessions, t))[t.invitee] == "external"
    rows = await run(
        app_sessions,
        "SELECT status, responded_by, responded_at IS NOT NULL AS stamped FROM group_invitations",
        user=t.creator,
        workspace=t.ws,
    )
    assert [(r.status, r.responded_by, r.stamped) for r in rows] == [("accepted", t.invitee, True)]


async def test_nobody_answers_an_invitation_sent_to_someone_else(
    app_sessions: Sessions, seed: AsyncEngine, invited: Invited
) -> None:
    t = invited
    # Holding the token is not enough: the invitee policies hide it from others.
    with pytest.raises(DBAPIError, match="row-level security"):
        await try_join(app_sessions, t, t.stranger, present_hash=True, accept=True)
    seen = await run(
        app_sessions,
        "SELECT id FROM group_invitations",
        user=t.stranger,
        workspace=t.ws,
    )
    assert seen == []
    # A manager cannot accept on the invitee's behalf.
    with pytest.raises(DBAPIError, match="not allowed to change this invitation"):
        await run(
            app_sessions,
            "UPDATE group_invitations SET status = 'accepted' WHERE id = :id",
            user=t.creator,
            workspace=t.ws,
            id=t.invitation,
        )
    # Nor the invitee whose email is not verified.
    async with seed.begin() as conn:
        await conn.execute(text("SET LOCAL session_replication_role = replica"))
        await conn.execute(
            text("UPDATE qrza.users SET email_verified_at = NULL WHERE id = :id"),
            {"id": t.invitee},
        )
    with pytest.raises(DBAPIError, match="row-level security"):
        await try_join(app_sessions, t, t.invitee, present_hash=True, accept=True)
    rows = await run(
        app_sessions, "SELECT status FROM group_invitations", user=t.creator, workspace=t.ws
    )
    assert [r.status for r in rows] == ["pending"]


async def test_an_invitation_is_never_rewritten(app_sessions: Sessions, invited: Invited) -> None:
    t = invited
    for change in (
        "invitee_email = 'someone-else@example.test'",
        "expires_at = expires_at + interval '1 year'",
        "group_id = gen_random_uuid()",
    ):
        with pytest.raises(DBAPIError, match="cannot be rewritten"):
            await run(
                app_sessions,
                f"UPDATE group_invitations SET {change} WHERE id = :id",  # noqa: S608
                user=t.creator,
                workspace=t.ws,
                id=t.invitation,
            )
    # A revocation is final.
    await run(
        app_sessions,
        "UPDATE group_invitations SET status = 'revoked' WHERE id = :id",
        user=t.creator,
        workspace=t.ws,
        id=t.invitation,
    )
    with pytest.raises(DBAPIError, match="not allowed to change this invitation"):
        await run(
            app_sessions,
            "UPDATE group_invitations SET status = 'pending' WHERE id = :id",
            user=t.creator,
            workspace=t.ws,
            id=t.invitation,
        )
    with pytest.raises(DBAPIError, match="row-level security"):
        await try_join(app_sessions, t, t.invitee, present_hash=True, accept=True)


async def test_the_member_email_check_answers_nobody_outside_the_guard(
    app_sessions: Sessions, seed: AsyncEngine, invited: Invited
) -> None:
    t = invited
    owner = (
        await run(
            app_sessions,
            "SELECT created_by FROM workspaces WHERE id = :ws",
            user=t.creator,
            workspace=t.ws,
            ws=t.ws,
        )
    )[0].created_by
    member_email = f"{t.creator}@example.test"
    # Called directly, it answers false even to the Owner, for a member's email.
    for who in (owner, t.creator):
        rows = await run(
            app_sessions,
            "SELECT app.workspace_member_email(:e) AS found",
            user=who,
            workspace=t.ws,
            e=member_email,
        )
        assert rows[0].found is False
    # Inside the guard: the Owner is refused a member's email, a Member manager is not.
    async with seed.begin() as conn:
        await conn.execute(text("SET LOCAL session_replication_role = replica"))
        await conn.execute(
            text(
                "INSERT INTO qrza.group_participants (workspace_id, group_id, user_id,"
                " participant_type, added_by, joined_via)"
                " VALUES (:ws, :g, :o, 'member', :c, 'direct')"
            ),
            {"ws": t.ws, "g": t.group, "o": owner, "c": t.creator},
        )
    invite = (
        "INSERT INTO group_invitations (id, workspace_id, group_id, invitee_email, token_hash,"
        " expires_at, created_by) VALUES (gen_random_uuid(), :ws, :g, :email, :hash, now(), :me)"
    )
    with pytest.raises(DBAPIError, match="already_workspace_member"):
        await run(
            app_sessions,
            invite,
            user=owner,
            workspace=t.ws,
            ws=t.ws,
            g=t.group,
            email=f"{owner}@example.test",
            hash=secrets.token_bytes(32),
            me=owner,
        )
    await run(
        app_sessions,
        invite,
        user=t.creator,
        workspace=t.ws,
        ws=t.ws,
        g=t.group,
        email=f"{owner}@example.test",
        hash=secrets.token_bytes(32),
        me=t.creator,
    )


async def test_a_former_members_participation_turns_external_only_on_acceptance(
    app_sessions: Sessions, seed: AsyncEngine, invited: Invited
) -> None:
    t = invited
    # The invitee once took part as a member, and their participation ended with
    # their membership (seeded as it ends then).
    async with seed.begin() as conn:
        await conn.execute(text("SET LOCAL session_replication_role = replica"))
        await conn.execute(
            text(
                "INSERT INTO qrza.group_participants (workspace_id, group_id, user_id,"
                " participant_type, added_by, joined_via, status, removed_at)"
                " VALUES (:ws, :g, :u, 'member', :c, 'direct', 'left', now())"
            ),
            {"ws": t.ws, "g": t.group, "u": t.invitee, "c": t.creator},
        )
    convert = (
        "UPDATE group_participants SET status = 'active', participant_type = 'external'"
        " WHERE group_id = :g AND user_id = app.current_user_id()"
    )
    # Without accepting in the same transaction, nothing changes; a manager cannot
    # do it either.
    async with tenant_session(
        app_sessions, TenantContext(user_id=t.invitee, workspace_id=t.ws)
    ) as s:
        await present(s, t.token_hash)
        assert getattr(await s.execute(text(convert), {"g": t.group}), "rowcount", 0) == 0
    with pytest.raises(DBAPIError, match="participant history cannot be changed"):
        await run(
            app_sessions,
            "UPDATE group_participants SET status = 'active', participant_type = 'external'"
            " WHERE group_id = :g AND user_id = :u",
            user=t.creator,
            workspace=t.ws,
            g=t.group,
            u=t.invitee,
        )
    # Nothing else of the row may change on the way.
    rewrite = convert.replace(" SET ", " SET joined_via = 'invitation', ")
    with pytest.raises(DBAPIError, match="participant history cannot be changed"):
        async with tenant_session(
            app_sessions, TenantContext(user_id=t.invitee, workspace_id=t.ws)
        ) as s:
            await present(s, t.token_hash)
            await s.execute(text(ACCEPT), {"id": t.invitation})
            await s.execute(text(rewrite), {"g": t.group})
    # Accepting and converting in one transaction works.
    async with tenant_session(
        app_sessions, TenantContext(user_id=t.invitee, workspace_id=t.ws)
    ) as s:
        await present(s, t.token_hash)
        assert getattr(await s.execute(text(ACCEPT), {"id": t.invitation}), "rowcount", 0) == 1
        assert getattr(await s.execute(text(convert), {"g": t.group}), "rowcount", 0) == 1
    assert (await participants(app_sessions, t))[t.invitee] == "external"
