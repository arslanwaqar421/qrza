"""Row-level security and the guard on qrza.files, as qrza_app (migration 0019)."""

import uuid
from typing import Any

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncEngine

from qrza.core.db import TenantContext, sqlstate, tenant_session

from .helpers import Sessions, add_member, make_user, make_workspace, run

pytestmark = pytest.mark.integration

DENIED, CHECK = "42501", "23514"
INSERT = (
    "INSERT INTO files (workspace_id, purpose, content_type, size_bytes)"
    " VALUES (:ws, 'expense_receipt', 'image/png', 100) RETURNING id"
)


async def new_file(sessions: Sessions, user: uuid.UUID, ws: uuid.UUID) -> uuid.UUID:
    [row] = await run(sessions, INSERT, user=user, workspace=ws, ws=ws)
    return uuid.UUID(str(row.id))


async def refused(
    sessions: Sessions, sql: str, who: uuid.UUID, space: uuid.UUID, **params: Any
) -> str:
    with pytest.raises(DBAPIError) as caught:
        await run(sessions, sql, user=who, workspace=space, **params)
    return sqlstate(caught.value) or ""


@pytest.fixture
async def world(app_sessions: Sessions, seed: AsyncEngine) -> dict[str, uuid.UUID]:
    owner, ali, sara, vic = [await make_user(app_sessions) for _ in range(4)]
    ws = await make_workspace(app_sessions, owner)
    await add_member(seed, ws, owner, ali, "member")
    await add_member(seed, ws, owner, sara, "member")
    await add_member(seed, ws, owner, vic, "viewer")
    return {"ws": ws, "owner": owner, "ali": ali, "sara": sara, "vic": vic}


async def test_the_server_sets_uploader_key_status_and_window(
    app_sessions: Sessions, world: dict[str, uuid.UUID]
) -> None:
    ws, ali, sara = world["ws"], world["ali"], world["sara"]
    [row] = await run(
        app_sessions,
        "INSERT INTO files (id, workspace_id, uploader_id, purpose, content_type, size_bytes,"
        " object_key, status, upload_expires_at, completed_at, checked_at, actual_size_bytes)"
        " VALUES (gen_random_uuid(), :ws, :sara, 'settlement_proof', 'image/jpeg', 100,"
        " 'ws/elsewhere/evil', 'ready', now() + interval '1 year', now(), now(), 100)"
        " RETURNING id, uploader_id, object_key, status, completed_at, checked_at,"
        " actual_size_bytes, upload_expires_at - created_at AS window",
        user=ali,
        workspace=ws,
        ws=ws,
        sara=sara,
    )
    assert row.uploader_id == ali
    assert row.object_key == f"ws/{ws}/{row.id}"
    assert (row.status, row.completed_at, row.checked_at, row.actual_size_bytes) == (
        "pending",
        None,
        None,
        None,
    )
    assert row.window.total_seconds() == 300


async def test_viewers_and_outsiders_cannot_insert(
    app_sessions: Sessions, world: dict[str, uuid.UUID]
) -> None:
    ws = world["ws"]
    stranger = await make_user(app_sessions)
    for who in (world["vic"], stranger):
        assert await refused(app_sessions, INSERT, who, ws, ws=ws) == DENIED


async def test_others_neither_see_nor_change_a_users_files(
    app_sessions: Sessions, world: dict[str, uuid.UUID]
) -> None:
    ws, ali = world["ws"], world["ali"]
    file_id = await new_file(app_sessions, ali, ws)
    for who in (world["sara"], world["owner"], world["vic"]):
        for oversight in (False, True):
            seen = await run(
                app_sessions,
                "SELECT id FROM files WHERE id = :id",
                user=who,
                workspace=ws,
                oversight=oversight,
                id=file_id,
            )
            assert seen == []
        changed = await run(
            app_sessions,
            "UPDATE files SET status = 'uploaded' WHERE id = :id RETURNING id",
            user=who,
            workspace=ws,
            id=file_id,
        )
        assert changed == []
    # Ali sees it only with that workspace in context.
    assert await run(app_sessions, "SELECT id FROM files", user=ali) == []
    assert len(await run(app_sessions, "SELECT id FROM files", user=ali, workspace=ws)) == 1


async def test_a_client_cannot_mark_a_file_checked(
    app_sessions: Sessions, world: dict[str, uuid.UUID]
) -> None:
    ws, ali = world["ws"], world["ali"]
    file_id = await new_file(app_sessions, ali, ws)
    ready = (
        "UPDATE files SET status = 'ready', actual_size_bytes = 100,"
        " sha256 = sha256('x') WHERE id = :id"
    )
    assert await refused(app_sessions, ready, ali, ws, id=file_id) == DENIED
    await run(
        app_sessions,
        "UPDATE files SET status = 'uploaded' WHERE id = :id",
        user=ali,
        workspace=ws,
        id=file_id,
    )
    for status in ("ready", "quarantined", "pending"):
        sql = f"UPDATE files SET status = '{status}' WHERE id = :id"  # noqa: S608
        assert await refused(app_sessions, sql, ali, ws, id=file_id) == DENIED
    # Without the worker's marker the move is refused; with it, only from uploaded.
    async with tenant_session(app_sessions, TenantContext(ali, ws)) as s:
        await s.execute(text("SELECT set_config('app.file_check', 'on', true)"))
        await s.execute(text(ready), {"id": file_id})
    [row] = await run(
        app_sessions,
        "SELECT status, checked_at FROM files WHERE id = :id",
        user=ali,
        workspace=ws,
        id=file_id,
    )
    assert row.status == "ready" and row.checked_at is not None
    with pytest.raises(DBAPIError) as caught:
        async with tenant_session(app_sessions, TenantContext(ali, ws)) as s:
            await s.execute(text("SELECT set_config('app.file_check', 'on', true)"))
            await s.execute(
                text("UPDATE files SET status = 'quarantined' WHERE id = :id"), {"id": file_id}
            )
    assert sqlstate(caught.value) == DENIED


async def test_the_marker_cannot_skip_the_upload(
    app_sessions: Sessions, world: dict[str, uuid.UUID]
) -> None:
    ws, ali = world["ws"], world["ali"]
    file_id = await new_file(app_sessions, ali, ws)
    with pytest.raises(DBAPIError) as caught:
        async with tenant_session(app_sessions, TenantContext(ali, ws)) as s:
            await s.execute(text("SELECT set_config('app.file_check', 'on', true)"))
            await s.execute(
                text(
                    "UPDATE files SET status = 'ready', actual_size_bytes = 1,"
                    " sha256 = sha256('x') WHERE id = :id"
                ),
                {"id": file_id},
            )
    assert sqlstate(caught.value) == DENIED


@pytest.mark.parametrize(
    "change",
    ["size_bytes = 5", "content_type = 'image/jpeg'", "object_key = 'x'", "uploader_id = :me"],
)
async def test_declared_values_cannot_be_rewritten(
    app_sessions: Sessions, world: dict[str, uuid.UUID], change: str
) -> None:
    ws, ali = world["ws"], world["ali"]
    file_id = await new_file(app_sessions, ali, ws)
    sql = f"UPDATE files SET {change} WHERE id = :id"  # noqa: S608
    assert await refused(app_sessions, sql, ali, ws, id=file_id, me=ali) == DENIED


async def test_an_expired_upload_cannot_be_completed(
    app_sessions: Sessions, seed: AsyncEngine, world: dict[str, uuid.UUID]
) -> None:
    ws, ali = world["ws"], world["ali"]
    file_id = await new_file(app_sessions, ali, ws)
    async with seed.begin() as conn:
        await conn.execute(text("SET LOCAL session_replication_role = replica"))
        await conn.execute(
            text(
                "UPDATE qrza.files SET upload_expires_at = now() - interval '1 second'"
                " WHERE id = :id"
            ),
            {"id": file_id},
        )
    sql = "UPDATE files SET status = 'uploaded' WHERE id = :id"
    assert await refused(app_sessions, sql, ali, ws, id=file_id) == CHECK


async def test_no_file_is_inserted_in_an_archived_workspace(
    app_sessions: Sessions, world: dict[str, uuid.UUID]
) -> None:
    ws, owner, ali = world["ws"], world["owner"], world["ali"]
    await run(
        app_sessions,
        "UPDATE workspaces SET status = 'archived', archived_at = now() WHERE id = :ws",
        user=owner,
        workspace=ws,
        ws=ws,
    )
    for who in (owner, ali):
        assert await refused(app_sessions, INSERT, who, ws, ws=ws) == DENIED


QUOTA = "SELECT app.workspace_file_bytes() AS used"


async def used(sessions: Sessions, who: uuid.UUID, ws: uuid.UUID | None) -> int:
    [row] = await run(sessions, QUOTA, user=who, workspace=ws)
    return int(row.used)


async def test_the_workspace_total_counts_every_uploaders_live_files(
    app_sessions: Sessions, seed: AsyncEngine, world: dict[str, uuid.UUID]
) -> None:
    ws, ali, sara = world["ws"], world["ali"], world["sara"]
    elsewhere = await make_workspace(app_sessions, ali)
    await new_file(app_sessions, ali, elsewhere)  # another workspace: not counted
    await new_file(app_sessions, ali, ws)  # pending, window open
    ready = await new_file(app_sessions, sara, ws)
    quarantined = await new_file(app_sessions, sara, ws)
    expired = await new_file(app_sessions, ali, ws)
    async with seed.begin() as conn:
        await conn.execute(text("SET LOCAL session_replication_role = replica"))
        await conn.execute(
            text(
                "UPDATE qrza.files SET status = 'ready', actual_size_bytes = 60,"
                " sha256 = sha256('x') WHERE id = :ready"
            ),
            {"ready": ready},
        )
        await conn.execute(
            text("UPDATE qrza.files SET status = 'quarantined' WHERE id = :id"),
            {"id": quarantined},
        )
        await conn.execute(
            text(
                "UPDATE qrza.files SET upload_expires_at = now() - interval '1 second'"
                " WHERE id = :id"
            ),
            {"id": expired},
        )
    # 100 declared bytes pending, 60 ready; RLS would show each of them only their own.
    for who in (ali, sara, world["owner"]):
        assert await used(app_sessions, who, ws) == 160
    # Viewers, outsiders and callers with no workspace in context learn nothing.
    stranger = await make_user(app_sessions)
    assert await used(app_sessions, world["vic"], ws) == 0
    assert await used(app_sessions, stranger, ws) == 0
    assert await used(app_sessions, ali, None) == 0
