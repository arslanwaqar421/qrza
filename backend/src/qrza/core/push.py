"""Push notifications through Expo's push service, sent by the worker.

The API never talks to Expo. ``ExpoPushClient`` posts messages in batches of at
most 100 and returns one ticket per message, in order. A push token identifies
a device and a message body says what happened in someone's group, so neither
is ever logged: failures are logged by HTTP status, error type and Expo's error
code only. Redirects are refused, so the access token goes to the configured
URL and nowhere else.
"""

import http.client
import json
import urllib.error
import urllib.request
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Protocol
from urllib.parse import urlsplit

from anyio import to_thread

from qrza.core.config import Settings
from qrza.core.logging import get_logger

EXPO_BATCH_SIZE = 100
EXPO_TIMEOUT_SECONDS = 10.0
# The most of Expo's answer that is read; 100 tickets are a few kilobytes.
EXPO_MAX_RESPONSE_BYTES = 1_048_576
# Expo's ticket error for a token whose app was uninstalled or that expired.
DEVICE_NOT_REGISTERED = "DeviceNotRegistered"
_TOO_MANY_REQUESTS = 429
_SERVER_ERROR = 500

log = get_logger(__name__)


class PushError(RuntimeError):
    """Expo refused the request itself; sending it again would not help. Carries
    no token or message text."""


class PushTransientError(PushError):
    """The request may succeed later: a network error, a timeout, 429 or 5xx."""


@dataclass(frozen=True, slots=True)
class PushMessage:
    to: str = field(repr=False)
    title: str
    body: str = field(repr=False)
    data: Mapping[str, str] = field(default_factory=dict, repr=False)

    def payload(self) -> dict[str, Any]:
        return {
            "to": self.to,
            "title": self.title,
            "body": self.body,
            "data": dict(self.data),
            "sound": "default",
        }


@dataclass(frozen=True, slots=True)
class PushTicket:
    """Expo's answer for one message: accepted (no error) or refused with a code."""

    error: str | None = None


class PushSender(Protocol):
    async def send(self, messages: Sequence[PushMessage]) -> list[PushTicket]:
        """One ticket per message, in order."""


class _NoRedirects(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args: Any, **kwargs: Any) -> None:
        return None  # urllib then raises HTTPError for the 3xx answer


_OPENER = urllib.request.build_opener(_NoRedirects)


def _ticket(item: object) -> PushTicket:
    if isinstance(item, dict) and item.get("status") == "ok":
        return PushTicket()
    details = item.get("details") if isinstance(item, dict) else None
    code = details.get("error") if isinstance(details, dict) else None
    return PushTicket(error=code if isinstance(code, str) and code.isalnum() else "unknown")


@dataclass(frozen=True, slots=True)
class ExpoPushClient:
    url: str
    access_token: str | None = field(default=None, repr=False)
    timeout: float = EXPO_TIMEOUT_SECONDS

    @classmethod
    def from_settings(cls, settings: Settings) -> "ExpoPushClient":
        token = settings.expo_access_token
        return cls(
            url=settings.expo_push_url, access_token=token.get_secret_value() if token else None
        )

    async def send(self, messages: Sequence[PushMessage]) -> list[PushTicket]:
        tickets: list[PushTicket] = []
        for start in range(0, len(messages), EXPO_BATCH_SIZE):
            batch = messages[start : start + EXPO_BATCH_SIZE]
            tickets.extend(await to_thread.run_sync(self._post, batch))
        return tickets

    def _post(self, batch: Sequence[PushMessage]) -> list[PushTicket]:
        # Settings allow plain http only in local and test runs.
        if urlsplit(self.url).scheme not in ("https", "http"):
            raise PushError("unsupported push URL scheme")
        headers = {"Content-Type": "application/json", "Accept": "application/json"}
        if self.access_token:
            headers["Authorization"] = f"Bearer {self.access_token}"
        request = urllib.request.Request(  # noqa: S310 - scheme checked above
            self.url,
            data=json.dumps([m.payload() for m in batch]).encode(),
            headers=headers,
            method="POST",
        )
        try:
            with _OPENER.open(request, timeout=self.timeout) as response:
                raw = response.read(EXPO_MAX_RESPONSE_BYTES + 1)
        except urllib.error.HTTPError as error:
            status = error.code
            error.close()
            log.warning("push_send_failed", status=status)
            if status == _TOO_MANY_REQUESTS or status >= _SERVER_ERROR:
                raise PushTransientError(f"HTTP {status}") from None
            raise PushError(f"HTTP {status}") from None
        except (OSError, http.client.HTTPException, ValueError) as error:
            log.warning("push_send_failed", error=type(error).__name__)
            raise PushTransientError(type(error).__name__) from None
        if len(raw) > EXPO_MAX_RESPONSE_BYTES:
            # Not an answer Expo gives; sending again would get the same.
            log.warning("push_send_failed", error="response_too_large")
            raise PushError("response too large")
        try:
            answer = json.loads(raw)
        except ValueError as error:
            log.warning("push_send_failed", error=type(error).__name__)
            raise PushTransientError(type(error).__name__) from None
        data = answer.get("data") if isinstance(answer, dict) else None
        if not isinstance(data, list) or len(data) != len(batch):
            log.warning("push_send_failed", error="unexpected_response")
            raise PushError("unexpected response")
        return [_ticket(item) for item in data]
