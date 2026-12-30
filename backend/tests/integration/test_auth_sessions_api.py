"""The caller's signed-in devices: listing them and signing one out."""

import uuid
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import httpx2
import pytest
from sqlalchemy.ext.asyncio import AsyncEngine
from structlog.testing import capture_logs

from qrza.core.config import Settings
from qrza.main import create_app
from tests.mmdb import place, write_mmdb

from .test_auth_api import Api, execute, new_email, random_ip, scalar

pytestmark = pytest.mark.integration

SESSIONS = "/api/v1/auth/sessions"


@pytest.fixture
async def api(db_settings: Settings) -> AsyncIterator[Api]:
    app = create_app(db_settings)
    async with app.router.lifespan_context(app):
        transport = httpx2.ASGITransport(app=app, client=(random_ip(), 40000))
        async with httpx2.AsyncClient(transport=transport, base_url="http://test") as http:
            yield Api(app=app, http=http)


def bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


async def listed(api: Api, token: str) -> list[dict[str, Any]]:
    response = await api.http.get(SESSIONS, headers=bearer(token))
    assert response.status_code == 200, response.text
    items: list[dict[str, Any]] = response.json()["items"]
    return items


async def delete(api: Api, token: str, session_id: str) -> httpx2.Response:
    return await api.http.delete(f"{SESSIONS}/{session_id}", headers=bearer(token))


async def two_devices(api: Api) -> tuple[dict[str, Any], dict[str, Any]]:
    email = new_email()
    phone = await api.register(email)
    laptop = (await api.login(email)).json()
    return phone, laptop


async def test_list_shows_each_device_with_one_current(api: Api) -> None:
    phone, laptop = await two_devices(api)

    items = await listed(api, laptop["access_token"])

    assert len(items) == 2
    assert [item["current"] for item in items].count(True) == 1
    current = next(item for item in items if item["current"])
    other = next(item for item in items if not item["current"])
    assert current["id"] != other["id"]
    # The plain address, without the netmask PostgreSQL's inet type prints.
    assert current["ip_address"]
    assert "/" not in current["ip_address"]
    assert set(current) == {
        "id",
        "device_name",
        "platform",
        "user_agent",
        "ip_address",
        "city",
        "country",
        "created_at",
        "last_used_at",
        "current",
    }
    # Most recently used first: the laptop signed in last.
    assert items[0]["id"] == current["id"]
    # The phone's own view marks the other one.
    from_phone = await listed(api, phone["access_token"])
    assert next(item for item in from_phone if item["current"])["id"] == other["id"]


async def test_list_shows_the_city_each_device_was_last_seen_in(
    db_settings: Settings, seed: AsyncEngine, tmp_path: Path
) -> None:
    path = tmp_path / "ip-city.mmdb"
    write_mmdb(
        path,
        {
            "39.32.0.0/16": place("Lahore", "Pakistan"),
            "39.33.0.0/16": place(None, "Pakistan"),
            "2400:adc5::/32": place("Multan", "Pakistan"),
        },
    )
    app = create_app(db_settings.model_copy(update={"ip_city_db": path}))
    async with app.router.lifespan_context(app):
        transport = httpx2.ASGITransport(app=app, client=("39.32.1.2", 40000))
        async with httpx2.AsyncClient(transport=transport, base_url="http://test") as http:
            api = Api(app=app, http=http)
            phone, laptop = await two_devices(api)
            here = await listed(api, laptop["access_token"])
            assert [(item["city"], item["country"]) for item in here] == [
                ("Lahore", "Pakistan")
            ] * 2

            # The phone moves: refreshing its sign-in from a new address moves its city.
            transport.client = ("2400:adc5::1", 40000)
            assert (await api.refresh(phone["refresh_token"])).status_code == 200
            moved = await listed(api, laptop["access_token"])
            assert {item["current"]: item["city"] for item in moved} == {
                True: "Lahore",
                False: "Multan",
            }

            for address, expected in (
                ("39.33.1.2", (None, "Pakistan")),
                ("10.0.0.5", (None, None)),
                (None, (None, None)),
            ):
                await execute(
                    seed,
                    "UPDATE qrza.auth_sessions SET ip_address = CAST(:ip AS inet)"
                    " WHERE user_id = :u",
                    ip=address,
                    u=laptop["user"]["id"],
                )
                items = await listed(api, laptop["access_token"])
                assert {(item["city"], item["country"]) for item in items} == {expected}


async def test_list_hides_revoked_and_expired_sessions(api: Api, seed: AsyncEngine) -> None:
    email = new_email()
    first = await api.register(email)
    second = (await api.login(email)).json()
    third = (await api.login(email)).json()
    user_id = first["user"]["id"]

    items = await listed(api, third["access_token"])
    assert len(items) == 3
    ids_by_age = [item["id"] for item in reversed(items)]  # oldest first
    # Revoke the second sign-in; expire the first.
    assert (await delete(api, third["access_token"], ids_by_age[1])).status_code == 204
    await execute(
        seed,
        "UPDATE qrza.auth_sessions SET expires_at = created_at WHERE id = :id AND user_id = :u",
        id=ids_by_age[0],
        u=user_id,
    )

    remaining = await listed(api, third["access_token"])
    assert [item["id"] for item in remaining] == [ids_by_age[2]]
    assert (await api.me(first["access_token"])).status_code == 401
    assert (await api.me(second["access_token"])).status_code == 401


async def test_list_never_shows_another_users_sessions(api: Api) -> None:
    alice = await api.register()
    bob = await api.register()

    alice_items = await listed(api, alice["access_token"])
    bob_items = await listed(api, bob["access_token"])

    assert len(alice_items) == len(bob_items) == 1
    assert alice_items[0]["id"] != bob_items[0]["id"]


async def test_deleting_another_device_ends_its_access_and_refresh_tokens(api: Api) -> None:
    phone, laptop = await two_devices(api)
    phone_id = next(
        item["id"] for item in await listed(api, laptop["access_token"]) if not item["current"]
    )

    with capture_logs() as logs:
        response = await delete(api, laptop["access_token"], phone_id)

    assert response.status_code == 204
    assert (await api.me(phone["access_token"])).status_code == 401
    assert (await api.refresh(phone["refresh_token"])).status_code == 401
    assert (await api.me(laptop["access_token"])).status_code == 200
    assert (await api.refresh(laptop["refresh_token"])).status_code == 200
    events = [entry for entry in logs if entry["event"] == "session_revoked"]
    assert len(events) == 1
    assert events[0]["session_id"] == phone_id
    assert events[0]["user_id"] == phone["user"]["id"]
    assert set(events[0]) <= {"event", "log_level", "user_id", "session_id", "timestamp"}
    assert len(await listed(api, laptop["access_token"])) == 1


async def test_deleting_the_current_session_works_like_logout(api: Api) -> None:
    phone, laptop = await two_devices(api)
    current_id = next(
        item["id"] for item in await listed(api, laptop["access_token"]) if item["current"]
    )

    assert (await delete(api, laptop["access_token"], current_id)).status_code == 204

    assert (await api.me(laptop["access_token"])).status_code == 401
    assert (await api.refresh(laptop["refresh_token"])).status_code == 401
    assert (await api.me(phone["access_token"])).status_code == 200


async def test_a_removed_device_is_stored_apart_from_a_logout(api: Api, seed: AsyncEngine) -> None:
    phone, laptop = await two_devices(api)
    items = await listed(api, laptop["access_token"])
    ids = {item["current"]: item["id"] for item in items}

    assert (await delete(api, laptop["access_token"], ids[False])).status_code == 204
    assert (await delete(api, laptop["access_token"], ids[True])).status_code == 204

    for session_id, reason in ((ids[False], "device_removed"), (ids[True], "logout")):
        stored = await scalar(
            seed,
            "SELECT revoked_reason FROM qrza.auth_sessions WHERE id = :id AND user_id = :u",
            id=session_id,
            u=phone["user"]["id"],
        )
        assert stored == reason


async def test_unknown_foreign_revoked_and_expired_ids_all_get_the_same_404(
    api: Api, seed: AsyncEngine
) -> None:
    phone, laptop = await two_devices(api)
    stranger = await api.register()
    stranger_id = (await listed(api, stranger["access_token"]))[0]["id"]
    phone_id = next(
        item["id"] for item in await listed(api, laptop["access_token"]) if not item["current"]
    )
    assert (await delete(api, laptop["access_token"], phone_id)).status_code == 204
    expired = (await api.login(phone["user"]["email"])).json()
    expired_id = next(
        item["id"]
        for item in await listed(api, laptop["access_token"])
        if item["id"] not in {phone_id} and not item["current"]
    )
    await execute(
        seed,
        "UPDATE qrza.auth_sessions SET expires_at = created_at WHERE id = :id",
        id=expired_id,
    )
    assert (await api.me(expired["access_token"])).status_code == 401

    bodies = []
    for session_id in (str(uuid.uuid4()), stranger_id, phone_id, expired_id):
        response = await delete(api, laptop["access_token"], session_id)
        assert response.status_code == 404, session_id
        assert response.json()["code"] == "session_not_found"
        # ``instance`` echoes the requested path, so it differs by design.
        bodies.append(
            {k: v for k, v in response.json().items() if k not in {"request_id", "instance"}}
        )
    assert all(body == bodies[0] for body in bodies)
    # The stranger's session is untouched.
    assert (await api.me(stranger["access_token"])).status_code == 200


async def test_sessions_need_a_valid_token_and_uuid(api: Api) -> None:
    session_id = str(uuid.uuid4())
    assert (await api.http.get(SESSIONS)).status_code == 401
    assert (await api.http.delete(f"{SESSIONS}/{session_id}")).status_code == 401
    assert (await api.http.get(SESSIONS, headers=bearer("nope"))).status_code == 401

    registered = await api.register()
    response = await delete(api, registered["access_token"], "not-a-uuid")
    assert response.status_code == 422
