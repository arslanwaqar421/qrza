import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from qrza.core.config import Environment, Settings
from qrza.main import create_app


def test_reads_prefixed_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("QRZA_ENVIRONMENT", "staging")
    monkeypatch.setenv("QRZA_CORS_ORIGINS", "https://admin.example, http://localhost:3000")
    settings = Settings(_env_file=None)  # type: ignore[call-arg]
    assert settings.environment is Environment.STAGING
    assert settings.cors_origins == ["https://admin.example", "http://localhost:3000"]


def test_rejects_sync_database_driver() -> None:
    with pytest.raises(ValidationError):
        Settings(database_url="postgresql://u:p@localhost/db", _env_file=None)  # type: ignore[call-arg]


def test_secret_is_not_printed() -> None:
    settings = Settings(_env_file=None)  # type: ignore[call-arg]
    assert "change-me" not in repr(settings)


def test_openapi_hidden_in_production() -> None:
    settings = Settings(environment=Environment.PRODUCTION, _env_file=None)  # type: ignore[call-arg]
    with TestClient(create_app(settings)) as client:
        assert client.get("/openapi.json").status_code == 404
