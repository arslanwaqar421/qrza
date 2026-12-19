"""Row-level security and the guards on qrza.expense_attachments and
qrza.settlement_attachments, and who may read an attached file, as qrza_app
(migration 0020)."""

import uuid
from dataclasses import dataclass
from typing import Any

import pytest
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncEngine

from qrza.core.db import TenantContext, sqlstate, tenant_session

from .helpers import (
    Draft,
    Sessions,
    add_member,
    add_participant,
    make_group,
    make_user,
    make_workspace,
    post_expense,
    ready_file,
    run,
    settle,
)

pytestmark = pytest.mark.integration

DENIED, CHECK, MISSING = "42501", "23514", "P0002"
ATTACH = (
    "INSERT INTO expense_attachments (file_id, workspace_id, expense_id)"
    " VALUES (:f, :ws, :e) RETURNING attached_by, detached_at"
)
PROOF = (
    "INSERT INTO settlement_attachments (file_id, workspace_id, settlement_id) VALUES (:f, :ws, :s)"
)
DETACH = (
    "UPDATE expense_attachments SET detached_at = now(), detached_by = :me"
    " WHERE file_id = :f RETURNING detached_by"
)


@dataclass
class World:
    ws: uuid.UUID
    group: uuid.UUID
    owner: uuid.UUID
    ali: uuid.UUID  # owes the owner and paid part of it
    sara: uuid.UUID  # on the expense
    dina: uuid.UUID  # a member in no group
    vic: uuid.UUID  # a viewer in the group
    expense: uuid.UUID
    settlement: uuid.UUID


async def ready(sessions: Sessions, who: uuid.UUID, ws: uuid.UUID, purpose: str = "") -> uuid.UUID:
    async with tenant_session(sessions, TenantContext(who, ws)) as s:
        return await ready_file(s, ws, purpose or "expense_receipt")


async def refused(sessions: Sessions, sql: str, who: uuid.UUID, space: uuid.UUID, **p: Any) -> str:
    with pytest.raises(DBAPIError) as caught:
        await run(sessions, sql, user=who, workspace=space, **p)
    return sqlstate(caught.value) or ""


async def sees_file(
    sessions: Sessions, who: uuid.UUID, ws: uuid.UUID | None, file_id: uuid.UUID
) -> bool:
    return bool(await run(sessions, "SELECT 1 FROM files WHERE id = :f", who, ws, f=file_id))


@pytest.fixture
async def world(app_sessions: Sessions, seed: AsyncEngine) -> World:
    owner, ali, sara, dina, vic = [await make_user(app_sessions) for _ in range(5)]
    ws = await make_workspace(app_sessions, owner)
    for who, role in ((ali, "member"), (sara, "member"), (dina, "member"), (vic, "viewer")):
        await add_member(seed, ws, owner, who, role)
    group = await make_group(app_sessions, ws, owner)
    for who in (ali, sara, vic):
        await add_participant(app_sessions, owner, ws, group, who)

    @dataclass
    class Scope:
        ws: uuid.UUID
        group: uuid.UUID

    team = Scope(ws, group)
    draft = Draft(
        amount="300.00",
        payers={owner: "300.00"},
        shares={owner: "100.00", ali: "100.00", sara: "100.00"},
        debts=[(ali, owner, "100.00"), (sara, owner, "100.00")],
    )
    expense = await post_expense(app_sessions, team, owner, draft)
    [debt] = await run(
        app_sessions,
        "SELECT id, debtor_user_id, creditor_user_id FROM debts"
        " WHERE expense_id = :e AND debtor_user_id = :ali",
        user=ali,
        workspace=ws,
        e=expense,
        ali=ali,
    )
    settlement = await settle(app_sessions, team, ali, debt, "40.00")
    return World(ws, group, owner, ali, sara, dina, vic, expense, settlement.id)


async def test_the_guard_sets_who_attached_it(app_sessions: Sessions, world: World) -> None:
    file_id = await ready(app_sessions, world.ali, world.ws)
    [row] = await run(
        app_sessions,
        "INSERT INTO expense_attachments (file_id, workspace_id, expense_id, attached_by,"
        " attached_at, detached_at, detached_by) VALUES (:f, :ws, :e, :sara,"
        " now() - interval '1 year', now(), :sara) RETURNING attached_by, attached_at > now()"
        " - interval '1 minute' AS fresh, detached_at",
        user=world.ali,
        workspace=world.ws,
        f=file_id,
        ws=world.ws,
        e=world.expense,
        sara=world.sara,
    )
    assert (row.attached_by, row.fresh, row.detached_at) == (world.ali, True, None)


async def test_only_the_callers_own_ready_file_of_the_purpose_is_attached(
    app_sessions: Sessions, seed: AsyncEngine, world: World
) -> None:
    ws, ali = world.ws, world.ali
    saras = await ready(app_sessions, world.sara, ws)
    proof = await ready(app_sessions, ali, ws, "settlement_proof")
    [pending] = await run(
        app_sessions,
        "INSERT INTO files (workspace_id, purpose, content_type, size_bytes)"
        " VALUES (:ws, 'expense_receipt', 'image/png', 10) RETURNING id",
        user=ali,
        workspace=ws,
        ws=ws,
    )
    other_ws = await make_workspace(app_sessions, ali)
    elsewhere = await ready(app_sessions, ali, other_ws)
    mine = await ready(app_sessions, ali, ws)
    outcomes = {
        "someone else's": await refused(
            app_sessions, ATTACH, ali, ws, f=saras, ws=ws, e=world.expense
        ),
        "not ready": await refused(
            app_sessions, ATTACH, ali, ws, f=pending.id, ws=ws, e=world.expense
        ),
        "proof": await refused(app_sessions, ATTACH, ali, ws, f=proof, ws=ws, e=world.expense),
        "other workspace's file": await refused(
            app_sessions, ATTACH, ali, ws, f=elsewhere, ws=ws, e=world.expense
        ),
        "row in another workspace": await refused(
            app_sessions, ATTACH, ali, ws, f=mine, ws=other_ws, e=world.expense
        ),
        "expense through another workspace": await refused(
            app_sessions, ATTACH, ali, other_ws, f=elsewhere, ws=other_ws, e=world.expense
        ),
        "viewer": await refused(
            app_sessions, ATTACH, world.vic, ws, f=mine, ws=ws, e=world.expense
        ),
        "member outside the group": await refused(
            app_sessions, ATTACH, world.dina, ws, f=mine, ws=ws, e=world.expense
        ),
        "proof by someone not on the payment": await refused(
            app_sessions, PROOF, world.sara, ws, f=saras, ws=ws, s=world.settlement
        ),
    }
    assert outcomes == {
        "someone else's": MISSING,
        "not ready": CHECK,
        "proof": CHECK,
        "other workspace's file": MISSING,
        "row in another workspace": MISSING,
        "expense through another workspace": MISSING,
        "viewer": DENIED,
        "member outside the group": MISSING,
        "proof by someone not on the payment": DENIED,
    }
    # Ali is on the expense: the same file goes in once, and only once.
    await run(app_sessions, ATTACH, ali, ws, f=mine, ws=ws, e=world.expense)
    assert await refused(app_sessions, ATTACH, ali, ws, f=mine, ws=ws, e=world.expense) == "23505"


async def test_a_detach_happens_once_and_changes_nothing_else(
    app_sessions: Sessions, world: World
) -> None:
    ws, ali = world.ws, world.ali
    file_id = await ready(app_sessions, ali, ws)
    await run(app_sessions, ATTACH, ali, ws, f=file_id, ws=ws, e=world.expense)

    rewrite = "UPDATE expense_attachments SET attached_by = :me WHERE file_id = :f"
    assert await refused(app_sessions, rewrite, world.owner, ws, f=file_id, me=world.owner) == (
        DENIED
    )
    delete = "DELETE FROM expense_attachments WHERE file_id = :f"
    assert await refused(app_sessions, delete, ali, ws, f=file_id) == DENIED
    # Sara is on the expense, but neither attached it nor is an Owner or Admin.
    assert await run(app_sessions, DETACH, world.sara, ws, f=file_id, me=world.sara) == []
    # The Owner detaches it; whoever is named, the guard records the caller.
    assert await run(app_sessions, DETACH, world.owner, ws, f=file_id, me=world.sara) == [
        (world.owner,)
    ]
    assert await run(app_sessions, DETACH, ali, ws, f=file_id, me=ali) == []


async def test_an_attached_file_is_read_by_those_who_see_its_record(
    app_sessions: Sessions, world: World
) -> None:
    ws, ali = world.ws, world.ali
    receipt = await ready(app_sessions, ali, ws)
    proof = await ready(app_sessions, ali, ws, "settlement_proof")
    everyone = (world.owner, world.sara, world.vic, world.dina)
    assert [await sees_file(app_sessions, who, ws, receipt) for who in everyone] == [False] * 4

    await run(app_sessions, ATTACH, ali, ws, f=receipt, ws=ws, e=world.expense)
    await run(app_sessions, PROOF, ali, ws, f=proof, ws=ws, s=world.settlement)
    # The group (the viewer included) sees both; a member outside it sees neither.
    for file_id in (receipt, proof):
        seen = [await sees_file(app_sessions, who, ws, file_id) for who in everyone]
        assert seen == [True, True, True, False]
        # Only with this workspace in context.
        assert not await sees_file(app_sessions, world.owner, None, file_id)

    await run(app_sessions, DETACH, ali, ws, f=receipt, me=ali)
    assert [await sees_file(app_sessions, who, ws, receipt) for who in everyone] == [False] * 4
    assert await sees_file(app_sessions, ali, ws, receipt)
    # The detached row itself stays with who detached it.
    row = "SELECT 1 FROM expense_attachments WHERE file_id = :f"
    for who in (world.owner, world.sara, world.vic):
        assert await run(app_sessions, row, who, ws, f=receipt) == []
    assert len(await run(app_sessions, row, ali, ws, f=receipt)) == 1


async def test_payment_proof_cannot_be_changed(app_sessions: Sessions, world: World) -> None:
    ws, ali = world.ws, world.ali
    proof = await ready(app_sessions, ali, ws, "settlement_proof")
    await run(app_sessions, PROOF, ali, ws, f=proof, ws=ws, s=world.settlement)
    for sql in (
        "UPDATE settlement_attachments SET attached_by = attached_by WHERE file_id = :f",
        "DELETE FROM settlement_attachments WHERE file_id = :f",
    ):
        assert await refused(app_sessions, sql, ali, ws, f=proof) == DENIED
