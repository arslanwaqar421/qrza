"""Breached-password check (API spec 2.4) with the Pwned Passwords range API.

k-anonymity: the password's SHA-1 is computed here, and only its first five hex
characters are sent (``GET {url}/{prefix}``). The answer lists every breached
hash suffix under that prefix, about a thousand, and the match is made here, so
neither the password nor its full hash ever leaves the process. ``Add-Padding``
asks for decoy entries (count 0) so the answer's size says nothing either.

An offline list was not chosen: the full breach corpus is tens of gigabytes, and
a short "common passwords" list misses most breached ones. The URL is a setting,
so a self-hosted mirror of the range files serves as the offline option.

The check is extra protection on top of the length rules, so it fails open: if
the service can't be reached in time or answers oddly, the password is accepted
and the failure is logged by status or error type only. Passwords, hashes and
prefixes are never logged.

Lookups run in threads of their own small pool, never anyio's shared one
(Argon2 hashing for sign-in and every other blocking call use that), and only
when one of ``MAX_LOOKUPS`` slots is free at once; otherwise the check is
skipped. The whole lookup, DNS resolution included, has a deadline (urllib's
timeout is per socket operation and does not cover DNS, so a slow-dripping
answer or a slow resolver could outlast it). A lookup past its
deadline is abandoned so the request returns on time, but its thread keeps its
slot until it ends: anyio frees its own limiter token on cancellation, so the
slots are a separate count, released by the thread itself. A stalled service
therefore ties up at most ``MAX_LOOKUPS`` threads.
"""

import hashlib
import http.client
import threading
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from typing import Any, Protocol
from urllib.parse import urlsplit

from anyio import CapacityLimiter, move_on_after, to_thread

from qrza.core.config import Settings
from qrza.core.logging import get_logger
from qrza.modules.auth.domain.errors import BreachedPasswordError
from qrza.modules.auth.service.passwords import normalise_password

PREFIX_LENGTH = 5
# Sign-up waits on this; a slow answer is treated as no answer. It bounds both
# the whole lookup and each socket operation of it.
TIMEOUT_SECONDS = 3.0
# Lookups in flight at once, abandoned ones included.
MAX_LOOKUPS = 4
# A padded answer is 800 to 1,000 lines of 40 bytes or so.
MAX_RESPONSE_BYTES = 256 * 1024

log = get_logger(__name__)


class BreachedPasswords(Protocol):
    async def check(self, password: str) -> None:
        """Raise ``BreachedPasswordError`` when the password is known to be breached."""


class NoBreachCheck:
    """No check (local and test runs, which have no network)."""

    async def check(self, password: str) -> None:
        return None


class _NoRedirects(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args: Any, **kwargs: Any) -> None:
        return None  # urllib then raises HTTPError for the 3xx answer


_OPENER = urllib.request.build_opener(_NoRedirects)


@dataclass(slots=True)
class _Claim:
    """One lookup's slot, released exactly once: by its thread when the thread
    ends, or by the request if the thread never started."""

    slots: threading.BoundedSemaphore
    lock: threading.Lock = field(default_factory=threading.Lock)
    state: str = "queued"  # then "running" (the thread releases) or "dropped"

    def start(self) -> bool:
        with self.lock:
            if self.state == "dropped":
                return False
            self.state = "running"
            return True

    def drop(self) -> None:
        with self.lock:
            if self.state == "queued":
                self.state = "dropped"
                self.slots.release()


def sha1_parts(password: str) -> tuple[str, str]:
    """The uppercase SHA-1 hex of the password, NFKC-normalised as it is when
    hashed for storage, split into (prefix, suffix). SHA-1 because the range API
    is keyed by it; it is never stored."""
    data = normalise_password(password).encode()
    digest = hashlib.sha1(data, usedforsecurity=False).hexdigest().upper()
    return digest[:PREFIX_LENGTH], digest[PREFIX_LENGTH:]


def listed(answer: str, suffix: str) -> bool:
    """Whether ``suffix`` is in a range answer with a count above 0 (padding is 0)."""
    for line in answer.splitlines():
        found, _, count = line.strip().partition(":")
        if found.upper() == suffix:
            return count.strip().isdigit() and int(count) > 0
    return False


@dataclass(frozen=True, slots=True)
class PwnedPasswordsRange:
    url: str
    timeout: float = TIMEOUT_SECONDS
    max_lookups: int = MAX_LOOKUPS
    slots: threading.BoundedSemaphore = field(init=False)
    threads: CapacityLimiter = field(init=False)

    def __post_init__(self) -> None:
        object.__setattr__(self, "slots", threading.BoundedSemaphore(self.max_lookups))
        object.__setattr__(self, "threads", CapacityLimiter(self.max_lookups))

    @classmethod
    def from_settings(cls, settings: Settings) -> "PwnedPasswordsRange":
        return cls(url=settings.pwned_passwords_url)

    async def check(self, password: str) -> None:
        prefix, suffix = sha1_parts(password)
        if not self.slots.acquire(blocking=False):
            log.warning("breached_password_check_failed", error="busy")
            return
        claim = _Claim(self.slots)
        answer: str | None = None
        try:
            with move_on_after(self.timeout) as deadline:
                answer = await to_thread.run_sync(
                    self._claimed_range, claim, prefix, abandon_on_cancel=True, limiter=self.threads
                )
        finally:
            # Frees the slot if the thread never started (the deadline, or the
            # request cancelled from outside); a started thread frees its own.
            claim.drop()
        if deadline.cancelled_caught:
            log.warning("breached_password_check_failed", error="deadline")
            return
        if answer is not None and listed(answer, suffix):
            raise BreachedPasswordError

    def _claimed_range(self, claim: _Claim, prefix: str) -> str | None:
        if not claim.start():
            return None
        try:
            return self._range(prefix)
        finally:
            self.slots.release()

    def _range(self, prefix: str) -> str | None:
        """The range answer for ``prefix``, or None when there is none to go by."""
        url = f"{self.url}/{prefix}"
        # Settings allow plain http only in local and test runs.
        if urlsplit(url).scheme not in ("https", "http"):
            log.warning("breached_password_check_failed", error="unsupported_scheme")
            return None
        request = urllib.request.Request(  # noqa: S310 - scheme checked above
            url, headers={"Add-Padding": "true", "User-Agent": "qrza-api"}, method="GET"
        )
        try:
            with _OPENER.open(request, timeout=self.timeout) as response:
                raw: bytes = response.read(MAX_RESPONSE_BYTES + 1)
        except urllib.error.HTTPError as error:
            status = error.code
            error.close()
            log.warning("breached_password_check_failed", status=status)
            return None
        except (OSError, http.client.HTTPException, ValueError) as error:
            log.warning("breached_password_check_failed", error=type(error).__name__)
            return None
        if len(raw) > MAX_RESPONSE_BYTES:
            log.warning("breached_password_check_failed", error="response_too_large")
            return None
        try:
            return raw.decode("ascii")
        except UnicodeDecodeError:
            log.warning("breached_password_check_failed", error="unexpected_response")
            return None
