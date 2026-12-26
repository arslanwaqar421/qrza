"""The workspace invitation mail: our own words, one link, the real expiry."""

import pytest

from qrza.core.mail import AppLinks
from qrza.modules.membership.domain.emails import workspace_invitation_email


@pytest.mark.parametrize(("days", "shown"), [(1, "within 1 day:"), (30, "within 30 days:")])
def test_the_mail_holds_the_link_and_when_it_ends(days: int, shown: str) -> None:
    link = AppLinks("https://qrza.example").workspace_invite("a-token")
    message = workspace_invitation_email("sana@example.test", link, days)
    assert message.to == "sana@example.test"
    # In the fragment, which never reaches a server or a Referer header.
    assert link == "https://qrza.example/invite#token=a-token"
    assert message.body.count("http") == 1
    assert link in message.body
    assert shown in message.body
