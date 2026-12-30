"""The welcome and sign-in notice texts, and the fixed words for a device."""

import re
from datetime import datetime, timedelta, timezone

import pytest

from qrza.core.ip_location import UNKNOWN, Place
from qrza.modules.auth.domain.devices import device_label, same_device
from qrza.modules.auth.domain.emails import sign_in_notice_email, welcome_email

TO = "person@example.test"
AT = datetime(2026, 12, 30, 19, 5, tzinfo=timezone(timedelta(hours=5)))

CHROME_MAC = (
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36"
    " (KHTML, like Gecko) Chrome/140.0.0.0 Safari/537.36"
)
EDGE_WINDOWS = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko)"
    " Chrome/140.0 Safari/537.36 Edg/140.0"
)
SAFARI_IOS = (
    "Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X) AppleWebKit/605.1.15"
    " (KHTML, like Gecko) Version/18.0 Mobile/15E148 Safari/604.1"
)
FIREFOX_LINUX = "Mozilla/5.0 (X11; Linux x86_64; rv:140.0) Gecko/20100101 Firefox/140.0"
CHROME_ANDROID = (
    "Mozilla/5.0 (Linux; Android 15) AppleWebKit/537.36 (KHTML, like Gecko)"
    " Chrome/140.0 Mobile Safari/537.36"
)
APP_IOS = "QRZA/1 CFNetwork/1568 Darwin/24.0.0"
APP_ANDROID = "okhttp/4.12.0"
HOSTILE = "Click https://evil.example/reset?token=abc <b>now</b> 203.0.113.9"


@pytest.mark.parametrize(
    ("agent", "label"),
    [
        (CHROME_MAC, "Chrome on macOS"),
        (EDGE_WINDOWS, "Edge on Windows"),
        (SAFARI_IOS, "Safari on iOS"),
        (FIREFOX_LINUX, "Firefox on Linux"),
        (CHROME_ANDROID, "Chrome on Android"),
        (APP_IOS, "QRZA app on iPhone or iPad"),
        (APP_ANDROID, "QRZA app on Android"),
        (HOSTILE, "Unknown device"),
        (None, "Unknown device"),
    ],
)
def test_a_device_is_named_in_fixed_words(agent: str | None, label: str) -> None:
    assert device_label(agent) == label


def test_versions_do_not_make_another_device() -> None:
    assert same_device(CHROME_MAC, CHROME_MAC.replace("140.0.0.0", "141.0.0.0"))
    assert same_device(APP_ANDROID, "okhttp/5.0.1")
    assert not same_device(CHROME_MAC, CHROME_ANDROID)
    # Unnamed agents only match themselves; a missing one matches nothing.
    assert same_device("curl/8.0", "curl/8.0")
    assert not same_device("curl/8.0", "curl/8.1")
    assert not same_device(None, None)
    assert not same_device("", "")


def _links(body: str) -> list[str]:
    return re.findall(r"https?://[^\s)]+", body)


def test_the_notice_says_what_where_and_when() -> None:
    mail = sign_in_notice_email(
        TO, device="Chrome on macOS", place=Place("Lahore", "Pakistan"), at=AT
    )
    assert mail.to == TO
    for expected in (
        "Device: Chrome on macOS\n",
        "Place: Near Lahore, Pakistan\n",
        "Time: 30 December 2026 at 14:05 UTC\n",
        "may be off",
        "IP Geolocation by DB-IP (https://db-ip.com)",
        '"Signed-in devices"',
        "change your password if your account has one",
    ):
        assert expected in mail.body
    assert _links(mail.body) == ["https://db-ip.com"]
    assert TO not in mail.body


def test_a_country_alone_is_still_credited() -> None:
    mail = sign_in_notice_email(TO, device="Unknown device", place=Place(None, "Pakistan"), at=AT)
    assert "Place: In Pakistan\n" in mail.body
    assert _links(mail.body) == ["https://db-ip.com"]


def test_without_a_place_there_is_no_link() -> None:
    mail = sign_in_notice_email(TO, device=device_label(HOSTILE), place=UNKNOWN, at=AT)
    assert "Device: Unknown device\n" in mail.body
    assert "Place:" not in mail.body
    assert "DB-IP" not in mail.body
    assert _links(mail.body) == []
    for forbidden in ("evil", "token", "203.0.113.9", "<b>", TO):
        assert forbidden not in mail.body


def test_the_welcome_has_no_link_or_token() -> None:
    mail = welcome_email(TO)
    assert mail.to == TO
    assert mail.subject == "Welcome to QRZA"
    assert _links(mail.body) == []
    assert "token" not in mail.body
    assert TO not in mail.body
