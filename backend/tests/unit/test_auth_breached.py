"""The breached-password check, with no network: the opener it reads through is faked."""

import hashlib
import io
import threading
import time
import urllib.error
import urllib.request
from typing import Any

import anyio
import pytest
from structlog.testing import capture_logs

from qrza.modules.auth.domain.errors import BreachedPasswordError
from qrza.modules.auth.service import breached
from qrza.modules.auth.service.breached import (
    MAX_LOOKUPS,
    MAX_RESPONSE_BYTES,
    NoBreachCheck,
    PwnedPasswordsRange,
    _Claim,
    listed,
    sha1_parts,
)

URL = "https://api.pwnedpasswords.com/range"
PASSWORD = "correct horse battery"  # noqa: S105 - a test password
DIGEST = hashlib.sha1(PASSWORD.encode(), usedforsecurity=False).hexdigest().upper()
PREFIX, SUFFIX = DIGEST[:5], DIGEST[5:]


class FakeOpener:
    """Answers with ``answer``: bytes, or an exception to raise; after ``delay`` seconds."""

    def __init__(self, answer: Any, delay: float = 0.0) -> None:
        self.answer = answer
        self.delay = delay
        self.requests: list[tuple[urllib.request.Request, float]] = []

    def open(self, request: urllib.request.Request, timeout: float) -> io.BytesIO:
        self.requests.append((request, timeout))
        time.sleep(self.delay)
        if isinstance(self.answer, Exception):
            raise self.answer
        return io.BytesIO(self.answer)


def install(monkeypatch: pytest.MonkeyPatch, answer: Any, delay: float = 0.0) -> FakeOpener:
    opener = FakeOpener(answer, delay)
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


async def test_with_every_lookup_slot_taken_it_fails_open_without_a_lookup(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    opener = install(monkeypatch, range_answer(f"{SUFFIX}:42"))
    checker = PwnedPasswordsRange(URL, max_lookups=1)
    assert checker.slots.acquire(blocking=False)
    with capture_logs() as logs:
        await checker.check(PASSWORD)
    assert opener.requests == []
    assert [(e["event"], e["error"]) for e in logs] == [("breached_password_check_failed", "busy")]
    assert PwnedPasswordsRange(URL).max_lookups == MAX_LOOKUPS


async def test_a_lookup_past_its_deadline_fails_open_on_time(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # The answer would refuse the password, but it comes too late.
    opener = install(monkeypatch, range_answer(f"{SUFFIX}:42"), delay=0.8)
    checker = PwnedPasswordsRange(URL, timeout=0.2, max_lookups=1)
    started = time.monotonic()
    with capture_logs() as logs:
        await checker.check(PASSWORD)
    assert time.monotonic() - started < 0.6
    assert len(opener.requests) == 1
    assert [(e["event"], e["error"]) for e in logs] == [
        ("breached_password_check_failed", "deadline")
    ]
    assert repr(logs).count(PREFIX) == 0
    # The abandoned lookup keeps its slot until its thread ends, then frees it.
    with capture_logs() as busy:
        await checker.check(PASSWORD)
    assert [e["error"] for e in busy] == ["busy"]
    assert len(opener.requests) == 1
    freed = time.monotonic() + 3
    while not checker.slots.acquire(blocking=False):
        assert time.monotonic() < freed, "the abandoned lookup never freed its slot"
        await anyio.sleep(0.05)


async def test_a_check_cancelled_from_outside_before_its_thread_starts_frees_its_slot(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    opener = install(monkeypatch, range_answer(f"{SUFFIX}:42"))
    checker = PwnedPasswordsRange(URL, max_lookups=1)
    # With the thread pool full, the lookup stays queued until it is cancelled.
    holder = object()
    await checker.threads.acquire_on_behalf_of(holder)
    with anyio.move_on_after(0.1) as outer:
        await checker.check(PASSWORD)
    assert outer.cancelled_caught
    checker.threads.release_on_behalf_of(holder)
    assert opener.requests == []
    assert checker.slots.acquire(blocking=False)


async def test_finished_lookups_give_their_slot_back(monkeypatch: pytest.MonkeyPatch) -> None:
    install(monkeypatch, range_answer(f"{SUFFIX}:0"))
    checker = PwnedPasswordsRange(URL, max_lookups=1)
    for _ in range(3):
        await checker.check(PASSWORD)
    install(monkeypatch, urllib.error.URLError("no route"))
    await checker.check(PASSWORD)
    assert checker.slots.acquire(blocking=False)


def test_a_lookup_dropped_before_its_thread_starts_frees_its_slot_once() -> None:
    slots = threading.BoundedSemaphore(1)
    assert slots.acquire(blocking=False)
    claim = _Claim(slots)
    claim.drop()
    assert not claim.start()
    claim.drop()  # a second drop releases nothing (BoundedSemaphore would raise)
    assert slots.acquire(blocking=False)
    running = _Claim(slots)
    assert running.start()
    running.drop()  # the thread releases a running lookup's slot, not the request
    assert not slots.acquire(blocking=False)


async def test_without_the_check_every_password_passes() -> None:
    await NoBreachCheck().check("password")
