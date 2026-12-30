"""The notice of a sign-in from an unfamiliar device or place, against the real
database and Redis. Mails are captured instead of queued; cities come from a
small database written here."""

from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from pathlib import Path
from secrets import randbelow
from typing import Any

import httpx2
import pytest
from sqlalchemy.ext.asyncio import AsyncEngine
from structlog.testing import capture_logs

from qrza.core.config import Settings
from qrza.core.ip_location import IpCities, Place
from qrza.core.mail import EmailMessage
from qrza.main import create_app
from qrza.modules.auth.repo import sessions as sessions_repo
from tests.mmdb import place, write_mmdb

from .test_auth_api import PASSWORD, Api, execute, new_email
from .test_email_password_api import CapturingMailer, link_token

pytestmark = pytest.mark.integration

NOTICE = "New sign-in to your QRZA account"
# The first two octets of an address in each city of the test database.
LAHORE, KARACHI = "39.32", "39.33"
CHROME = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36"
    " (KHTML, like Gecko) Chrome/140.0.0.0 Safari/537.36"
)
CHROME_NEXT = CHROME.replace("140.0.0.0", "141.0.0.0")
FIREFOX = "Mozilla/5.0 (X11; Linux x86_64; rv:140.0) Gecko/20100101 Firefox/140.0"


def address(city: str) -> str:
    # Random, so tests never share a per-address rate-limit window.
    return f"{city}.{randbelow(256)}.{randbelow(254) + 1}"


@dataclass
class NoticeApi(Api):
    mailer: CapturingMailer = field(default_factory=CapturingMailer)
    transport: Any = None
    home: str = field(default_factory=lambda: address(LAHORE))

    def use(self, *, ip: str | None = None, agent: str = CHROME) -> None:
        self.transport.client = (ip or self.home, 40000)
        self.http.headers["User-Agent"] = agent

    async def verified_user(self) -> tuple[str, Any]:
        """A verified account with one session: Chrome at home."""
        self.use()
        email = new_email()
        registered = await self.register(email)
        token = link_token(self.mailer.to(email)[-1], "/verify-email")
        response = await self.http.post("/api/v1/auth/email/verify", json={"token": token})
        assert response.status_code == 204, response.text
        return email, registered

    async def signs_in(self, email: str, **where: str) -> Any:
        self.use(**where)
        response = await self.login(email)
        assert response.status_code == 200, response.text
        return response.json()

    def notices(self, email: str) -> list[EmailMessage]:
        return [m for m in self.mailer.to(email) if m.subject == NOTICE]


@pytest.fixture
async def api(db_settings: Settings, tmp_path: Path) -> AsyncIterator[NoticeApi]:
    path = tmp_path / "ip-city.mmdb"
    write_mmdb(
        path,
        {
            "39.32.0.0/16": place("Lahore", "Pakistan"),
            "39.33.0.0/16": place("Karachi", "Pakistan"),
        },
    )
    app = create_app(db_settings.model_copy(update={"ip_city_db": path}))
    async with app.router.lifespan_context(app):
        mailer = CapturingMailer()
        app.state.mailer = mailer
        transport = httpx2.ASGITransport(app=app, client=(address(LAHORE), 40000))
        async with httpx2.AsyncClient(transport=transport, base_url="http://test") as http:
            yield NoticeApi(app=app, http=http, mailer=mailer, transport=transport)


def bearer(signed_in: Any) -> dict[str, str]:
    return {"Authorization": f"Bearer {signed_in['access_token']}"}


async def test_the_same_device_in_the_same_place_is_silent(api: NoticeApi) -> None:
    email, _ = await api.verified_user()
    await api.signs_in(email)
    await api.signs_in(email, agent=CHROME_NEXT)
    await api.signs_in(email, ip=address(LAHORE))
    assert api.notices(email) == []


@pytest.mark.parametrize(
    ("agent", "city", "device", "near"),
    [
        (FIREFOX, LAHORE, "Firefox on Linux", "Lahore"),
        (CHROME, KARACHI, "Chrome on macOS", "Karachi"),
    ],
)
async def test_a_new_device_or_city_is_told(
    api: NoticeApi, agent: str, city: str, device: str, near: str
) -> None:
    email, _ = await api.verified_user()
    with capture_logs() as logs:
        await api.signs_in(email, agent=agent, ip=address(city))
    (notice,) = api.notices(email)
    assert f"Device: {device}\n" in notice.body
    assert f"Near {near}, Pakistan" in notice.body
    assert email not in notice.body
    logged = str(logs)
    for private in (email, "Mozilla", "39.3", near):
        assert private not in logged


async def test_a_signed_out_device_stays_familiar(api: NoticeApi) -> None:
    email, registered = await api.verified_user()
    response = await api.http.post("/api/v1/auth/logout", headers=bearer(registered))
    assert response.status_code == 204
    await api.signs_in(email)
    assert api.notices(email) == []


@pytest.mark.parametrize("ending", ["password_change", "logout_all", "reuse_detected", "admin"])
async def test_sessions_ended_for_safety_do_not_count(
    api: NoticeApi, seed: AsyncEngine, ending: str
) -> None:
    email, registered = await api.verified_user()
    await execute(
        seed,
        "UPDATE qrza.auth_sessions SET revoked_at = now(), revoked_reason = :reason"
        " WHERE user_id = :u",
        reason=ending,
        u=registered["user"]["id"],
    )
    await api.signs_in(email)
    assert len(api.notices(email)) == 1


async def test_logging_out_everywhere_forgets_the_devices(api: NoticeApi) -> None:
    email, registered = await api.verified_user()
    response = await api.http.post("/api/v1/auth/logout-all", headers=bearer(registered))
    assert response.status_code == 204
    await api.signs_in(email)
    assert len(api.notices(email)) == 1


async def test_a_password_reset_forgets_the_devices(api: NoticeApi) -> None:
    email, _ = await api.verified_user()
    await api.http.post("/api/v1/auth/password/forgot", json={"email": email})
    token = link_token(api.mailer.to(email)[-1], "/reset-password")
    response = await api.http.post(
        "/api/v1/auth/password/reset", json={"token": token, "new_password": PASSWORD}
    )
    assert response.status_code == 204, response.text
    await api.signs_in(email)
    assert len(api.notices(email)) == 1


async def test_a_removed_device_is_told_again(api: NoticeApi) -> None:
    email, registered = await api.verified_user()
    other = await api.signs_in(email, agent=FIREFOX)
    listed = await api.http.get("/api/v1/auth/sessions", headers=bearer(other))
    (removed,) = [s["id"] for s in listed.json()["items"] if s["current"]]
    response = await api.http.delete(f"/api/v1/auth/sessions/{removed}", headers=bearer(registered))
    assert response.status_code == 204
    await api.signs_in(email, agent=FIREFOX)
    assert len(api.notices(email)) == 2


async def test_sessions_unused_for_90_days_do_not_count(api: NoticeApi, seed: AsyncEngine) -> None:
    email, registered = await api.verified_user()
    await execute(
        seed,
        "UPDATE qrza.auth_sessions SET last_used_at = now() - interval '91 days'"
        " WHERE user_id = :u",
        u=registered["user"]["id"],
    )
    await api.signs_in(email)
    assert len(api.notices(email)) == 1


async def test_a_later_session_does_not_vouch_for_an_earlier_one(
    api: NoticeApi, seed: AsyncEngine
) -> None:
    """Otherwise sign-ins made at the same time would each find the other."""
    email, registered = await api.verified_user()
    await api.signs_in(email, agent=FIREFOX)
    await execute(
        seed,
        "UPDATE qrza.auth_sessions SET created_at = now() + interval '1 hour'"
        " WHERE user_id = :u AND user_agent = :agent",
        u=registered["user"]["id"],
        agent=FIREFOX,
    )
    await api.signs_in(email, agent=FIREFOX)
    assert len(api.notices(email)) == 2


async def test_another_users_sessions_do_not_count(api: NoticeApi) -> None:
    api.use(agent=FIREFOX)
    await api.register()
    email, _ = await api.verified_user()
    await api.signs_in(email, agent=FIREFOX)
    assert len(api.notices(email)) == 1


async def test_nothing_for_an_unverified_address_registration_or_refresh(api: NoticeApi) -> None:
    api.use()
    email = new_email()
    await api.register(email)
    await api.signs_in(email, agent=FIREFOX, ip=address(KARACHI))
    assert api.notices(email) == []

    verified, registered = await api.verified_user()
    api.use(agent=FIREFOX, ip=address(KARACHI))
    assert (await api.refresh(registered["refresh_token"])).status_code == 200
    assert api.notices(verified) == []


async def test_reactivating_from_a_new_device_is_told(api: NoticeApi) -> None:
    email, registered = await api.verified_user()
    response = await api.http.post("/api/v1/me/deactivate", headers=bearer(registered))
    assert response.status_code == 202, response.text
    api.use(agent=FIREFOX)
    refused = await api.login(email)
    assert refused.status_code == 409
    assert api.notices(email) == []
    response = await api.http.post(
        "/api/v1/auth/reactivate", json={"ticket": refused.json()["reactivation_ticket"]}
    )
    assert response.status_code == 200, response.text
    assert len(api.notices(email)) == 1


class _FailingMailer:
    async def send(self, message: EmailMessage) -> None:
        raise ConnectionError(message.to)


class _FailingCities(IpCities):
    def locate(self, address: str | None) -> Place:
        raise RuntimeError(address)


async def test_a_failing_mailer_does_not_fail_the_sign_in(api: NoticeApi) -> None:
    email, _ = await api.verified_user()
    api.app.state.mailer = _FailingMailer()
    with capture_logs() as logs:
        await api.signs_in(email, agent=FIREFOX)
    assert any(entry["event"] == "email_enqueue_failed" for entry in logs)
    assert email not in str(logs)


async def test_a_failing_lookup_sends_the_notice_without_a_place(api: NoticeApi) -> None:
    email, _ = await api.verified_user()
    api.app.state.ip_cities = _FailingCities(None)
    await api.signs_in(email, ip=address(KARACHI))
    (notice,) = api.notices(email)
    assert "Place:" not in notice.body


async def test_a_failing_comparison_still_tells_them(
    api: NoticeApi, monkeypatch: pytest.MonkeyPatch
) -> None:
    email, _ = await api.verified_user()

    async def broken(*args: object) -> None:
        raise RuntimeError("database")

    monkeypatch.setattr(sessions_repo, "familiar_candidates", broken)
    await api.signs_in(email)
    (notice,) = api.notices(email)
    assert "Near Lahore, Pakistan" in notice.body
