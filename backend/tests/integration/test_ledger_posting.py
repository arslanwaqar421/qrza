"""The posting service and balance reads, against the real database and its RLS."""

import asyncio
import uuid
from collections.abc import AsyncIterator, Mapping, Sequence
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from types import SimpleNamespace
from typing import Any

import pytest
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

from qrza.core.db import TenantContext, db_message, sqlstate, tenant_session
from qrza.core.money import Money
from qrza.modules.debts.public import Balance, balance_between, group_balances, user_debts
from qrza.modules.expenses.domain.splits import calculate_shares
from qrza.modules.expenses.public import (
    EditKind,
    ExpenseDraft,
    ExpenseNotFoundError,
    ExpensePermissionError,
    ExpenseReversedError,
    GroupArchivedError,
    InvalidExpenseError,
    Participant,
    RevisionConflictError,
    SettlementsExistError,
    SplitMethod,
    edit_expense,
    post_expense,
    reverse_expense,
)
from qrza.modules.expenses.repo import ledger as ledger_repo
from qrza.modules.expenses.service import posting

from ..unit.strategies import partition
from .helpers import (
    FOOD,
    Sessions,
    add_member,
    add_participant,
    make_group,
    make_user,
    make_workspace,
    run,
    settle,
)

pytestmark = pytest.mark.integration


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


async def make_team(sessions: Sessions, seed: AsyncEngine) -> Team:
    owner = await make_user(sessions)
    ali, sara, bilal, zoya, viewer = [await make_user(sessions) for _ in range(5)]
    ws = await make_workspace(sessions, owner)
    for who, role in (
        (ali, "member"),
        (sara, "member"),
        (bilal, "admin"),
        (zoya, "member"),
        (viewer, "viewer"),
    ):
        await add_member(seed, ws, owner, who, role)
    group = await make_group(sessions, ws, ali)
    for who in (sara, bilal, viewer):
        await add_participant(sessions, ali, ws, group, who)
    return Team(ws, group, owner, ali, sara, bilal, zoya, viewer)


@pytest.fixture
async def team(app_sessions: Sessions, seed: AsyncEngine) -> Team:
    return await make_team(app_sessions, seed)


@asynccontextmanager
async def acting(
    sessions: Sessions, team: Team, user: uuid.UUID, *, oversight: bool = False
) -> AsyncIterator[AsyncSession]:
    context = TenantContext(user_id=user, workspace_id=team.ws, oversight=oversight)
    async with tenant_session(sessions, context) as s:
        yield s


def pkr(amount: str | int) -> Money:
    return Money.from_decimal(amount if isinstance(amount, str) else Decimal(amount), "PKR")


def draft(
    amount: str,
    payers: Mapping[uuid.UUID, str],
    participants: Sequence[Participant],
    method: SplitMethod = SplitMethod.EQUAL,
    title: str = "Dinner",
) -> ExpenseDraft:
    return ExpenseDraft(
        title=title,
        amount=pkr(amount),
        category_id=FOOD,
        expense_date=date(2026, 12, 18),
        split_method=method,
        payers={u: pkr(a) for u, a in payers.items()},
        participants=participants,
    )


def dinner(team: Team) -> ExpenseDraft:
    """The worked example: Rs. 6,000, Ali paid 4,000, Sara 2,000, split three ways."""
    return draft(
        "6000.00",
        {team.ali: "4000.00", team.sara: "2000.00"},
        [Participant(team.ali), Participant(team.sara), Participant(team.bilal)],
    )


def lunch(team: Team) -> ExpenseDraft:
    """Rs. 100 paid by Ali, split equally: 33.34 / 33.33 / 33.33."""
    return draft(
        "100.00",
        {team.ali: "100.00"},
        [Participant(team.ali), Participant(team.sara), Participant(team.bilal)],
    )


async def post(sessions: Sessions, team: Team, by: uuid.UUID, d: ExpenseDraft) -> uuid.UUID:
    async with acting(sessions, team, by) as s:
        return await post_expense(s, team.ws, team.group, d)


async def add_payer(s: AsyncSession, team: Team, expense: uuid.UUID, user: uuid.UUID) -> None:
    """An extra payer row on the expense's first revision, through the caller's session."""
    await s.execute(
        text(
            "INSERT INTO expense_payers (workspace_id, revision_id, user_id, amount)"
            " SELECT :ws, r.id, :u, 1.00 FROM expense_revisions r"
            " WHERE r.expense_id = :e AND r.revision_no = 1"
        ),
        {"ws": team.ws, "e": expense, "u": user},
    )


async def debts_of(sessions: Sessions, team: Team, expense: uuid.UUID) -> list[Any]:
    return await run(
        sessions,
        "SELECT id, debtor_user_id, creditor_user_id, original_amount, outstanding_amount,"
        " status, origin_revision_id FROM debts WHERE expense_id = :e"
        " ORDER BY status, original_amount, debtor_user_id",
        user=team.ali,
        workspace=team.ws,
        e=expense,
    )


def live(debts: list[Any]) -> set[tuple[uuid.UUID, uuid.UUID, Decimal]]:
    return {
        (d.debtor_user_id, d.creditor_user_id, d.outstanding_amount)
        for d in debts
        if d.status != "superseded"
    }


async def balances(
    sessions: Sessions, team: Team, user: uuid.UUID, *, oversight: bool = False
) -> dict[uuid.UUID, int]:
    async with acting(sessions, team, user, oversight=oversight) as s:
        found: list[Balance] = await group_balances(s, team.group)
    assert all(b.currency == "PKR" for b in found)
    return {b.user_id: b.net for b in found}


# ---------------------------------------------------------------- posting


async def test_worked_example_posts_the_same_debts(app_sessions: Sessions, team: Team) -> None:
    expense = await post(app_sessions, team, team.ali, dinner(team))
    [debt] = await debts_of(app_sessions, team, expense)
    assert (debt.debtor_user_id, debt.creditor_user_id) == (team.bilal, team.ali)
    assert debt.original_amount == debt.outstanding_amount == Decimal("2000.00")
    assert debt.status == "open"
    [header] = await run(
        app_sessions,
        "SELECT title, amount, currency, split_method, current_revision_no, created_by"
        " FROM expenses WHERE id = :e",
        user=team.sara,
        workspace=team.ws,
        e=expense,
    )
    assert tuple(header) == ("Dinner", Decimal("6000.00"), "PKR", "equal", 1, team.ali)
    payers = await run(
        app_sessions,
        "SELECT p.user_id, p.amount FROM expense_payers p"
        " JOIN expense_revisions r ON r.id = p.revision_id WHERE r.expense_id = :e",
        user=team.bilal,
        workspace=team.ws,
        e=expense,
    )
    assert {(p.user_id, p.amount) for p in payers} == {
        (team.ali, Decimal("4000.00")),
        (team.sara, Decimal("2000.00")),
    }


async def test_multi_payer_is_net_first(app_sessions: Sessions, team: Team) -> None:
    """Ali paid 700 and Sara 300 for Bilal and the viewer: each owes both, 70:30."""
    expense = await post(
        app_sessions,
        team,
        team.ali,
        draft(
            "1000.00",
            {team.ali: "700.00", team.sara: "300.00"},
            [Participant(team.bilal), Participant(team.viewer)],
        ),
    )
    assert live(await debts_of(app_sessions, team, expense)) == {
        (team.bilal, team.ali, Decimal("350.00")),
        (team.bilal, team.sara, Decimal("150.00")),
        (team.viewer, team.ali, Decimal("350.00")),
        (team.viewer, team.sara, Decimal("150.00")),
    }


SPLITS: dict[SplitMethod, tuple[list[dict[str, Any]], str]] = {
    SplitMethod.EQUAL: ([{}, {}, {}], "333.33"),
    SplitMethod.EXACT: (
        [{"exact": pkr("500.00")}, {"exact": pkr("300.00")}, {"exact": pkr("200.00")}],
        "300.00",
    ),
    SplitMethod.PERCENTAGE: (
        [{"percent": Decimal(50)}, {"percent": Decimal(30)}, {"percent": Decimal(20)}],
        "300.00",
    ),
    SplitMethod.SHARES: (
        [{"shares": Decimal(5)}, {"shares": Decimal("3")}, {"shares": Decimal("2.0000")}],
        "300.00",
    ),
}


@pytest.mark.parametrize("method", list(SplitMethod))
async def test_every_split_method_posts(
    app_sessions: Sessions, team: Team, method: SplitMethod
) -> None:
    inputs, sara_owes = SPLITS[method]
    people = [team.ali, team.sara, team.bilal]
    participants = [Participant(u, **i) for u, i in zip(people, inputs, strict=True)]
    expense = await post(
        app_sessions, team, team.ali, draft("1000.00", {team.ali: "1000.00"}, participants, method)
    )
    splits = await run(
        app_sessions,
        "SELECT s.user_id, s.position, s.input_exact, s.input_percent, s.input_shares,"
        " s.share_amount FROM expense_splits s JOIN expense_revisions r ON r.id = s.revision_id"
        " WHERE r.expense_id = :e ORDER BY s.position",
        user=team.sara,
        workspace=team.ws,
        e=expense,
    )
    assert [s.user_id for s in splits] == people
    assert sum(s.share_amount for s in splits) == Decimal("1000.00")
    for row, given_input in zip(splits, inputs, strict=True):
        assert (row.input_exact is not None) == ("exact" in given_input)
        assert (row.input_percent is not None) == ("percent" in given_input)
        assert (row.input_shares is not None) == ("shares" in given_input)
    debts = live(await debts_of(app_sessions, team, expense))
    assert (team.sara, team.ali, Decimal(sara_owes)) in debts
    assert len(debts) == 2


async def test_invalid_drafts_are_refused_before_the_database(
    app_sessions: Sessions, team: Team
) -> None:
    bad = [
        draft("100.00", {team.ali: "90.00"}, [Participant(team.ali)]),  # payers short
        draft("100.00", {team.ali: "100.00"}, []),  # nobody shares
        draft("100.00", {team.ali: "100.00"}, [Participant(team.ali)], title=" "),
        draft(
            "100.00",
            {team.ali: "100.00"},
            [
                Participant(team.ali, percent=Decimal(60)),
                Participant(team.sara, percent=Decimal(30)),
            ],
            SplitMethod.PERCENTAGE,
        ),
    ]
    for d in bad:
        with pytest.raises(InvalidExpenseError):
            await post(app_sessions, team, team.ali, d)
    usd = ExpenseDraft(
        title="Taxi",
        amount=Money(1000, "USD"),
        category_id=FOOD,
        expense_date=date(2026, 12, 18),
        split_method=SplitMethod.EQUAL,
        payers={team.ali: Money(1000, "USD")},
        participants=[Participant(team.ali), Participant(team.sara)],
    )
    with pytest.raises(InvalidExpenseError, match="workspace currency"):
        await post(app_sessions, team, team.ali, usd)


@pytest.mark.parametrize(
    ("who", "error"),
    [("viewer", ExpensePermissionError), ("zoya", ExpenseNotFoundError)],
)
async def test_viewers_and_non_participants_cannot_post(
    app_sessions: Sessions, team: Team, who: str, error: type[Exception]
) -> None:
    with pytest.raises(error) as caught:
        await post(app_sessions, team, getattr(team, who), dinner(team))
    message = str(caught.value)
    assert message == error().args[0]  # fixed text only
    for leak in ("2000", "6000", str(team.ali), str(team.group), "row-level"):
        assert leak not in message
    assert await balances(app_sessions, team, team.ali) == {}


async def test_people_outside_the_group_cannot_be_put_on_an_expense(
    app_sessions: Sessions, team: Team
) -> None:
    outsider = draft(
        "100.00", {team.ali: "100.00"}, [Participant(team.ali), Participant(team.zoya)]
    )
    with pytest.raises(InvalidExpenseError, match="active participant") as caught:
        await post(app_sessions, team, team.ali, outsider)
    assert str(team.zoya) not in str(caught.value)


async def test_archived_group_is_refused(app_sessions: Sessions, team: Team) -> None:
    await run(
        app_sessions,
        "UPDATE groups SET status = 'archived' WHERE id = :g",
        user=team.ali,
        workspace=team.ws,
        g=team.group,
    )
    with pytest.raises(GroupArchivedError):
        await post(app_sessions, team, team.ali, lunch(team))


async def test_two_expenses_in_one_transaction(app_sessions: Sessions, team: Team) -> None:
    """The ledger check runs inside each call, and later writes are deferred again."""
    async with acting(app_sessions, team, team.ali) as s:
        first = await post_expense(s, team.ws, team.group, lunch(team))
        second = await post_expense(s, team.ws, team.group, dinner(team))
        assert await edit_expense(s, first, 1, dinner(team)) == 2
    assert live(await debts_of(app_sessions, team, first)) == live(
        await debts_of(app_sessions, team, second)
    )


async def test_a_bad_write_after_posting_is_refused_at_commit(
    app_sessions: Sessions, team: Team
) -> None:
    """The check run inside the call is deferred again, so a later write is still checked."""
    third: uuid.UUID | None = None
    with pytest.raises(DBAPIError) as caught:
        async with acting(app_sessions, team, team.ali) as s:
            third = await post_expense(s, team.ws, team.group, lunch(team))
            await add_payer(s, team, third, team.sara)  # the payers no longer add up
    assert sqlstate(caught.value) == "23514"
    assert (db_message(caught.value) or "").startswith("L1: ")
    assert third is not None
    assert await debts_of(app_sessions, team, third) == []


async def test_post_refuses_another_workspace(app_sessions: Sessions, team: Team) -> None:
    other_ws = await make_workspace(app_sessions, team.ali)
    async with acting(app_sessions, team, team.ali) as s:
        with pytest.raises(ExpenseNotFoundError):
            await post_expense(s, other_ws, team.group, lunch(team))


async def test_unknown_check_violations_are_not_translated(
    app_sessions: Sessions, team: Team
) -> None:
    """A trigger refusal the service does not know stays a database error."""
    expense = await post(app_sessions, team, team.ali, lunch(team))
    with pytest.raises(IntegrityError) as caught:
        async with acting(app_sessions, team, team.ali) as s, posting.translated():
            await add_payer(s, team, expense, team.sara)  # an earlier revision's payers
    assert sqlstate(caught.value) == "23514"
    assert db_message(caught.value) == "payers and splits are written with their revision"
    assert posting.translate_db_error(caught.value) is None


# ---------------------------------------------------------------- edit and reversal


async def test_edit_supersedes_every_live_debt(app_sessions: Sessions, team: Team) -> None:
    expense = await post(app_sessions, team, team.ali, lunch(team))
    revised = draft(
        "90.00",
        {team.ali: "60.00", team.bilal: "30.00"},
        [Participant(team.ali), Participant(team.sara), Participant(team.bilal)],
    )
    async with acting(app_sessions, team, team.ali) as s:
        assert await edit_expense(s, expense, 1, revised) == 2
    debts = await debts_of(app_sessions, team, expense)
    assert live(debts) == {(team.sara, team.ali, Decimal("30.00"))}
    assert sorted(d.status for d in debts) == ["open", "superseded", "superseded"]
    [header] = await run(
        app_sessions,
        "SELECT amount, current_revision_no, version FROM expenses WHERE id = :e",
        user=team.sara,
        workspace=team.ws,
        e=expense,
    )
    assert tuple(header) == (Decimal("90.00"), 2, 2)
    [adjustment] = await run(
        app_sessions,
        "SELECT kind, created_by FROM expense_adjustments WHERE expense_id = :e",
        user=team.ali,
        workspace=team.ws,
        e=expense,
    )
    assert tuple(adjustment) == ("edit", team.ali)


async def test_the_session_user_is_recorded_as_the_author(
    app_sessions: Sessions, team: Team
) -> None:
    expense = await post(app_sessions, team, team.ali, lunch(team))
    async with acting(app_sessions, team, team.bilal) as s:
        assert await edit_expense(s, expense, 1, dinner(team)) == 2
    async with acting(app_sessions, team, team.ali) as s:
        assert await reverse_expense(s, expense, 2, "duplicate") == 3

    def rows(sql: str) -> Any:
        return run(app_sessions, sql, user=team.ali, workspace=team.ws, e=expense)

    [header] = await rows("SELECT created_by FROM expenses WHERE id = :e")
    assert header.created_by == team.ali
    revisions = await rows(
        "SELECT revision_no, created_by FROM expense_revisions WHERE expense_id = :e"
        " ORDER BY revision_no"
    )
    assert [tuple(r) for r in revisions] == [(1, team.ali), (2, team.bilal), (3, team.ali)]
    adjustments = await rows(
        "SELECT kind, created_by FROM expense_adjustments WHERE expense_id = :e ORDER BY kind"
    )
    assert [tuple(a) for a in adjustments] == [("edit", team.bilal), ("reversal", team.ali)]
    entries = await rows(
        "SELECT l.entry_type, r.revision_no, l.actor_user_id FROM debt_ledger_entries l"
        " JOIN debts d ON d.id = l.debt_id JOIN expense_revisions r"
        " ON r.id = d.origin_revision_id WHERE d.expense_id = :e"
    )
    assert {tuple(e) for e in entries} == {
        ("origination", 1, team.ali),
        ("supersede", 1, team.bilal),
        ("origination", 2, team.bilal),
        ("supersede", 2, team.ali),
    }


async def test_admin_corrects_with_a_reason(app_sessions: Sessions, team: Team) -> None:
    expense = await post(app_sessions, team, team.ali, lunch(team))
    async with acting(app_sessions, team, team.bilal) as s:
        with pytest.raises(InvalidExpenseError, match="reason"):
            await edit_expense(s, expense, 1, dinner(team), kind=EditKind.CORRECTION)
        assert (
            await edit_expense(s, expense, 1, dinner(team), kind=EditKind.CORRECTION, reason="typo")
            == 2
        )
    assert live(await debts_of(app_sessions, team, expense)) == {
        (team.bilal, team.ali, Decimal("2000.00"))
    }


async def test_only_the_author_or_an_admin_edits(app_sessions: Sessions, team: Team) -> None:
    expense = await post(app_sessions, team, team.ali, lunch(team))
    async with acting(app_sessions, team, team.sara) as s:
        with pytest.raises(ExpensePermissionError):
            await edit_expense(s, expense, 1, dinner(team))
    async with acting(app_sessions, team, team.zoya) as s:
        with pytest.raises(ExpenseNotFoundError):
            await edit_expense(s, expense, 1, dinner(team))
        with pytest.raises(ExpenseNotFoundError):
            await reverse_expense(s, expense, 1, "spam")
    assert len(live(await debts_of(app_sessions, team, expense))) == 2


async def test_reversal_supersedes_everything(app_sessions: Sessions, team: Team) -> None:
    expense = await post(app_sessions, team, team.ali, lunch(team))
    async with acting(app_sessions, team, team.ali) as s:
        with pytest.raises(InvalidExpenseError, match="reason"):
            await reverse_expense(s, expense, 1, "  ")
        assert await reverse_expense(s, expense, 1, "duplicate") == 2
    [header] = await run(
        app_sessions,
        "SELECT status, amount, title FROM expenses WHERE id = :e",
        user=team.ali,
        workspace=team.ws,
        e=expense,
    )
    assert tuple(header) == ("reversed", Decimal("0.00"), "Dinner")
    assert live(await debts_of(app_sessions, team, expense)) == set()
    assert await balances(app_sessions, team, team.ali) == {}
    async with acting(app_sessions, team, team.ali) as s:
        with pytest.raises(ExpenseReversedError):
            await edit_expense(s, expense, 2, lunch(team))


@pytest.mark.parametrize("policy", ["automatic", "recipient_confirmation"])
async def test_edit_after_a_settlement_is_refused(
    app_sessions: Sessions, team: Team, policy: str
) -> None:
    await run(
        app_sessions,
        "UPDATE workspaces SET settlement_policy = :p WHERE id = :ws",
        user=team.owner,
        workspace=team.ws,
        p=policy,
        ws=team.ws,
    )
    expense = await post(app_sessions, team, team.ali, dinner(team))
    [debt] = await debts_of(app_sessions, team, expense)
    await settle(app_sessions, team, team.bilal, debt, "500.00")  # completed or pending
    async with acting(app_sessions, team, team.ali) as s:
        with pytest.raises(SettlementsExistError):
            await edit_expense(s, expense, 1, lunch(team))
        with pytest.raises(SettlementsExistError):
            await reverse_expense(s, expense, 1, "wrong")
    assert [d.status for d in await debts_of(app_sessions, team, expense)] == [
        "partially_settled" if policy == "automatic" else "open"
    ]


async def test_a_superseded_debt_never_carries_money(app_sessions: Sessions, team: Team) -> None:
    """Edits look only at live debts (migration 0048) because nothing can settle,
    write off or supersede a superseded debt."""
    expense = await post(app_sessions, team, team.ali, dinner(team))
    [debt] = await debts_of(app_sessions, team, expense)
    async with acting(app_sessions, team, team.ali) as s:
        await edit_expense(s, expense, 1, lunch(team))
    assert {d.id: d.status for d in await debts_of(app_sessions, team, expense)}[debt.id] == (
        "superseded"
    )
    with pytest.raises(DBAPIError, match="the debt is not open"):
        await settle(app_sessions, team, team.bilal, debt, "1.00")
    with pytest.raises(DBAPIError, match="the debt is closed"):
        await run(
            app_sessions,
            "INSERT INTO debt_ledger_entries (workspace_id, debt_id, entry_type, amount,"
            " outstanding_after, actor_user_id) VALUES (:ws, :d, 'write_off', 0, 0, :me)",
            user=team.owner,
            workspace=team.ws,
            oversight=True,
            ws=team.ws,
            d=debt.id,
            me=team.owner,
        )
    [moved] = await run(
        app_sessions,
        "SELECT count(*) AS n FROM settlements s JOIN debts d ON d.id = s.debt_id"
        " WHERE d.status = 'superseded'",
        user=team.ali,
        workspace=team.ws,
    )
    assert moved.n == 0


async def test_edit_cost_does_not_grow_with_history(
    app_sessions: Sessions, seed: AsyncEngine, team: Team
) -> None:
    """Measured by the ledger locks one edit takes: as many for the 20th edit of a
    12-person expense as for the first, not one more per superseded debt (#161)."""
    people = [team.ali, team.sara, team.bilal]
    for _ in range(9):
        who = await make_user(app_sessions)
        await add_member(seed, team.ws, team.owner, who, "member")
        await add_participant(app_sessions, team.ali, team.ws, team.group, who)
        people.append(who)
    everyone = [Participant(p) for p in people]
    expense = await post(
        app_sessions, team, team.ali, draft("1200.00", {team.ali: "1200.00"}, everyone)
    )
    locks: list[int] = []
    for revision in range(1, 21):
        payer = people[revision % 2]  # Sara and Ali take turns
        async with acting(app_sessions, team, team.ali) as s:
            await edit_expense(s, expense, revision, draft("1200.00", {payer: "1200.00"}, everyone))
            held = await s.scalar(
                text(
                    "SELECT count(*) FROM pg_locks"
                    " WHERE locktype = 'advisory' AND pid = pg_backend_pid()"
                )
            )
            locks.append(int(held or 0))
    assert locks[-1] == locks[0]
    debts = await debts_of(app_sessions, team, expense)
    assert len(debts) == 21 * 11
    assert len(live(debts)) == 11
    async with acting(app_sessions, team, team.ali) as s:
        await s.execute(text("SET LOCAL enable_seqscan = off"))
        plan = await s.scalars(
            text(
                "EXPLAIN SELECT 1 FROM debts d WHERE d.expense_id = :e AND d.status <> 'superseded'"
            ),
            {"e": expense},
        )
        assert "ix_debts_expense_live" in "\n".join(plan)


async def test_a_stale_revision_number_is_a_conflict(app_sessions: Sessions, team: Team) -> None:
    expense = await post(app_sessions, team, team.ali, lunch(team))
    async with acting(app_sessions, team, team.ali) as s:
        assert await edit_expense(s, expense, 1, dinner(team)) == 2
    async with acting(app_sessions, team, team.bilal) as s:
        with pytest.raises(RevisionConflictError):
            await edit_expense(s, expense, 1, lunch(team))
        with pytest.raises(RevisionConflictError):
            await reverse_expense(s, expense, 3, "late")
    assert live(await debts_of(app_sessions, team, expense)) == {
        (team.bilal, team.ali, Decimal("2000.00"))
    }


async def test_concurrent_edits_one_wins(
    app_sessions: Sessions, team: Team, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Both editors read revision 1 before either writes; exactly one of them wins."""
    expense = await post(app_sessions, team, team.ali, lunch(team))
    both_read = asyncio.Barrier(2)
    read_live_debts = ledger_repo.live_debts

    async def live_debts_once_both_read(
        session: AsyncSession, expense_id: uuid.UUID
    ) -> list[ledger_repo.LiveDebt]:
        await asyncio.wait_for(both_read.wait(), timeout=10)  # first step of the writes
        return await read_live_debts(session, expense_id)

    monkeypatch.setattr(ledger_repo, "live_debts", live_debts_once_both_read)

    async def edit(by: uuid.UUID, d: ExpenseDraft) -> int:
        async with acting(app_sessions, team, by) as s:
            return await edit_expense(s, expense, 1, d)

    results = await asyncio.gather(
        edit(team.ali, dinner(team)), edit(team.bilal, lunch(team)), return_exceptions=True
    )
    assert [r for r in results if isinstance(r, int)] == [2]
    assert [type(r) for r in results if not isinstance(r, int)] == [RevisionConflictError]
    [header] = await run(
        app_sessions,
        "SELECT current_revision_no FROM expenses WHERE id = :e",
        user=team.ali,
        workspace=team.ws,
        e=expense,
    )
    assert header.current_revision_no == 2


# ---------------------------------------------------------------- balances


async def test_balances_are_visible_only_to_participants(
    app_sessions: Sessions, team: Team
) -> None:
    await post(app_sessions, team, team.ali, dinner(team))
    expected = {team.ali: 200000, team.bilal: -200000}
    for who in (team.ali, team.sara, team.bilal, team.viewer):
        assert await balances(app_sessions, team, who) == expected
    assert await balances(app_sessions, team, team.zoya) == {}
    assert await balances(app_sessions, team, team.owner) == {}
    assert await balances(app_sessions, team, team.owner, oversight=True) == expected
    other_ws = await make_workspace(app_sessions, team.ali)
    async with tenant_session(
        app_sessions, TenantContext(user_id=team.ali, workspace_id=other_ws)
    ) as s:
        assert await group_balances(s, team.group) == []
        assert await user_debts(s, team.group) == []
    async with acting(app_sessions, team, team.zoya) as s:
        assert await user_debts(s, team.group) == []
        assert await balance_between(s, team.group, team.ali, team.bilal) is None


async def test_balance_between_and_open_debts(app_sessions: Sessions, team: Team) -> None:
    await post(app_sessions, team, team.ali, dinner(team))
    await post(
        app_sessions,
        team,
        team.bilal,
        draft("300.00", {team.bilal: "300.00"}, [Participant(team.ali)]),
    )
    async with acting(app_sessions, team, team.sara) as s:
        between = await balance_between(s, team.group, team.ali, team.bilal)
        assert between is not None
        assert (between.user_id, between.net, between.amount) == (
            team.ali,
            170000,
            pkr("1700.00"),
        )
        reverse = await balance_between(s, team.group, team.bilal, team.ali)
        assert reverse is not None
        assert reverse.net == -170000
        assert await balance_between(s, team.group, team.ali, team.sara) is None
        everything = await user_debts(s, team.group)
        assert [(d.debtor, d.creditor, d.outstanding) for d in everything] == [
            (team.bilal, team.ali, pkr("2000.00")),
            (team.ali, team.bilal, pkr("300.00")),
        ]
        assert await user_debts(s, team.group, involving=team.sara) == []
        assert len(await user_debts(s, team.group, involving=team.bilal)) == 2


PEOPLE = 4  # ali, sara and bilal pay and share; the viewer only shares


@st.composite
def ledgers(draw: st.DrawFn) -> list[dict[str, Any]]:
    """Expenses as indexes into the team: author, payers, method and split inputs."""
    expenses = []
    for _ in range(draw(st.integers(1, 4))):
        amount = draw(st.integers(3, 1_000_000))
        payers = draw(st.lists(st.integers(0, 2), min_size=1, max_size=3, unique=True))
        sharers = draw(st.lists(st.integers(0, PEOPLE - 1), min_size=1, max_size=4, unique=True))
        method = draw(st.sampled_from(list(SplitMethod)))
        if method is SplitMethod.EXACT:
            inputs = partition(draw, amount, len(sharers), 0)
        elif method is SplitMethod.PERCENTAGE:
            inputs = partition(draw, 100 * 10**4, len(sharers), 1)
        elif method is SplitMethod.SHARES:
            inputs = [draw(st.integers(1, 50_000)) for _ in sharers]
        else:
            inputs = [0] * len(sharers)
        expenses.append(
            {
                "author": draw(st.integers(0, 2)),
                "amount": amount,
                "payers": dict(zip(payers, partition(draw, amount, len(payers), 1), strict=True)),
                "method": method,
                "sharers": list(zip(sharers, inputs, strict=True)),
                "settle": draw(st.lists(st.integers(0, 100), max_size=6)),
            }
        )
    return expenses


def participant(user: uuid.UUID, method: SplitMethod, value: int) -> Participant:
    if method is SplitMethod.EXACT:
        return Participant(user, exact=Money(value, "PKR"))
    if method is SplitMethod.PERCENTAGE:
        return Participant(user, percent=Decimal(value).scaleb(-4))
    if method is SplitMethod.SHARES:
        return Participant(user, shares=Decimal(value).scaleb(-2))
    return Participant(user)


@settings(
    max_examples=15,
    deadline=None,
    database=None,
    suppress_health_check=[HealthCheck.function_scoped_fixture, HealthCheck.too_slow],
)
@given(ledger=ledgers())
async def test_balances_match_posted_expenses_and_settlements(
    app_sessions: Sessions, seed: AsyncEngine, ledger: list[dict[str, Any]]
) -> None:
    team = await make_team(app_sessions, seed)  # a fresh group for every example
    people = [team.ali, team.sara, team.bilal, team.viewer]
    expected = dict.fromkeys(people, 0)
    for spec in ledger:
        amount = Money(spec["amount"], "PKR")
        payers = {people[i]: Money(u, "PKR") for i, u in spec["payers"].items()}
        parts = [participant(people[i], spec["method"], v) for i, v in spec["sharers"]]
        d = ExpenseDraft("Shared", amount, FOOD, date(2026, 12, 18), spec["method"], payers, parts)
        await post(app_sessions, team, people[spec["author"]], d)
        for who, paid in payers.items():
            expected[who] += paid.minor_units
        for share in calculate_shares(amount, spec["method"], parts):
            expected[share.user_id] -= share.amount.minor_units

        # Settle part of some open debts, as their debtors, or as the creditor
        # receiving it when the debtor is the Viewer, who cannot record payments.
        async with acting(app_sessions, team, team.ali) as s:
            open_debts = await user_debts(s, team.group)
        for debt, percent in zip(open_debts, spec["settle"], strict=False):
            paid_back = debt.outstanding.minor_units * percent // 100
            if paid_back == 0:
                continue
            row = SimpleNamespace(
                id=debt.id, debtor_user_id=debt.debtor, creditor_user_id=debt.creditor
            )
            by = debt.creditor if debt.debtor == team.viewer else debt.debtor
            await settle(app_sessions, team, by, row, str(Money(paid_back, "PKR").to_decimal()))
            expected[debt.debtor] += paid_back
            expected[debt.creditor] -= paid_back

    seen = await balances(app_sessions, team, team.sara)
    assert sum(seen.values()) == 0
    assert set(seen) <= set(people)
    assert {u: seen.get(u, 0) for u in people} == expected
    # The pairwise view agrees with the group view.
    async with acting(app_sessions, team, team.bilal) as s:
        for user in people:
            pairs = [await balance_between(s, team.group, user, other) for other in people]
            assert sum(p.net for p in pairs if p is not None) == expected[user]
