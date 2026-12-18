"""Auth request handling that needs no database: validation, bearer parsing, Redis down."""

from typing import Any

import pytest
from fastapi.testclient import TestClient

from qrza.core.mail import plain_address
from qrza.modules.auth.api.schemas import RegisterRequest


class _DownRedis:
    def pipeline(self, transaction: bool = True) -> Any:
        raise ConnectionError("redis down")


@pytest.mark.parametrize(
    "body",
    [
        {"email": "a@example.com", "password": "x" * 9, "display_name": "A"},
        {"email": "a@example.com", "password": "x" * 129, "display_name": "A"},
        {"email": "not-an-email", "password": "x" * 12, "display_name": "A"},
        {"email": "a@example", "password": "x" * 12, "display_name": "A"},
        {"email": "a" * 250 + "@example.com", "password": "x" * 12, "display_name": "A"},
        {"email": "a@example.com", "password": "x" * 12, "display_name": "   "},
        {"email": "a@example.com", "password": "x" * 12, "display_name": "x" * 61},
        {"email": "a@example.com", "password": "x" * 12, "display_name": "A\u0000B"},
        {"email": "a@example.com", "password": "x" * 12, "display_name": "A", "role": "admin"},
        {"email": "a\u200bb@example.com", "password": "x" * 12, "display_name": "A"},
    ],
)
def test_register_rejects_bad_input(client: TestClient, body: dict[str, Any]) -> None:
    response = client.post("/api/v1/auth/register", json=body)
    assert response.status_code == 422
    assert response.json()["code"] == "validation_failed"
    assert "x" * 9 not in response.text  # passwords are not echoed back


# Addresses the mailer refuses, or that need SMTPUTF8: no account may have one,
# or it could never get a verification or reset mail.
_UNMAILABLE_EMAILS = [
    "a,b@example.com",
    "a;b@example.com",
    "a<b@example.com",
    "a>b@example.com",
    'a"b@example.com',
    "a(b)@example.com",
    "a)b@example.com",
    "\u00e9t\u00e9@example.com",
    "a\u0430@example.com",  # Cyrillic a
]


@pytest.mark.parametrize("email", _UNMAILABLE_EMAILS)
def test_register_refuses_addresses_the_mailer_cannot_send_to(
    client: TestClient, email: str
) -> None:
    response = client.post(
        "/api/v1/auth/register",
        json={"email": email, "password": "x" * 12, "display_name": "A"},
    )
    assert (response.status_code, response.json()["code"]) == (422, "validation_failed")
    assert response.json()["errors"][0]["pointer"] == "email"


@pytest.mark.parametrize("email", _UNMAILABLE_EMAILS)
def test_forgot_refuses_addresses_the_mailer_cannot_send_to(client: TestClient, email: str) -> None:
    # Refused before the rate limits or any lookup.
    client.app.state.redis = _DownRedis()  # type: ignore[attr-defined]
    response = client.post("/api/v1/auth/password/forgot", json={"email": email})
    assert (response.status_code, response.json()["code"]) == (422, "validation_failed")
    assert response.json()["errors"][0]["pointer"] == "email"


@pytest.mark.parametrize(
    "email", ["a.b+tag@example.com", "o'brien@example.co.uk", "x_y-z@sub.example.org"]
)
def test_addresses_sign_up_accepts_are_ones_the_mailer_sends_to(email: str) -> None:
    body = RegisterRequest(email=email, password="x" * 12, display_name="A")
    assert plain_address(body.email) == email


# As JSON text, so a lone surrogate can be sent at all.
_CONTROL_EMAILS = [
    r"a\u0000@example.com",
    r"a@exa\u0007mple.com",
    r"a\u0085@example.com",
    r"\ud800",
]


@pytest.mark.parametrize("email", _CONTROL_EMAILS)
def test_login_refuses_control_characters_in_the_email(client: TestClient, email: str) -> None:
    # Refused before the rate limits, the database or any password work.
    client.app.state.redis = _DownRedis()  # type: ignore[attr-defined]
    response = client.post(
        "/api/v1/auth/login",
        content=f'{{"email": "{email}", "password": "whatever"}}',
        headers={"Content-Type": "application/json"},
    )
    assert (response.status_code, response.json()["code"]) == (422, "validation_failed")
    assert response.json()["errors"][0]["pointer"] == "email"


def test_register_refuses_a_lone_surrogate_in_the_email(client: TestClient) -> None:
    response = client.post(
        "/api/v1/auth/register",
        content=r'{"email": "a\ud800b@example.com", "password": "'
        + "x" * 12
        + '", "display_name": "A"}',
        headers={"Content-Type": "application/json"},
    )
    assert (response.status_code, response.json()["code"]) == (422, "validation_failed")


@pytest.mark.parametrize(
    "headers",
    [{}, {"Authorization": "Basic dXNlcjpwYXNz"}, {"Authorization": "Bearer "}],
)
def test_me_without_a_bearer_token_is_401(client: TestClient, headers: dict[str, str]) -> None:
    response = client.get("/api/v1/me", headers=headers)
    assert response.status_code == 401
    assert response.headers["www-authenticate"] == "Bearer"
    assert response.json()["code"] == "unauthenticated"


def test_login_fails_closed_when_redis_is_down(client: TestClient) -> None:
    client.app.state.redis = _DownRedis()  # type: ignore[attr-defined]
    response = client.post(
        "/api/v1/auth/login", json={"email": "a@example.com", "password": "whatever-it-is"}
    )
    assert response.status_code == 503
    assert response.json()["code"] == "service_unavailable"
