from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import BaseModel

from qrza.core.config import Settings
from qrza.core.errors import PROBLEM_MEDIA_TYPE, ApiError
from qrza.main import create_app


class _Payload(BaseModel):
    amount: str


def _app_with_test_routes(settings: Settings) -> FastAPI:
    app = create_app(settings)

    @app.get("/_test/conflict")
    async def conflict() -> None:
        raise ApiError(409, "pending_settlement_exists", "A settlement is already pending.")

    @app.post("/_test/validate")
    async def validate(payload: _Payload) -> _Payload:
        return payload

    @app.get("/_test/boom")
    async def boom() -> None:
        raise RuntimeError("secret internals")

    return app


def test_api_error_is_problem_json(settings: Settings) -> None:
    with TestClient(_app_with_test_routes(settings)) as client:
        response = client.get("/_test/conflict")
    assert response.status_code == 409
    assert response.headers["content-type"] == PROBLEM_MEDIA_TYPE
    body = response.json()
    assert body["code"] == "pending_settlement_exists"
    assert body["status"] == 409
    assert body["detail"] == "A settlement is already pending."
    assert body["request_id"] == response.headers["x-request-id"]


def test_unknown_route_is_not_found_problem(client: TestClient) -> None:
    response = client.get("/nope")
    assert response.status_code == 404
    assert response.json()["code"] == "not_found"


def test_validation_errors_use_pointers(settings: Settings) -> None:
    with TestClient(_app_with_test_routes(settings)) as client:
        response = client.post("/_test/validate", json={})
    assert response.status_code == 422
    body = response.json()
    assert body["code"] == "validation_failed"
    assert body["errors"][0]["pointer"] == "amount"


def test_unhandled_error_hides_internals(settings: Settings) -> None:
    app = _app_with_test_routes(settings)
    with TestClient(app, raise_server_exceptions=False) as client:
        response = client.get("/_test/boom")
    assert response.status_code == 500
    body = response.json()
    assert body["code"] == "internal_error"
    assert "secret internals" not in response.text
