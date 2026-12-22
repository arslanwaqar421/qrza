"""X-Client handling (API spec section 1.4).

The apps send ``X-Client: <platform>/<major>.<minor>.<patch>``, for example
``ios/1.4.0``, ``android/1.4.0`` or ``admin-web/1.0.0``. A well-formed value is
bound to every log line of the request; anything else is ignored, so a header
can never put arbitrary text in the logs. A client older than the minimum
configured for its platform gets ``X-Client-Update: recommended`` on every
response: a notice to update, never a refusal.
"""

import re
from collections.abc import Mapping

import structlog
from starlette.types import ASGIApp, Message, Receive, Scope, Send

HEADER = b"x-client"
UPDATE_HEADER = "X-Client-Update"
UPDATE_RECOMMENDED = "recommended"
PLATFORMS = frozenset({"ios", "android", "admin-web"})

Version = tuple[int, int, int]

_VERSION = re.compile(r"(0|[1-9][0-9]{0,3})\.(0|[1-9][0-9]{0,3})\.(0|[1-9][0-9]{0,3})")
_CLIENT = re.compile(r"(ios|android|admin-web)/(" + _VERSION.pattern + ")")


def parse_version(text: str) -> Version | None:
    match = _VERSION.fullmatch(text)
    if match is None:
        return None
    return int(match.group(1)), int(match.group(2)), int(match.group(3))


def parse_client(value: str) -> tuple[str, Version] | None:
    """The platform and version of a well-formed X-Client value, else None."""
    match = _CLIENT.fullmatch(value)
    if match is None:
        return None
    version = parse_version(match.group(2))
    return (match.group(1), version) if version is not None else None


def _header(scope: Scope) -> str | None:
    for name, value in scope.get("headers", []):
        if name == HEADER:
            text: str = value.decode("latin-1")
            return text
    return None


class ClientVersionMiddleware:
    def __init__(self, app: ASGIApp, minimum_versions: Mapping[str, Version]) -> None:
        self.app = app
        self.minimum_versions = dict(minimum_versions)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        raw = _header(scope) if scope["type"] == "http" else None
        client = parse_client(raw) if raw is not None else None
        if client is None:
            await self.app(scope, receive, send)
            return

        platform, version = client
        minimum = self.minimum_versions.get(platform)
        outdated = minimum is not None and version < minimum

        async def send_with_notice(message: Message) -> None:
            if outdated and message["type"] == "http.response.start":
                headers = list(message.get("headers", []))
                headers.append((UPDATE_HEADER.lower().encode(), UPDATE_RECOMMENDED.encode()))
                message["headers"] = headers
            await send(message)

        structlog.contextvars.bind_contextvars(client=raw)
        try:
            await self.app(scope, receive, send_with_notice)
        finally:
            structlog.contextvars.unbind_contextvars("client")
