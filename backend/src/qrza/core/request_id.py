"""X-Request-ID handling (API spec section 1.4).

The client may send an X-Request-ID; otherwise the server makes one. Either way
it is returned on the response, bound to every log line and put in errors. It
also rides in the headers of every Celery task queued while handling the request
(``TASK_HEADER``), and the worker binds it to the task's log lines, so one id
follows a request into the work it caused.
"""

import re
import uuid
from contextvars import ContextVar

import structlog
from celery.signals import before_task_publish, task_postrun, task_prerun
from starlette.types import ASGIApp, Message, Receive, Scope, Send

HEADER = "x-request-id"
_SAFE = re.compile(r"^[A-Za-z0-9._:-]{8,128}$")
TASK_HEADER = "qrza_request_id"

_request_id: ContextVar[str | None] = ContextVar("request_id", default=None)


def current_request_id() -> str | None:
    return _request_id.get()


def _pick_request_id(scope: Scope) -> str:
    for name, value in scope.get("headers", []):
        if name == HEADER.encode():
            candidate: str = value.decode("latin-1")
            if _SAFE.match(candidate):
                return candidate
            break
    return str(uuid.uuid4())


class RequestIdMiddleware:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        request_id = _pick_request_id(scope)
        token = _request_id.set(request_id)
        structlog.contextvars.bind_contextvars(request_id=request_id)

        async def send_with_header(message: Message) -> None:
            if message["type"] == "http.response.start":
                headers = list(message.get("headers", []))
                headers.append((HEADER.encode(), request_id.encode()))
                message["headers"] = headers
            await send(message)

        try:
            await self.app(scope, receive, send_with_header)
        finally:
            structlog.contextvars.unbind_contextvars("request_id")
            _request_id.reset(token)


@before_task_publish.connect
def carry_request_id(headers: dict[str, object] | None = None, **_: object) -> None:
    """Put the current request id in the headers of a task being queued."""
    request_id = _request_id.get()
    if request_id is not None and headers is not None:
        headers.setdefault(TASK_HEADER, request_id)


@task_prerun.connect
def bind_task_request_id(task: object = None, **_: object) -> None:
    """Bind the request id a task was queued with to its log lines."""
    request = getattr(task, "request", None)
    candidate = getattr(request, TASK_HEADER, None)
    if isinstance(candidate, str) and _SAFE.match(candidate):
        structlog.contextvars.bind_contextvars(request_id=candidate)


@task_postrun.connect
def unbind_task_request_id(**_: object) -> None:
    structlog.contextvars.unbind_contextvars("request_id")
