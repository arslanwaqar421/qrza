"""The clean-up jobs (migration 0046) against the real database: each removes only
dead rows, only in the workspace in context, and a second run changes nothing."""

import os
import uuid
from dataclasses import dataclass
from datetime import timedelta

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncEngine

from qrza.core import cleanup
from qrza.core.cleanup import Swept, clean_up

from .helpers import Sessions, add_member, make_group, make_user, make_workspace, run
from .test_uploads_api import FakeStorage

pytestmark = pytest.mark.integration

# Ages, as intervals from now(); NOW for "just now", None for never.
OLD = timedelta(days=-31)
GONE = timedelta(minutes=-1)
LIVE = timedelta(days=1)
NOW = timedelta()


@dataclass(frozen=True)
class Tenant:
    ws: uuid.UUID
    owner: uuid.UUID
    ali: uuid.UUID
    group: uuid.UUID


@dataclass
class Rows:
    """Ids of what a tenant was seeded with: ``dead`` should go, ``kept`` stay."""

    dead_notes: list[uuid.UUID]
    kept_notes: list[uuid.UUID]
    dead_files: list[uuid.UUID]
    kept_files: list[uuid.UUID]
    dead_exports: list[uuid.UUID]
    kept_exports: list[uuid.UUID]
    dead_events: list[int]
    kept_events: list[int]
    expired_invitations: list[uuid.UUID]
    live_invitations: list[uuid.UUID]
    expired_group_invitations: list[uuid.UUID]


async def _tenant(app_sessions: Sessions, seed: AsyncEngine) -> Tenant:
    owner, ali = await make_user(app_sessions), await make_user(app_sessions)
    ws = await make_workspace(app_sessions, owner)
    await add_member(seed, ws, owner, ali, "member")
    group = await make_group(app_sessions, ws, owner)
    return Tenant(ws, owner, ali, group)


async def _seed(seed: AsyncEngine, t: Tenant) -> Rows:
    """Rows as time leaves them, written as the superuser with triggers off."""
    async with seed.begin() as conn:
        await conn.execute(text("SET LOCAL session_replication_role = replica"))

        async def note(read_at: timedelta | None, created_at: timedelta) -> uuid.UUID:
            return (
                await conn.execute(
                    text(
                        "INSERT INTO qrza.notifications (user_id, workspace_id, category, title,"
                        " body, read_at, created_at) VALUES (:u, :ws, 'role_changed', 't', 'b',"
                        " now() + CAST(:read AS interval), now() + CAST(:created AS interval))"
                        " RETURNING id"
                    ),
                    {"u": t.ali, "ws": t.ws, "read": read_at, "created": created_at},
                )
            ).scalar_one()

        async def file(status: str, window: timedelta) -> uuid.UUID:
            file_id = uuid.uuid4()
            await conn.execute(
                text(
                    "INSERT INTO qrza.files (id, workspace_id, uploader_id, purpose, content_type,"
                    " size_bytes, object_key, status, actual_size_bytes, upload_expires_at,"
                    " sha256) VALUES (:id, :ws, :u, 'expense_receipt', 'image/png', 100, :key,"
                    " :status, 100, now() + CAST(:window AS interval),"
                    " CASE WHEN :status = 'ready' THEN sha256('x') END)"
                ),
                {
                    "window": window,
                    "id": file_id,
                    "ws": t.ws,
                    "u": t.ali,
                    "key": f"ws/{t.ws}/{file_id}",
                    "status": status,
                },
            )
            return file_id

        async def export(status: str, expires: timedelta | None) -> uuid.UUID:
            export_id = uuid.uuid4()
            await conn.execute(
                text(
                    "INSERT INTO qrza.report_exports (id, workspace_id, requested_by, scope,"
                    " format, filters, status, object_key, size_bytes, error_code, expires_at)"
                    " VALUES (:id, :ws, :u, 'personal', 'csv', '{}', :status, :key, 10,"
                    " CASE WHEN :status = 'failed' THEN 'build_failed' END,"
                    " now() + CAST(:expires AS interval))"
                ),
                {
                    "expires": expires,
                    "id": export_id,
                    "ws": t.ws,
                    "u": t.ali,
                    "status": status,
                    "key": f"exports/ws/{t.ws}/{export_id}.csv",
                },
            )
            return export_id

        async def event(published_at: timedelta | None) -> int:
            return (
                await conn.execute(
                    text(
                        "INSERT INTO qrza.outbox_events (user_id, workspace_id, event_type,"
                        " aggregate_id, published_at, available_at) VALUES (:u, :ws,"
                        " 'notification.created', :agg, now() + CAST(:published AS interval),"
                        # Never ready, so the relay tests that drain the outbox skip it.
                        " now() + interval '100 years') RETURNING id"
                    ),
                    {"u": t.ali, "ws": t.ws, "agg": uuid.uuid4(), "published": published_at},
                )
            ).scalar_one()

        async def invitation(expires: timedelta) -> uuid.UUID:
            invitation_id = uuid.uuid4()
            await conn.execute(
                text(
                    "INSERT INTO qrza.workspace_invitations (id, workspace_id, kind, email,"
                    " token_hash, role, max_uses, expires_at, created_by) VALUES (:id, :ws,"
                    " 'email', :email, :hash, 'member', 1, now() + CAST(:expires AS interval), :by)"
                ),
                {
                    "expires": expires,
                    "id": invitation_id,
                    "ws": t.ws,
                    "email": f"{invitation_id}@example.com",
                    "hash": os.urandom(32),
                    "by": t.owner,
                },
            )
            return invitation_id

        async def group_invitation(expires: timedelta) -> uuid.UUID:
            invitation_id = uuid.uuid4()
            await conn.execute(
                text(
                    "INSERT INTO qrza.group_invitations (id, workspace_id, group_id,"
                    " invitee_email, token_hash, expires_at, created_by) VALUES (:id, :ws, :g,"
                    " :email, :hash, now() + CAST(:expires AS interval), :by)"
                ),
                {
                    "expires": expires,
                    "id": invitation_id,
                    "ws": t.ws,
                    "g": t.group,
                    "email": f"{invitation_id}@example.com",
                    "hash": os.urandom(32),
                    "by": t.owner,
                },
            )
            return invitation_id

        return Rows(
            dead_notes=[await note(NOW, OLD)],
            kept_notes=[await note(None, OLD), await note(NOW, NOW)],
            dead_files=[await file("pending", GONE)],
            kept_files=[await file("pending", LIVE), await file("ready", GONE)],
            dead_exports=[await export("ready", GONE)],
            kept_exports=[await export("ready", LIVE), await export("failed", None)],
            dead_events=[await event(timedelta(days=-4))],
            kept_events=[await event(NOW), await event(None)],
            expired_invitations=[await invitation(GONE)],
            live_invitations=[await invitation(LIVE)],
            expired_group_invitations=[await group_invitation(GONE)],
        )


async def _present(seed: AsyncEngine, table: str, ids: list[uuid.UUID] | list[int]) -> int:
    async with seed.connect() as conn:
        return (
            await conn.execute(
                text(f"SELECT count(*) FROM qrza.{table} WHERE id = ANY (:ids)"),  # noqa: S608
                {"ids": ids},
            )
        ).scalar_one()


async def _statuses(seed: AsyncEngine, table: str, ids: list[uuid.UUID]) -> list[str]:
    async with seed.connect() as conn:
        rows = await conn.execute(
            text(f"SELECT status FROM qrza.{table} WHERE id = ANY (:ids)"),  # noqa: S608
            {"ids": ids},
        )
        return [r.status for r in rows]


@pytest.fixture
async def tenants(app_sessions: Sessions, seed: AsyncEngine) -> tuple[Tenant, Tenant]:
    return await _tenant(app_sessions, seed), await _tenant(app_sessions, seed)


async def test_a_sweep_removes_only_dead_rows_of_its_own_workspace(
    app_sessions: Sessions, seed: AsyncEngine, tenants: tuple[Tenant, Tenant]
) -> None:
    mine, other = tenants
    rows, theirs = await _seed(seed, mine), await _seed(seed, other)

    swept, keys = await cleanup._sweep(app_sessions, mine.ws)

    assert swept == Swept(notifications=1, uploads=1, exports=1, outbox_events=1, invitations=2)
    [file_id], [export_id] = rows.dead_files, rows.dead_exports
    assert sorted(keys) == sorted(
        [f"uploads/ws/{mine.ws}/{file_id}", f"exports/ws/{mine.ws}/{export_id}.csv"]
    )
    assert await _present(seed, "notifications", rows.dead_notes) == 0
    assert await _present(seed, "notifications", rows.kept_notes) == 2
    assert await _present(seed, "files", rows.dead_files) == 0
    assert await _present(seed, "files", rows.kept_files) == 2
    assert await _present(seed, "report_exports", rows.dead_exports) == 0
    assert await _present(seed, "report_exports", rows.kept_exports) == 2
    assert await _present(seed, "outbox_events", rows.dead_events) == 0
    assert await _present(seed, "outbox_events", rows.kept_events) == 2
    assert await _statuses(seed, "workspace_invitations", rows.expired_invitations) == ["expired"]
    assert await _statuses(seed, "workspace_invitations", rows.live_invitations) == ["pending"]
    assert await _statuses(seed, "group_invitations", rows.expired_group_invitations) == ["expired"]

    # The other workspace is untouched.
    assert await _present(seed, "notifications", theirs.dead_notes) == 1
    assert await _present(seed, "files", theirs.dead_files) == 1
    assert await _present(seed, "report_exports", theirs.dead_exports) == 1
    assert await _present(seed, "outbox_events", theirs.dead_events) == 1
    assert await _statuses(seed, "workspace_invitations", theirs.expired_invitations) == ["pending"]
    assert await _statuses(seed, "group_invitations", theirs.expired_group_invitations) == [
        "pending"
    ]

    # Safe to run twice: nothing more goes.
    assert await cleanup._sweep(app_sessions, mine.ws) == (Swept(), [])


async def test_expiry_is_audited_as_the_system(
    app_sessions: Sessions, seed: AsyncEngine, tenants: tuple[Tenant, Tenant]
) -> None:
    mine = tenants[0]
    rows = await _seed(seed, mine)
    await cleanup._sweep(app_sessions, mine.ws)
    async with seed.connect() as conn:
        found = (
            await conn.execute(
                text(
                    "SELECT action, actor_type, actor_user_id FROM qrza.audit_events"
                    " WHERE entity_id = ANY (:ids) AND action LIKE '%expired' ORDER BY action"
                ),
                {"ids": rows.expired_invitations + rows.expired_group_invitations},
            )
        ).all()
    assert [tuple(r) for r in found] == [
        ("group_invitation.expired", "system", None),
        ("invitation.expired", "system", None),
    ]


async def test_clean_up_goes_through_every_workspace_and_deletes_the_objects(
    app_sessions: Sessions, seed: AsyncEngine, tenants: tuple[Tenant, Tenant]
) -> None:
    storage = FakeStorage()
    seeded = [(t, await _seed(seed, t)) for t in tenants]
    keys = []
    for t, rows in seeded:
        keys += [f"uploads/ws/{t.ws}/{rows.dead_files[0]}"]
        keys += [f"exports/ws/{t.ws}/{rows.dead_exports[0]}.csv"]
        keys += [f"exports/ws/{t.ws}/{rows.kept_exports[0]}.csv"]
    for key in keys:
        storage.put(key, b"x", None)

    swept = await clean_up(app_sessions, storage)

    assert swept.uploads >= 2 and swept.exports >= 2 and swept.invitations >= 4
    for t, rows in seeded:
        assert await _present(seed, "files", rows.dead_files) == 0
        assert await _present(seed, "report_exports", rows.dead_exports) == 0
        assert f"exports/ws/{t.ws}/{rows.kept_exports[0]}.csv" in storage.objects
        assert f"exports/ws/{t.ws}/{rows.dead_exports[0]}.csv" not in storage.objects
        assert f"uploads/ws/{t.ws}/{rows.dead_files[0]}" not in storage.objects


async def test_storage_that_fails_leaves_the_rows_deleted(
    app_sessions: Sessions, seed: AsyncEngine, tenants: tuple[Tenant, Tenant]
) -> None:
    mine = tenants[0]
    rows = await _seed(seed, mine)
    storage = FakeStorage(failing=True)
    await clean_up(app_sessions, storage)
    # The bucket's lifecycle rule expires what was left.
    assert await _present(seed, "files", rows.dead_files) == 0
    assert await _present(seed, "report_exports", rows.dead_exports) == 0


async def test_the_system_context_cannot_read_or_otherwise_change_invitations(
    app_sessions: Sessions, seed: AsyncEngine, tenants: tuple[Tenant, Tenant]
) -> None:
    mine = tenants[0]
    rows = await _seed(seed, mine)
    for table in ("workspace_invitations", "group_invitations"):
        [(count,)] = await run(app_sessions, f"SELECT count(*) FROM {table}", workspace=mine.ws)  # noqa: S608
        assert count == 0
    with pytest.raises(DBAPIError, match=r"not allowed to change|row-level security"):
        await run(
            app_sessions, "UPDATE workspace_invitations SET status = 'revoked'", workspace=mine.ws
        )
    assert await _statuses(seed, "workspace_invitations", rows.expired_invitations) == ["pending"]


async def test_a_user_cannot_expire_invitations_through_the_job(
    app_sessions: Sessions, seed: AsyncEngine, tenants: tuple[Tenant, Tenant]
) -> None:
    mine = tenants[0]
    rows = await _seed(seed, mine)
    [(changed,)] = await run(
        app_sessions, "SELECT app.expire_invitations()", user=mine.ali, workspace=mine.ws
    )
    assert changed == 0
    assert await _statuses(seed, "workspace_invitations", rows.expired_invitations) == ["pending"]


async def test_the_guard_still_refuses_expiring_a_live_invitation(
    app_sessions: Sessions, seed: AsyncEngine, tenants: tuple[Tenant, Tenant]
) -> None:
    mine = tenants[0]
    rows = await _seed(seed, mine)
    with pytest.raises(DBAPIError, match="not allowed to change this invitation"):
        await run(
            app_sessions,
            "UPDATE workspace_invitations SET status = 'expired' WHERE id = :id",
            user=mine.owner,
            workspace=mine.ws,
            id=rows.live_invitations[0],
        )


async def test_notifications_and_events_of_no_workspace_are_cleaned_too(
    app_sessions: Sessions, seed: AsyncEngine
) -> None:
    """Security notices belong to no workspace: the job's last pass takes them."""
    me = await make_user(app_sessions)
    async with seed.begin() as conn:
        await conn.execute(text("SET LOCAL session_replication_role = replica"))
        notes = [
            (
                await conn.execute(
                    text(
                        "INSERT INTO qrza.notifications (user_id, category, title, body,"
                        " read_at, created_at) VALUES (:u, 'security', 't', 'b',"
                        " now() + CAST(:read AS interval), now() + CAST(:created AS interval))"
                        " RETURNING id"
                    ),
                    {"u": me, "read": read, "created": created},
                )
            ).scalar_one()
            for read, created in ((NOW, OLD), (None, OLD))
        ]
        events = [
            (
                await conn.execute(
                    text(
                        "INSERT INTO qrza.outbox_events (user_id, event_type, aggregate_id,"
                        " published_at, available_at) VALUES (:u, 'notification.created',"
                        " :agg, now() + CAST(:published AS interval),"
                        " now() + interval '100 years') RETURNING id"
                    ),
                    {"u": me, "agg": note, "published": published},
                )
            ).scalar_one()
            for note, published in zip(notes, (timedelta(days=-4), NOW), strict=True)
        ]

    swept = await clean_up(app_sessions, FakeStorage())

    assert swept.notifications >= 1 and swept.outbox_events >= 1
    assert await _present(seed, "notifications", notes[:1]) == 0
    assert await _present(seed, "notifications", notes[1:]) == 1  # unread: kept
    assert await _present(seed, "outbox_events", events[:1]) == 0
    assert await _present(seed, "outbox_events", events[1:]) == 1  # recent: kept
