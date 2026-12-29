"""RFC 9457 Problem Details error model (API spec section 4).

Clients branch on ``code``, never on ``title`` or ``detail``.
"""

import traceback
from http import HTTPStatus
from typing import Any

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from sqlalchemy.exc import DBAPIError
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from qrza.core.logging import get_logger
from qrza.core.refusals import note_problem
from qrza.core.request_id import current_request_id
from qrza.core.telemetry import report_exception

PROBLEM_MEDIA_TYPE = "application/problem+json"

log = get_logger(__name__)


class ApiError(Exception):
    """Raise from any layer to return a problem response with a stable code."""

    def __init__(
        self,
        status: int,
        code: str,
        detail: str | None = None,
        *,
        title: str | None = None,
        errors: list[dict[str, str]] | None = None,
        headers: dict[str, str] | None = None,
        extensions: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(detail or code)
        self.status = status
        self.code = code
        self.detail = detail
        self.title = title or HTTPStatus(status).phrase
        self.errors = errors
        self.headers = headers
        # Extra members of the Problem Details body (RFC 9457 section 3.2).
        self.extensions = extensions


_DEFAULT_CODES = {
    400: "bad_request",
    401: "unauthenticated",
    403: "forbidden",
    404: "not_found",
    405: "method_not_allowed",
    409: "conflict",
    413: "payload_too_large",
    415: "unsupported_media_type",
    422: "validation_failed",
    429: "rate_limited",
    500: "internal_error",
    503: "service_unavailable",
}


def problem_response(
    request: Request,
    status: int,
    code: str,
    *,
    title: str | None = None,
    detail: str | None = None,
    errors: list[dict[str, str]] | None = None,
    headers: dict[str, str] | None = None,
    extensions: dict[str, Any] | None = None,
) -> JSONResponse:
    note_problem(request, status, code)
    body: dict[str, Any] = {
        "type": "about:blank",
        "title": title or HTTPStatus(status).phrase,
        "status": status,
        "code": code,
        "instance": request.url.path,
        "request_id": current_request_id(),
    }
    if detail:
        body["detail"] = detail
    if errors:
        body["errors"] = errors
    if extensions:
        body.update({k: v for k, v in extensions.items() if k not in body})
    return JSONResponse(body, status_code=status, media_type=PROBLEM_MEDIA_TYPE, headers=headers)


def _pointer(loc: tuple[int | str, ...]) -> str:
    # Drop the leading "body" / "query" / "path" segment and use JSON-pointer style.
    parts = [str(part) for part in loc[1:]] if len(loc) > 1 else [str(p) for p in loc]
    return "/".join(parts)


async def _api_error_handler(request: Request, exc: Exception) -> JSONResponse:
    if not isinstance(exc, ApiError):  # pragma: no cover - registration guarantees the type
        raise exc
    return problem_response(
        request,
        exc.status,
        exc.code,
        title=exc.title,
        detail=exc.detail,
        errors=exc.errors,
        headers=exc.headers,
        extensions=exc.extensions,
    )


async def _http_error_handler(request: Request, exc: Exception) -> JSONResponse:
    if not isinstance(
        exc, StarletteHTTPException
    ):  # pragma: no cover - registration guarantees the type
        raise exc
    detail = exc.detail if isinstance(exc.detail, str) else None
    code = _DEFAULT_CODES.get(exc.status_code, "error")
    return problem_response(
        request,
        exc.status_code,
        code,
        detail=detail if detail != HTTPStatus(exc.status_code).phrase else None,
        headers=getattr(exc, "headers", None),
    )


async def _validation_error_handler(request: Request, exc: Exception) -> JSONResponse:
    if not isinstance(
        exc, RequestValidationError
    ):  # pragma: no cover - registration guarantees the type
        raise exc
    errors = [
        {"pointer": _pointer(tuple(err.get("loc", ()))), "message": str(err.get("msg", ""))}
        for err in exc.errors()
    ]
    return problem_response(request, 422, "validation_failed", errors=errors)


def _frames(exc: BaseException) -> list[str]:
    """Where an error came from, without anything it carried: exception types and
    code locations only. Messages are left out because they can hold data (a
    database error echoes the value it could not use, e.g. a password hash)."""
    lines: list[str] = []
    seen: set[int] = set()
    current: BaseException | None = exc
    while current is not None and id(current) not in seen:
        seen.add(id(current))
        lines.append(type(current).__qualname__)
        lines.extend(
            f"  {frame.filename}:{frame.lineno} in {frame.name}"
            for frame in traceback.extract_tb(current.__traceback__)
        )
        current = current.__cause__ or current.__context__
    return lines


def log_unhandled(path: str, exc: BaseException) -> None:
    sqlstate = None
    if isinstance(exc, DBAPIError):
        code = getattr(exc.orig, "sqlstate", None)
        sqlstate = code if isinstance(code, str) else None
    log.error(
        "unhandled_error",
        path=path,
        error_type=type(exc).__name__,
        sqlstate=sqlstate,
        frames=_frames(exc),
    )
    report_exception(exc)


class UnhandledErrorMiddleware:
    """Turns any exception that escapes the routes into a 500 problem response.

    Starlette's own last-resort handler re-raises after responding so the server
    can log it, and the server's log line holds the exception message. Here the
    error is logged once, without its message or the request body, and not
    re-raised.
    """

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        started = False

        async def tracking_send(message: Message) -> None:
            nonlocal started
            if message["type"] == "http.response.start":
                started = True
            await send(message)

        try:
            await self.app(scope, receive, tracking_send)
        except Exception as exc:
            request = Request(scope)
            log_unhandled(request.url.path, exc)
            if started:
                return  # too late for a response; the server closes the connection
            response = problem_response(request, 500, "internal_error")
            await response(scope, receive, send)


def register_error_handlers(app: FastAPI) -> None:
    app.add_exception_handler(ApiError, _api_error_handler)
    app.add_exception_handler(StarletteHTTPException, _http_error_handler)
    app.add_exception_handler(RequestValidationError, _validation_error_handler)
    # Unhandled exceptions: UnhandledErrorMiddleware, added by the app factory.
