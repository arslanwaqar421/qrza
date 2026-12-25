"""The recurring expenses scheduler (``post_due`` and ``due_jobs``), against the real database."""

import asyncio
import uuid
from datetime import date, timedelta
from typing import Any

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncEngine

from qrza.modules.recurring import public as recurring_public
from qrza.modules.recurring.public import Job, due_jobs, post_due
from tests.conftest import run_alembic

from .helpers import Sessions
from .test_groups_api import Api, Team, api, team
from .test_notifications_api import inbox
from .test_recurring_api import created, listing, one, patch, plan, template, today
from .test_workspaces_api import deactivate

pytestmark = pytest.mark.integration

__all__ = ["api", "team"]  # fixtures used by name


async def recurring(api: Api, team: Team, rule: str = "daily", **options: Any) -> Job:
    """The member's template in a group with the owner, member and other."""
    group = str((await api.ok("POST", f"{team.path}/groups", team.owner, {"name": "Flat"}))["id"])
    await api.ok(
        "POST",
        f"{team.path}/groups/{group}/participants",
        team.owner,
        {"user_id": str(team.member.id)},
    )
    await api.ok(
        "POST",
        f"{team.path}/groups/{group}/participants",
        team.owner,
        {"user_id": str(team.other.id)},
    )
    made = await created(
        api,
        team,
        group,
        team.member,
        plan(template(team.member, team.member, team.other), rule, **options),
    )
    return Job(uuid.UUID(made["id"]), team.id, team.member.id)


async def backdate(seed: AsyncEngine, job: Job, **columns: Any) -> None:
    """Set columns the app would never set this way (dates in the past), triggers off."""
    sets = ", ".join(f"{name} = :{name}" for name in columns)
    async with seed.begin() as conn:
        await conn.execute(text("SET LOCAL session_replication_role = replica"))
        await conn.execute(
            text(f"UPDATE qrza.recurring_expenses SET {sets} WHERE id = :id"),  # noqa: S608
            {**columns, "id": job.recurring_id},
        )


async def state(seed: AsyncEngine, job: Job) -> dict[str, Any]:
    async with seed.connect() as conn:
        row = (
            await conn.execute(
                text(
                    "SELECT status, next_occurrence, skipped_dates, failure_count,"
                    " last_error_code FROM qrza.recurring_expenses WHERE id = :id"
                ),
                {"id": job.recurring_id},
            )
        ).one()
    return dict(row._mapping)


async def posted(seed: AsyncEngine, job: Job) -> list[tuple[date, uuid.UUID, uuid.UUID, date]]:
    """(occurrence date, expense creator, expense workspace, expense date), by date."""
    async with seed.connect() as conn:
        rows = await conn.execute(
            text(
                "SELECT o.occurrence_date, e.created_by, e.workspace_id, e.expense_date"
                " FROM qrza.recurring_occurrences o JOIN qrza.expenses e ON e.id = o.expense_id"
                " WHERE o.recurring_expense_id = :id ORDER BY o.occurrence_date"
            ),
            {"id": job.recurring_id},
        )
        return [tuple(r) for r in rows]  # type: ignore[misc]


async def test_due_occurrences_post_as_the_creator_and_only_once(
    api: Api, team: Team, seed: AsyncEngine, app_sessions: Sessions
) -> None:
    job = await recurring(api, team)
    await post_due(app_sessions, job)
    assert await posted(seed, job) == [(today(), team.member.id, team.id, today())]
    found = await state(seed, job)
    assert (found["status"], found["next_occurrence"]) == ("active", today() + timedelta(days=1))
    assert job not in await due_jobs(app_sessions, limit=1000)

    # Run again, and again after the date was put back: nothing posted twice.
    await post_due(app_sessions, job)
    await backdate(seed, job, next_occurrence=today())
    await post_due(app_sessions, job)
    assert len(await posted(seed, job)) == 1
    assert (await state(seed, job))["next_occurrence"] == today() + timedelta(days=1)

    expenses = await api.ok(
        "GET", f"{team.path}/groups/{await group_of(seed, job)}/expenses", team.other
    )
    assert [e["title"] for e in expenses["data"]] == ["Groceries"]


async def group_of(seed: AsyncEngine, job: Job) -> str:
    async with seed.connect() as conn:
        found = await conn.execute(
            text("SELECT group_id FROM qrza.recurring_expenses WHERE id = :id"),
            {"id": job.recurring_id},
        )
        return str(found.scalar_one())


async def test_due_jobs_name_active_templates_due_by_today(
    api: Api, team: Team, seed: AsyncEngine, app_sessions: Sessions
) -> None:
    job = await recurring(api, team)
    later = await recurring(api, team, start=today() + timedelta(days=2))
    # Oldest due first: put it at the head of the list.
    old = date(2000, 1, 1)
    await backdate(seed, job, start_date=old, next_occurrence=old)
    due = await due_jobs(app_sessions)
    assert due[0] == job
    assert later not in due
    await api.ok("POST", one(team, str(job.recurring_id), "/pause"), team.member)
    assert job not in await due_jobs(app_sessions)


async def test_ids_from_the_queue_never_post_elsewhere_or_as_someone_else(
    api: Api, team: Team, seed: AsyncEngine, app_sessions: Sessions
) -> None:
    job = await recurring(api, team)
    elsewhere = (await api.ok("POST", "/workspaces", team.member, {"name": "Mine"}))["id"]
    for forged in (
        Job(job.recurring_id, uuid.UUID(elsewhere), team.member.id),
        Job(job.recurring_id, team.id, team.owner.id),
        Job(job.recurring_id, team.id, team.other.id),
        Job(job.recurring_id, team.id, team.outsider.id),
    ):
        await post_due(app_sessions, forged)
    assert await posted(seed, job) == []
    assert (await state(seed, job))["next_occurrence"] == today()


async def test_it_catches_up_30_days_leaving_out_skipped_ones(
    api: Api, team: Team, seed: AsyncEngine, app_sessions: Sessions
) -> None:
    job = await recurring(api, team)
    start = today() - timedelta(days=40)
    skipped = [today() - timedelta(days=2), today() - timedelta(days=5)]
    later = today() + timedelta(days=3)
    await backdate(
        seed, job, start_date=start, next_occurrence=start, skipped_dates=[*skipped, later]
    )
    await post_due(app_sessions, job)
    days = [today() - timedelta(days=n) for n in range(30, -1, -1)]
    expected = [d for d in days if d not in skipped]
    found = await posted(seed, job)
    assert [p[0] for p in found] == [p[3] for p in found] == expected
    assert {(p[1], p[2]) for p in found} == {(team.member.id, team.id)}
    after = await state(seed, job)
    assert after["next_occurrence"] == today() + timedelta(days=1)
    assert after["skipped_dates"] == [later]


async def test_it_ends_after_its_end_date(
    api: Api, team: Team, seed: AsyncEngine, app_sessions: Sessions
) -> None:
    job = await recurring(api, team, "weekly")
    start = today() - timedelta(days=14)
    await backdate(
        seed, job, start_date=start, next_occurrence=start, end_date=today() - timedelta(days=1)
    )
    await post_due(app_sessions, job)
    assert [p[0] for p in await posted(seed, job)] == [start, start + timedelta(days=7)]
    assert (await state(seed, job))["status"] == "ended"
    assert job not in await due_jobs(app_sessions, limit=1000)


async def test_three_refusals_in_a_row_pause_it_and_tell_the_creator(
    api: Api, team: Team, seed: AsyncEngine, app_sessions: Sessions
) -> None:
    job = await recurring(api, team)
    await api.ok("PATCH", f"{team.path}/members/{team.member.id}", team.owner, {"role": "viewer"})
    for attempt in (1, 2):
        await post_due(app_sessions, job)
        found = await state(seed, job)
        assert (found["status"], found["failure_count"]) == ("active", attempt)
        assert found["last_error_code"] == "forbidden"
        assert found["next_occurrence"] == today()
    assert not [n for n in await inbox(api, team.member) if n["category"] == "recurring_failed"]
    await post_due(app_sessions, job)
    found = await state(seed, job)
    assert (found["status"], found["failure_count"]) == ("paused", 3)
    assert await posted(seed, job) == []
    notices = [n for n in await inbox(api, team.member) if n["category"] == "recurring_failed"]
    assert len(notices) == 1
    assert notices[0]["title"] == "Recurring expense paused"
    assert job not in await due_jobs(app_sessions, limit=1000)
    for other in (team.owner, team.other):
        assert not [n for n in await inbox(api, other) if n["category"] == "recurring_failed"]

    # Back to member: resuming starts again from today with a clean count.
    await api.ok("PATCH", f"{team.path}/members/{team.member.id}", team.owner, {"role": "member"})
    resumed = await api.ok("POST", one(team, str(job.recurring_id), "/resume"), team.member)
    assert (resumed["status"], resumed["failure_count"]) == ("active", 0)
    await post_due(app_sessions, job)
    assert len(await posted(seed, job)) == 1


async def test_a_success_clears_the_failure_count(
    api: Api, team: Team, seed: AsyncEngine, app_sessions: Sessions
) -> None:
    job = await recurring(api, team)
    await api.ok("PATCH", f"{team.path}/members/{team.member.id}", team.owner, {"role": "viewer"})
    await post_due(app_sessions, job)
    await api.ok("PATCH", f"{team.path}/members/{team.member.id}", team.owner, {"role": "member"})
    await post_due(app_sessions, job)
    found = await state(seed, job)
    assert (found["failure_count"], found["last_error_code"]) == (0, None)
    assert len(await posted(seed, job)) == 1


async def test_a_creator_who_left_the_workspace_gets_it_paused(
    api: Api, team: Team, seed: AsyncEngine, app_sessions: Sessions
) -> None:
    job = await recurring(api, team)
    group = await group_of(seed, job)
    assert (await api.call("POST", f"{team.path}/leave", team.member)).status_code == 204
    await post_due(app_sessions, job)
    found = await state(seed, job)
    assert (found["status"], found["last_error_code"]) == ("paused", "creator_left")
    assert await posted(seed, job) == []
    assert not [n for n in await inbox(api, team.member) if n["category"] == "recurring_failed"]
    # The group still sees it, paused, and an Owner can end it.
    page = await api.ok("GET", listing(team, group), team.owner)
    assert [t["status"] for t in page["data"]] == ["paused"]
    ended = await api.call("DELETE", one(team, str(job.recurring_id)), team.owner)
    assert ended.status_code == 204


async def notices(seed: AsyncEngine, job: Job) -> int:
    """recurring_failed notices sent to anyone about the template."""
    async with seed.connect() as conn:
        found = await conn.execute(
            text(
                "SELECT count(*) FROM qrza.notifications WHERE category = 'recurring_failed'"
                " AND data ->> 'recurring_expense_id' = :id"
            ),
            {"id": str(job.recurring_id)},
        )
        return int(found.scalar_one())


async def test_two_runs_at_once_post_each_occurrence_once(
    api: Api, team: Team, seed: AsyncEngine, app_sessions: Sessions
) -> None:
    job = await recurring(api, team)
    start = today() - timedelta(days=3)
    await backdate(seed, job, start_date=start, next_occurrence=start)
    await asyncio.gather(post_due(app_sessions, job), post_due(app_sessions, job))
    assert [p[0] for p in await posted(seed, job)] == [start + timedelta(days=n) for n in range(4)]
    assert (await state(seed, job))["next_occurrence"] == today() + timedelta(days=1)


async def leave_group(api: Api, team: Team, seed: AsyncEngine, job: Job) -> None:
    group = await group_of(seed, job)
    await api.ok("POST", f"{team.path}/groups/{group}/leave", team.other)


async def change_currency(api: Api, team: Team, seed: AsyncEngine, job: Job) -> None:
    await api.ok("PATCH", f"/workspaces/{team.ws}", team.owner, {"base_currency": "AED"})


async def demote(api: Api, team: Team, seed: AsyncEngine, job: Job) -> None:
    await api.ok("PATCH", f"{team.path}/members/{team.member.id}", team.owner, {"role": "viewer"})


@pytest.mark.parametrize(
    ("event", "code"),
    [(demote, "forbidden"), (leave_group, "invalid_expense"), (change_currency, "invalid_expense")],
)
async def test_what_the_creator_can_no_longer_post_fails_three_times_then_pauses(
    api: Api,
    team: Team,
    seed: AsyncEngine,
    app_sessions: Sessions,
    *,
    event: Any,
    code: str,
) -> None:
    job = await recurring(api, team)
    await event(api, team, seed, job)
    for attempt in (1, 2, 3):
        await post_due(app_sessions, job)
        found = await state(seed, job)
        assert found["failure_count"] == attempt
        assert found["last_error_code"] == code
        assert found["next_occurrence"] == today()
        assert found["status"] == ("paused" if attempt == 3 else "active")
    assert await posted(seed, job) == []
    assert await notices(seed, job) == 1
    assert job not in await due_jobs(app_sessions, limit=1000)


async def test_a_deactivated_creator_gets_it_paused_without_a_notice(
    api: Api, team: Team, seed: AsyncEngine, app_sessions: Sessions
) -> None:
    job = await recurring(api, team)
    async with seed.begin() as conn:
        await conn.execute(
            text("UPDATE qrza.users SET status = 'deactivated' WHERE id = :u"),
            {"u": team.member.id},
        )
    await post_due(app_sessions, job)
    found = await state(seed, job)
    assert (found["status"], found["last_error_code"]) == ("paused", "creator_inactive")
    assert found["failure_count"] == 0
    assert await posted(seed, job) == []
    assert await notices(seed, job) == 0


async def test_an_occurrence_with_a_deactivated_participant_is_skipped_not_deleted(
    api: Api, team: Team, seed: AsyncEngine, app_sessions: Sessions
) -> None:
    job = await recurring(api, team)
    await deactivate(seed, team.other)
    await post_due(app_sessions, job)
    found = await state(seed, job)
    assert (found["status"], found["last_error_code"]) == ("active", "user_deactivated")
    assert (found["failure_count"], found["next_occurrence"]) == (1, today())
    assert await posted(seed, job) == []


async def archive(api: Api, team: Team, seed: AsyncEngine, job: Job) -> None:
    await api.ok("POST", f"{team.path}/groups/{await group_of(seed, job)}/archive", team.owner)


# Where the scheduler looks up the expenses module's create path.
CREATE_EXPENSE = "qrza.modules.recurring.service.scheduler.create_expense"


def refused_by_the_database(errcode: str) -> Any:
    """A stand-in for creating the expense that the database refuses with ``errcode``
    and a message no module translates."""

    async def create(scope: Any, group_id: Any, draft: Any) -> Any:
        await scope.session.execute(
            text(
                "DO $$ BEGIN RAISE EXCEPTION 'a check nobody knows'"
                f" USING ERRCODE = '{errcode}'; END $$"
            )
        )
        raise AssertionError("not reached")

    return create


@pytest.mark.parametrize("errcode", ["check_violation", "raise_exception", "division_by_zero"])
async def test_a_refusal_the_modules_do_not_name_still_counts_and_pauses_it(
    api: Api,
    team: Team,
    seed: AsyncEngine,
    app_sessions: Sessions,
    monkeypatch: pytest.MonkeyPatch,
    *,
    errcode: str,
) -> None:
    job = await recurring(api, team)
    monkeypatch.setattr(CREATE_EXPENSE, refused_by_the_database(errcode))
    for attempt in (1, 2, 3):
        await post_due(app_sessions, job)
        found = await state(seed, job)
        assert (found["failure_count"], found["last_error_code"]) == (attempt, "database_refused")
        assert found["status"] == ("paused" if attempt == 3 else "active")
    assert await posted(seed, job) == []
    assert await notices(seed, job) == 1
    assert job not in await due_jobs(app_sessions, limit=1000)


async def test_connection_and_serialization_errors_still_propagate_for_a_retry(
    api: Api,
    team: Team,
    seed: AsyncEngine,
    app_sessions: Sessions,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    job = await recurring(api, team)
    monkeypatch.setattr(CREATE_EXPENSE, refused_by_the_database("40001"))
    with pytest.raises(DBAPIError):
        await post_due(app_sessions, job)
    found = await state(seed, job)
    assert (found["status"], found["failure_count"]) == ("active", 0)


async def test_a_task_that_gave_up_counts_a_failure_and_the_third_pauses_it(
    api: Api, team: Team, seed: AsyncEngine, app_sessions: Sessions
) -> None:
    job = await recurring(api, team)
    for attempt in (1, 2, 3):
        await recurring_public.record_gave_up(app_sessions, job)
        found = await state(seed, job)
        assert (found["failure_count"], found["last_error_code"]) == (
            attempt,
            "retries_exhausted",
        )
        assert found["next_occurrence"] == today()
        assert found["status"] == ("paused" if attempt == 3 else "active")
    assert await notices(seed, job) == 1
    # Paused, or not its creator's job: nothing more is counted.
    await recurring_public.record_gave_up(app_sessions, job)
    owners = Job(job.recurring_id, team.id, team.owner.id)
    await recurring_public.record_gave_up(app_sessions, owners)
    assert (await state(seed, job))["failure_count"] == 3
    assert await notices(seed, job) == 1


async def test_a_template_not_due_yet_counts_no_failure_when_a_task_gave_up(
    api: Api, team: Team, seed: AsyncEngine, app_sessions: Sessions
) -> None:
    job = await recurring(api, team, start=today() + timedelta(days=2))
    await recurring_public.record_gave_up(app_sessions, job)
    assert (await state(seed, job))["failure_count"] == 0


async def archive_workspace(api: Api, team: Team, seed: AsyncEngine, job: Job) -> None:
    await api.ok("POST", f"/workspaces/{team.ws}/archive", team.owner)


@pytest.mark.parametrize(
    ("event", "code"), [(archive, "group_archived"), (archive_workspace, "workspace_archived")]
)
async def test_an_archived_group_or_workspace_pauses_it_at_once_without_a_notice(
    api: Api,
    team: Team,
    seed: AsyncEngine,
    app_sessions: Sessions,
    *,
    event: Any,
    code: str,
) -> None:
    job = await recurring(api, team)
    await event(api, team, seed, job)
    await post_due(app_sessions, job)
    found = await state(seed, job)
    assert (found["status"], found["last_error_code"]) == ("paused", code)
    assert (found["failure_count"], found["next_occurrence"]) == (0, today())
    assert await posted(seed, job) == []
    assert await notices(seed, job) == 0
    assert job not in await due_jobs(app_sessions, limit=1000)


@pytest.mark.parametrize(
    ("event", "code"), [(demote, "creator_no_access"), (archive, "group_archived")]
)
async def test_nothing_to_post_without_write_access_pauses_it_instead_of_failing_forever(
    api: Api,
    team: Team,
    seed: AsyncEngine,
    app_sessions: Sessions,
    *,
    event: Any,
    code: str,
) -> None:
    job = await recurring(api, team)
    # Today's is skipped, so the run has nothing to post, only dates to tidy.
    await backdate(seed, job, skipped_dates=[today()])
    await event(api, team, seed, job)
    await post_due(app_sessions, job)
    found = await state(seed, job)
    assert (found["status"], found["last_error_code"]) == ("paused", code)
    assert found["skipped_dates"] == [today()]
    assert await posted(seed, job) == []
    assert await notices(seed, job) == 0


async def test_a_one_off_posts_on_its_date_as_the_creator_then_ends(
    api: Api, team: Team, seed: AsyncEngine, app_sessions: Sessions
) -> None:
    job = await recurring(api, team, "once")
    await post_due(app_sessions, job)
    assert await posted(seed, job) == [(today(), team.member.id, team.id, today())]
    found = await state(seed, job)
    assert (found["status"], found["next_occurrence"]) == ("ended", today() + timedelta(days=1))
    assert job not in await due_jobs(app_sessions, limit=1000)
    # A rerun, even of a row put back to active, posts nothing twice.
    await post_due(app_sessions, job)
    await backdate(seed, job, status="active", next_occurrence=today())
    await post_due(app_sessions, job)
    assert len(await posted(seed, job)) == 1
    assert (await state(seed, job))["status"] == "ended"


async def test_a_one_off_waits_for_its_date_and_ending_it_first_posts_nothing(
    api: Api, team: Team, seed: AsyncEngine, app_sessions: Sessions
) -> None:
    day = today() + timedelta(days=1)
    job = await recurring(api, team, "once", start=day)
    assert job not in await due_jobs(app_sessions, limit=1000)
    await post_due(app_sessions, job)
    found = await state(seed, job)
    assert (found["status"], found["next_occurrence"]) == ("active", day)
    assert await posted(seed, job) == []

    ended = await recurring(api, team, "once", start=day)
    gone = await api.call("DELETE", one(team, str(ended.recurring_id)), team.member)
    assert gone.status_code == 204
    await post_due(app_sessions, ended, on=day)
    assert await posted(seed, ended) == []
    assert (await state(seed, ended))["status"] == "ended"


async def test_a_one_off_catches_up_30_days_at_most(
    api: Api, team: Team, seed: AsyncEngine, app_sessions: Sessions
) -> None:
    recent, old = await recurring(api, team, "once"), await recurring(api, team, "once")
    for job, back in ((recent, 10), (old, 40)):
        day = today() - timedelta(days=back)
        await backdate(seed, job, start_date=day, next_occurrence=day)
        await post_due(app_sessions, job)
        assert (await state(seed, job))["status"] == "ended"
    assert [p[0] for p in await posted(seed, recent)] == [today() - timedelta(days=10)]
    assert await posted(seed, old) == []


async def test_resuming_a_one_off_whose_date_passed_ends_it_unless_moved(
    api: Api, team: Team, seed: AsyncEngine, app_sessions: Sessions
) -> None:
    passed, moved = await recurring(api, team, "once"), await recurring(api, team, "once")
    day = today() - timedelta(days=3)
    for job in (passed, moved):
        await backdate(seed, job, start_date=day, next_occurrence=day, status="paused")
    resumed = await api.ok("POST", one(team, str(passed.recurring_id), "/resume"), team.member)
    assert resumed["status"] == "ended"

    # Moved to today first, it posts on the next run.
    rid = str(moved.recurring_id)
    edited = await patch(api, team, team.member, rid, {"start_date": today().isoformat()})
    assert edited.status_code == 200, edited.text
    resumed = await api.ok("POST", one(team, rid, "/resume"), team.member)
    assert resumed["status"] == "active"
    for job in (passed, moved):
        await post_due(app_sessions, job)
    assert await posted(seed, passed) == []
    assert [p[0] for p in await posted(seed, moved)] == [today()]


async def test_a_one_off_downgrades_to_a_daily_ending_on_its_date(
    api: Api, team: Team, seed: AsyncEngine
) -> None:
    job = await recurring(api, team, "once", start=today() + timedelta(days=2))
    # A paused one whose date passed downgrades the same way, still paused.
    stale = await recurring(api, team, "once")
    passed = today() - timedelta(days=3)
    await backdate(seed, stale, start_date=passed, next_occurrence=passed, status="paused")
    try:
        down = run_alembic("downgrade", "0023")
        assert down.returncode == 0, down.stderr
        async with seed.connect() as conn:
            rows = await conn.execute(
                text(
                    "SELECT id, rule, interval_count, start_date, end_date, status"
                    " FROM qrza.recurring_expenses WHERE id IN (:job, :stale)"
                ),
                {"job": job.recurring_id, "stale": stale.recurring_id},
            )
            found = {r[0]: tuple(r[1:]) for r in rows}
        start = today() + timedelta(days=2)
        assert found[job.recurring_id] == ("daily", 1, start, start, "active")
        assert found[stale.recurring_id] == ("daily", 1, passed, passed, "paused")
    finally:
        up = run_alembic("upgrade", "head")
        assert up.returncode == 0, up.stderr
