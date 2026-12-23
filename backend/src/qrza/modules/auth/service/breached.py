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
"""

import hashlib
import http.client
import urllib.error
import urllib.request
from dataclasses import dataclass
from typing import Any, Protocol
from urllib.parse import urlsplit

from anyio import to_thread

from qrza.core.config import Settings
from qrza.core.logging import get_logger
from qrza.modules.auth.domain.errors import BreachedPasswordError
from qrza.modules.auth.service.passwords import normalise_password

PREFIX_LENGTH = 5
# Sign-up waits on this; a slow answer is treated as no answer.
TIMEOUT_SECONDS = 3.0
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

    @classmethod
    def from_settings(cls, settings: Settings) -> "PwnedPasswordsRange":
        return cls(url=settings.pwned_passwords_url)

    async def check(self, password: str) -> None:
        prefix, suffix = sha1_parts(password)
        answer = await to_thread.run_sync(self._range, prefix)
        if answer is not None and listed(answer, suffix):
            raise BreachedPasswordError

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
