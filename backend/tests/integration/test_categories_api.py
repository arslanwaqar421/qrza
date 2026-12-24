"""Editing and archiving workspace categories through the API (API spec 7.2, #211)."""

import uuid
from typing import Any

import httpx2
import pytest

from .helpers import FOOD
from .test_groups_api import Api, Person, Team, api, codes, set_oversight, team

pytestmark = pytest.mark.integration

__all__ = ["api", "team"]  # fixtures used by name


async def make(api: Api, team: Team, name: str = "Office", **extra: Any) -> dict[str, Any]:
    created = await api.call("POST", f"{team.path}/categories", team.owner, {"name": name, **extra})
    assert created.status_code == 201, created.text
    assert created.headers["etag"] == '"1"'
    return created.json()  # type: ignore[no-any-return]


async def patch(
    api: Api,
    team: Team,
    category_id: str,
    who: Person,
    json: Any,
    *,
    version: int | None = 1,
    ws: str | None = None,
) -> httpx2.Response:
    headers = dict(who.headers)
    if version is not None:
        headers["If-Match"] = f'"{version}"'
    path = f"/api/v1/workspaces/{ws or team.ws}/categories/{category_id}"
    return await api.http.patch(path, json=json, headers=headers)


async def archive(
    api: Api, team: Team, category_id: str, who: Person, ws: str | None = None
) -> httpx2.Response:
    path = f"/workspaces/{ws or team.ws}/categories/{category_id}/archive"
    return await api.call("POST", path, who)


async def test_an_admin_edits_a_category_and_gets_the_new_version(api: Api, team: Team) -> None:
    made = await make(api, team)
    assert (made["version"], made["status"]) == (1, "active")

    edited = await patch(
        api, team, made["id"], team.admin, {"name": "  Office   kit ", "color": "#ab12cd"}
    )
    assert edited.status_code == 200, edited.text
    assert edited.headers["etag"] == '"2"'
    body = edited.json()
    assert (body["name"], body["icon"], body["color"]) == ("Office kit", "tag", "#AB12CD")
    assert (body["version"], body["status"], body["system"]) == (2, "active", False)

    icon = await patch(api, team, made["id"], team.owner, {"icon": "briefcase"}, version=2)
    assert icon.status_code == 200, icon.text
    assert (icon.json()["icon"], icon.json()["version"]) == ("briefcase", 3)
    listed = await api.ok("GET", f"{team.path}/categories", team.viewer, limit=100)
    mine = [c for c in listed["data"] if c["id"] == made["id"]]
    assert [(c["name"], c["version"], c["status"]) for c in mine] == [("Office kit", 3, "active")]


async def test_a_change_needs_the_current_version(api: Api, team: Team) -> None:
    made = await make(api, team)
    missing = await patch(api, team, made["id"], team.owner, {"name": "Desk"}, version=None)
    assert codes(missing) == [(428, "precondition_required")]
    stale = await patch(api, team, made["id"], team.owner, {"name": "Desk"}, version=7)
    assert codes(stale) == [(412, "version_conflict")]
    malformed = await api.http.patch(
        f"/api/v1{team.path}/categories/{made['id']}",
        json={"name": "Desk"},
        headers={**team.owner.headers, "If-Match": "1"},
    )
    assert codes(malformed) == [(412, "version_conflict")]
    assert (await patch(api, team, made["id"], team.owner, {"name": "Desk"})).status_code == 200
    again = await patch(api, team, made["id"], team.owner, {"name": "Den"})
    assert codes(again) == [(412, "version_conflict")]


async def test_a_change_has_at_least_one_known_field(api: Api, team: Team) -> None:
    made = await make(api, team)
    for body in (
        {},
        {"name": None},
        {"name": ""},
        {"name": "x" * 51},
        {"icon": "Bad Icon"},
        {"color": "red"},
        {"system": True},
        {"workspace_id": str(uuid.uuid4())},
        {"status": "archived"},
    ):
        refused = await patch(api, team, made["id"], team.owner, body)
        assert refused.status_code == 422, (body, refused.text)


async def test_only_owners_and_admins_change_workspace_categories(api: Api, team: Team) -> None:
    made = await make(api, team)
    for who in (team.member, team.viewer):
        edit = await patch(api, team, made["id"], who, {"name": "Mine"})
        assert codes(edit) == [(403, "forbidden")]
        assert codes(await archive(api, team, made["id"], who)) == [(403, "forbidden")]
    outsider = await patch(api, team, made["id"], team.outsider, {"name": "Mine"})
    assert outsider.status_code == 404
    assert (await archive(api, team, made["id"], team.outsider)).status_code == 404

    # A system category is nobody's to change, the Owner's included.
    for who in (team.owner, team.admin):
        edit = await patch(api, team, str(FOOD), who, {"name": "Meals"})
        assert codes(edit) == [(403, "forbidden")]
        assert codes(await archive(api, team, str(FOOD), who)) == [(403, "forbidden")]
    listed = await api.ok("GET", f"{team.path}/categories", team.viewer, limit=100)
    assert "Food & Dining" in {c["name"] for c in listed["data"]}


async def test_unknown_other_workspace_and_archived_categories_are_not_found(
    api: Api, team: Team
) -> None:
    unknown = await patch(api, team, str(uuid.uuid4()), team.owner, {"name": "Desk"})
    assert codes(unknown) == [(404, "category_not_found")]
    assert codes(await archive(api, team, str(uuid.uuid4()), team.owner)) == [
        (404, "category_not_found")
    ]

    elsewhere = (await api.ok("POST", "/workspaces", team.owner, {"name": "Office"}))["id"]
    await set_oversight(api, elsewhere, team.owner, True)
    theirs = await api.ok(
        "POST", f"/workspaces/{elsewhere}/categories", team.owner, {"name": "Theirs"}
    )
    # The owner is Owner of both workspaces, but a category belongs to one.
    across = await patch(api, team, theirs["id"], team.owner, {"name": "Mine"})
    assert codes(across) == [(404, "category_not_found")]
    assert codes(await archive(api, team, theirs["id"], team.owner)) == [
        (404, "category_not_found")
    ]

    made = await make(api, team)
    assert (await archive(api, team, made["id"], team.owner)).status_code == 200
    gone = await patch(api, team, made["id"], team.owner, {"name": "Desk"}, version=2)
    assert codes(gone) == [(404, "category_not_found")]


async def test_a_new_name_may_not_clash_but_a_case_change_of_its_own_may(
    api: Api, team: Team
) -> None:
    await make(api, team, "Snacks")
    office = await make(api, team, "Office")
    clash = [
        await patch(api, team, office["id"], team.owner, {"name": "snacks"}),
        await patch(api, team, office["id"], team.owner, {"name": "food & dining"}),
        await patch(api, team, office["id"], team.owner, {"name": "\uff33NACKS"}),
    ]
    assert codes(*clash) == [(409, "category_exists")] * 3

    cased = await patch(api, team, office["id"], team.owner, {"name": "OFFICE"})
    assert cased.status_code == 200, cased.text
    assert cased.json()["name"] == "OFFICE"
    same = await patch(api, team, office["id"], team.owner, {"name": "OFFICE"}, version=2)
    assert same.status_code == 200, same.text


async def test_archiving_hides_the_category_and_is_idempotent(api: Api, team: Team) -> None:
    made = await make(api, team)
    archived = await archive(api, team, made["id"], team.admin)
    assert archived.status_code == 200, archived.text
    assert archived.headers["etag"] == '"2"'
    body = archived.json()
    assert (body["id"], body["name"], body["status"], body["version"]) == (
        made["id"],
        "Office",
        "archived",
        2,
    )

    again = await archive(api, team, made["id"], team.owner)
    assert again.status_code == 200, again.text
    assert again.json() == body
    assert again.headers["etag"] == '"2"'

    listed = await api.ok("GET", f"{team.path}/categories", team.viewer, limit=100)
    assert made["id"] not in {c["id"] for c in listed["data"]}
    assert all(c["status"] == "active" for c in listed["data"])

    # Its name is free again.
    reused = await api.call("POST", f"{team.path}/categories", team.member, {"name": "office"})
    assert reused.status_code == 201, reused.text
    assert reused.json()["id"] != made["id"]


async def test_changes_in_an_archived_workspace_are_refused(api: Api, team: Team) -> None:
    made = await make(api, team)
    await api.ok("POST", f"{team.path}/archive", team.owner)
    refused = [
        await patch(api, team, made["id"], team.owner, {"name": "Desk"}),
        await archive(api, team, made["id"], team.owner),
    ]
    assert codes(*refused) == [(409, "workspace_archived")] * 2
