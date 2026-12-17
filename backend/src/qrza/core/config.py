"""Twelve-factor configuration, validated at startup (SAD section 8.5).

Every setting comes from an environment variable prefixed with QRZA_, or from a
local .env file during development. Secrets never have real defaults here.
"""

from enum import StrEnum
from functools import lru_cache
from typing import Annotated

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict
from sqlalchemy.engine import make_url

from qrza.core.signing_keys import SigningKeyError, load_configured_keys

LOCAL_APP_DB_PASSWORD = "qrza-app-local"  # noqa: S105 - local placeholder, rejected in production
LOCAL_MIGRATOR_DB_PASSWORD = "qrza-migrator-local"  # noqa: S105
LOCAL_READONLY_DB_PASSWORD = "qrza-readonly-local"  # noqa: S105
LOCAL_DB_PASSWORDS = frozenset(
    {LOCAL_APP_DB_PASSWORD, LOCAL_MIGRATOR_DB_PASSWORD, LOCAL_READONLY_DB_PASSWORD}
)


class Environment(StrEnum):
    LOCAL = "local"
    TEST = "test"
    STAGING = "staging"
    PRODUCTION = "production"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="QRZA_",
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    environment: Environment = Environment.LOCAL
    app_name: str = "QRZA API"
    log_level: str = "INFO"
    log_json: bool = False

    # PostgreSQL. The API and workers connect as qrza_app (through PgBouncer when
    # deployed); migrations connect as qrza_migrator; only `qrza.cli bootstrap-db`
    # uses the admin (superuser) URL, to create the roles (SAD section 4.3).
    database_url: str = "postgresql+asyncpg://qrza_app:qrza-app-local@localhost:5432/qrza"
    migrator_database_url: str | None = None
    database_admin_url: str | None = None
    database_pool_size: int = Field(default=10, ge=1)
    database_max_overflow: int = Field(default=10, ge=0)
    database_echo: bool = False
    # Refuse to start if the connected role could bypass row-level security.
    # Cannot be turned off in production.
    database_startup_check: bool = True

    # Passwords that bootstrap-db gives the login roles. Local defaults only.
    database_app_password: SecretStr = SecretStr(LOCAL_APP_DB_PASSWORD)
    database_migrator_password: SecretStr = SecretStr(LOCAL_MIGRATOR_DB_PASSWORD)
    database_readonly_password: SecretStr = SecretStr(LOCAL_READONLY_DB_PASSWORD)

    # Redis: Celery broker and results, rate limits, short-lived caches.
    redis_url: str = "redis://localhost:6379/0"

    # Object storage (RustFS, S3-compatible).
    s3_endpoint_url: str = "http://localhost:9000"
    s3_access_key: str = "qrza-local"
    s3_secret_key: SecretStr = SecretStr("change-me-local-only")
    s3_bucket: str = "qrza-local"
    s3_region: str = "us-east-1"

    # ES256 key pair for access tokens, as PEM (P-256). Required in staging and
    # production; local and test runs generate an ephemeral pair when unset. During a
    # rotation, put the old public key in jwt_previous_public_key so tokens it signed
    # stay valid until they expire (15 minutes).
    jwt_private_key: SecretStr | None = None
    jwt_public_key: str | None = None
    jwt_previous_public_key: str | None = None

    # Comma-separated list of origins allowed to call the API from a browser.
    cors_origins: Annotated[list[str], NoDecode] = Field(
        default_factory=lambda: ["http://localhost:3000"]
    )

    @field_validator("cors_origins", mode="before")
    @classmethod
    def _split_origins(cls, value: object) -> object:
        if isinstance(value, str):
            return [item.strip() for item in value.split(",") if item.strip()]
        return value

    @field_validator("database_url", "migrator_database_url", "database_admin_url")
    @classmethod
    def _require_async_driver(cls, value: str | None) -> str | None:
        if value is not None and not value.startswith("postgresql+asyncpg://"):
            raise ValueError("database URLs must use the postgresql+asyncpg:// driver")
        return value

    @model_validator(mode="after")
    def _no_local_passwords_when_deployed(self) -> "Settings":
        if self.environment in (Environment.STAGING, Environment.PRODUCTION):
            for name in ("database_url", "migrator_database_url", "database_admin_url"):
                url = getattr(self, name)
                if url is not None and make_url(url).password in LOCAL_DB_PASSWORDS:
                    raise ValueError(f"{name} uses a local default password in {self.environment}")
        return self

    @model_validator(mode="after")
    def _startup_check_on_in_production(self) -> "Settings":
        if self.is_production and not self.database_startup_check:
            raise ValueError("database_startup_check cannot be turned off in production")
        return self

    @model_validator(mode="after")
    def _signing_keys_are_valid(self) -> "Settings":
        private = self.jwt_private_key.get_secret_value() if self.jwt_private_key else None
        try:
            keys = load_configured_keys(private, self.jwt_public_key, self.jwt_previous_public_key)
        except SigningKeyError as error:
            raise ValueError(str(error)) from None
        if keys is None and self.environment in (Environment.STAGING, Environment.PRODUCTION):
            raise ValueError(
                f"jwt_private_key and jwt_public_key are required in {self.environment}"
            )
        return self

    @property
    def is_production(self) -> bool:
        return self.environment is Environment.PRODUCTION


@lru_cache
def get_settings() -> Settings:
    return Settings()
