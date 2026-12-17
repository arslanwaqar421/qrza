from typing import Any

import pytest
from fastapi.testclient import TestClient


class _FailingEngine:
    def connect(self) -> Any:
        raise ConnectionError("database down")


class _Redis:
    def __init__(self, ok: bool) -> None:
        self.ok = ok

    async def ping(self) -> bool:
        if not self.ok:
            raise ConnectionError("redis down")
        return True


def test_liveness_returns_ok(client: TestClient) -> None:
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_liveness_returns_a_request_id(client: TestClient) -> None:
    response = client.get("/health")
    assert len(response.headers["x-request-id"]) >= 8


def test_request_id_from_client_is_echoed(client: TestClient) -> None:
    response = client.get("/health", headers={"X-Request-ID": "client-supplied-1234"})
    assert response.headers["x-request-id"] == "client-supplied-1234"


def test_unsafe_request_id_is_replaced(client: TestClient) -> None:
    response = client.get("/health", headers={"X-Request-ID": "bad id <script>"})
    assert response.headers["x-request-id"] != "bad id <script>"


def test_readiness_reports_failing_dependencies(client: TestClient) -> None:
    client.app.state.db_engine = _FailingEngine()  # type: ignore[attr-defined]
    client.app.state.redis = _Redis(ok=True)  # type: ignore[attr-defined]
    response = client.get("/health/ready")
    assert response.status_code == 503
    assert response.json() == {
        "status": "unavailable",
        "checks": {"database": "fail", "redis": "ok"},
    }


@pytest.mark.integration
def test_readiness_with_real_dependencies(client: TestClient) -> None:
    response = client.get("/health/ready")
    assert response.status_code == 200
    assert response.json()["checks"] == {"database": "ok", "redis": "ok"}
