import runpy
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from qrza.core.config import (
    LOCAL_MIGRATOR_DB_PASSWORD,
    LOCAL_READONLY_DB_PASSWORD,
    Environment,
    Settings,
    get_settings,
)
from qrza.core.db import create_engine
from qrza.core.db_bootstrap import bootstrap_database
from qrza.main import create_app

from .signing import pem_pair

DEPLOYED_DATABASE_URL = "postgresql+asyncpg://qrza_app:app-secret-from-env@pgbouncer:6432/qrza"


@pytest.fixture(autouse=True)
def _no_settings_from_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    # The integration setup exports local settings; these tests set their own.
    for name in (
        "QRZA_ENVIRONMENT",
        "QRZA_DATABASE_URL",
        "QRZA_MIGRATOR_DATABASE_URL",
        "QRZA_DATABASE_ADMIN_URL",
        "QRZA_CORS_ORIGINS",
        "QRZA_TRUSTED_PROXY_IPS",
        "QRZA_DATABASE_ECHO",
    ):
        monkeypatch.delenv(name, raising=False)


def _local(**values: object) -> Settings:
    return Settings(environment=Environment.LOCAL, _env_file=None, **values)  # type: ignore[call-arg,arg-type]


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


def test_environment_must_be_set_explicitly() -> None:
    with pytest.raises(ValidationError, match="environment"):
        Settings(_env_file=None)  # type: ignore[call-arg]


def test_local_tooling_reads_the_environment_from_the_env_file(tmp_path: Path) -> None:
    example = (Path(__file__).resolve().parents[2] / ".env.example").read_text()
    env_file = tmp_path / ".env"
    env_file.write_text(example)
    settings = Settings(_env_file=env_file)  # type: ignore[call-arg]
    assert settings.environment is Environment.LOCAL


def test_rejects_sync_database_driver() -> None:
    with pytest.raises(ValidationError):
        _local(database_url="postgresql://u:p@localhost/db")


def test_secret_is_not_printed() -> None:
    assert "change-me" not in repr(_local())


@pytest.mark.parametrize("environment", [Environment.STAGING, Environment.PRODUCTION])
def test_statement_echo_is_refused_when_deployed(environment: Environment) -> None:
    with pytest.raises(ValidationError, match="database_echo"):
        Settings(
            environment=environment,
            database_url=DEPLOYED_DATABASE_URL,
            database_echo=True,
            **_keys(),  # type: ignore[arg-type]
            _env_file=None,  # type: ignore[call-arg]
        )


def test_statement_echo_is_allowed_locally() -> None:
    assert _local(database_echo=True).database_echo


def test_engine_hides_statement_parameters() -> None:
    engine = create_engine(_local())
    assert engine.sync_engine.hide_parameters


@pytest.mark.parametrize("environment", [Environment.STAGING, Environment.PRODUCTION])
@pytest.mark.parametrize("setting", ["cors_origins", "trusted_proxy_ips"])
def test_wildcards_are_refused_when_deployed(environment: Environment, setting: str) -> None:
    with pytest.raises(ValidationError, match=f"{setting} cannot be"):
        Settings(
            environment=environment,
            database_url=DEPLOYED_DATABASE_URL,
            **{setting: "*"},  # type: ignore[arg-type]
            **_keys(),  # type: ignore[arg-type]
            _env_file=None,  # type: ignore[call-arg]
        )


def test_trusted_proxies_default_to_none_and_parse(monkeypatch: pytest.MonkeyPatch) -> None:
    assert _local().trusted_proxy_ips == []
    monkeypatch.setenv("QRZA_TRUSTED_PROXY_IPS", "10.0.0.5, 172.18.0.0/16,fd00::/8")
    assert _local().trusted_proxy_ips == ["10.0.0.5", "172.18.0.0/16", "fd00::/8"]


@pytest.mark.parametrize("value", ["proxy.internal", "10.0.0.1/8", "300.1.1.1"])
def test_trusted_proxies_must_be_addresses_or_networks(value: str) -> None:
    with pytest.raises(ValidationError, match="trusted_proxy_ips"):
        _local(trusted_proxy_ips=value)


def test_cors_never_allows_credentials() -> None:
    client = TestClient(create_app(_local(database_startup_check=False)))
    response = client.options(
        "/health",
        headers={
            "Origin": "http://localhost:3000",
            "Access-Control-Request-Method": "POST",
            "Access-Control-Request-Headers": "authorization",
        },
    )
    assert response.headers["access-control-allow-origin"] == "http://localhost:3000"
    assert "access-control-allow-credentials" not in response.headers


def _keys() -> dict[str, str]:
    private, public = pem_pair()
    return {"jwt_private_key": private, "jwt_public_key": public}


@pytest.mark.parametrize("environment", [Environment.STAGING, Environment.PRODUCTION])
def test_api_docs_hidden_when_deployed(environment: Environment) -> None:
    settings = Settings(
        environment=environment,
        database_url=DEPLOYED_DATABASE_URL,
        **_keys(),  # type: ignore[arg-type]
        _env_file=None,  # type: ignore[call-arg]
    )
    # No `with`: the lifespan (and its database role check) is not entered.
    client = TestClient(create_app(settings))
    for path in ("/openapi.json", "/docs", "/redoc"):
        assert client.get(path).status_code == 404


@pytest.mark.parametrize("environment", [Environment.LOCAL, Environment.TEST])
def test_api_docs_served_locally(environment: Environment) -> None:
    settings = Settings(environment=environment, database_startup_check=False, _env_file=None)  # type: ignore[call-arg]
    client = TestClient(create_app(settings))
    assert client.get("/openapi.json").status_code == 200
    assert client.get("/docs").status_code == 200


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
        # Set explicitly, so a CI environment that exports real role passwords
        # cannot turn this into a connection attempt.
        database_migrator_password=LOCAL_MIGRATOR_DB_PASSWORD,  # type: ignore[arg-type]
        database_readonly_password=LOCAL_READONLY_DB_PASSWORD,  # type: ignore[arg-type]
        **_keys(),  # type: ignore[arg-type]
        _env_file=None,  # type: ignore[call-arg]
    )
    with pytest.raises(ValueError, match="local defaults"):
        await bootstrap_database(settings)


def test_database_urls_must_use_asyncpg() -> None:
    with pytest.raises(ValidationError, match="asyncpg"):
        _local(migrator_database_url="postgresql://x@y/z")


@pytest.mark.parametrize(
    ("configured", "forwarded"), [("", ""), ("10.0.0.5, fd00::/8", "10.0.0.5,fd00::/8")]
)
def test_gunicorn_trusts_only_the_configured_proxies(
    monkeypatch: pytest.MonkeyPatch, configured: str, forwarded: str
) -> None:
    monkeypatch.setenv("QRZA_ENVIRONMENT", "local")
    monkeypatch.setenv("QRZA_TRUSTED_PROXY_IPS", configured)
    get_settings.cache_clear()
    try:
        conf = runpy.run_path(str(Path(__file__).resolve().parents[1] / "docker/gunicorn.conf.py"))
    finally:
        get_settings.cache_clear()
    assert conf["forwarded_allow_ips"] == forwarded


def test_gunicorn_refuses_to_trust_every_proxy(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("QRZA_ENVIRONMENT", "local")
    monkeypatch.setenv("QRZA_TRUSTED_PROXY_IPS", "*")
    get_settings.cache_clear()
    try:
        with pytest.raises(SystemExit, match="not allowed"):
            runpy.run_path(str(Path(__file__).resolve().parents[1] / "docker/gunicorn.conf.py"))
    finally:
        get_settings.cache_clear()
