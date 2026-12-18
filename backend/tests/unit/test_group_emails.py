"""The group invitation mail holds nothing a user typed."""

from qrza.modules.groups.domain.emails import group_invitation_email


def test_the_mail_is_only_the_products_own_words_and_the_link() -> None:
    link = "https://x/group-invite#token=t"
    message = group_invitation_email("friend@example.test", link)
    assert message.to == "friend@example.test"
    assert message.subject == "You are invited to a group on QRZA"
    words = message.body.split()
    assert [w for w in words if "://" in w or "www." in w] == [link]
    # The same text whoever invites: no name, so no address or instruction in one.
    assert message.body == group_invitation_email("other@example.test", link).body
