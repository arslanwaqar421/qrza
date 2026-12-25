"""Comments on expenses through the API, against the real database."""

import uuid
from typing import Any

import httpx2
import pytest
from sqlalchemy.ext.asyncio import AsyncEngine

from qrza.modules.comments.api import routes

from .test_expenses_api import body, post, trip
from .test_group_invitations_api import answer, api, invited_token
from .test_groups_api import Api, Person, Team, add, codes, create_group, team
from .test_notifications_api import inbox
from .test_workspaces_api import verify

pytestmark = pytest.mark.integration

__all__ = ["api", "team"]  # fixtures used by name

NO_STORE = "private, no-store"


async def expense(api: Api, team: Team, group: str, who: Person, json: dict[str, Any]) -> str:
    created = await post(api, team, group, who, json)
    assert created.status_code == 201, created.text
    return str(created.json()["id"])


def thread(team: Team, expense_id: str) -> str:
    return f"{team.path}/expenses/{expense_id}/comments"


async def say(
    api: Api, team: Team, who: Person, expense_id: str, text: str = "Paid in cash", **extra: Any
) -> httpx2.Response:
    return await api.call("POST", thread(team, expense_id), who, {"body": text, **extra})


async def said(api: Api, team: Team, who: Person, expense_id: str, **extra: Any) -> str:
    made = await say(api, team, who, expense_id, **extra)
    assert made.status_code == 201, made.text
    return str(made.json()["id"])


async def edit(api: Api, team: Team, who: Person, comment_id: str, text: str) -> httpx2.Response:
    return await api.call("PATCH", f"{team.path}/comments/{comment_id}", who, {"body": text})


async def delete(api: Api, team: Team, who: Person, comment_id: str) -> httpx2.Response:
    return await api.call("DELETE", f"{team.path}/comments/{comment_id}", who)


async def read(api: Api, team: Team, who: Person, expense_id: str, **params: Any) -> Any:
    response = await api.call("GET", thread(team, expense_id), who, **params)
    assert response.status_code == 200, response.text
    assert response.headers["cache-control"] == NO_STORE
    return response.json()


async def shared(api: Api, team: Team) -> tuple[str, str]:
    """The member pays for the member and other in the trip (owner, member, other)."""
    group = await trip(api, team)
    return group, await expense(
        api, team, group, team.member, body(team.member, team.member, team.other)
    )


async def test_people_on_the_expense_comment_and_the_group_reads(api: Api, team: Team) -> None:
    _, spent = await shared(api, team)
    made = await say(api, team, team.member, spent, "  Paid\r\nin cash  ")
    assert made.status_code == 201, made.text
    assert made.headers["cache-control"] == NO_STORE
    first = made.json()
    assert set(first) == {
        "id",
        "expense_id",
        "parent_id",
        "author",
        "body",
        "deleted",
        "created_at",
        "edited_at",
    }
    assert first["body"] == "Paid\nin cash"
    assert first["author"] == {
        "id": str(team.member.id),
        "display_name": "Member",
        "avatar_id": None,
    }
    assert (first["expense_id"], first["parent_id"], first["deleted"]) == (spent, None, False)
    assert first["edited_at"] is None
    reply = await said(api, team, team.other, spent, parent_id=first["id"])

    # The owner is in the group but not on the expense: reads, cannot post.
    page = await read(api, team, team.owner, spent)
    assert [c["id"] for c in page["data"]] == [first["id"], reply]
    assert page["data"][1]["parent_id"] == first["id"]
    assert page["next_cursor"] is None
    assert codes(await say(api, team, team.owner, spent)) == [(403, "forbidden")]
    # Paging, oldest first.
    one = await read(api, team, team.member, spent, limit=1)
    two = await read(api, team, team.member, spent, limit=1, cursor=one["next_cursor"])
    assert [c["id"] for c in one["data"] + two["data"]] == [first["id"], reply]
    assert two["next_cursor"] is None

    # Not in the group: not found, unless an Owner or Admin asks for oversight.
    missing = await api.call("GET", thread(team, spent), team.admin)
    assert codes(missing) == [(404, "expense_not_found")]
    assert codes(await say(api, team, team.admin, spent)) == [(404, "expense_not_found")]
    overseen = await read(api, team, team.admin, spent, oversight="true")
    assert len(overseen["data"]) == 2
    refused = await api.call("GET", thread(team, spent), team.viewer, oversight="true")
    assert codes(refused) == [(403, "forbidden")]
    outsider = await api.call("GET", thread(team, spent), team.outsider)
    assert codes(outsider) == [(404, "not_found")]
    unknown = await api.call("GET", thread(team, str(uuid.uuid4())), team.member)
    assert codes(unknown) == [(404, "expense_not_found")]


async def test_a_viewer_on_the_expense_reads_but_cannot_post(api: Api, team: Team) -> None:
    group = await trip(api, team)
    await add(api, team, group, team.owner, team.viewer)
    spent = await expense(api, team, group, team.member, body(team.member, team.viewer))
    assert codes(await say(api, team, team.viewer, spent)) == [(403, "forbidden")]
    await said(api, team, team.member, spent)
    assert len((await read(api, team, team.viewer, spent))["data"]) == 1


async def test_bodies_are_cleaned_and_bounded(api: Api, team: Team) -> None:
    _, spent = await shared(api, team)
    bad = {
        "blank": await say(api, team, team.member, spent, " \n "),
        "long": await say(api, team, team.member, spent, "x" * 2001),
        "control": await say(api, team, team.member, spent, "a\x00b"),
        "bidi": await say(api, team, team.member, spent, "a\u202eb"),
        "extra": await say(api, team, team.member, spent, x=1),
        "parent": await say(api, team, team.member, spent, parent_id="nope"),
    }
    assert {k: codes(r)[0] for k, r in bad.items()} == dict.fromkeys(
        bad, (422, "validation_failed")
    )
    assert (await say(api, team, team.member, spent, "x" * 2000)).status_code == 201


async def test_replies_go_one_level_deep_on_the_same_expense(api: Api, team: Team) -> None:
    group, spent = await shared(api, team)
    other_expense = await expense(
        api, team, group, team.member, body(team.member, team.member, team.other)
    )
    top = await said(api, team, team.member, spent)
    reply = await said(api, team, team.other, spent, parent_id=top)
    elsewhere = await said(api, team, team.member, other_expense)

    refusals = {
        "reply to reply": await say(api, team, team.member, spent, parent_id=reply),
        "other expense": await say(api, team, team.member, spent, parent_id=elsewhere),
        "unknown": await say(api, team, team.member, spent, parent_id=str(uuid.uuid4())),
    }
    assert {k: codes(r)[0] for k, r in refusals.items()} == dict.fromkeys(
        refusals, (422, "invalid_parent")
    )
    assert (await delete(api, team, team.member, top)).status_code == 204
    late = await say(api, team, team.other, spent, parent_id=top)
    assert codes(late) == [(409, "comment_deleted")]


async def test_only_the_author_edits_or_deletes(api: Api, team: Team) -> None:
    _, spent = await shared(api, team)
    top = await said(api, team, team.member, spent)
    reply = await said(api, team, team.other, spent, parent_id=top)

    assert codes(await edit(api, team, team.other, top, "Mine now")) == [(403, "forbidden")]
    assert codes(await delete(api, team, team.owner, top)) == [(403, "forbidden")]
    assert codes(await edit(api, team, team.admin, top, "Hi")) == [(404, "comment_not_found")]
    assert codes(await delete(api, team, team.outsider, top)) == [(404, "not_found")]
    missing = await edit(api, team, team.member, str(uuid.uuid4()), "Hi")
    assert codes(missing) == [(404, "comment_not_found")]

    changed = await edit(api, team, team.member, top, " Paid by card ")
    assert changed.status_code == 200, changed.text
    assert changed.headers["cache-control"] == NO_STORE
    assert changed.json()["body"] == "Paid by card"
    assert changed.json()["edited_at"] is not None

    gone = await delete(api, team, team.member, top)
    assert gone.status_code == 204, gone.text
    assert gone.headers["cache-control"] == NO_STORE
    items = (await read(api, team, team.other, spent))["data"]
    assert [(c["id"], c["body"], c["deleted"]) for c in items] == [
        (top, None, True),
        (reply, "Paid in cash", False),
    ]
    # The placeholder names no author; the author gets 409, not 403, from now on.
    assert items[0]["author"] is None
    assert items[1]["author"]["id"] == str(team.other.id)
    assert codes(await edit(api, team, team.member, top, "Back")) == [(409, "comment_deleted")]
    assert codes(await delete(api, team, team.member, top)) == [(409, "comment_deleted")]


async def test_reversed_expenses_and_archived_groups_take_no_new_text(api: Api, team: Team) -> None:
    _, spent = await shared(api, team)
    kept = await said(api, team, team.member, spent)
    other = await said(api, team, team.other, spent)
    path = f"/api/v1{team.path}/expenses/{spent}/reverse"
    headers = {**team.member.headers, "If-Match": '"1"'}
    reversed_ = await api.http.post(path, json={"reason": "Duplicate"}, headers=headers)
    assert reversed_.status_code == 200, reversed_.text

    assert len((await read(api, team, team.other, spent))["data"]) == 2
    assert codes(await say(api, team, team.member, spent)) == [(409, "expense_reversed")]
    assert codes(await edit(api, team, team.member, kept, "Hi")) == [(409, "expense_reversed")]
    # Deleting one's own words stays possible.
    assert (await delete(api, team, team.other, other)).status_code == 204

    solo = await create_group(api, team, team.member, "Solo")
    alone = await expense(api, team, solo, team.member, body(team.member, team.member))
    note = await said(api, team, team.member, alone)
    await api.ok("POST", f"{team.path}/groups/{solo}/archive", team.member)
    assert codes(await say(api, team, team.member, alone)) == [(409, "group_archived")]
    assert codes(await edit(api, team, team.member, note, "Hi")) == [(409, "group_archived")]
    # Archived is read-only: deleting is refused too, and the comment stays.
    assert codes(await delete(api, team, team.member, note)) == [(409, "group_archived")]
    [kept_note] = (await read(api, team, team.member, alone))["data"]
    assert (kept_note["id"], kept_note["body"]) == (note, "Paid in cash")


async def test_an_archived_workspace_takes_no_comment_change(api: Api, team: Team) -> None:
    mine = (await api.ok("POST", "/workspaces", team.member, {"name": "Mine"}))["id"]
    me = team.member
    elsewhere = Team(mine, me, me, me, me, me, team.outsider)
    solo = await create_group(api, elsewhere, me, "Solo")
    spent = await expense(api, elsewhere, solo, me, body(me, me))
    note = await said(api, elsewhere, me, spent)
    await api.ok("POST", f"/workspaces/{mine}/archive", me)

    assert codes(await edit(api, elsewhere, me, note, "Hi")) == [(409, "group_archived")]
    assert codes(await delete(api, elsewhere, me, note)) == [(409, "group_archived")]
    [kept] = (await read(api, elsewhere, me, spent))["data"]
    assert (kept["id"], kept["body"]) == (note, "Paid in cash")


async def test_comments_of_another_workspace_are_not_found(api: Api, team: Team) -> None:
    _, spent = await shared(api, team)
    here = await said(api, team, team.member, spent)
    mine = (await api.ok("POST", "/workspaces", team.member, {"name": "Mine"}))["id"]
    me = team.member
    elsewhere = Team(mine, me, me, me, me, me, team.outsider)
    solo = await create_group(api, elsewhere, me, "Solo")
    there = await expense(api, elsewhere, solo, me, body(me, me))

    assert codes(await say(api, elsewhere, me, spent)) == [(404, "expense_not_found")]
    assert codes(await say(api, team, me, there)) == [(404, "expense_not_found")]
    assert codes(await edit(api, elsewhere, me, here, "Hi")) == [(404, "comment_not_found")]
    assert codes(await delete(api, elsewhere, me, here)) == [(404, "comment_not_found")]
    assert (await read(api, elsewhere, me, there))["data"] == []


async def test_a_comment_notifies_the_creator_and_the_people_on_the_expense(
    api: Api, team: Team
) -> None:
    group = await trip(api, team)
    await add(api, team, group, team.owner, team.admin)
    # The owner records it; the member paid and shares it with other.
    spent = await expense(api, team, group, team.owner, body(team.member, team.member, team.other))
    top = await said(api, team, team.other, spent)

    def comments(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
        return [n for n in items if n["category"] == "comment"]

    for who in (team.owner, team.member):
        [note] = comments(await inbox(api, who))
        assert (note["title"], note["body"]) == ("New comment", 'Other commented on "Groceries"')
        assert (note["entity_type"], note["entity_id"]) == ("expense", spent)
        assert note["data"]["comment_id"] == top
        assert "Paid in cash" not in str(note)
    # Not the author, and nobody in the group who is not on the expense.
    assert comments(await inbox(api, team.other)) == []
    assert comments(await inbox(api, team.admin)) == []
    # Edits and deletes tell nobody.
    await edit(api, team, team.other, top, "Changed")
    await delete(api, team, team.other, top)
    assert len(comments(await inbox(api, team.member))) == 1


async def test_posting_and_changing_are_rate_limited_per_user(
    api: Api, team: Team, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, spent = await shared(api, team)
    monkeypatch.setattr(routes, "POSTS_PER_MINUTE", 1)
    monkeypatch.setattr(routes, "CHANGES_PER_MINUTE", 1)
    top = await said(api, team, team.member, spent)
    assert (await say(api, team, team.member, spent)).status_code == 429
    assert (await say(api, team, team.other, spent)).status_code == 201
    assert (await edit(api, team, team.member, top, "One")).status_code == 200
    assert (await delete(api, team, team.member, top)).status_code == 429


async def test_posting_is_rate_limited_per_user_and_expense(
    api: Api, team: Team, monkeypatch: pytest.MonkeyPatch
) -> None:
    group, spent = await shared(api, team)
    elsewhere = await expense(
        api, team, group, team.member, body(team.member, team.member, team.other)
    )
    assert routes.POSTS_PER_MINUTE == 10
    assert routes.POSTS_PER_EXPENSE_PER_MINUTE == 5
    monkeypatch.setattr(routes, "POSTS_PER_EXPENSE_PER_MINUTE", 2)
    for _ in range(2):
        await said(api, team, team.member, spent)
    assert (await say(api, team, team.member, spent)).status_code == 429
    # Another expense, or someone else on the same one, is counted apart.
    assert (await say(api, team, team.member, elsewhere)).status_code == 201
    assert (await say(api, team, team.other, spent)).status_code == 201


async def test_an_external_participant_on_the_expense_comments(
    api: Api, team: Team, seed: AsyncEngine
) -> None:
    group = await create_group(api, team, team.member)
    await verify(seed, team.outsider)
    token = await invited_token(api, team, group, team.member, team.outsider)
    assert (await answer(api, "accept", team.outsider, token)).status_code == 200
    spent = await expense(api, team, group, team.member, body(team.member, team.outsider))
    apart = await expense(api, team, group, team.member, body(team.member, team.member))
    top = await said(api, team, team.member, spent)

    reply = await say(api, team, team.outsider, spent, "Thanks", parent_id=top)
    assert reply.status_code == 201, reply.text
    items = (await read(api, team, team.outsider, spent))["data"]
    assert [c["author"]["display_name"] for c in items] == ["Member", "Outsider"]
    theirs = reply.json()["id"]
    assert (await edit(api, team, team.outsider, theirs, "Thank you")).status_code == 200
    assert codes(await edit(api, team, team.outsider, top, "Hi")) == [(403, "forbidden")]
    assert (await delete(api, team, team.outsider, theirs)).status_code == 204
    # In the group but not on that expense.
    assert codes(await say(api, team, team.outsider, apart)) == [(403, "forbidden")]
    [note] = [n for n in await inbox(api, team.outsider) if n["category"] == "comment"]
    assert note["entity_id"] == spent


async def test_an_external_participant_removed_from_the_group_sees_none_of_its_notes(
    api: Api, team: Team, seed: AsyncEngine
) -> None:
    group = await create_group(api, team, team.member)
    await verify(seed, team.outsider)
    token = await invited_token(api, team, group, team.member, team.outsider)
    assert (await answer(api, "accept", team.outsider, token)).status_code == 200
    # The outsider pays for themselves alone: on the expense, owing nothing.
    spent = await expense(api, team, group, team.member, body(team.outsider, team.outsider))
    await said(api, team, team.member, spent)
    assert [n for n in await inbox(api, team.outsider) if n["category"] == "comment"] != []

    removed = await api.call(
        "DELETE", f"{team.path}/groups/{group}/participants/{team.outsider.id}", team.member
    )
    assert removed.status_code == 204, removed.text
    # In no group of the workspace any more: none of its notifications show.
    assert [n for n in await inbox(api, team.outsider) if n["workspace_id"] == team.ws] == []


async def test_a_removed_member_back_as_an_external_sees_only_that_groups_notes(
    api: Api, team: Team, seed: AsyncEngine
) -> None:
    kept_group = await create_group(api, team, team.member, "Kept")
    await add(api, team, kept_group, team.member, team.other)
    other_group = await create_group(api, team, team.member, "Other")
    await add(api, team, other_group, team.member, team.other)
    # Other pays for themselves alone in each: on the expense, owing nothing.
    kept = await expense(api, team, kept_group, team.member, body(team.other, team.other))
    gone = await expense(api, team, other_group, team.member, body(team.other, team.other))
    await said(api, team, team.member, kept)
    await said(api, team, team.member, gone)
    await api.ok("PATCH", f"{team.path}/members/{team.other.id}", team.owner, {"role": "viewer"})

    def mine(items: list[dict[str, Any]]) -> list[tuple[str, str | None]]:
        return sorted(
            (n["category"], n["data"].get("group_id"))
            for n in items
            if n["workspace_id"] == team.ws
        )

    before = mine(await inbox(api, team.other))
    assert ("role_changed", None) in before
    assert ("comment", other_group) in before

    removed = await api.call("DELETE", f"{team.path}/members/{team.other.id}", team.owner)
    assert removed.status_code == 204, removed.text
    assert mine(await inbox(api, team.other)) == []

    await verify(seed, team.other)
    token = await invited_token(api, team, kept_group, team.member, team.other)
    accepted = await answer(api, "accept", team.other, token)
    assert accepted.status_code == 200, accepted.text
    # Only the group they are back in: not the other group's, not the workspace's.
    assert mine(await inbox(api, team.other)) == [
        ("comment", kept_group),
        ("expense_added", kept_group),
    ]
    await said(api, team, team.member, kept)
    assert mine(await inbox(api, team.other)).count(("comment", kept_group)) == 2


@pytest.mark.parametrize("how", ["left", "removed"])
async def test_someone_out_of_the_group_reaches_no_comment_and_is_not_told(
    api: Api, team: Team, how: str
) -> None:
    group = await create_group(api, team, team.member)
    await add(api, team, group, team.member, team.other)
    # Other pays for themselves alone: on the expense, owing nothing.
    spent = await expense(api, team, group, team.member, body(team.other, team.other))
    theirs = await said(api, team, team.other, spent)
    base = f"{team.path}/groups/{group}"
    if how == "left":
        gone = await api.call("POST", f"{base}/leave", team.other)
    else:
        gone = await api.call("DELETE", f"{base}/participants/{team.other.id}", team.member)
    assert gone.status_code == 204, gone.text
    await said(api, team, team.member, spent)

    listed = await api.call("GET", thread(team, spent), team.other)
    assert codes(listed) == [(404, "expense_not_found")]
    assert codes(await say(api, team, team.other, spent)) == [(404, "expense_not_found")]
    assert codes(await edit(api, team, team.other, theirs, "Hi")) == [(404, "comment_not_found")]
    assert codes(await delete(api, team, team.other, theirs)) == [(404, "comment_not_found")]
    assert [n for n in await inbox(api, team.other) if n["category"] == "comment"] == []
    # Their comment is untouched.
    [kept, _] = (await read(api, team, team.member, spent))["data"]
    assert (kept["id"], kept["body"]) == (theirs, "Paid in cash")


async def test_an_external_of_one_group_reaches_no_comment_of_another(
    api: Api, team: Team, seed: AsyncEngine
) -> None:
    group = await create_group(api, team, team.member)
    await verify(seed, team.outsider)
    token = await invited_token(api, team, group, team.member, team.outsider)
    assert (await answer(api, "accept", team.outsider, token)).status_code == 200
    hidden_group = await create_group(api, team, team.member, "Hidden")
    hidden = await expense(api, team, hidden_group, team.member, body(team.member, team.member))
    note = await said(api, team, team.member, hidden)
    me = team.outsider

    assert codes(await api.call("GET", thread(team, hidden), me)) == [(404, "expense_not_found")]
    assert codes(await say(api, team, me, hidden)) == [(404, "expense_not_found")]
    assert codes(await edit(api, team, me, note, "Hi")) == [(404, "comment_not_found")]
    assert codes(await delete(api, team, me, note)) == [(404, "comment_not_found")]
    assert len((await read(api, team, team.member, hidden))["data"]) == 1


async def test_owners_outside_the_group_cannot_post_even_with_oversight(
    api: Api, team: Team
) -> None:
    group = await create_group(api, team, team.member)
    spent = await expense(api, team, group, team.member, body(team.member, team.member))
    note = await said(api, team, team.member, spent)
    for who in (team.owner, team.admin):
        for params in ({}, {"oversight": "true"}):
            made = await api.call("POST", thread(team, spent), who, {"body": "Hi"}, **params)
            assert codes(made) == [(404, "expense_not_found")], (who.name, params)
            changed = await api.call(
                "PATCH", f"{team.path}/comments/{note}", who, {"body": "Hi"}, **params
            )
            assert codes(changed) == [(404, "comment_not_found")], (who.name, params)
    # Oversight reads, and nothing was posted or changed.
    [only] = (await read(api, team, team.owner, spent, oversight="true"))["data"]
    assert (only["id"], only["body"]) == (note, "Paid in cash")
