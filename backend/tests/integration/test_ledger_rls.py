"""The ledger tables: invariants L1-L9, settlements and RLS (DB design sections 5, 7, 9)."""

import uuid
from dataclasses import dataclass, field, replace
from decimal import Decimal
from typing import Any

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

from qrza.core.db import TenantContext, tenant_session

from .helpers import (
    Sessions,
    add_member,
    add_participant,
    make_group,
    make_user,
    make_workspace,
    run,
)

pytestmark = pytest.mark.integration

# Deterministic id of the "Food & Dining" system category (migration 0004).
FOOD = uuid.uuid5(uuid.UUID("6f1d3c52-6b0e-4a43-9a51-6a2b8f0c4e11"), "Food & Dining")


@dataclass
class Team:
    ws: uuid.UUID
    group: uuid.UUID
    owner: uuid.UUID
    ali: uuid.UUID  # Member, created the group
    sara: uuid.UUID  # Member in the group
    bilal: uuid.UUID  # Admin in the group
    zoya: uuid.UUID  # Member, not in the group
    viewer: uuid.UUID  # Viewer in the group


@pytest.fixture
async def team(app_sessions: Sessions, seed: AsyncEngine) -> Team:
    owner = await make_user(app_sessions)
    ali, sara, bilal, zoya, viewer = [await make_user(app_sessions) for _ in range(5)]
    ws = await make_workspace(app_sessions, owner)
    for who, role in (
        (ali, "member"),
        (sara, "member"),
        (bilal, "admin"),
        (zoya, "member"),
        (viewer, "viewer"),
    ):
        await add_member(seed, ws, owner, who, role)
    group = await make_group(app_sessions, ws, ali)
    for who in (sara, bilal, viewer):
        await add_participant(app_sessions, ali, ws, group, who)
    return Team(ws, group, owner, ali, sara, bilal, zoya, viewer)


@dataclass
class Draft:
    amount: str
    payers: dict[uuid.UUID, str]
    shares: dict[uuid.UUID, str]
    debts: list[tuple[uuid.UUID, uuid.UUID, str]]
    currency: str = "PKR"
    expense_id: uuid.UUID = field(default_factory=uuid.uuid4)


async def _exec(s: AsyncSession, sql: str, **params: Any) -> None:
    await s.execute(text(sql), params)


async def write_revision(
    s: AsyncSession,
    team: Team,
    by: uuid.UUID,
    draft: Draft,
    *,
    revision_no: int,
    kind: str,
    reason: str | None = None,
) -> uuid.UUID:
    revision_id = uuid.uuid4()
    await _exec(
        s,
        "INSERT INTO expense_revisions (id, workspace_id, expense_id, revision_no, kind, title,"
        " amount, currency, category_id, expense_date, split_method, reason, created_by)"
        " VALUES (:id, :ws, :e, :no, :kind, 'Dinner', :amount, :cur, :cat, '2026-12-18',"
        " 'exact', :reason, :me)",
        id=revision_id,
        ws=team.ws,
        e=draft.expense_id,
        no=revision_no,
        kind=kind,
        amount=Decimal(draft.amount),
        cur=draft.currency,
        cat=FOOD,
        reason=reason,
        me=by,
    )
    for user, amount in draft.payers.items():
        await _exec(
            s,
            "INSERT INTO expense_payers (workspace_id, revision_id, user_id, amount)"
            " VALUES (:ws, :r, :u, :a)",
            ws=team.ws,
            r=revision_id,
            u=user,
            a=Decimal(amount),
        )
    for position, (user, amount) in enumerate(draft.shares.items()):
        await _exec(
            s,
            "INSERT INTO expense_splits (workspace_id, revision_id, user_id, position,"
            " input_exact, share_amount) VALUES (:ws, :r, :u, :p, :a, :a)",
            ws=team.ws,
            r=revision_id,
            u=user,
            p=position,
            a=Decimal(amount),
        )
    for debtor, creditor, amount in draft.debts:
        await _exec(
            s,
            "INSERT INTO debts (id, workspace_id, group_id, expense_id, origin_revision_id,"
            " origin, debtor_user_id, creditor_user_id, currency, original_amount,"
            " current_amount, outstanding_amount)"
            " VALUES (:id, :ws, :g, :e, :r, 'expense', :d, :c, :cur, :a, 0, 0)",
            id=uuid.uuid4(),
            ws=team.ws,
            g=team.group,
            e=draft.expense_id,
            r=revision_id,
            d=debtor,
            c=creditor,
            cur=draft.currency,
            a=Decimal(amount),
        )
    return revision_id


async def post_expense(sessions: Sessions, team: Team, by: uuid.UUID, draft: Draft) -> uuid.UUID:
    """Write an expense, revision 1, payers, splits and debts in one transaction."""
    async with tenant_session(sessions, TenantContext(user_id=by, workspace_id=team.ws)) as s:
        await _exec(
            s,
            "INSERT INTO expenses (id, workspace_id, group_id, title, amount, currency,"
            " category_id, expense_date, split_method, created_by)"
            " VALUES (:id, :ws, :g, 'Dinner', :amount, :cur, :cat, '2026-12-18', 'exact', :me)",
            id=draft.expense_id,
            ws=team.ws,
            g=team.group,
            amount=Decimal(draft.amount),
            cur=draft.currency,
            cat=FOOD,
            me=by,
        )
        await write_revision(s, team, by, draft, revision_no=1, kind="original")
    return draft.expense_id


def dinner(team: Team) -> Draft:
    """The worked example: Rs. 6,000, Ali paid 4,000, Sara 2,000, split three ways."""
    return Draft(
        amount="6000.00",
        payers={team.ali: "4000.00", team.sara: "2000.00"},
        shares={team.ali: "2000.00", team.sara: "2000.00", team.bilal: "2000.00"},
        debts=[(team.bilal, team.ali, "2000.00")],
    )


def lunch(team: Team) -> Draft:
    """Rs. 100 paid by Ali, split 33.34 / 33.33 / 33.33."""
    return Draft(
        amount="100.00",
        payers={team.ali: "100.00"},
        shares={team.ali: "33.34", team.sara: "33.33", team.bilal: "33.33"},
        debts=[(team.sara, team.ali, "33.33"), (team.bilal, team.ali, "33.33")],
    )


async def debts_of(
    sessions: Sessions, team: Team, user: uuid.UUID, expense: uuid.UUID
) -> list[Any]:
    return await run(
        sessions,
        "SELECT id, debtor_user_id, creditor_user_id, original_amount, current_amount,"
        " outstanding_amount, status FROM debts WHERE expense_id = :e ORDER BY original_amount",
        user=user,
        workspace=team.ws,
        e=expense,
    )


async def settle(
    sessions: Sessions,
    team: Team,
    by: uuid.UUID,
    debt: Any,
    amount: str,
    *,
    key: str | None = None,
) -> Any:
    rows = await run(
        sessions,
        "INSERT INTO settlements (id, workspace_id, group_id, debt_id, payer_user_id,"
        " recipient_user_id, recorded_by, amount, currency, method, policy_applied, status,"
        " idempotency_key) VALUES (:id, :ws, :g, :d, :payer, :recipient, :me, :a, 'PKR',"
        " 'jazzcash', 'automatic', 'completed', :key) RETURNING id, status",
        user=by,
        workspace=team.ws,
        id=uuid.uuid4(),
        ws=team.ws,
        g=team.group,
        d=debt.id,
        payer=debt.debtor_user_id,
        recipient=debt.creditor_user_id,
        me=by,
        a=Decimal(amount),
        key=key or str(uuid.uuid4()),
    )
    return rows[0]


async def respond(
    sessions: Sessions, team: Team, by: uuid.UUID, settlement: uuid.UUID, status: str
) -> list[Any]:
    return await run(
        sessions,
        "UPDATE settlements SET status = :status WHERE id = :id RETURNING status",
        user=by,
        workspace=team.ws,
        status=status,
        id=settlement,
    )


async def set_policy(sessions: Sessions, team: Team, policy: str) -> None:
    await run(
        sessions,
        "UPDATE workspaces SET settlement_policy = :p WHERE id = :ws",
        user=team.owner,
        workspace=team.ws,
        p=policy,
        ws=team.ws,
    )


# ---------------------------------------------------------------- posting


async def test_worked_example_posts_one_debt_with_its_origination(
    app_sessions: Sessions, team: Team
) -> None:
    expense = await post_expense(app_sessions, team, team.ali, dinner(team))
    [debt] = await debts_of(app_sessions, team, team.ali, expense)
    assert (debt.debtor_user_id, debt.creditor_user_id) == (team.bilal, team.ali)
    assert debt.original_amount == debt.current_amount == debt.outstanding_amount
    assert debt.outstanding_amount == Decimal("2000.00")
    assert debt.status == "open"
    entries = await run(
        app_sessions,
        "SELECT entry_type, amount, outstanding_after, actor_user_id FROM debt_ledger_entries"
        " WHERE debt_id = :d",
        user=team.bilal,
        workspace=team.ws,
        d=debt.id,
    )
    assert [(e.entry_type, e.amount, e.outstanding_after, e.actor_user_id) for e in entries] == [
        ("origination", Decimal("2000.00"), Decimal("2000.00"), team.ali)
    ]


async def test_largest_remainder_split_posts(app_sessions: Sessions, team: Team) -> None:
    expense = await post_expense(app_sessions, team, team.ali, lunch(team))
    debts = await debts_of(app_sessions, team, team.ali, expense)
    assert [d.outstanding_amount for d in debts] == [Decimal("33.33"), Decimal("33.33")]


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ({"payers": "short"}, "L1"),
        ({"shares": "short"}, "L2"),
        ({"debts": "wrong"}, "L3"),
        ({"debts": "missing"}, "L3"),
    ],
)
async def test_unbalanced_expenses_are_refused_at_commit(
    app_sessions: Sessions, team: Team, change: dict[str, str], message: str
) -> None:
    draft = lunch(team)
    if change.get("payers"):
        draft.payers = {team.ali: "99.99"}
    if change.get("shares"):
        draft.shares = {team.ali: "33.34", team.sara: "33.33", team.bilal: "33.32"}
        draft.debts = [(team.sara, team.ali, "33.33"), (team.bilal, team.ali, "33.32")]
    if change.get("debts") == "wrong":
        draft.debts = [(team.sara, team.ali, "33.33"), (team.bilal, team.ali, "30.00")]
    if change.get("debts") == "missing":
        draft.debts = [(team.sara, team.ali, "33.33")]
    with pytest.raises(DBAPIError, match=message):
        await post_expense(app_sessions, team, team.ali, draft)
    assert await debts_of(app_sessions, team, team.ali, draft.expense_id) == []


async def test_expense_currency_is_the_workspace_currency(
    app_sessions: Sessions, team: Team
) -> None:
    draft = lunch(team)
    draft.currency = "USD"
    with pytest.raises(DBAPIError, match="workspace currency"):
        await post_expense(app_sessions, team, team.ali, draft)


async def test_currency_is_fixed_after_the_first_expense(
    app_sessions: Sessions, team: Team
) -> None:
    async def change_currency() -> None:
        await run(
            app_sessions,
            "UPDATE workspaces SET base_currency = 'USD' WHERE id = :ws",
            user=team.owner,
            workspace=team.ws,
            ws=team.ws,
        )
        await run(
            app_sessions,
            "UPDATE workspaces SET base_currency = 'PKR' WHERE id = :ws",
            user=team.owner,
            workspace=team.ws,
            ws=team.ws,
        )

    await change_currency()  # allowed while there are no expenses
    await post_expense(app_sessions, team, team.ali, lunch(team))
    with pytest.raises(DBAPIError, match="currency is fixed"):
        await change_currency()


@pytest.mark.parametrize("who", ["viewer", "zoya"])
async def test_viewers_and_non_participants_cannot_add_expenses(
    app_sessions: Sessions, team: Team, who: str
) -> None:
    with pytest.raises(DBAPIError, match="row-level security"):
        await post_expense(app_sessions, team, getattr(team, who), lunch(team))


async def test_expenses_and_debts_are_private_to_the_group(
    app_sessions: Sessions, team: Team
) -> None:
    expense = await post_expense(app_sessions, team, team.ali, lunch(team))
    for table in (
        "expenses",
        "expense_revisions",
        "expense_payers",
        "expense_splits",
        "debts",
        "debt_ledger_entries",
    ):
        rows = await run(
            app_sessions,
            f"SELECT 1 FROM {table}",  # noqa: S608
            user=team.zoya,
            workspace=team.ws,
        )
        assert rows == [], table
    # Another workspace's context sees nothing either.
    other_ws = await make_workspace(app_sessions, team.ali)
    rows = await run(
        app_sessions,
        "SELECT 1 FROM expenses WHERE id = :e",
        user=team.ali,
        workspace=other_ws,
        e=expense,
    )
    assert rows == []
    # The owner reads it only with oversight on.
    seen = await run(
        app_sessions,
        "SELECT 1 FROM debts WHERE expense_id = :e",
        user=team.owner,
        workspace=team.ws,
        oversight=True,
        e=expense,
    )
    assert len(seen) == 2


async def test_ledger_history_is_append_only(app_sessions: Sessions, team: Team) -> None:
    expense = await post_expense(app_sessions, team, team.ali, lunch(team))
    for sql in (
        "UPDATE expense_revisions SET title = 'x'",
        "UPDATE expense_payers SET amount = 1",
        "UPDATE debt_ledger_entries SET amount = -1",
        "DELETE FROM expense_splits",
        "DELETE FROM debts",
        "DELETE FROM expenses",
    ):
        with pytest.raises(DBAPIError, match="permission denied"):
            await run(app_sessions, sql, user=team.ali, workspace=team.ws)
    assert len(await debts_of(app_sessions, team, team.ali, expense)) == 2


async def test_owner_role_cannot_rewrite_history_either(
    app_sessions: Sessions, seed: AsyncEngine, team: Team
) -> None:
    await post_expense(app_sessions, team, team.ali, lunch(team))
    async with seed.connect() as conn:
        with pytest.raises(DBAPIError, match="append-only"):
            await conn.execute(text("UPDATE qrza.debt_ledger_entries SET amount = -1"))


async def test_debt_amounts_follow_the_ledger_only(app_sessions: Sessions, team: Team) -> None:
    expense = await post_expense(app_sessions, team, team.ali, lunch(team))
    debt = (await debts_of(app_sessions, team, team.ali, expense))[0]
    rows = await run(
        app_sessions,
        "UPDATE debts SET outstanding_amount = 0, status = 'settled' WHERE id = :d"
        " RETURNING outstanding_amount, status",
        user=team.sara,
        workspace=team.ws,
        d=debt.id,
    )
    assert [(r.outstanding_amount, r.status) for r in rows] == [(Decimal("33.33"), "open")]
    with pytest.raises(DBAPIError, match="identity cannot be changed"):
        await run(
            app_sessions,
            "UPDATE debts SET creditor_user_id = :me WHERE id = :d",
            user=team.sara,
            workspace=team.ws,
            d=debt.id,
            me=team.sara,
        )


async def test_ledger_entries_cannot_be_forged(app_sessions: Sessions, team: Team) -> None:
    expense = await post_expense(app_sessions, team, team.ali, lunch(team))
    debt = (await debts_of(app_sessions, team, team.ali, expense))[0]
    for entry_type, amount in (("origination", "10.00"), ("settlement", "-10.00")):
        with pytest.raises(DBAPIError):
            await run(
                app_sessions,
                "INSERT INTO debt_ledger_entries (workspace_id, debt_id, entry_type, amount,"
                " outstanding_after, settlement_id, actor_user_id)"
                " VALUES (:ws, :d, :t, :a, 0, NULL, :me)",
                user=team.ali,
                workspace=team.ws,
                ws=team.ws,
                d=debt.id,
                t=entry_type,
                a=Decimal(amount),
                me=team.ali,
            )
    # A member cannot write off; the owner can, in full.
    write_off = (
        "INSERT INTO debt_ledger_entries (workspace_id, debt_id, entry_type, amount,"
        " outstanding_after, actor_user_id) VALUES (:ws, :d, 'write_off', :a, 0, :me)"
    )
    with pytest.raises(DBAPIError, match="only the owner"):
        await run(
            app_sessions,
            write_off,
            user=team.ali,
            workspace=team.ws,
            ws=team.ws,
            d=debt.id,
            a=Decimal("-33.33"),
            me=team.ali,
        )
    with pytest.raises(DBAPIError, match="whole balance"):
        await run(
            app_sessions,
            write_off,
            user=team.owner,
            workspace=team.ws,
            oversight=True,
            ws=team.ws,
            d=debt.id,
            a=Decimal("-10.00"),
            me=team.owner,
        )
    await run(
        app_sessions,
        write_off,
        user=team.owner,
        workspace=team.ws,
        oversight=True,
        ws=team.ws,
        d=debt.id,
        a=Decimal("-33.33"),
        me=team.owner,
    )
    [after] = [d for d in await debts_of(app_sessions, team, team.ali, expense) if d.id == debt.id]
    assert (after.outstanding_amount, after.status) == (Decimal("0.00"), "written_off")


# ---------------------------------------------------------------- settlements


async def test_automatic_settlement_reduces_the_debt(app_sessions: Sessions, team: Team) -> None:
    expense = await post_expense(app_sessions, team, team.ali, dinner(team))
    [debt] = await debts_of(app_sessions, team, team.bilal, expense)
    first = await settle(app_sessions, team, team.bilal, debt, "500.00")
    assert first.status == "completed"
    [debt] = await debts_of(app_sessions, team, team.bilal, expense)
    assert (debt.outstanding_amount, debt.current_amount, debt.status) == (
        Decimal("1500.00"),
        Decimal("2000.00"),
        "partially_settled",
    )
    with pytest.raises(DBAPIError, match="more than"):
        await settle(app_sessions, team, team.bilal, debt, "1500.01")
    await settle(app_sessions, team, team.bilal, debt, "1500.00")
    [debt] = await debts_of(app_sessions, team, team.bilal, expense)
    assert (debt.outstanding_amount, debt.status) == (Decimal("0.00"), "settled")
    history = await run(
        app_sessions,
        "SELECT from_status, to_status FROM settlement_status_history WHERE settlement_id = :s",
        user=team.ali,
        workspace=team.ws,
        s=first.id,
    )
    assert [(h.from_status, h.to_status) for h in history] == [(None, "completed")]


async def test_only_the_parties_record_a_settlement(app_sessions: Sessions, team: Team) -> None:
    expense = await post_expense(app_sessions, team, team.ali, dinner(team))
    [debt] = await debts_of(app_sessions, team, team.ali, expense)
    with pytest.raises(DBAPIError, match="row-level security"):
        await settle(app_sessions, team, team.sara, debt, "100.00")


async def test_idempotency_key_posts_once(app_sessions: Sessions, team: Team) -> None:
    expense = await post_expense(app_sessions, team, team.ali, dinner(team))
    [debt] = await debts_of(app_sessions, team, team.bilal, expense)
    await settle(app_sessions, team, team.bilal, debt, "100.00", key="k1")
    with pytest.raises(DBAPIError, match="uq_settlements_idempotency"):
        await settle(app_sessions, team, team.bilal, debt, "100.00", key="k1")


async def test_confirmation_policy_state_machine(app_sessions: Sessions, team: Team) -> None:
    await set_policy(app_sessions, team, "recipient_confirmation")
    expense = await post_expense(app_sessions, team, team.ali, dinner(team))
    [debt] = await debts_of(app_sessions, team, team.bilal, expense)

    pending = await settle(app_sessions, team, team.bilal, debt, "800.00")
    assert pending.status == "pending"
    [unchanged] = await debts_of(app_sessions, team, team.bilal, expense)
    assert unchanged.outstanding_amount == Decimal("2000.00")

    # The payer cannot confirm their own payment; the recipient cannot cancel it.
    with pytest.raises(DBAPIError, match="not allowed"):
        await respond(app_sessions, team, team.bilal, pending.id, "completed")
    with pytest.raises(DBAPIError, match="not allowed"):
        await respond(app_sessions, team, team.ali, pending.id, "cancelled")
    # Editing the expense waits for the pending settlement.
    async with tenant_session(
        app_sessions, TenantContext(user_id=team.ali, workspace_id=team.ws)
    ) as s:
        with pytest.raises(DBAPIError, match="pending_settlements_exist"):
            await write_revision(
                s,
                team,
                team.ali,
                replace(dinner(team), expense_id=expense),
                revision_no=2,
                kind="edit",
            )

    confirmed = await respond(app_sessions, team, team.ali, pending.id, "completed")
    assert [r.status for r in confirmed] == ["completed"]
    [debt] = await debts_of(app_sessions, team, team.bilal, expense)
    assert debt.outstanding_amount == Decimal("1200.00")
    # Nothing leaves completed.
    with pytest.raises(DBAPIError, match="not allowed"):
        await respond(app_sessions, team, team.ali, pending.id, "rejected")

    # A recipient recording money they received completes at once.
    received = await settle(app_sessions, team, team.ali, debt, "200.00")
    assert received.status == "completed"
    # The recorder cancels their own pending settlement.
    other = await settle(app_sessions, team, team.bilal, debt, "100.00")
    assert [
        r.status for r in await respond(app_sessions, team, team.bilal, other.id, "cancelled")
    ] == ["cancelled"]
    [debt] = await debts_of(app_sessions, team, team.bilal, expense)
    assert debt.outstanding_amount == Decimal("1000.00")


async def test_settlement_must_match_its_debt(app_sessions: Sessions, team: Team) -> None:
    expense = await post_expense(app_sessions, team, team.ali, dinner(team))
    [debt] = await debts_of(app_sessions, team, team.bilal, expense)
    with pytest.raises(DBAPIError, match="does not match"):
        await run(
            app_sessions,
            "INSERT INTO settlements (id, workspace_id, group_id, debt_id, payer_user_id,"
            " recipient_user_id, recorded_by, amount, currency, method, policy_applied, status,"
            " idempotency_key) VALUES (:id, :ws, :g, :d, :me, :sara, :me, 10, 'PKR', 'cash',"
            " 'automatic', 'completed', 'x')",
            user=team.bilal,
            workspace=team.ws,
            id=uuid.uuid4(),
            ws=team.ws,
            g=team.group,
            d=debt.id,
            me=team.bilal,
            sara=team.sara,
        )


# ---------------------------------------------------------------- leaving and editing


async def test_leaving_waits_for_zero_balance(app_sessions: Sessions, team: Team) -> None:
    expense = await post_expense(app_sessions, team, team.ali, dinner(team))
    leave = (
        "UPDATE group_participants SET status = 'left' WHERE group_id = :g AND user_id = :me"
        " RETURNING status"
    )
    with pytest.raises(DBAPIError, match="open_balances"):
        await run(
            app_sessions, leave, user=team.bilal, workspace=team.ws, g=team.group, me=team.bilal
        )
    [debt] = await debts_of(app_sessions, team, team.bilal, expense)
    await settle(app_sessions, team, team.bilal, debt, "2000.00")
    assert (
        await run(
            app_sessions, leave, user=team.bilal, workspace=team.ws, g=team.group, me=team.bilal
        )
        != []
    )
    # They still see the debt they were part of.
    assert len(await debts_of(app_sessions, team, team.bilal, expense)) == 1


async def test_edit_supersedes_unsettled_debts(app_sessions: Sessions, team: Team) -> None:
    expense = await post_expense(app_sessions, team, team.ali, lunch(team))
    old = await debts_of(app_sessions, team, team.ali, expense)
    revised = Draft(
        amount="90.00",
        payers={team.ali: "90.00"},
        shares={team.ali: "30.00", team.sara: "30.00", team.bilal: "30.00"},
        debts=[(team.sara, team.ali, "30.00"), (team.bilal, team.ali, "30.00")],
        expense_id=expense,
    )
    async with tenant_session(
        app_sessions, TenantContext(user_id=team.ali, workspace_id=team.ws)
    ) as s:
        rev1 = (
            await s.execute(
                text("SELECT id FROM expense_revisions WHERE expense_id = :e"), {"e": expense}
            )
        ).scalar_one()
        rev2 = await write_revision(s, team, team.ali, revised, revision_no=2, kind="edit")
        adjustment = uuid.uuid4()
        await _exec(
            s,
            "INSERT INTO expense_adjustments (id, workspace_id, expense_id, from_revision_id,"
            " to_revision_id, kind, created_by) VALUES (:id, :ws, :e, :f, :t, 'edit', :me)",
            id=adjustment,
            ws=team.ws,
            e=expense,
            f=rev1,
            t=rev2,
            me=team.ali,
        )
        for debt in old:
            await _exec(
                s,
                "INSERT INTO debt_ledger_entries (workspace_id, debt_id, entry_type, amount,"
                " outstanding_after, expense_adjustment_id, actor_user_id)"
                " VALUES (:ws, :d, 'supersede', :a, 0, :adj, :me)",
                ws=team.ws,
                d=debt.id,
                a=-debt.outstanding_amount,
                adj=adjustment,
                me=team.ali,
            )
        await _exec(s, "UPDATE expenses SET current_revision_no = 2 WHERE id = :e", e=expense)
    rows = await run(
        app_sessions,
        "SELECT amount, version FROM expenses WHERE id = :e",
        user=team.sara,
        workspace=team.ws,
        e=expense,
    )
    assert (rows[0].amount, rows[0].version) == (Decimal("90.00"), 2)
    statuses = sorted(
        (d.status, d.outstanding_amount)
        for d in await debts_of(app_sessions, team, team.ali, expense)
    )
    assert statuses == [
        ("open", Decimal("30.00")),
        ("open", Decimal("30.00")),
        ("superseded", Decimal("0.00")),
        ("superseded", Decimal("0.00")),
    ]


async def test_only_author_or_admin_edits_and_header_follows_revisions(
    app_sessions: Sessions, team: Team
) -> None:
    expense = await post_expense(app_sessions, team, team.ali, lunch(team))
    # Header fields change only through a revision.
    with pytest.raises(DBAPIError, match="through a new revision"):
        await run(
            app_sessions,
            "UPDATE expenses SET amount = 1 WHERE id = :e",
            user=team.ali,
            workspace=team.ws,
            e=expense,
        )
    # Sara is a participant but did not write it.
    rows = await run(
        app_sessions,
        "UPDATE expenses SET current_revision_no = 2 WHERE id = :e RETURNING id",
        user=team.sara,
        workspace=team.ws,
        e=expense,
    )
    assert rows == []
    with pytest.raises(DBAPIError, match="row-level security"):
        async with tenant_session(
            app_sessions, TenantContext(user_id=team.sara, workspace_id=team.ws)
        ) as s:
            await write_revision(
                s,
                team,
                team.sara,
                replace(lunch(team), expense_id=expense),
                revision_no=2,
                kind="edit",
            )


async def test_archived_group_takes_no_expenses_or_settlements(
    app_sessions: Sessions, team: Team
) -> None:
    expense = await post_expense(app_sessions, team, team.ali, dinner(team))
    [debt] = await debts_of(app_sessions, team, team.bilal, expense)
    await run(
        app_sessions,
        "UPDATE groups SET status = 'archived' WHERE id = :g",
        user=team.ali,
        workspace=team.ws,
        g=team.group,
    )
    with pytest.raises(DBAPIError, match="archived"):
        await post_expense(app_sessions, team, team.ali, lunch(team))
    with pytest.raises(DBAPIError, match="archived"):
        await settle(app_sessions, team, team.bilal, debt, "10.00")
