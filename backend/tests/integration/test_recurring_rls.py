"""Row-level security, the guard and the due function of recurring expenses, as qrza_app
(migration 0022)."""

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncEngine

from qrza.core.db import TenantContext, db_message, sqlstate, tenant_session

from .helpers import (
    Draft,
    Sessions,
    add_member,
    add_participant,
    make_group,
    make_user,
    make_workspace,
    post_expense,
    run,
)

pytestmark = pytest.mark.integration

DENIED, CHECK, MISSING, DUPLICATE = "42501", "23514", "P0002", "23505"
TODAY = "(now() AT TIME ZONE 'UTC')::date"
INSERT = (
    "INSERT INTO recurring_expenses (workspace_id, group_id, created_by, template, rule,"
    " interval_count, start_date, next_occurrence, status, failure_count, version)"
    " VALUES (:ws, :g, :by, '{}', 'monthly', 1, (now() AT TIME ZONE 'UTC')::date,"
    " (now() AT TIME ZONE 'UTC')::date, 'paused', 2, 5)"
    " RETURNING id, created_by, status, failure_count, version"
)
# Not due for a month, so they never crowd the due list.
MANY = (
    "INSERT INTO recurring_expenses (workspace_id, group_id, created_by, template, rule,"
    " interval_count, start_date, next_occurrence)"
    " SELECT :ws, :g, :by, '{}', 'monthly', 1, (now() AT TIME ZONE 'UTC')::date + 30,"
    " (now() AT TIME ZONE 'UTC')::date + 30"
    " FROM generate_series(1, CAST(:n AS integer)) RETURNING id"
)
LINK = (
    "INSERT INTO recurring_occurrences (workspace_id, recurring_expense_id, occurrence_date,"
    " expense_id) VALUES (:ws, :r, (now() AT TIME ZONE 'UTC')::date - CAST(:back AS integer), :e)"
)


@dataclass
class World:
    ws: uuid.UUID
    group: uuid.UUID
    owner: uuid.UUID
    ali: uuid.UUID  # a member, the template's creator
    dina: uuid.UUID  # a member in the group
    vic: uuid.UUID  # a viewer in the group
    template: uuid.UUID
    alis_expense: uuid.UUID
    owners_expense: uuid.UUID


@dataclass
class Scope:
    ws: uuid.UUID
    group: uuid.UUID


def mine(payer: uuid.UUID, other: uuid.UUID) -> Draft:
    return Draft(
        amount="20.00",
        payers={payer: "20.00"},
        shares={payer: "10.00", other: "10.00"},
        debts=[(other, payer, "10.00")],
    )


@pytest.fixture
async def world(app_sessions: Sessions, seed: AsyncEngine) -> World:
    owner, ali, dina, vic = [await make_user(app_sessions) for _ in range(4)]
    ws = await make_workspace(app_sessions, owner)
    for who, role in ((ali, "member"), (dina, "member"), (vic, "viewer")):
        await add_member(seed, ws, owner, who, role)
    group = await make_group(app_sessions, ws, owner)
    for who in (ali, dina, vic):
        await add_participant(app_sessions, owner, ws, group, who)
    [row] = await run(app_sessions, INSERT, user=ali, workspace=ws, ws=ws, g=group, by=ali)
    scope = Scope(ws, group)
    alis = await post_expense(app_sessions, scope, ali, mine(ali, dina))
    owners = await post_expense(app_sessions, scope, owner, mine(owner, dina))
    return World(ws, group, owner, ali, dina, vic, row.id, alis, owners)


async def refused(sessions: Sessions, sql: str, who: uuid.UUID, space: uuid.UUID, **p: Any) -> str:
    with pytest.raises(DBAPIError) as caught:
        await run(sessions, sql, user=who, workspace=space, **p)
    return sqlstate(caught.value) or ""


async def change(sessions: Sessions, w: World, who: uuid.UUID, sets: str) -> list[Any]:
    return await run(
        sessions,
        f"UPDATE recurring_expenses SET {sets} WHERE id = :id RETURNING status, version",  # noqa: S608
        user=who,
        workspace=w.ws,
        id=w.template,
    )


async def role(seed: AsyncEngine, w: World, who: uuid.UUID, new: str) -> None:
    async with seed.begin() as conn:
        await conn.execute(text("SET LOCAL session_replication_role = replica"))
        await conn.execute(
            text(
                "UPDATE qrza.workspace_members SET role = :r"
                " WHERE workspace_id = :ws AND user_id = :u"
            ),
            {"r": new, "ws": w.ws, "u": who},
        )


async def test_the_guard_sets_the_creator_and_a_fresh_state(
    app_sessions: Sessions, world: World
) -> None:
    [row] = await run(
        app_sessions,
        INSERT,
        user=world.ali,
        workspace=world.ws,
        ws=world.ws,
        g=world.group,
        by=world.owner,
    )
    assert (row.created_by, row.status, row.failure_count, row.version) == (
        world.ali,
        "active",
        0,
        1,
    )


async def test_viewers_and_people_outside_the_group_cannot_set_one_up(
    app_sessions: Sessions, seed: AsyncEngine, world: World
) -> None:
    params = {"ws": world.ws, "g": world.group}
    assert await refused(app_sessions, INSERT, world.vic, world.ws, by=world.vic, **params) == (
        DENIED
    )
    newcomer = await make_user(app_sessions)
    await add_member(seed, world.ws, world.owner, newcomer, "member")
    assert await refused(app_sessions, INSERT, newcomer, world.ws, by=newcomer, **params) == DENIED
    elsewhere = await make_workspace(app_sessions, world.ali)
    assert (
        await refused(app_sessions, INSERT, world.ali, elsewhere, by=world.ali, **params) == MISSING
    )


async def test_only_the_creator_changes_what_it_posts_and_when(
    app_sessions: Sessions, world: World
) -> None:
    assert await change(app_sessions, world, world.dina, "interval_count = 2") == []
    assert await change(app_sessions, world, world.vic, "status = 'paused'") == []
    assert await change(app_sessions, world, world.ali, "interval_count = 3") == [("active", 2)]
    # Bookkeeping only (the date moves on, failures counted) leaves the version.
    moved = await change(
        app_sessions, world, world.ali, f"next_occurrence = {TODAY} + 1, failure_count = 1"
    )
    assert moved == [("active", 2)]
    # An Owner posts nothing in Ali's name, counts no failure, moves no date back.
    for sets in (
        "interval_count = 2",
        "rule = 'weekly'",
        'template = \'{"title": "Mine"}\'',
        f"end_date = {TODAY} + 90",
        "failure_count = 3, status = 'paused'",
        "last_error_code = 'forged'",
        f"next_occurrence = {TODAY} - 1",
    ):
        assert (
            await refused(
                app_sessions,
                f"UPDATE recurring_expenses SET {sets} WHERE id = :id",  # noqa: S608
                world.owner,
                world.ws,
                id=world.template,
            )
            == DENIED
        ), sets
    # Nor does Ali: a date only goes back as far as today (a resume, a new schedule).
    assert (
        await refused(
            app_sessions,
            f"UPDATE recurring_expenses SET next_occurrence = {TODAY} - 1 WHERE id = :id",  # noqa: S608
            world.ali,
            world.ws,
            id=world.template,
        )
        == DENIED
    )
    # An Owner pauses, resumes (clearing the failures), skips and ends it.
    assert await change(app_sessions, world, world.owner, "status = 'paused'") == [("paused", 3)]
    resumed = await change(
        app_sessions,
        world,
        world.owner,
        f"status = 'active', next_occurrence = {TODAY}, failure_count = 0, last_error_code = NULL",
    )
    assert resumed == [("active", 4)]
    skipped = await change(app_sessions, world, world.owner, f"skipped_dates = ARRAY[{TODAY} + 40]")
    assert skipped == [("active", 5)]
    assert await change(app_sessions, world, world.owner, "status = 'ended'") == [("ended", 6)]
    for column in ("created_by = :me", "group_id = gen_random_uuid()", "version = 9"):
        assert (
            await refused(
                app_sessions,
                f"UPDATE recurring_expenses SET {column} WHERE id = :id",  # noqa: S608
                world.ali,
                world.ws,
                id=world.template,
                me=world.owner,
            )
            == DENIED
        )


async def test_a_creator_who_cannot_write_may_only_stop_it(
    app_sessions: Sessions, seed: AsyncEngine, world: World
) -> None:
    await role(seed, world, world.ali, "viewer")
    for sets in (
        "interval_count = 2",
        "skipped_dates = ARRAY[current_date + 40]",
        f"next_occurrence = {TODAY} - 1",
    ):
        assert (
            await refused(
                app_sessions,
                f"UPDATE recurring_expenses SET {sets} WHERE id = :id",  # noqa: S608
                world.ali,
                world.ws,
                id=world.template,
            )
            == DENIED
        )
    stopped = await change(
        app_sessions, world, world.ali, "status = 'paused', last_error_code = 'forbidden'"
    )
    assert stopped == [("paused", 2)]
    assert (
        await refused(
            app_sessions,
            "UPDATE recurring_expenses SET status = 'active' WHERE id = :id",
            world.ali,
            world.ws,
            id=world.template,
        )
        == DENIED
    )


async def test_an_ended_one_stays_ended(app_sessions: Sessions, world: World) -> None:
    assert await change(app_sessions, world, world.ali, "status = 'ended'") == [("ended", 2)]
    for sets in ("status = 'active'", "status = 'ended'"):
        assert (
            await refused(
                app_sessions,
                f"UPDATE recurring_expenses SET {sets} WHERE id = :id",  # noqa: S608
                world.owner,
                world.ws,
                id=world.template,
            )
            == CHECK
        )


async def test_a_group_holds_at_most_50_running_ones(
    app_sessions: Sessions, seed: AsyncEngine, world: World
) -> None:
    # 49 more of Dina's, seeded past the per-creator cap.
    async with seed.begin() as conn:
        await conn.execute(text("SET LOCAL session_replication_role = replica"))
        await conn.execute(
            text(
                "INSERT INTO qrza.recurring_expenses (workspace_id, group_id, created_by,"
                " template, rule, interval_count, start_date, next_occurrence)"
                " SELECT :ws, :g, :by, '{}', 'monthly', 1, current_date + 30, current_date + 30"
                " FROM generate_series(1, 49)"
            ),
            {"ws": world.ws, "g": world.group, "by": world.dina},
        )
    params = {"ws": world.ws, "g": world.group, "by": world.owner}
    with pytest.raises(DBAPIError) as caught:
        await run(app_sessions, INSERT, user=world.owner, workspace=world.ws, **params)
    assert sqlstate(caught.value) == CHECK
    assert db_message(caught.value) == "too many recurring expenses in this group"
    await change(app_sessions, world, world.ali, "status = 'ended'")
    assert len(await run(app_sessions, INSERT, user=world.owner, workspace=world.ws, **params)) == 1


async def test_one_person_holds_at_most_10_running_ones_in_a_group(
    app_sessions: Sessions, world: World
) -> None:
    def many(who: uuid.UUID, n: int) -> Any:
        context = {"user": who, "workspace": world.ws}
        return run(app_sessions, MANY, **context, ws=world.ws, g=world.group, by=who, n=n)

    assert len(await many(world.ali, 9)) == 9  # with the world's template, 10
    params = {"ws": world.ws, "g": world.group, "by": world.ali}
    for attempt in ("running", "one paused"):
        with pytest.raises(DBAPIError) as caught:
            await run(app_sessions, INSERT, user=world.ali, workspace=world.ws, **params)
        assert sqlstate(caught.value) == CHECK, attempt
        assert db_message(caught.value) == "too many recurring expenses of yours in this group"
        await change(app_sessions, world, world.ali, "status = 'paused'")
    # Others in the group are not held back by Ali's.
    assert len(await many(world.dina, 1)) == 1
    await change(app_sessions, world, world.ali, "status = 'ended'")
    assert len(await run(app_sessions, INSERT, user=world.ali, workspace=world.ws, **params)) == 1


async def seed_templates(
    seed: AsyncEngine, ws: uuid.UUID, group: uuid.UUID, by: uuid.UUID, n: int, *, due: bool = False
) -> None:
    """``n`` running templates, triggers off (past the caps the guard keeps);
    due today, or not for a month."""
    async with seed.begin() as conn:
        await conn.execute(text("SET LOCAL session_replication_role = replica"))
        await conn.execute(
            text(
                "INSERT INTO qrza.recurring_expenses (workspace_id, group_id, created_by,"
                " template, rule, interval_count, start_date, next_occurrence)"
                " SELECT :ws, :g, :by, '{}', 'monthly', 1, d, d"
                " FROM generate_series(1, CAST(:n AS integer)),"
                " (SELECT (now() AT TIME ZONE 'UTC')::date + CAST(:ahead AS integer) AS d) day"
            ),
            {"ws": ws, "g": group, "by": by, "n": n, "ahead": 0 if due else 30},
        )


async def test_one_person_holds_at_most_30_running_ones_in_a_workspace(
    app_sessions: Sessions, seed: AsyncEngine, world: World
) -> None:
    # 29 more of Ali's in another group: 30 with the world's template.
    other = await make_group(app_sessions, world.ws, world.owner, "Other")
    await seed_templates(seed, world.ws, other, world.ali, 29)
    params = {"ws": world.ws, "g": world.group, "by": world.ali}
    with pytest.raises(DBAPIError) as caught:
        await run(app_sessions, INSERT, user=world.ali, workspace=world.ws, **params)
    assert sqlstate(caught.value) == CHECK
    assert db_message(caught.value) == "too many recurring expenses of yours in this workspace"
    # Others are not held back by Ali's; ending one makes room again.
    dinas = {"ws": world.ws, "g": world.group, "by": world.dina}
    assert len(await run(app_sessions, INSERT, user=world.dina, workspace=world.ws, **dinas)) == 1
    await change(app_sessions, world, world.ali, "status = 'ended'")
    assert len(await run(app_sessions, INSERT, user=world.ali, workspace=world.ws, **params)) == 1


async def test_a_workspace_holds_at_most_200_running_ones_whoever_sees_them(
    app_sessions: Sessions, seed: AsyncEngine, world: World
) -> None:
    # 199 in a group Ali is not in (so Ali cannot see them): 200 with the world's.
    other = await make_group(app_sessions, world.ws, world.owner, "Other")
    await seed_templates(seed, world.ws, other, world.owner, 199)
    params = {"ws": world.ws, "g": world.group, "by": world.dina}
    for who in (world.dina, world.ali):
        with pytest.raises(DBAPIError) as caught:
            await run(app_sessions, INSERT, user=who, workspace=world.ws, **params)
        assert sqlstate(caught.value) == CHECK
        assert db_message(caught.value) == "too many recurring expenses in this workspace"
    # Another workspace is not held back.
    elsewhere = await make_workspace(app_sessions, world.dina)
    mine = await make_group(app_sessions, elsewhere, world.dina, "Mine")
    theirs = {"ws": elsewhere, "g": mine, "by": world.dina}
    assert len(await run(app_sessions, INSERT, user=world.dina, workspace=elsewhere, **theirs)) == 1
    await change(app_sessions, world, world.ali, "status = 'ended'")
    assert len(await run(app_sessions, INSERT, user=world.dina, workspace=world.ws, **params)) == 1


async def test_the_guard_keeps_the_start_date_near_and_starts_it_fresh(
    app_sessions: Sessions, world: World
) -> None:
    dated = (
        "INSERT INTO recurring_expenses (workspace_id, group_id, created_by, template, rule,"
        " interval_count, start_date, next_occurrence, skipped_dates)"
        " VALUES (:ws, :g, :by, '{}', 'daily', 1,"
        " (now() AT TIME ZONE 'UTC')::date + CAST(:start AS integer),"
        " (now() AT TIME ZONE 'UTC')::date + CAST(:next AS integer), CAST(:skipped AS date[]))"
        " RETURNING start_date, next_occurrence, skipped_dates"
    )
    params = {"ws": world.ws, "g": world.group, "by": world.dina, "skipped": []}
    for start in (-5, -2, 367):
        with pytest.raises(DBAPIError) as caught:
            await run(
                app_sessions,
                dated,
                user=world.dina,
                workspace=world.ws,
                **params,
                start=start,
                next=start,
            )
        assert sqlstate(caught.value) == CHECK, start
        assert db_message(caught.value) == "the start date is out of range"
    # It is first due on its start date, with nothing skipped, whatever was sent.
    later = datetime.now(UTC).date() + timedelta(days=30)
    [row] = await run(
        app_sessions,
        dated,
        user=world.dina,
        workspace=world.ws,
        **{**params, "skipped": [later]},
        start=10,
        next=40,
    )
    assert row.next_occurrence == row.start_date
    assert row.skipped_dates == []


async def test_the_due_list_takes_workspaces_in_turns(
    app_sessions: Sessions, seed: AsyncEngine, world: World
) -> None:
    # A busy workspace with 25 due today, and the world's single one.
    owner = await make_user(app_sessions)
    busy = await make_workspace(app_sessions, owner)
    group = await make_group(app_sessions, busy, owner)
    await seed_templates(seed, busy, group, owner, 25, due=True)
    async with tenant_session(app_sessions, TenantContext()) as s:
        rows = list(await s.execute(text("SELECT * FROM app.due_recurring_expenses(1000)")))
    busy_at = [n for n, r in enumerate(rows) if r.workspace_id == busy]
    # At most 20 a workspace per call, and the world's comes before the busy one's second.
    assert len(busy_at) == 20
    [world_at] = [n for n, r in enumerate(rows) if r.id == world.template]
    assert world_at < busy_at[1]
    assert len({r.id for r in rows}) == len(rows)


async def test_the_workspace_count_is_a_read_only_definer_answering_yes_or_no(
    app_sessions: Sessions, seed: AsyncEngine, world: World
) -> None:
    async with seed.connect() as conn:
        found = (
            await conn.execute(
                text(
                    "SELECT p.prosecdef, p.provolatile::text, l.lanname,"
                    " pg_get_userbyid(p.proowner), p.proconfig,"
                    " has_function_privilege('qrza_readonly', p.oid, 'EXECUTE'),"
                    " EXISTS (SELECT 1 FROM aclexplode(p.proacl) a WHERE a.grantee = 0),"
                    " pg_get_function_result(p.oid), pg_get_function_arguments(p.oid)"
                    " FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace"
                    " JOIN pg_language l ON l.oid = p.prolang"
                    " WHERE n.nspname = 'app' AND p.proname = 'recurring_workspace_full'"
                )
            )
        ).one()
    assert tuple(found) == (
        True,
        "s",
        "sql",
        "qrza_policy",
        ["search_path=pg_catalog, pg_temp"],
        False,
        False,
        "boolean",
        "",
    )
    full = "SELECT app.recurring_workspace_full()"
    assert await run(app_sessions, full, user=world.vic, workspace=world.ws) == [(False,)]


async def test_only_the_creator_links_their_own_expenses_of_the_group(
    app_sessions: Sessions, seed: AsyncEngine, world: World
) -> None:
    def link(expense: uuid.UUID, back: int = 0) -> dict[str, Any]:
        return {"ws": world.ws, "r": world.template, "e": expense, "back": back}

    assert await refused(app_sessions, LINK, world.ali, world.ws, **link(world.owners_expense)) == (
        DENIED
    )
    assert await refused(
        app_sessions, LINK, world.owner, world.ws, **link(world.owners_expense)
    ) == (DENIED)
    # Ali's expense in another group of the workspace.
    other = await make_group(app_sessions, world.ws, world.owner, "Other")
    await add_participant(app_sessions, world.owner, world.ws, other, world.ali)
    elsewhere = await post_expense(
        app_sessions, Scope(world.ws, other), world.ali, mine(world.ali, world.owner)
    )
    assert await refused(app_sessions, LINK, world.ali, world.ws, **link(elsewhere)) == DENIED

    await run(app_sessions, LINK, user=world.ali, workspace=world.ws, **link(world.alis_expense))
    assert (
        await refused(app_sessions, LINK, world.ali, world.ws, **link(world.alis_expense, back=1))
        == DUPLICATE
    )
    seen = "SELECT count(*) FROM recurring_occurrences WHERE recurring_expense_id = :r"
    for who in (world.dina, world.owner, world.ali):
        [(count,)] = await run(app_sessions, seen, user=who, workspace=world.ws, r=world.template)
        assert count == 1
    outsider = await make_workspace(app_sessions, world.dina)
    [(count,)] = await run(
        app_sessions, seen, user=world.dina, workspace=outsider, r=world.template
    )
    assert count == 0


async def test_a_paused_notice_cannot_be_forged(app_sessions: Sessions, world: World) -> None:
    assert (
        await refused(
            app_sessions,
            "INSERT INTO notifications (user_id, workspace_id, category, title, body,"
            " actor_user_id) VALUES (:me, :ws, 'recurring_failed', 'Forged', 'Forged', :me)",
            world.ali,
            world.ws,
            me=world.ali,
            ws=world.ws,
        )
        == DENIED
    )


async def test_the_due_function_is_a_read_only_definer_returning_only_ids(
    app_sessions: Sessions, readonly_sessions: Sessions, seed: AsyncEngine, world: World
) -> None:
    async with seed.connect() as conn:
        found = (
            await conn.execute(
                text(
                    "SELECT p.prosecdef, p.provolatile::text, l.lanname,"
                    " pg_get_userbyid(p.proowner),"
                    " p.proconfig, has_function_privilege('qrza_readonly', p.oid, 'EXECUTE'),"
                    " EXISTS (SELECT 1 FROM aclexplode(p.proacl) a WHERE a.grantee = 0)"
                    " FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace"
                    " JOIN pg_language l ON l.oid = p.prolang"
                    " WHERE n.nspname = 'app' AND p.proname = 'due_recurring_expenses'"
                )
            )
        ).one()
    # A STABLE SQL function cannot write; its owner bypasses RLS to read.
    assert tuple(found) == (
        True,
        "s",
        "sql",
        "qrza_policy",
        ["search_path=pg_catalog, pg_temp"],
        False,
        False,
    )

    # Oldest due first: put it at the head of the list.
    async with seed.begin() as conn:
        await conn.execute(text("SET LOCAL session_replication_role = replica"))
        await conn.execute(
            text(
                "UPDATE qrza.recurring_expenses SET start_date = '2000-01-01',"
                " next_occurrence = '2000-01-01' WHERE id = :id"
            ),
            {"id": world.template},
        )
    async with tenant_session(app_sessions, TenantContext()) as s:
        await s.execute(text("SET LOCAL transaction_read_only = on"))
        result = await s.execute(text("SELECT * FROM app.due_recurring_expenses(1000)"))
        assert list(result.keys()) == ["id", "workspace_id", "created_by"]
        rows = {tuple(r) for r in result}
    assert (world.template, world.ws, world.ali) in rows
    async with tenant_session(app_sessions, TenantContext()) as s:
        none = await s.execute(text("SELECT count(*) FROM app.due_recurring_expenses(-5)"))
        assert none.scalar_one() == 0
    # A session acting as a user gets nothing, in a workspace or not.
    for context in (
        TenantContext(user_id=world.ali, workspace_id=world.ws),
        TenantContext(user_id=world.owner),
    ):
        async with tenant_session(app_sessions, context) as s:
            seen = await s.execute(text("SELECT count(*) FROM app.due_recurring_expenses(1000)"))
            assert seen.scalar_one() == 0

    await change(app_sessions, world, world.ali, "status = 'paused'")
    async with tenant_session(app_sessions, TenantContext()) as s:
        result = await s.execute(text("SELECT id FROM app.due_recurring_expenses(1000)"))
        assert world.template not in {r.id for r in result}
    with pytest.raises(DBAPIError) as caught:
        await run(readonly_sessions, "SELECT * FROM app.due_recurring_expenses(1)")
    assert sqlstate(caught.value) == DENIED


async def test_a_one_off_has_interval_1_no_end_and_nothing_skipped(
    app_sessions: Sessions, world: World
) -> None:
    for sets in (
        "rule = 'once', interval_count = 2",
        f"rule = 'once', end_date = {TODAY} + 5",
        f"rule = 'once', skipped_dates = ARRAY[{TODAY} + 5]",
    ):
        assert (
            await refused(
                app_sessions,
                f"UPDATE recurring_expenses SET {sets} WHERE id = :id",  # noqa: S608
                world.ali,
                world.ws,
                id=world.template,
            )
            == CHECK
        ), sets
    assert await change(app_sessions, world, world.ali, "rule = 'once'") == [("active", 2)]
