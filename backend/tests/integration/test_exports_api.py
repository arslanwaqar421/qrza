"""Report exports through the API and the worker's build, against the real database,
with object storage and the build queue faked; and the table's row-level security."""

import asyncio
import codecs
import csv
import io
import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx2
import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncEngine

from qrza.core.db import TenantContext, tenant_session
from qrza.core.storage import StorageError
from qrza.modules.reporting.api import exports as exports_api
from qrza.modules.reporting.public import ExportJob, build_export, fail_export
from qrza.modules.reporting.repo import reports as report_queries
from qrza.modules.reporting.service import exports as exports_service

from ..unit.test_report_exports import check_pdf
from .helpers import FOOD, Sessions, run
from .test_groups_api import Api, Person, Team, add, api, codes, create_group, team
from .test_reports_api import EARLIER, TODAY, created, expense, fresh_dates, month, scenario
from .test_uploads_api import FakeStorage

pytestmark = pytest.mark.integration

__all__ = ["api", "fresh_dates", "team"]  # fixtures used by name

CSV_TYPE = "text/csv; charset=utf-8"


def since() -> str:
    """The first day of a report that names no dates."""
    return (TODAY - timedelta(days=365)).isoformat()


class Storage(FakeStorage):
    """The uploads' fake, whose writes fail too while ``failing``."""

    def put(self, key: str, data: bytes, content_type: str | None) -> None:
        self._check()
        super().put(key, data, content_type)


@dataclass
class Queue:
    queued: list[ExportJob] = field(default_factory=list)

    async def enqueue(self, job: ExportJob) -> None:
        self.queued.append(job)


@dataclass
class Fakes:
    storage: Storage
    queue: Queue


@pytest.fixture
def fakes(api: Api) -> Fakes:
    found = Fakes(Storage(), Queue())
    api.app.state.file_storage = found.storage
    api.app.state.export_builds = found.queue
    return found


FILTERS = ("group_id", "from", "to", "oversight")


async def ask(api: Api, team: Team, who: Person, **given: Any) -> httpx2.Response:
    """Ask for an export: group_id, from, to and oversight go in ``filters``."""
    body = {k: v for k, v in given.items() if k not in FILTERS}
    filters = {k: v for k, v in given.items() if k in FILTERS}
    if filters:
        body["filters"] = filters
    return await api.call("POST", f"{team.path}/exports", who, body)


async def requested(api: Api, team: Team, fakes: Fakes, who: Person, **body: Any) -> ExportJob:
    response = await ask(api, team, who, **body)
    assert response.status_code == 202, response.text
    assert response.headers["cache-control"] == "private, no-store"
    job = fakes.queue.queued[-1]
    assert response.json() == {"export_id": str(job.export_id)}
    assert (job.user_id, job.workspace_id) == (who.id, team.id)
    return job


async def status(api: Api, team: Team, who: Person, job: ExportJob) -> dict[str, Any]:
    response = await api.call("GET", f"{team.path}/exports/{job.export_id}", who)
    assert response.status_code == 200, response.text
    assert response.headers["cache-control"] == "private, no-store"
    found: dict[str, Any] = response.json()
    return found


def key(team: Team, job: ExportJob, ext: str) -> str:
    return f"exports/ws/{team.ws}/{job.export_id}.{ext}"


def csv_rows(data: bytes) -> list[list[str]]:
    assert data.startswith(codecs.BOM_UTF8)
    return list(csv.reader(io.StringIO(data.decode("utf-8-sig"), newline="")))


def table(rows: list[list[str]], title: str) -> list[list[str]]:
    start = rows.index([title]) + 1
    end = rows.index([], start) if [] in rows[start:] else len(rows)
    return rows[start:end]


async def test_a_csv_export_is_requested_built_and_downloaded(
    api: Api, team: Team, fakes: Fakes, app_sessions: Sessions
) -> None:
    await scenario(api, team)
    job = await requested(api, team, fakes, team.member, scope="personal", format="csv")
    queued = await status(api, team, team.member, job)
    assert queued == {
        "id": str(job.export_id),
        "scope": "personal",
        "format": "csv",
        "status": "queued",
        "created_at": queued["created_at"],
        "finished_at": None,
        "error_code": None,
        "download_url": None,
        "download_expires_at": None,
    }

    assert await build_export(app_sessions, fakes.storage, job) == "ready"
    assert await build_export(app_sessions, fakes.storage, job) is None  # built already
    stored = fakes.storage.objects[key(team, job, "csv")]
    assert set(fakes.storage.objects) == {key(team, job, "csv")}
    assert stored.content_type == CSV_TYPE
    rows = csv_rows(stored.data)
    assert table(rows, "Report") == [
        ["field", "value"],
        ["scope", "personal"],
        ["from", since()],
        ["to", TODAY.isoformat()],
        ["currency", "PKR"],
    ]
    assert table(rows, "Totals") == [["paid", "share", "net"], ["290.00", "185.00", "105.00"]]
    assert table(rows, "By month") == [
        ["month", "paid", "share", "net"],
        [month(EARLIER), "90.00", "85.00", "5.00"],
        [month(TODAY), "200.00", "100.00", "100.00"],
    ]
    assert table(rows, "By category")[1:] == [
        ["Food & Dining", "200.00", "100.00", "100.00"],
        ["Other", "90.00", "85.00", "5.00"],
    ]
    assert table(rows, "Settled") == [["paid", "received"], ["0.00", "20.00"]]
    assert table(rows, "Outstanding") == [
        ["owed_to_me", "i_owe", "net"],
        ["100.00", "15.00", "85.00"],
    ]

    ready = await status(api, team, team.member, job)
    assert (ready["status"], ready["error_code"]) == ("ready", None)
    assert ready["finished_at"] is not None
    name = f"qrza-report-personal-{since()}-{TODAY.isoformat()}.csv"
    assert ready["download_url"] == (
        f"https://files.test/qrza/{key(team, job, 'csv')}?type={CSV_TYPE}&name={name}"
    )
    left = datetime.fromisoformat(ready["download_expires_at"]) - datetime.now(UTC)
    assert timedelta(minutes=4) < left <= timedelta(minutes=5)
    [row] = await run(
        app_sessions,
        "SELECT size_bytes, expires_at - finished_at AS kept FROM report_exports WHERE id = :id",
        user=team.member.id,
        workspace=team.id,
        id=job.export_id,
    )
    assert (row.size_bytes, row.kept) == (len(stored.data), timedelta(hours=24))


async def test_a_pdf_export_of_a_group_and_of_the_workspace(
    api: Api, team: Team, fakes: Fakes, app_sessions: Sessions
) -> None:
    group = await scenario(api, team)
    dates = {"from": TODAY.replace(day=1).isoformat(), "to": TODAY.isoformat()}
    job = await requested(
        api, team, fakes, team.other, scope="group", group_id=group, format="pdf", **dates
    )
    assert await build_export(app_sessions, fakes.storage, job) == "ready"
    stored = fakes.storage.objects[key(team, job, "pdf")]
    assert stored.content_type == "application/pdf"
    assert stored.data.startswith(b"%PDF-")
    shown = check_pdf(stored.data)
    for text_ in (b"group", group.encode(), b"300.00", b"Member", b"Other", b"Owner"):
        assert text_ in shown
    assert b"170.00" not in shown  # earlier months are outside the period
    found = await status(api, team, team.other, job)
    assert found["download_url"].endswith(
        f"type=application/pdf&name=qrza-report-group-{dates['from']}-{dates['to']}.pdf"
    )

    whole = await requested(api, team, fakes, team.owner, scope="workspace", format="pdf")
    assert await build_export(app_sessions, fakes.storage, whole) == "ready"
    shown = check_pdf(fakes.storage.objects[key(team, whole, "pdf")].data)
    assert b"Open balances" in shown
    assert b"165.00" in shown
    assert b"470.00" in shown


async def test_exports_are_refused_as_the_reports_are(api: Api, team: Team, fakes: Fakes) -> None:
    group = await scenario(api, team)
    alone = await create_group(api, team, team.admin, "Admin only")
    for who in (team.admin, team.viewer):
        response = await ask(api, team, who, scope="group", group_id=group, format="csv")
        assert codes(response) == [(404, "not_found")]
    await requested(
        api, team, fakes, team.admin, scope="group", group_id=group, format="csv", oversight=True
    )
    for body in (
        {"scope": "group", "group_id": group, "oversight": True},
        {"scope": "workspace", "oversight": True},
    ):
        assert codes(await ask(api, team, team.member, format="pdf", **body)) == [
            (403, "forbidden")
        ]
    assert codes(
        await ask(api, team, team.member, scope="group", group_id=alone, format="csv")
    ) == [(404, "not_found")]
    unknown = str(uuid.uuid4())
    missing = await ask(
        api, team, team.owner, scope="group", group_id=unknown, format="csv", oversight=True
    )
    assert codes(missing) == [(404, "not_found")]
    for who in (team.member, team.viewer):
        assert codes(await ask(api, team, who, scope="workspace", format="csv")) == [
            (403, "forbidden")
        ]
    await requested(api, team, fakes, team.admin, scope="workspace", format="csv", oversight=True)
    await requested(api, team, fakes, team.viewer, scope="personal", format="pdf")
    assert len(fakes.queue.queued) == 3

    for body in ({"scope": "personal"}, {"scope": "workspace"}):
        assert (await ask(api, team, team.outsider, format="csv", **body)).status_code == 404
    elsewhere = (await api.ok("POST", "/workspaces", team.outsider, {"name": "Elsewhere"}))["id"]
    switched = {"oversight_enabled": True}
    await api.ok("PATCH", f"/workspaces/{elsewhere}", team.outsider, switched)
    crossed = await api.call(
        "POST",
        f"/workspaces/{elsewhere}/exports",
        team.outsider,
        {"scope": "group", "format": "csv", "filters": {"group_id": group, "oversight": True}},
    )
    assert codes(crossed) == [(404, "not_found")]
    assert len(fakes.queue.queued) == 3


PERSONAL = {"scope": "personal", "format": "csv"}
INVALID, BAD_PERIOD = (422, "validation_failed"), (422, "invalid_period")
GROUP_ID = str(uuid.uuid4())


@pytest.mark.parametrize(
    ("body", "expected"),
    [
        ({"scope": "group", "format": "csv"}, INVALID),
        ({"scope": "group", "format": "csv", "group_id": GROUP_ID}, INVALID),  # not in filters
        ({**PERSONAL, "filters": {"group_id": GROUP_ID}}, INVALID),
        ({**PERSONAL, "filters": {"oversight": True}}, INVALID),
        ({**PERSONAL, "filters": {"oversight": "yes"}}, INVALID),
        ({**PERSONAL, "filters": {"currency": "USD"}}, INVALID),
        ({**PERSONAL, "filters": "all"}, INVALID),
        ({**PERSONAL, "filters": None}, INVALID),
        ({**PERSONAL, "from": "2026-03-01"}, INVALID),  # not in filters
        ({**PERSONAL, "format": "xlsx"}, INVALID),
        ({**PERSONAL, "scope": "everything"}, INVALID),
        ({**PERSONAL, "object_key": "x"}, INVALID),
        ({**PERSONAL, "filters": {"from": "yesterday"}}, INVALID),
        ({"format": "csv"}, INVALID),
        ({**PERSONAL, "filters": {"from": "2026-03-02", "to": "2026-03-01"}}, BAD_PERIOD),
        ({**PERSONAL, "filters": {"from": "2024-12-31", "to": "2026-01-01"}}, BAD_PERIOD),
        ({"scope": "workspace", "format": "pdf", "filters": {"to": "9999-12-31"}}, BAD_PERIOD),
    ],
)
async def test_bad_requests_are_refused(
    api: Api, team: Team, fakes: Fakes, body: dict[str, Any], expected: tuple[int, str]
) -> None:
    response = await api.call("POST", f"{team.path}/exports", team.owner, body)
    assert codes(response) == [expected]
    assert fakes.queue.queued == []


async def test_only_the_requester_finds_an_export(
    api: Api, team: Team, fakes: Fakes, app_sessions: Sessions
) -> None:
    job = await requested(api, team, fakes, team.member, scope="personal", format="csv")
    await build_export(app_sessions, fakes.storage, job)
    path = f"{team.path}/exports/{job.export_id}"
    for who in (team.owner, team.admin, team.other):
        assert codes(await api.call("GET", path, who)) == [(404, "not_found")]
    assert (await api.call("GET", path, team.outsider)).status_code == 404
    unknown = f"{team.path}/exports/{uuid.uuid4()}"
    assert codes(await api.call("GET", unknown, team.member)) == [(404, "not_found")]
    elsewhere = (await api.ok("POST", "/workspaces", team.member, {"name": "Mine"}))["id"]
    crossed = await api.call("GET", f"/workspaces/{elsewhere}/exports/{job.export_id}", team.member)
    assert codes(crossed) == [(404, "not_found")]
    assert (await status(api, team, team.member, job))["status"] == "ready"


async def test_an_export_fails_when_access_was_lost_before_the_build(
    api: Api, team: Team, fakes: Fakes, app_sessions: Sessions
) -> None:
    group = await scenario(api, team)
    oversight = await requested(
        api, team, fakes, team.admin, scope="group", group_id=group, format="pdf", oversight=True
    )
    whole = await requested(api, team, fakes, team.admin, scope="workspace", format="csv")
    mine = await requested(api, team, fakes, team.viewer, scope="personal", format="csv")
    await api.ok("PATCH", f"{team.path}/members/{team.admin.id}", team.owner, {"role": "member"})
    removed = await api.call("DELETE", f"{team.path}/members/{team.viewer.id}", team.owner)
    assert removed.status_code == 204, removed.text

    for job in (oversight, whole, mine):
        assert await build_export(app_sessions, fakes.storage, job) == "failed"
    assert fakes.storage.objects == {}
    for job in (oversight, whole):
        found = await status(api, team, team.admin, job)
        assert (found["status"], found["error_code"]) == ("failed", "access_lost")
        assert found["finished_at"] is not None
        assert found["download_url"] is None
    [row] = await run(
        app_sessions,
        "SELECT status, error_code FROM report_exports WHERE id = :id",
        user=team.viewer.id,
        workspace=team.id,
        id=mine.export_id,
    )
    assert tuple(row) == ("failed", "access_lost")


async def test_an_export_fails_when_the_requester_left_the_group(
    api: Api, team: Team, fakes: Fakes, app_sessions: Sessions
) -> None:
    group = await create_group(api, team, team.member, "Weekend")
    await add(api, team, group, team.member, team.other)
    job = await requested(api, team, fakes, team.other, scope="group", group_id=group, format="csv")
    left = await api.call("POST", f"{team.path}/groups/{group}/leave", team.other)
    assert left.status_code == 204, left.text

    assert await build_export(app_sessions, fakes.storage, job) == "failed"
    assert fakes.storage.objects == {}
    found = await status(api, team, team.other, job)  # still in the workspace
    assert (found["status"], found["error_code"]) == ("failed", "access_lost")


async def test_a_csv_export_quotes_a_name_a_spreadsheet_could_run(
    api: Api, team: Team, fakes: Fakes, app_sessions: Sessions
) -> None:
    sneaky = await api.person("=HYPERLINK(1)")
    await api.join(team.ws, team.owner, sneaky, "member")
    group = await create_group(api, team, team.member, "Flat")
    await add(api, team, group, team.member, sneaky)
    m = team.member
    await created(api, team, group, m, expense({m: "100.00"}, [m, sneaky], "100.00", TODAY, FOOD))
    job = await requested(api, team, fakes, m, scope="group", group_id=group, format="csv")
    assert await build_export(app_sessions, fakes.storage, job) == "ready"
    people = table(csv_rows(fakes.storage.objects[key(team, job, "csv")].data), "People")
    assert ["'=HYPERLINK(1)", "0.00", "50.00", "-50.00"] in people
    assert "=HYPERLINK(1)" not in [row[0] for row in people]


async def test_an_export_over_the_size_cap_fails(
    api: Api, team: Team, fakes: Fakes, app_sessions: Sessions, monkeypatch: pytest.MonkeyPatch
) -> None:
    job = await requested(api, team, fakes, team.member, scope="personal", format="pdf")
    monkeypatch.setattr(exports_service, "MAX_EXPORT_BYTES", 100)
    assert await build_export(app_sessions, fakes.storage, job) == "failed"
    found = await status(api, team, team.member, job)
    assert (found["status"], found["error_code"]) == ("failed", "export_too_large")
    assert fakes.storage.objects == {}


async def test_a_storage_failure_leaves_the_export_running_for_a_retry(
    api: Api, team: Team, fakes: Fakes, app_sessions: Sessions
) -> None:
    job = await requested(api, team, fakes, team.member, scope="personal", format="csv")
    fakes.storage.failing = True
    with pytest.raises(StorageError):
        await build_export(app_sessions, fakes.storage, job)
    assert (await status(api, team, team.member, job))["status"] == "running"
    fakes.storage.failing = False
    assert await build_export(app_sessions, fakes.storage, job) == "ready"

    given_up = await requested(api, team, fakes, team.member, scope="personal", format="pdf")
    fakes.storage.failing = True
    with pytest.raises(StorageError):
        await build_export(app_sessions, fakes.storage, given_up)
    assert await fail_export(app_sessions, given_up, "storage_unavailable") is True
    assert await fail_export(app_sessions, given_up, "storage_unavailable") is False
    found = await status(api, team, team.member, given_up)
    assert (found["status"], found["error_code"]) == ("failed", "storage_unavailable")


async def test_an_expired_export_has_no_link(
    api: Api, team: Team, fakes: Fakes, app_sessions: Sessions, seed: AsyncEngine
) -> None:
    job = await requested(api, team, fakes, team.member, scope="personal", format="csv")
    await build_export(app_sessions, fakes.storage, job)
    async with seed.begin() as conn:
        await conn.execute(text("SET LOCAL session_replication_role = replica"))
        await conn.execute(
            text(
                "UPDATE qrza.report_exports SET expires_at = now() - interval '1 second'"
                " WHERE id = :id"
            ),
            {"id": job.export_id},
        )
    found = await status(api, team, team.member, job)
    assert (found["status"], found["download_url"]) == ("expired", None)


async def backdate(seed: AsyncEngine, job: ExportJob, minutes: int) -> None:
    async with seed.begin() as conn:
        await conn.execute(text("SET LOCAL session_replication_role = replica"))
        await conn.execute(
            text(
                "UPDATE qrza.report_exports"
                " SET created_at = now() - make_interval(mins => :minutes) WHERE id = :id"
            ),
            {"id": job.export_id, "minutes": minutes},
        )


async def test_an_export_open_for_over_an_hour_shows_failed_and_is_never_built(
    api: Api, team: Team, fakes: Fakes, app_sessions: Sessions, seed: AsyncEngine
) -> None:
    queued = await requested(api, team, fakes, team.member, scope="personal", format="csv")
    running = await requested(api, team, fakes, team.member, scope="personal", format="pdf")
    fakes.storage.failing = True
    with pytest.raises(StorageError):
        await build_export(app_sessions, fakes.storage, running)
    fakes.storage.failing = False
    recent = await requested(api, team, fakes, team.member, scope="personal", format="csv")
    for job in (queued, running):
        await backdate(seed, job, 61)
    await backdate(seed, recent, 59)

    for job in (queued, running):
        found = await status(api, team, team.member, job)
        assert (found["status"], found["error_code"]) == ("failed", "build_timed_out")
        assert found["download_url"] is None
    assert (await status(api, team, team.member, recent))["status"] == "queued"
    # They no longer count toward the cap either.
    await requested(api, team, fakes, team.member, scope="personal", format="pdf")

    for job in (queued, running):
        assert await build_export(app_sessions, fakes.storage, job) == "failed"
        assert await build_export(app_sessions, fakes.storage, job) is None
    assert fakes.storage.objects == {}
    stored = await run(
        app_sessions,
        "SELECT status, error_code, finished_at IS NOT NULL AS finished FROM report_exports"
        " WHERE id IN (:a, :b)",
        user=team.member.id,
        workspace=team.id,
        a=queued.export_id,
        b=running.export_id,
    )
    assert [tuple(row) for row in stored] == [("failed", "build_timed_out", True)] * 2
    assert await build_export(app_sessions, fakes.storage, recent) == "ready"


async def test_a_duplicate_delivery_of_a_running_export_is_harmless(
    api: Api, team: Team, fakes: Fakes, app_sessions: Sessions
) -> None:
    job = await requested(api, team, fakes, team.member, scope="personal", format="csv")
    fakes.storage.failing = True
    with pytest.raises(StorageError):
        await build_export(app_sessions, fakes.storage, job)
    fakes.storage.failing = False
    assert (await status(api, team, team.member, job))["status"] == "running"

    results = await asyncio.gather(
        build_export(app_sessions, fakes.storage, job),
        build_export(app_sessions, fakes.storage, job),
    )
    assert sorted(map(str, results)) == ["None", "ready"]
    assert set(fakes.storage.objects) == {key(team, job, "csv")}
    stored = await run(
        app_sessions,
        "SELECT id, status FROM report_exports",
        user=team.member.id,
        workspace=team.id,
    )
    assert [tuple(row) for row in stored] == [(job.export_id, "ready")]
    assert (await status(api, team, team.member, job))["status"] == "ready"


async def test_open_exports_are_capped_per_person(
    api: Api, team: Team, fakes: Fakes, app_sessions: Sessions
) -> None:
    jobs = [
        await requested(api, team, fakes, team.member, scope="personal", format="csv")
        for _ in range(3)
    ]
    capped = await ask(api, team, team.member, scope="personal", format="pdf")
    assert codes(capped) == [(429, "too_many_exports")]
    await requested(api, team, fakes, team.other, scope="personal", format="pdf")
    assert await build_export(app_sessions, fakes.storage, jobs[0]) == "ready"
    await requested(api, team, fakes, team.member, scope="personal", format="pdf")


@pytest.mark.usefixtures("one_window")
async def test_export_requests_are_rate_limited_per_user(
    api: Api, team: Team, fakes: Fakes, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(exports_api, "EXPORTS_PER_HOUR", 2)
    await requested(api, team, fakes, team.owner, scope="personal", format="csv")
    backwards = {"from": "2026-03-02", "to": "2026-03-01"}
    assert codes(await ask(api, team, team.owner, scope="personal", format="csv", **backwards)) == [
        (422, "invalid_period")
    ]
    limited = await ask(api, team, team.owner, scope="workspace", format="csv")
    assert codes(limited) == [(429, "rate_limited")]
    await requested(api, team, fakes, team.member, scope="personal", format="csv")


# ---------------------------------------------------------------- row-level security


async def _move(sessions: Sessions, job: ExportJob, context: TenantContext, change: str) -> int:
    """An update with the build's setting on: the rows it changed."""
    async with tenant_session(sessions, context) as s:
        await s.execute(text("SELECT set_config('app.export_build', 'on', true)"))
        result = await s.execute(
            text(f"UPDATE report_exports SET {change} WHERE id = :id RETURNING id"),  # noqa: S608
            {"id": job.export_id},
        )
        return len(result.all())


def denied(error: pytest.ExceptionInfo[DBAPIError]) -> bool:
    return getattr(error.value.orig, "sqlstate", None) == "42501"


async def test_the_table_keeps_exports_to_their_requester(
    api: Api, team: Team, fakes: Fakes, app_sessions: Sessions
) -> None:
    job = await requested(api, team, fakes, team.member, scope="personal", format="csv")
    for user in (team.owner.id, team.other.id):
        others = TenantContext(user, team.id, oversight=True)
        assert await run(app_sessions, "SELECT id FROM report_exports", user, team.id, True) == []
        assert await _move(app_sessions, job, others, "status = 'failed', error_code = 'x'") == 0
    assert await run(app_sessions, "SELECT id FROM report_exports", team.member.id) == []

    me = TenantContext(team.member.id, team.id)
    for change in (
        "status = 'ready', size_bytes = 1",  # never straight to ready
        "status = 'queued'",
        "object_key = 'exports/ws/elsewhere.csv'",  # no UPDATE privilege on the key
    ):
        with pytest.raises(DBAPIError) as caught:
            await _move(app_sessions, job, me, change)
        assert denied(caught), change
    with pytest.raises(DBAPIError) as caught:  # no move without the build's setting
        await run(
            app_sessions,
            "UPDATE report_exports SET status = 'failed', error_code = 'x' WHERE id = :id",
            team.member.id,
            team.id,
            id=job.export_id,
        )
    assert denied(caught)
    [row] = await run(
        app_sessions,
        "SELECT status FROM report_exports WHERE id = :id",
        team.member.id,
        team.id,
        id=job.export_id,
    )
    assert row.status == "queued"


async def test_inserts_get_server_made_values(
    team: Team, app_sessions: Sessions, readonly_sessions: Sessions
) -> None:
    [row] = await run(
        app_sessions,
        "INSERT INTO report_exports (id, workspace_id, requested_by, scope, format, filters,"
        " status, object_key, size_bytes, finished_at, expires_at)"
        " VALUES (gen_random_uuid(), :ws, :other, 'personal', 'csv', '{}', 'ready',"
        " 'exports/ws/elsewhere.csv', 10, now(), now() + interval '9 days')"
        " RETURNING id, requested_by, status, object_key, size_bytes, expires_at",
        user=team.viewer.id,
        workspace=team.id,
        ws=team.id,
        other=team.owner.id,
    )
    assert row.requested_by == team.viewer.id
    assert (row.status, row.size_bytes, row.expires_at) == ("queued", None, None)
    assert row.object_key == f"exports/ws/{team.ws}/{row.id}.csv"
    with pytest.raises(DBAPIError) as caught:  # an outsider is no member there
        await run(
            app_sessions,
            "INSERT INTO report_exports (workspace_id, scope, format, filters)"
            " VALUES (:ws, 'personal', 'csv', '{}')",
            user=team.outsider.id,
            workspace=team.id,
            ws=team.id,
        )
    assert denied(caught)
    with pytest.raises(DBAPIError) as caught:  # reports have no user: nothing here for them
        await run(readonly_sessions, "SELECT id FROM report_exports", user=team.viewer.id)
    assert denied(caught)


async def test_a_ready_export_has_no_link_once_access_is_lost(
    api: Api, team: Team, fakes: Fakes, app_sessions: Sessions
) -> None:
    group = await scenario(api, team)
    whole = await requested(
        api, team, fakes, team.admin, scope="workspace", format="csv", oversight=True
    )
    theirs = await requested(
        api, team, fakes, team.admin, scope="group", group_id=group, format="pdf", oversight=True
    )
    for job in (whole, theirs):
        assert await build_export(app_sessions, fakes.storage, job) == "ready"
        assert (await status(api, team, team.admin, job))["download_url"] is not None

    await api.ok("PATCH", f"{team.path}/members/{team.admin.id}", team.owner, {"role": "member"})
    assert codes(
        await api.call("GET", f"{team.path}/reports/workspace", team.admin, oversight="true")
    ) == [(403, "forbidden")]
    for job in (whole, theirs):
        found = await status(api, team, team.admin, job)
        assert (found["status"], found["error_code"]) == ("failed", "access_lost")
        assert (found["download_url"], found["download_expires_at"]) == (None, None)

    # Promoted again, the file is theirs to download again.
    await api.ok("PATCH", f"{team.path}/members/{team.admin.id}", team.owner, {"role": "admin"})
    assert (await status(api, team, team.admin, whole))["download_url"] is not None


async def test_a_ready_group_export_has_no_link_after_leaving_the_group(
    api: Api, team: Team, fakes: Fakes, app_sessions: Sessions
) -> None:
    group = await create_group(api, team, team.member, "Weekend")
    await add(api, team, group, team.member, team.other)
    job = await requested(api, team, fakes, team.other, scope="group", group_id=group, format="csv")
    mine = await requested(api, team, fakes, team.other, scope="personal", format="csv")
    for built in (job, mine):
        assert await build_export(app_sessions, fakes.storage, built) == "ready"
    assert (await status(api, team, team.other, job))["download_url"] is not None

    left = await api.call("POST", f"{team.path}/groups/{group}/leave", team.other)
    assert left.status_code == 204, left.text
    found = await status(api, team, team.other, job)
    assert (found["status"], found["error_code"], found["download_url"]) == (
        "failed",
        "access_lost",
        None,
    )
    # Their personal export does not depend on the group.
    assert (await status(api, team, team.other, mine))["download_url"] is not None


@dataclass
class BrokenQueue:
    async def enqueue(self, job: ExportJob) -> None:
        raise ConnectionError("broker down")


async def test_an_export_whose_build_cannot_be_queued_fails_and_frees_its_slot(
    api: Api, team: Team, fakes: Fakes
) -> None:
    api.app.state.export_builds = BrokenQueue()
    ids = []
    for _ in range(3):
        response = await ask(api, team, team.member, scope="personal", format="csv")
        assert response.status_code == 202, response.text
        ids.append(response.json()["export_id"])
    for export_id in ids:
        found = await api.ok("GET", f"{team.path}/exports/{export_id}", team.member)
        assert (found["status"], found["error_code"]) == ("failed", "build_failed")
        assert found["download_url"] is None
    # None of them holds one of the three open slots.
    api.app.state.export_builds = fakes.queue
    await requested(api, team, fakes, team.member, scope="personal", format="csv")


async def test_a_csv_export_neutralises_text_that_looks_like_a_number(
    api: Api, team: Team, fakes: Fakes, app_sessions: Sessions
) -> None:
    numeric = await api.person("-5.00")
    await api.join(team.ws, team.owner, numeric, "member")
    group = await create_group(api, team, team.member, "Flat")
    await add(api, team, group, team.member, numeric)
    m = team.member
    await created(api, team, group, m, expense({m: "10.00"}, [m, numeric], "10.00", TODAY, FOOD))
    job = await requested(api, team, fakes, m, scope="group", group_id=group, format="csv")
    assert await build_export(app_sessions, fakes.storage, job) == "ready"
    people = table(csv_rows(fakes.storage.objects[key(team, job, "csv")].data), "People")
    # The name is quoted; the server-written amount -5.00 stays a number.
    assert ["'-5.00", "0.00", "5.00", "-5.00"] in people
    assert ["Member", "10.00", "5.00", "5.00"] in people


async def test_an_export_whose_report_runs_out_of_time_fails(
    api: Api,
    team: Team,
    fakes: Fakes,
    app_sessions: Sessions,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    job = await requested(api, team, fakes, team.member, scope="personal", format="csv")

    async def slow(session: Any, *args: Any, **kwargs: Any) -> Any:
        await session.execute(text("SELECT pg_sleep(2)"))
        raise AssertionError("the statement should have been cancelled")

    monkeypatch.setattr(report_queries, "STATEMENT_TIMEOUT_MS", 100)
    monkeypatch.setattr(report_queries, "my_paid_share", slow)
    assert await build_export(app_sessions, fakes.storage, job) == "failed"
    assert fakes.storage.objects == {}
    found = await status(api, team, team.member, job)
    assert (found["status"], found["error_code"]) == ("failed", "report_timeout")


async def test_reports_have_indexes_for_their_workspace_wide_reads(seed: AsyncEngine) -> None:
    async with seed.connect() as conn:
        rows = await conn.execute(
            text(
                "SELECT indexname, indexdef FROM pg_indexes WHERE schemaname = 'qrza'"
                " AND indexname IN ('ix_expenses_workspace_date',"
                " 'ix_settlements_payer_completed', 'ix_settlements_recipient_completed')"
            )
        )
        found = {row.indexname: row.indexdef for row in rows}
        assert (
            "(workspace_id, expense_date) WHERE (status = 'active'::text)"
            in (found["ix_expenses_workspace_date"])
        )
        assert (
            "(workspace_id, payer_user_id, completed_at)"
            in (found["ix_settlements_payer_completed"])
        )
        assert (
            "(workspace_id, recipient_user_id, completed_at)"
            in (found["ix_settlements_recipient_completed"])
        )
        await conn.execute(text("SET LOCAL enable_seqscan = off"))
        plan = (
            await conn.execute(
                text(
                    "EXPLAIN SELECT count(*) FROM qrza.expenses e WHERE e.workspace_id = :ws"
                    " AND e.status = 'active' AND e.expense_date BETWEEN :a AND :b"
                ),
                {"ws": uuid.uuid4(), "a": EARLIER, "b": TODAY},
            )
        ).scalars()
        assert "ix_expenses_workspace_date" in "\n".join(plan)
