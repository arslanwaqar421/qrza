"""Push devices through the API, against the real database."""

import uuid
from typing import Any

import pytest

from qrza.core.db import TenantContext, tenant_session
from qrza.modules.notifications.api import devices as routes
from qrza.modules.notifications.domain.model import MAX_PUSH_DEVICES
from qrza.modules.notifications.repo import devices as device_repo

from .helpers import Sessions, run
from .test_groups_api import Api, Person, api

pytestmark = pytest.mark.integration

__all__ = ["api"]  # fixtures used by name

DEVICES = "/me/push-devices"


def token() -> str:
    return f"ExponentPushToken[{uuid.uuid4().hex[:22]}]"


def device(expo_push_token: str, **changes: Any) -> dict[str, Any]:
    return {
        "expo_push_token": expo_push_token,
        "platform": "android",
        "app_version": "1.4.2",
        **changes,
    }


async def register(api: Api, who: Person, body: dict[str, Any]) -> dict[str, Any]:
    response = await api.call("POST", DEVICES, who, body)
    assert response.status_code == 201, response.text
    assert response.headers["cache-control"] == "private, no-store"
    return dict(response.json())


async def targets(app_sessions: Sessions, who: Person) -> list[device_repo.Target]:
    """The devices a push to ``who`` would go to, read as the delivery worker does."""
    async with tenant_session(app_sessions, TenantContext(user_id=who.id)) as session:
        return await device_repo.targets(session, MAX_PUSH_DEVICES)


async def live(app_sessions: Sessions, who: Person) -> dict[uuid.UUID, str]:
    rows = await run(
        app_sessions,
        "SELECT id, expo_push_token FROM push_devices WHERE removed_at IS NULL",
        user=who.id,
    )
    return {r.id: r.expo_push_token for r in rows}


async def test_a_device_is_registered_updated_and_removed(api: Api, app_sessions: Sessions) -> None:
    ali = await api.person("Ali")
    mine = token()
    created = await register(api, ali, device(mine))
    assert set(created) == {"id", "platform", "app_version", "created_at"}
    assert (created["platform"], created["app_version"]) == ("android", "1.4.2")

    # The same token again updates the same device.
    again = await register(api, ali, device(mine, platform="ios", app_version="1.5.0+77"))
    assert (again["id"], again["created_at"]) == (created["id"], created["created_at"])
    assert (again["platform"], again["app_version"]) == ("ios", "1.5.0+77")
    assert await live(app_sessions, ali) == {uuid.UUID(created["id"]): mine}

    removed = await api.call("DELETE", f"{DEVICES}/{created['id']}", ali)
    assert removed.status_code == 204
    assert removed.headers["cache-control"] == "private, no-store"
    assert await live(app_sessions, ali) == {}
    gone = await api.call("DELETE", f"{DEVICES}/{created['id']}", ali)
    assert (gone.status_code, gone.json()["code"]) == (404, "push_device_not_found")


async def test_someone_elses_device_is_not_found(api: Api, app_sessions: Sessions) -> None:
    ali, sara = await api.person("Ali"), await api.person("Sara")
    theirs = await register(api, ali, device(token()))
    for path in (theirs["id"], str(uuid.uuid4())):
        response = await api.call("DELETE", f"{DEVICES}/{path}", sara)
        assert (response.status_code, response.json()["code"]) == (404, "push_device_not_found")
    assert len(await live(app_sessions, ali)) == 1


@pytest.mark.parametrize(
    "body",
    [
        device("ExponentPushToken[]"),
        device("ExponentPushToken[abc"),
        device("PushToken[abc]"),
        device("ExponentPushToken[a b]"),
        device("ExponentPushToken[abc]\n"),
        device("ExponentPushToken[abc]x"),
        device("ExponentPushToken[" + "a" * 129 + "]"),
        device(token(), platform="web"),
        device(token(), app_version=""),
        device(token(), app_version="1" * 33),
        device(token(), app_version="1.0 beta"),
        device(token(), app_version=".1"),
        device(token(), user_id=str(uuid.uuid4())),
        {"expo_push_token": token(), "platform": "ios"},
    ],
)
async def test_bad_input_is_refused(api: Api, body: dict[str, Any]) -> None:
    ali = await api.person("Ali")
    response = await api.call("POST", DEVICES, ali, body)
    assert response.status_code == 422, response.text


async def test_both_token_forms_are_accepted(api: Api) -> None:
    ali = await api.person("Ali")
    for form in ("ExponentPushToken[aB3-_x]", f"ExpoPushToken[{uuid.uuid4().hex}]"):
        await register(api, ali, device(form))


@pytest.fixture
def unhurried(monkeypatch: pytest.MonkeyPatch) -> None:
    """Lifts the hourly registration limit, for tests that register many."""
    monkeypatch.setattr(routes, "DEVICE_REGISTRATIONS_PER_USER_HOURLY", 1000)


async def test_an_eleventh_device_replaces_the_oldest(
    api: Api, app_sessions: Sessions, unhurried: None
) -> None:
    ali = await api.person("Ali")
    first = await register(api, ali, device(token()))
    for _ in range(10):
        await register(api, ali, device(token()))
    devices = await live(app_sessions, ali)
    assert len(devices) == 10
    assert uuid.UUID(first["id"]) not in devices
    response = await api.call("DELETE", f"{DEVICES}/{first['id']}", ali)
    assert response.status_code == 404


async def test_a_users_rows_stay_bounded(api: Api, app_sessions: Sessions, unhurried: None) -> None:
    ali = await api.person("Ali")
    for _ in range(2 * MAX_PUSH_DEVICES):  # within the per-minute limit
        await register(api, ali, device(token()))
    newest = await register(api, ali, device(token()))
    rows = await run(app_sessions, "SELECT count(*) AS n FROM push_devices", user=ali.id)
    assert rows[0].n <= MAX_PUSH_DEVICES + 1
    assert len(await live(app_sessions, ali)) == MAX_PUSH_DEVICES
    # A removed row taken over by a new token answers to a new id only.
    removed = await api.call("DELETE", f"{DEVICES}/{newest['id']}", ali)
    assert removed.status_code == 204
    again = await register(api, ali, device(token()))
    assert again["id"] != newest["id"]
    gone = await api.call("DELETE", f"{DEVICES}/{newest['id']}", ali)
    assert gone.status_code == 404
    rows = await run(app_sessions, "SELECT count(*) AS n FROM push_devices", user=ali.id)
    assert rows[0].n <= MAX_PUSH_DEVICES + 1


async def test_registering_is_limited_to_ten_an_hour(api: Api) -> None:
    ali = await api.person("Ali")
    for _ in range(10):
        await register(api, ali, device(token()))
    response = await api.call("POST", DEVICES, ali, device(token()))
    assert response.status_code == 429


async def test_a_token_moves_to_the_account_that_registers_it_last(
    api: Api, app_sessions: Sessions
) -> None:
    ali, sara = await api.person("Ali"), await api.person("Sara")
    shared = token()
    await register(api, ali, device(token()))
    before = await register(api, ali, device(shared))
    after = await register(api, sara, device(shared, platform="ios"))
    assert after["platform"] == "ios"
    assert shared not in (await live(app_sessions, ali)).values()
    assert list((await live(app_sessions, sara)).values()) == [shared]
    # The move ends Ali's binding: the device answers to a new id, which names
    # nothing of Ali's, and Ali's old id names nothing at all.
    assert after["id"] != before["id"]
    for who, device_id in ((ali, before["id"]), (sara, before["id"]), (ali, after["id"])):
        response = await api.call("DELETE", f"{DEVICES}/{device_id}", who)
        assert response.status_code == 404
    assert len(await live(app_sessions, ali)) == 1
    # Ali's pushes no longer go to it; Sara's do.
    assert shared not in [t.token for t in await targets(app_sessions, ali)]
    assert [t.token for t in await targets(app_sessions, sara)] == [shared]

    # Registering it again takes it back the same way: Sara's binding ends.
    back = await register(api, ali, device(shared))
    assert back["id"] not in (before["id"], after["id"])
    assert await live(app_sessions, sara) == {}
    assert shared in [t.token for t in await targets(app_sessions, ali)]


async def test_signing_out_removes_the_devices_of_that_sign_in(
    api: Api, app_sessions: Sessions
) -> None:
    ali = await api.person("Ali")
    await register(api, ali, device(token()))
    assert len(await live(app_sessions, ali)) == 1
    response = await api.call("POST", "/auth/logout", ali)
    assert response.status_code == 204, response.text
    assert await live(app_sessions, ali) == {}


async def test_devices_need_a_signed_in_caller(api: Api) -> None:
    response = await api.http.post(f"/api/v1{DEVICES}", json=device(token()))
    assert response.status_code == 401
