"""Row-level security and the guard on qrza.expense_comments, as qrza_app (migration 0021)."""

import uuid
from dataclasses import dataclass
from typing import Any

import pytest
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncEngine

from qrza.core.db import sqlstate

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

DENIED, CHECK, MISSING = "42501", "23514", "P0002"
POST = (
    "INSERT INTO expense_comments (workspace_id, expense_id, author_id, parent_id, body)"
    " VALUES (:ws, :e, :author, :parent, 'Hello') RETURNING id, author_id"
)


@dataclass
class World:
    ws: uuid.UUID
    owner: uuid.UUID  # paid
    ali: uuid.UUID  # shares it
    dina: uuid.UUID  # in the group, not on the expense
    vic: uuid.UUID  # a viewer in the group, on the expense
    expense: uuid.UUID


@pytest.fixture
async def world(app_sessions: Sessions, seed: AsyncEngine) -> World:
    owner, ali, dina, vic = [await make_user(app_sessions) for _ in range(4)]
    ws = await make_workspace(app_sessions, owner)
    for who, role in ((ali, "member"), (dina, "member"), (vic, "viewer")):
        await add_member(seed, ws, owner, who, role)
    group = await make_group(app_sessions, ws, owner)
    for who in (ali, dina, vic):
        await add_participant(app_sessions, owner, ws, group, who)

    @dataclass
    class Scope:
        ws: uuid.UUID
        group: uuid.UUID

    draft = Draft(
        amount="300.00",
        payers={owner: "300.00"},
        shares={owner: "100.00", ali: "100.00", vic: "100.00"},
        debts=[(ali, owner, "100.00"), (vic, owner, "100.00")],
    )
    expense = await post_expense(app_sessions, Scope(ws, group), owner, draft)
    return World(ws, owner, ali, dina, vic, expense)


async def post(
    sessions: Sessions, w: World, who: uuid.UUID, *, author: uuid.UUID | None = None, **p: Any
) -> Any:
    [row] = await run(
        sessions,
        POST,
        user=who,
        workspace=w.ws,
        ws=w.ws,
        e=w.expense,
        author=author or who,
        parent=p.get("parent"),
    )
    return row


async def refused(sessions: Sessions, sql: str, who: uuid.UUID, w: World, **p: Any) -> str:
    with pytest.raises(DBAPIError) as caught:
        await run(sessions, sql, user=who, workspace=w.ws, **p)
    return sqlstate(caught.value) or ""


async def test_a_comment_is_always_the_callers_own(app_sessions: Sessions, world: World) -> None:
    row = await post(app_sessions, world, world.ali, author=world.owner)
    assert row.author_id == world.ali


async def test_only_people_on_the_expense_who_can_write_post(
    app_sessions: Sessions, world: World
) -> None:
    params = {"ws": world.ws, "e": world.expense, "parent": None}
    for who in (world.dina, world.vic):
        assert await refused(app_sessions, POST, who, world, author=who, **params) == DENIED
    outsider = await make_user(app_sessions)
    assert await refused(app_sessions, POST, outsider, world, author=outsider, **params) in (
        DENIED,
        MISSING,
    )


async def test_only_the_author_edits_and_never_after_deleting(
    app_sessions: Sessions, world: World
) -> None:
    mine = (await post(app_sessions, world, world.ali)).id
    edit = "UPDATE expense_comments SET body = 'Changed' WHERE id = :c RETURNING edited_at"
    assert await run(app_sessions, edit, world.owner, world.ws, oversight=True, c=mine) == []
    [edited] = await run(app_sessions, edit, world.ali, world.ws, c=mine)
    assert edited.edited_at is not None

    moved = "UPDATE expense_comments SET author_id = :me WHERE id = :c"
    assert await refused(app_sessions, moved, world.owner, world, me=world.owner, c=mine) == (
        DENIED
    )

    delete = (
        "UPDATE expense_comments SET deleted_at = now() WHERE id = :c RETURNING body, deleted_at"
    )
    [gone] = await run(app_sessions, delete, world.ali, world.ws, c=mine)
    assert gone.body is None and gone.deleted_at is not None
    undelete = "UPDATE expense_comments SET deleted_at = NULL, body = 'Back' WHERE id = :c"
    assert await refused(app_sessions, undelete, world.ali, world, c=mine) == CHECK
    assert await refused(app_sessions, edit, world.ali, world, c=mine) == CHECK


async def test_replies_go_one_level_deep_on_the_same_expense(
    app_sessions: Sessions, world: World
) -> None:
    top = (await post(app_sessions, world, world.ali)).id
    reply = (await post(app_sessions, world, world.owner, parent=top)).id
    params = {"ws": world.ws, "e": world.expense, "author": world.ali}
    assert await refused(app_sessions, POST, world.ali, world, parent=reply, **params) == CHECK
    assert await refused(app_sessions, POST, world.ali, world, parent=uuid.uuid4(), **params) == (
        MISSING
    )


async def test_comments_of_another_workspace_are_unseen(
    app_sessions: Sessions, world: World
) -> None:
    await post(app_sessions, world, world.ali)
    other = await make_user(app_sessions)
    elsewhere = await make_workspace(app_sessions, other)
    sql = "SELECT count(*) AS n FROM expense_comments"
    for who, space in ((world.ali, elsewhere), (other, world.ws), (other, elsewhere)):
        [row] = await run(app_sessions, sql, who, space, oversight=True)
        assert row.n == 0
    [own] = await run(app_sessions, sql, world.dina, world.ws)
    assert own.n == 1
