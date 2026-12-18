"""The group invitation mail quotes the inviter's name only after cleaning it."""

from qrza.modules.groups.domain.emails import NAME_MAX, clean_name, group_invitation_email


def test_the_inviters_name_is_one_short_clean_line() -> None:
    assert clean_name("  Ayesha\r\nBcc: x@example.test\u202e ") == "Ayesha Bcc: x@example.test"
    assert clean_name("\x00\u200b") == "Someone"
    assert clean_name("\uff37ide") == "Wide"  # NFKC folds look-alikes
    long = clean_name("a" * 500)
    assert len(long) == NAME_MAX
    assert long.endswith("...")


def test_the_mail_keeps_names_out_of_its_headers() -> None:
    message = group_invitation_email(
        "friend@example.test", "https://x/group-invite#token=t", "Ali\nB"
    )
    assert message.to == "friend@example.test"
    assert "Ali" not in message.subject
    assert '"Ali B" invited you' in message.body
    assert "https://x/group-invite#token=t" in message.body


def test_link_like_words_never_reach_the_mail() -> None:
    assert clean_name("Ali https://evil.example/pay now") == "Ali now"
    assert clean_name("Visit WWW.evil.example today") == "Visit today"
    # Full-width look-alikes fold to ASCII first, then the word is dropped.
    assert clean_name("Ali \uff48ttps\uff1a//evil.example") == "Ali"
    assert clean_name("www.evil.example") == "Someone"
    message = group_invitation_email(
        "friend@example.test", "https://x/group-invite#token=t", "Ali http://evil.example"
    )
    assert "evil" not in message.body
