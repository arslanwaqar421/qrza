"""Profile pictures, workspace logos and group images, against the real database, with
object storage and the check queue faked."""

import io
import uuid
from dataclasses import dataclass
from typing import Any

import pytest
from PIL import Image
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncEngine

from qrza.core.anonymize import anonymize_accounts
from qrza.core.cleanup import clean_up
from qrza.core.db import sqlstate
from qrza.modules.attachments.public import CheckRequest

from ..images import image_bytes
from .helpers import Sessions, run
from .test_account_deletion import request_deletion, waited
from .test_expenses_api import body as expense_body
from .test_expenses_api import post as post_expense
from .test_groups_api import Api, Person, Team, add, api, codes, create_group, team
from .test_uploads_api import Fakes, ask, check, fakes
from .test_workspaces_api import execute

pytestmark = pytest.mark.integration

__all__ = ["api", "fakes", "team"]  # fixtures used by name

PHOTO = image_bytes("image/jpeg", size=(900, 600))


@dataclass
class Uploader:
    api: Api
    fakes: Fakes
    sessions: Sessions

    async def request(self, who: Person, workspace: str, purpose: str) -> Any:
        return await self.api.call(
            "POST",
            f"/workspaces/{workspace}/uploads",
            who,
            ask("image/jpeg", len(PHOTO), purpose=purpose),
        )

    async def ready(
        self, who: Person, workspace: str, purpose: str, *, checked: bool = True
    ) -> str:
        """The id of a file uploaded for ``purpose`` and, unless not ``checked``, ready."""
        asked = await self.request(who, workspace, purpose)
        assert asked.status_code == 201, asked.text
        upload = asked.json()
        self.fakes.storage.put(upload["fields"]["key"], PHOTO, "image/jpeg")
        path = f"/workspaces/{workspace}/uploads/{upload['file_id']}/complete"
        assert (await self.api.call("POST", path, who)).status_code == 202
        if checked:
            request = CheckRequest(uuid.UUID(upload["file_id"]), who.id, uuid.UUID(workspace))
            assert await check(self.sessions, self.fakes, request) == "ready"
        return str(upload["file_id"])

    async def personal(self, who: Person) -> str:
        found = (await self.api.call("GET", "/workspaces?limit=1", who)).json()["data"][0]
        assert found["type"] == "personal"
        return str(found["id"])

    async def avatar(self, who: Person) -> str:
        """Give ``who`` a profile picture."""
        file_id = await self.ready(who, await self.personal(who), "avatar")
        done = await self.api.call("PUT", "/me/avatar", who, {"file_id": file_id})
        assert done.status_code == 200, done.text
        assert done.json() == {"id": file_id}
        return file_id

    async def sees(self, who: Person, picture: str) -> bool:
        response = await self.api.call("GET", f"/pictures/{picture}", who)
        if response.status_code != 200:
            assert codes(response) == [(404, "picture_not_found")]
        return bool(response.status_code == 200)


@pytest.fixture
def up(api: Api, fakes: Fakes, app_sessions: Sessions) -> Uploader:
    return Uploader(api, fakes, app_sessions)


async def test_a_profile_picture_is_set_shown_to_coworkers_and_removed(
    api: Api, team: Team, up: Uploader
) -> None:
    assert (await api.call("GET", "/me", team.member)).json()["avatar_id"] is None
    picture = await up.avatar(team.member)
    assert (await api.call("GET", "/me", team.member)).json()["avatar_id"] == picture

    # Only the small picture is kept: no original, no thumbnail, nothing under uploads/.
    assert set(up.fakes.storage.objects) == {f"pictures/{picture}"}
    shown = await api.call("GET", f"/pictures/{picture}", team.viewer)
    assert shown.status_code == 200
    assert shown.headers["content-type"] == "image/webp"
    assert shown.headers["cache-control"] == "private, max-age=86400, immutable"
    with Image.open(io.BytesIO(shown.content)) as image:
        assert (image.format, image.size) == ("WEBP", (384, 384))
        assert not image.getexif()

    for path in ("members", "directory"):
        people = (await api.call("GET", f"{team.path}/{path}", team.owner)).json()["data"]
        found = {p["id"]: p["avatar_id"] for p in people}
        assert found[str(team.member.id)] == picture
        assert found[str(team.owner.id)] is None

    assert (await api.call("DELETE", "/me/avatar", team.member)).status_code == 204
    assert (await api.call("DELETE", "/me/avatar", team.member)).status_code == 204
    assert (await api.call("GET", "/me", team.member)).json()["avatar_id"] is None
    assert not await up.sees(team.member, picture)


async def test_people_who_share_nothing_do_not_see_a_picture(
    api: Api, team: Team, up: Uploader, seed: AsyncEngine, app_sessions: Sessions
) -> None:
    picture = await up.avatar(team.member)
    assert await up.sees(team.owner, picture)
    assert not await up.sees(team.outsider, picture)
    # Nor does naming the workspace tell an outsider which picture is whose.
    for who, answer in ((team.owner, uuid.UUID(picture)), (team.outsider, None)):
        rows = await run(
            app_sessions,
            "SELECT app.user_avatar(:u) AS id",
            user=who.id,
            workspace=uuid.UUID(str(team.id)),
            u=team.member.id,
        )
        assert rows[0].id == answer
    assert codes(await api.http.get(f"/api/v1/pictures/{picture}"))[0][0] == 401
    assert not await up.sees(team.owner, str(uuid.uuid4()))
    # Someone who has left the workspace no longer sees it, nor is seen.
    await execute(
        seed,
        "UPDATE qrza.workspace_members SET status = 'left', left_at = now()"
        " WHERE workspace_id = :ws AND user_id = :u",
        ws=team.id,
        u=team.viewer.id,
    )
    assert not await up.sees(team.viewer, picture)


async def test_pictures_come_with_participants_comments_and_debts(
    api: Api, team: Team, up: Uploader
) -> None:
    picture = await up.avatar(team.member)
    group = await create_group(api, team, team.owner)
    await add(api, team, group, team.owner, team.member)
    path = f"{team.path}/groups/{group}"
    people = (await api.call("GET", f"{path}/participants", team.owner)).json()["data"]
    assert {p["user_id"]: p["avatar_id"] for p in people} == {
        str(team.owner.id): None,
        str(team.member.id): picture,
    }

    spent = await post_expense(
        api, team, group, team.owner, expense_body(team.owner, team.owner, team.member)
    )
    comments = f"{team.path}/expenses/{spent.json()['id']}/comments"
    said = await api.call("POST", comments, team.member, {"body": "Thanks"})
    assert said.status_code == 201, said.text
    [comment] = (await api.call("GET", comments, team.owner)).json()["data"]
    assert comment["author"]["avatar_id"] == picture
    [debt] = (await api.call("GET", f"{team.path}/debts", team.owner)).json()["data"]
    assert debt["debtor"]["avatar_id"] == picture
    assert debt["creditor"]["avatar_id"] is None
    [owing] = (await api.call("GET", f"{team.path}/balances/me", team.owner)).json()["people"]
    assert owing["person"]["avatar_id"] == picture


async def test_a_logo_is_for_owners_and_admins_and_shown_to_members(
    api: Api, team: Team, up: Uploader
) -> None:
    for who in (team.member, team.viewer):
        assert codes(await up.request(who, team.ws, "workspace_logo")) == [(403, "forbidden")]
    logo = await up.ready(team.admin, team.ws, "workspace_logo")
    # Uploaded, but nobody's logo yet.
    assert not await up.sees(team.admin, logo)
    # Another manager cannot use someone else's upload, nor a member set one at all.
    use = {"file_id": logo}
    assert codes(await api.call("PUT", f"{team.path}/logo", team.owner, use)) == [
        (404, "file_not_found")
    ]
    assert codes(await api.call("PUT", f"{team.path}/logo", team.member, use)) == [
        (403, "forbidden")
    ]
    before = (await api.call("GET", team.path, team.admin)).json()
    assert before["logo_id"] is None
    for _ in range(2):  # setting it again changes nothing
        done = await api.call("PUT", f"{team.path}/logo", team.admin, use)
        assert done.status_code == 200, done.text

    with Image.open(io.BytesIO(up.fakes.storage.objects[f"pictures/{logo}"].data)) as image:
        assert image.size == (384, 256)  # whole, never cropped
    assert (await api.call("GET", team.path, team.viewer)).json()["logo_id"] == logo
    mine = (await api.call("GET", "/me/workspaces", team.viewer)).json()["data"]
    assert {w["id"]: w["logo_id"] for w in mine}[team.ws] == logo
    assert await up.sees(team.viewer, logo)
    assert not await up.sees(team.outsider, logo)

    assert codes(await api.call("DELETE", f"{team.path}/logo", team.member)) == [(403, "forbidden")]
    assert (await api.call("DELETE", f"{team.path}/logo", team.owner)).status_code == 204
    events = (await api.call("GET", f"{team.path}/audit-events", team.owner)).json()["data"]
    summaries = [e["summary"] for e in events if "logo" in e["summary"]]
    assert len(summaries) == 2
    assert summaries[0].endswith("removed the workspace logo")
    assert summaries[1].endswith("changed the workspace logo")
    assert logo not in str(events)


async def test_a_group_image_is_for_its_managers_and_shown_to_participants(
    api: Api, team: Team, up: Uploader
) -> None:
    group = await create_group(api, team, team.owner)
    await add(api, team, group, team.owner, team.member)
    path = f"{team.path}/groups/{group}"
    assert (await api.call("GET", path, team.owner)).json()["image_id"] is None
    image = await up.ready(team.owner, team.ws, "group_image")
    theirs = await up.ready(team.member, team.ws, "group_image")
    refused = await api.call("PUT", f"{path}/image", team.member, {"file_id": theirs})
    assert codes(refused) == [(403, "forbidden")]
    hidden = await api.call("PUT", f"{path}/image", team.admin, {"file_id": theirs})
    assert codes(hidden)[0][0] == 404

    done = await api.call("PUT", f"{path}/image", team.owner, {"file_id": image})
    assert done.status_code == 200, done.text
    assert (await api.call("GET", path, team.member)).json()["image_id"] == image
    assert await up.sees(team.member, image)
    assert not await up.sees(team.viewer, image)  # in the workspace, not in the group
    # One upload is the image of one group.
    other = await create_group(api, team, team.owner, name="Other")
    twice = await api.call(
        "PUT", f"{team.path}/groups/{other}/image", team.owner, {"file_id": image}
    )
    assert codes(twice) == [(409, "already_attached")]

    # Oversight, which the Owner has on, shows it to Admins as it shows the group.
    assert await up.sees(team.admin, image)
    off = await api.call("PATCH", f"{team.path}/settings", team.owner, {"oversight_enabled": False})
    assert off.status_code == 200, off.text
    assert not await up.sees(team.admin, image)
    assert not await up.sees(team.viewer, image)

    activity = (await api.call("GET", f"{path}/activity", team.member)).json()["data"]
    assert activity[0]["summary"].endswith("changed the group picture")
    assert (await api.call("POST", f"{path}/archive", team.owner)).status_code == 200
    closed = await api.call("DELETE", f"{path}/image", team.owner)
    assert codes(closed) == [(409, "group_archived")]


async def test_only_a_ready_file_of_that_purpose_becomes_a_picture(
    api: Api, team: Team, up: Uploader
) -> None:
    home = await up.personal(team.owner)
    assert codes(await up.request(team.owner, team.ws, "avatar")) == [(403, "forbidden")]
    waiting = await up.ready(team.owner, home, "avatar", checked=False)
    logo = await up.ready(team.owner, team.ws, "workspace_logo")
    foreign = await up.ready(team.owner, home, "workspace_logo")

    async def avatar(file_id: str) -> tuple[int, str]:
        response = await api.call("PUT", "/me/avatar", team.owner, {"file_id": file_id})
        return codes(response)[0]

    assert await avatar(waiting) == (409, "file_not_ready")
    assert await avatar(logo) == (422, "invalid_file_purpose")
    assert await avatar(str(uuid.uuid4())) == (404, "file_not_found")
    elsewhere = await api.call("PUT", f"{team.path}/logo", team.owner, {"file_id": foreign})
    assert codes(elsewhere) == [(404, "file_not_found")]
    # Pictures are not downloads.
    link = await api.call("GET", f"{team.path}/files/{logo}/url", team.owner)
    assert codes(link) == [(404, "file_not_found")]


async def test_nothing_changes_in_an_archived_workspace(api: Api, team: Team, up: Uploader) -> None:
    logo = await up.ready(team.owner, team.ws, "workspace_logo")
    assert (await api.call("POST", f"{team.path}/archive", team.owner)).status_code == 200
    refused = await api.call("PUT", f"{team.path}/logo", team.owner, {"file_id": logo})
    assert codes(refused) == [(409, "workspace_archived")]


async def test_the_database_itself_refuses_other_peoples_pictures(
    api: Api, team: Team, up: Uploader, app_sessions: Sessions
) -> None:
    file_id = await up.ready(team.member, await up.personal(team.member), "avatar")
    with pytest.raises(DBAPIError) as refused:
        await run(
            app_sessions,
            "UPDATE users SET avatar_file_id = :f WHERE id = :u",
            user=team.owner.id,
            f=uuid.UUID(file_id),
            u=team.owner.id,
        )
    assert sqlstate(refused.value) == "P0002"
    # Another person's row is not theirs to change, and the column is not readable.
    changed = await run(
        app_sessions,
        "UPDATE users SET avatar_file_id = NULL WHERE id = :u RETURNING id",
        user=team.owner.id,
        u=team.member.id,
    )
    assert changed == []
    with pytest.raises(DBAPIError) as hidden:
        await run(app_sessions, "SELECT avatar_file_id FROM users", user=team.owner.id)
    assert sqlstate(hidden.value) == "42501"


async def _age(seed: AsyncEngine, *files: str) -> None:
    async with seed.begin() as conn:
        await conn.execute(text("SET LOCAL session_replication_role = replica"))
        await conn.execute(
            text(
                "UPDATE qrza.files SET created_at = now() - interval '2 days'"
                " WHERE id = ANY(CAST(:ids AS uuid[]))"
            ),
            {"ids": list(files)},
        )


async def test_clean_up_deletes_only_pictures_nothing_uses(
    api: Api, team: Team, up: Uploader, app_sessions: Sessions, seed: AsyncEngine
) -> None:
    replaced = await up.avatar(team.member)
    current = await up.avatar(team.member)
    unused = await up.ready(team.owner, team.ws, "group_image")
    fresh = await up.ready(team.owner, team.ws, "group_image")
    await _age(seed, replaced, current, unused)

    await clean_up(app_sessions, up.fakes.storage)

    assert set(up.fakes.storage.objects) == {f"pictures/{current}", f"pictures/{fresh}"}
    assert await up.sees(team.member, current)


async def test_deleting_an_account_deletes_its_picture(
    api: Api, team: Team, up: Uploader, app_sessions: Sessions, seed: AsyncEngine
) -> None:
    picture = await up.avatar(team.member)
    await _age(seed, picture)
    assert (await request_deletion(api, team.member)).status_code == 202
    await waited(seed, team.member)
    await anonymize_accounts(app_sessions)
    assert not await up.sees(team.owner, picture)
    await clean_up(app_sessions, up.fakes.storage)
    assert up.fakes.storage.objects == {}
