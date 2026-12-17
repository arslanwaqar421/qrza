"""Twelve-factor configuration, validated at startup (SAD section 8.5).

Every setting comes from an environment variable prefixed with QRZA_, or from a
local .env file during development. Secrets never have real defaults here.
"""

from enum import StrEnum
from functools import lru_cache
from typing import Annotated

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict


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

    # PostgreSQL. The API and workers connect as the application role.
    database_url: str = "postgresql+asyncpg://qrza:qrza@localhost:5432/qrza"
    database_pool_size: int = Field(default=10, ge=1)
    database_echo: bool = False

    # Redis: Celery broker and results, rate limits, short-lived caches.
    redis_url: str = "redis://localhost:6379/0"

    # Object storage (RustFS, S3-compatible).
    s3_endpoint_url: str = "http://localhost:9000"
    s3_access_key: str = "qrza-local"
    s3_secret_key: SecretStr = SecretStr("change-me-local-only")
    s3_bucket: str = "qrza-local"
    s3_region: str = "us-east-1"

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

    @field_validator("database_url")
    @classmethod
    def _require_async_driver(cls, value: str) -> str:
        if not value.startswith("postgresql+asyncpg://"):
            raise ValueError("database_url must use the postgresql+asyncpg:// driver")
        return value

    @property
    def is_production(self) -> bool:
        return self.environment is Environment.PRODUCTION


@lru_cache
def get_settings() -> Settings:
    return Settings()
