import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from qrza.core.config import Environment, Settings
from qrza.core.db_bootstrap import bootstrap_database
from qrza.main import create_app

from .signing import pem_pair

DEPLOYED_DATABASE_URL = "postgresql+asyncpg://qrza_app:app-secret-from-env@pgbouncer:6432/qrza"


@pytest.fixture(autouse=True)
def _no_database_urls_from_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    # The integration setup exports local database URLs; these tests set their own.
    for name in ("QRZA_DATABASE_URL", "QRZA_MIGRATOR_DATABASE_URL", "QRZA_DATABASE_ADMIN_URL"):
        monkeypatch.delenv(name, raising=False)


def test_reads_prefixed_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("QRZA_ENVIRONMENT", "staging")
    monkeypatch.setenv("QRZA_DATABASE_URL", DEPLOYED_DATABASE_URL)
    monkeypatch.setenv("QRZA_CORS_ORIGINS", "https://admin.example, http://localhost:3000")
    private, public = pem_pair()
    monkeypatch.setenv("QRZA_JWT_PRIVATE_KEY", private)
    monkeypatch.setenv("QRZA_JWT_PUBLIC_KEY", public)
    settings = Settings(_env_file=None)  # type: ignore[call-arg]
    assert settings.environment is Environment.STAGING
    assert settings.cors_origins == ["https://admin.example", "http://localhost:3000"]


def test_rejects_sync_database_driver() -> None:
    with pytest.raises(ValidationError):
        Settings(database_url="postgresql://u:p@localhost/db", _env_file=None)  # type: ignore[call-arg]


def test_secret_is_not_printed() -> None:
    settings = Settings(_env_file=None)  # type: ignore[call-arg]
    assert "change-me" not in repr(settings)


def _keys() -> dict[str, str]:
    private, public = pem_pair()
    return {"jwt_private_key": private, "jwt_public_key": public}


def test_openapi_hidden_in_production() -> None:
    settings = Settings(
        environment=Environment.PRODUCTION,
        database_url=DEPLOYED_DATABASE_URL,
        **_keys(),  # type: ignore[arg-type]
        _env_file=None,  # type: ignore[call-arg]
    )
    # No `with`: the lifespan (and its database role check) is not entered.
    client = TestClient(create_app(settings))
    assert client.get("/openapi.json").status_code == 404


@pytest.mark.parametrize("environment", [Environment.STAGING, Environment.PRODUCTION])
@pytest.mark.parametrize(
    "url_setting", ["database_url", "migrator_database_url", "database_admin_url"]
)
def test_deployed_environments_reject_local_database_passwords(
    environment: Environment, url_setting: str
) -> None:
    urls = {
        "database_url": DEPLOYED_DATABASE_URL,
        url_setting: "postgresql+asyncpg://qrza_migrator:qrza-migrator-local@db:5432/qrza",
    }
    with pytest.raises(ValidationError, match="local default password"):
        Settings(environment=environment, _env_file=None, **urls)  # type: ignore[call-arg]


def test_production_refuses_to_skip_the_startup_check() -> None:
    with pytest.raises(ValidationError, match="database_startup_check"):
        Settings(
            environment=Environment.PRODUCTION,
            database_url=DEPLOYED_DATABASE_URL,
            database_startup_check=False,
            _env_file=None,  # type: ignore[call-arg]
        )


async def test_bootstrap_refuses_local_role_passwords_when_deployed() -> None:
    settings = Settings(
        environment=Environment.STAGING,
        database_url=DEPLOYED_DATABASE_URL,
        database_admin_url="postgresql+asyncpg://postgres:admin-secret@db:5432/qrza",
        database_app_password="app-secret-from-env",  # type: ignore[arg-type]  # noqa: S106
        **_keys(),  # type: ignore[arg-type]
        _env_file=None,  # type: ignore[call-arg]
    )
    with pytest.raises(ValueError, match="local defaults"):
        await bootstrap_database(settings)


def test_database_urls_must_use_asyncpg() -> None:
    with pytest.raises(ValidationError, match="asyncpg"):
        Settings(migrator_database_url="postgresql://x@y/z", _env_file=None)  # type: ignore[call-arg]
