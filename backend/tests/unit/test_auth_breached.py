"""The breached-password check, with no network: the opener it reads through is faked."""

import hashlib
import io
import urllib.error
import urllib.request
from typing import Any

import pytest
from structlog.testing import capture_logs

from qrza.modules.auth.domain.errors import BreachedPasswordError
from qrza.modules.auth.service import breached
from qrza.modules.auth.service.breached import (
    MAX_RESPONSE_BYTES,
    NoBreachCheck,
    PwnedPasswordsRange,
    listed,
    sha1_parts,
)

URL = "https://api.pwnedpasswords.com/range"
PASSWORD = "correct horse battery"  # noqa: S105 - a test password
DIGEST = hashlib.sha1(PASSWORD.encode(), usedforsecurity=False).hexdigest().upper()
PREFIX, SUFFIX = DIGEST[:5], DIGEST[5:]


class FakeOpener:
    """Answers with ``answer``: bytes, or an exception to raise."""

    def __init__(self, answer: Any) -> None:
        self.answer = answer
        self.requests: list[tuple[urllib.request.Request, float]] = []

    def open(self, request: urllib.request.Request, timeout: float) -> io.BytesIO:
        self.requests.append((request, timeout))
        if isinstance(self.answer, Exception):
            raise self.answer
        return io.BytesIO(self.answer)


def install(monkeypatch: pytest.MonkeyPatch, answer: Any) -> FakeOpener:
    opener = FakeOpener(answer)
    monkeypatch.setattr(breached, "_OPENER", opener)
    return opener


def range_answer(*lines: str) -> bytes:
    return "\r\n".join(lines).encode()


def test_the_hash_is_split_into_a_five_character_prefix_and_the_rest() -> None:
    # SHA-1 of "password", as published by the Pwned Passwords documentation.
    assert sha1_parts("password") == ("5BAA6", "1E4C9B93F3F0682250B6CF8331B7EE68FD8")


def test_the_password_is_normalised_as_for_storage_before_hashing() -> None:
    # Full-width letters are the same password once NFKC-normalised.
    full_width = "\uff50\uff41\uff53\uff53\uff57\uff4f\uff52\uff44"
    assert sha1_parts(full_width) == sha1_parts("password")


def test_a_suffix_counts_only_with_a_count_above_zero() -> None:
    answer = f"0018A45C4D1DEF81644B54AB7F969B88D65:1\r\n{SUFFIX.lower()}:3\r\nFFFF:0"
    assert listed(answer, SUFFIX)
    assert not listed(f"{SUFFIX}:0", SUFFIX)  # padding
    assert not listed("0018A45C4D1DEF81644B54AB7F969B88D65:1", SUFFIX)
    assert not listed(f"{SUFFIX}:many", SUFFIX)


async def test_only_the_prefix_is_sent_and_a_listed_password_is_refused(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    opener = install(
        monkeypatch, range_answer("0018A45C4D1DEF81644B54AB7F969B88D65:2", f"{SUFFIX}:42")
    )
    with pytest.raises(BreachedPasswordError):
        await PwnedPasswordsRange(URL).check(PASSWORD)
    (request, timeout) = opener.requests[0]
    assert request.full_url == f"{URL}/{PREFIX}"
    assert request.get_method() == "GET"
    assert request.data is None
    assert request.get_header("Add-padding") == "true"
    assert timeout == breached.TIMEOUT_SECONDS
    sent = request.full_url + repr(request.header_items())
    assert SUFFIX not in sent
    assert PASSWORD not in sent


async def test_a_password_not_listed_passes(monkeypatch: pytest.MonkeyPatch) -> None:
    install(monkeypatch, range_answer("0018A45C4D1DEF81644B54AB7F969B88D65:2", f"{SUFFIX}:0"))
    await PwnedPasswordsRange(URL).check(PASSWORD)


@pytest.mark.parametrize(
    ("answer", "logged"),
    [
        (urllib.error.HTTPError(URL, 503, "busy", {}, io.BytesIO(b"")), {"status": 503}),  # type: ignore[arg-type]
        # A redirect is not followed: urllib reports the 3xx as an error.
        (urllib.error.HTTPError(URL, 302, "moved", {}, io.BytesIO(b"")), {"status": 302}),  # type: ignore[arg-type]
        (TimeoutError("timed out"), {"error": "TimeoutError"}),
        (urllib.error.URLError("no route"), {"error": "URLError"}),
        (b"x" * (MAX_RESPONSE_BYTES + 1), {"error": "response_too_large"}),
        ("é".encode() * 10, {"error": "unexpected_response"}),
    ],
)
async def test_it_fails_open_and_logs_nothing_about_the_password(
    monkeypatch: pytest.MonkeyPatch, answer: Any, logged: dict[str, Any]
) -> None:
    install(monkeypatch, answer)
    with capture_logs() as logs:
        await PwnedPasswordsRange(URL).check(PASSWORD)
    assert len(logs) == 1
    assert logs[0]["event"] == "breached_password_check_failed"
    assert logs[0].items() >= logged.items()
    text = repr(logs)
    for secret in (PASSWORD, DIGEST, PREFIX, SUFFIX):
        assert secret not in text


async def test_without_the_check_every_password_passes() -> None:
    await NoBreachCheck().check("password")
