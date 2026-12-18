"""Request body size limit and oversized passwords: refused before any expensive work."""

import json
import time
from collections.abc import Iterator
from typing import Any

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.types import Message, Receive, Scope, Send

from qrza.core.body_limit import BodySizeLimitMiddleware
from qrza.core.config import Settings
from qrza.main import create_app
from qrza.modules.auth.api import schemas
from qrza.modules.auth.api.schemas import LoginRequest, RegisterRequest

LIMIT = 64 * 1024


def test_the_default_limit_is_64_kib(settings: Settings) -> None:
    assert settings.max_request_body_bytes == LIMIT


def test_a_declared_length_over_the_limit_is_refused_unread(client: TestClient) -> None:
    response = client.post(
        "/api/v1/auth/login",
        content=b"{" + b" " * LIMIT + b"}",
        headers={"Content-Type": "application/json"},
    )
    assert response.status_code == 413
    assert response.headers["content-type"] == "application/problem+json"
    body = response.json()
    assert (body["status"], body["code"]) == (413, "payload_too_large")
    assert body["request_id"] == response.headers["x-request-id"]


def test_a_chunked_body_over_the_limit_is_refused(client: TestClient) -> None:
    def chunks() -> Iterator[bytes]:
        yield b'{"email": "a@example.com", "password": "'
        for _ in range(LIMIT // 1024 + 1):
            yield b"x" * 1024
        yield b'"}'

    response = client.post(
        "/api/v1/auth/login", content=chunks(), headers={"Content-Type": "application/json"}
    )
    assert "content-length" not in {k.lower() for k in response.request.headers}
    assert (response.status_code, response.json()["code"]) == (413, "payload_too_large")


def test_requests_under_the_limit_are_unaffected(client: TestClient) -> None:
    assert client.get("/health").status_code == 200
    response = client.post(
        "/api/v1/auth/register",
        json={"email": "not-an-email", "password": "x" * 12, "display_name": "A"},
    )
    assert (response.status_code, response.json()["code"]) == (422, "validation_failed")


async def _read_body_app(scope: Scope, receive: Receive, send: Send) -> None:
    body = await Request(scope, receive).body()
    await JSONResponse({"read": len(body)})(scope, receive, send)


async def _call(
    max_bytes: int, chunks: list[bytes], headers: list[tuple[bytes, bytes]]
) -> list[Message]:
    sent: list[Message] = []
    pending = list(chunks)

    async def receive() -> Message:
        if not pending:
            return {"type": "http.disconnect"}
        chunk = pending.pop(0)
        return {"type": "http.request", "body": chunk, "more_body": bool(pending)}

    async def send(message: Message) -> None:
        sent.append(message)

    scope: Scope = {
        "type": "http",
        "method": "POST",
        "path": "/upload",
        "raw_path": b"/upload",
        "query_string": b"",
        "headers": headers,
        "scheme": "http",
        "server": ("test", 80),
    }
    await BodySizeLimitMiddleware(_read_body_app, max_bytes)(scope, receive, send)
    return sent


def _status_and_body(sent: list[Message]) -> tuple[int, dict[str, Any]]:
    start = next(m for m in sent if m["type"] == "http.response.start")
    body = b"".join(m.get("body", b"") for m in sent if m["type"] == "http.response.body")
    return int(start["status"]), json.loads(body)


async def test_streamed_chunks_are_counted_and_stopped_past_the_limit() -> None:
    sent = await _call(1024, [b"x" * 600, b"x" * 600, b"x" * 600], [])
    status, body = _status_and_body(sent)
    assert (status, body["code"]) == (413, "payload_too_large")
    # Only the 413 went out, nothing the app tried to answer instead.
    assert sum(m["type"] == "http.response.start" for m in sent) == 1


async def test_streamed_chunks_within_the_limit_reach_the_app() -> None:
    sent = await _call(1024, [b"x" * 500, b"x" * 500], [])
    assert _status_and_body(sent) == (200, {"read": 1000})


async def test_a_declared_length_over_the_limit_never_reaches_the_app() -> None:
    sent = await _call(1024, [b"x" * 10], [(b"content-length", b"1025")])
    assert _status_and_body(sent)[0] == 413


# ---------------------------------------------------------------- passwords


def _never_normalise(monkeypatch: pytest.MonkeyPatch) -> None:
    def refuse(value: str) -> str:
        # Not a ValueError or AssertionError, which pydantic would turn into a 422.
        raise RuntimeError("an oversized password must not be normalised")

    monkeypatch.setattr(schemas, "normalise_password", refuse)


@pytest.mark.parametrize("model", [LoginRequest, RegisterRequest])
def test_an_oversized_password_is_refused_before_normalising(
    model: type[LoginRequest | RegisterRequest], monkeypatch: pytest.MonkeyPatch
) -> None:
    _never_normalise(monkeypatch)
    body = {"email": "a@example.com", "password": "\ufdfa" * 513}
    if model is RegisterRequest:
        body["display_name"] = "A"
    with pytest.raises(ValidationError) as caught:
        model.model_validate(body)
    errors = caught.value.errors()
    assert [(e["loc"], e["type"]) for e in errors] == [(("password",), "string_too_long")]


def test_a_password_within_the_raw_limit_is_still_normalised_then_measured() -> None:
    # 8 characters that expand to 144 once normalised: over the 128 limit.
    with pytest.raises(ValidationError, match="string_too_long"):
        LoginRequest.model_validate({"email": "a@example.com", "password": "\ufdfa" * 8})
    ligature = LoginRequest.model_validate({"email": "a@example.com", "password": "\ufb01"})
    assert ligature.password == "fi"  # noqa: S105 - a test value


@pytest.fixture
def big_body_client(settings: Settings) -> Iterator[TestClient]:
    roomy = settings.model_copy(update={"max_request_body_bytes": 16 * 1024 * 1024})
    with TestClient(create_app(roomy)) as test_client:
        yield test_client


def test_a_9_mb_password_gets_422_quickly(
    big_body_client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    _never_normalise(monkeypatch)
    password = "\ufdfa" * (3 * 1024 * 1024)  # 9 MiB as UTF-8
    body = json.dumps({"email": "a@example.com", "password": password}, ensure_ascii=False)
    started = time.monotonic()
    response = big_body_client.post(
        "/api/v1/auth/login",
        content=body.encode(),
        headers={"Content-Type": "application/json"},
    )
    assert time.monotonic() - started < 5
    assert (response.status_code, response.json()["code"]) == (422, "validation_failed")
    assert "\ufdfa" not in response.text
