"""An email invitation to a workspace is mailed to the invitee."""

from collections.abc import AsyncIterator

import httpx2
import pytest

from qrza.core.config import Settings
from qrza.core.mail import EmailMessage
from qrza.main import create_app

from .test_email_password_api import CapturingMailer, link_token
from .test_workspaces_api import Api, Person, random_ip

pytestmark = pytest.mark.integration


@pytest.fixture
async def api(db_settings: Settings) -> AsyncIterator[Api]:
    app = create_app(db_settings)
    async with app.router.lifespan_context(app):
        app.state.mailer = CapturingMailer()
        transport = httpx2.ASGITransport(app=app, client=(random_ip(), 40000))
        async with httpx2.AsyncClient(transport=transport, base_url="http://test") as http:
            yield Api(app=app, http=http)


def invitations(api: Api, who: Person | None = None) -> list[EmailMessage]:
    mailer: CapturingMailer = api.app.state.mailer
    sent = mailer.sent if who is None else mailer.to(who.email)
    return [m for m in sent if "/invite#" in m.body]


async def test_the_invitee_is_mailed_a_link_that_joins(api: Api) -> None:
    owner, sana = await api.person(), await api.person()
    ws = (await api.workspace(owner, name="Click http://evil.test now"))["id"]
    invited = await api.invite(ws, owner, kind="email", email=sana.email, expires_in_days=3)
    assert invited.status_code == 201, invited.text
    (mail,) = invitations(api, sana)
    assert "within 3 days" in mail.body
    # Nothing a user typed is in it.
    assert "evil.test" not in mail.body + mail.subject
    assert "Ayesha" not in mail.body + mail.subject
    token = link_token(mail, "/invite")
    assert token == invited.json()["token"]
    joined = await api.accept(token, sana)
    assert joined.status_code == 200, joined.text


async def test_a_link_and_a_refused_invitation_mail_nobody(api: Api) -> None:
    owner, member, sana = await api.person(), await api.person(), await api.person()
    ws = (await api.workspace(owner))["id"]
    await api.join(ws, owner, member, "member")  # through a link
    refused = await api.invite(ws, member, kind="email", email=sana.email)
    assert refused.status_code == 403, refused.text
    # Nothing the mailer would refuse to deliver to is stored.
    undeliverable = await api.invite(ws, owner, kind="email", email="a,b@example.test")
    assert undeliverable.status_code == 422, undeliverable.text
    assert invitations(api) == []


async def test_a_mail_queue_failure_does_not_undo_the_invitation(api: Api) -> None:
    class Broken:
        async def send(self, message: EmailMessage) -> None:
            raise ConnectionError(message.to)

    owner, sana = await api.person(), await api.person()
    ws = (await api.workspace(owner))["id"]
    api.app.state.mailer = Broken()
    invited = await api.invite(ws, owner, kind="email", email=sana.email)
    assert invited.status_code == 201, invited.text
    assert (await api.accept(invited.json()["token"], sana)).status_code == 200
