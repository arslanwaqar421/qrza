"""X-Client: parsed, bound to the request's log lines, and answered with an
update notice when the client is older than its platform's minimum."""

from collections.abc import Iterator

import pytest
import structlog
from fastapi.testclient import TestClient
from pydantic import ValidationError

from qrza.core.client_version import parse_client
from qrza.core.config import Environment, Settings
from qrza.main import create_app


def _settings(**overrides: object) -> Settings:
    return Settings(
        environment=Environment.TEST,
        database_startup_check=False,
        _env_file=None,  # type: ignore[call-arg]
        **overrides,  # type: ignore[arg-type]
    )


@pytest.fixture
def client() -> Iterator[TestClient]:
    settings = _settings(client_minimum_versions="ios=1.4.0, admin-web=1.0.0")
    with TestClient(create_app(settings)) as test_client:
        yield test_client


@pytest.mark.parametrize(
    ("value", "parsed"),
    [
        ("ios/1.4.0", ("ios", (1, 4, 0))),
        ("android/10.0.12", ("android", (10, 0, 12))),
        ("admin-web/1.0.0", ("admin-web", (1, 0, 0))),
        ("web/1.0.0", None),
        ("ios/1.4", None),
        ("ios/01.4.0", None),
        ("ios/1.4.0 ", None),
        ("ios/1.4.0\nforged=1", None),
        ("IOS/1.4.0", None),
        ("ios/99999.0.0", None),
    ],
)
def test_parse_client(value: str, parsed: object) -> None:
    assert parse_client(value) == parsed


def test_minimum_versions_from_the_environment_format() -> None:
    settings = _settings(client_minimum_versions="ios=1.4.0,android=2.0.1,admin-web=1.0.0")
    assert settings.client_minimum_versions == {
        "ios": (1, 4, 0),
        "android": (2, 0, 1),
        "admin-web": (1, 0, 0),
    }
    assert _settings().client_minimum_versions == {}


@pytest.mark.parametrize("value", ["web=1.0.0", "ios=1.4", "ios", "ios=latest"])
def test_bad_minimum_versions_are_refused(value: str) -> None:
    with pytest.raises(ValidationError, match="client_minimum_versions"):
        _settings(client_minimum_versions=value)


@pytest.mark.parametrize("value", ["ios/1.3.9", "ios/0.9.0", "admin-web/0.1.0"])
def test_an_outdated_client_is_told_to_update(client: TestClient, value: str) -> None:
    response = client.get("/health", headers={"X-Client": value})
    assert response.status_code == 200
    assert response.headers["x-client-update"] == "recommended"


def test_the_notice_comes_on_errors_too(client: TestClient) -> None:
    response = client.post("/api/v1/auth/login", json={}, headers={"X-Client": "ios/1.0.0"})
    assert response.status_code == 422
    assert response.headers["x-client-update"] == "recommended"


@pytest.mark.parametrize(
    "headers",
    [
        {"X-Client": "ios/1.4.0"},
        {"X-Client": "ios/2.0.0"},
        # No minimum for Android.
        {"X-Client": "android/0.0.1"},
        # Malformed: ignored, never a notice.
        {"X-Client": "ios/1"},
        {},
    ],
)
def test_no_notice_otherwise(client: TestClient, headers: dict[str, str]) -> None:
    response = client.get("/health", headers=headers)
    assert response.status_code == 200
    assert "x-client-update" not in response.headers


def test_browsers_may_read_the_notice(client: TestClient) -> None:
    response = client.get(
        "/health", headers={"Origin": "http://localhost:3000", "X-Client": "ios/1.0.0"}
    )
    assert "X-Client-Update" in response.headers["access-control-expose-headers"]


def test_a_well_formed_client_is_bound_to_log_lines(client: TestClient) -> None:
    seen: list[object] = []

    @client.app.get("/_client_probe")  # type: ignore[attr-defined]
    def probe() -> dict[str, str]:
        seen.append(structlog.contextvars.get_contextvars().get("client"))
        return {}

    client.get("/_client_probe", headers={"X-Client": "android/1.4.0"})
    client.get("/_client_probe", headers={"X-Client": "android/1.4.0; drop table"})
    client.get("/_client_probe")
    assert seen == ["android/1.4.0", None, None]
