"""Twelve-factor configuration, validated at startup (SAD section 8.5).

Every setting comes from an environment variable prefixed with QRZA_, or during
development from a .env file: the repository's (``../.env`` when run from
backend/, copied from .env.example) and then backend/.env, which wins. Secrets
never have real defaults here, and QRZA_ENVIRONMENT has no default at all.
"""

import base64
import binascii
import ipaddress
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from functools import lru_cache
from pathlib import Path
from typing import Annotated
from urllib.parse import urlsplit

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict
from redis.connection import parse_url
from sqlalchemy.engine import make_url

from qrza.core.client_version import PLATFORMS, Version, parse_version
from qrza.core.signing_keys import SigningKeyError, load_configured_keys

LOCAL_APP_DB_PASSWORD = "qrza-app-local"  # noqa: S105 - local placeholder, rejected in production
LOCAL_MIGRATOR_DB_PASSWORD = "qrza-migrator-local"  # noqa: S105
LOCAL_READONLY_DB_PASSWORD = "qrza-readonly-local"  # noqa: S105
LOCAL_DB_PASSWORDS = frozenset(
    {LOCAL_APP_DB_PASSWORD, LOCAL_MIGRATOR_DB_PASSWORD, LOCAL_READONLY_DB_PASSWORD}
)
# Object storage credentials of local runs (these defaults and .env.example's),
# rejected when deployed.
LOCAL_S3_ACCESS_KEY = "qrza-local"
LOCAL_S3_SECRET_KEY = "change-me-local-only"  # noqa: S105 - local placeholder
LOCAL_S3_SECRET_KEYS = frozenset({LOCAL_S3_SECRET_KEY, "qrza-local-secret"})
# Where links in mails point when nothing else is configured (local and test
# runs only: staging and production must set QRZA_APP_BASE_URL).
LOCAL_APP_BASE_URL = "http://localhost:3000"
EXPO_PUSH_URL = "https://exp.host/--/api/v2/push/send"
# Keys for payment account numbers at rest (key id 1) and for their duplicate
# check in local and test runs only: public, so staging and production refuse
# them (32 bytes each, base64).
LOCAL_PAYMENT_ACCOUNT_KEY = "cXJ6YS1sb2NhbC1wYXltZW50LWtleS1ub3QtcmVhbCE="
LOCAL_PAYMENT_ACCOUNT_INDEX_KEY = "cXJ6YS1sb2NhbC1wYXltZW50LWluZGV4LWtleS1ubyE="
PAYMENT_ACCOUNT_KEY_BYTES = 32
PAYMENT_ACCOUNT_KEY_ID_MAX = 32767  # key_id is a smallint
# 32 random bytes nearly always hold about 30 different values; a key with
# fewer than this many was typed or padded, not drawn at random.
PAYMENT_ACCOUNT_KEY_MIN_DISTINCT_BYTES = 16
# The previous signing key verifies tokens only while ones it signed can still be
# live (15 minutes); an expiry further ahead than this is a mistake.
PREVIOUS_KEY_MAX_AHEAD = timedelta(hours=1)


def decode_payment_account_key(value: str, name: str = "payment_account_keys") -> bytes:
    """32 bytes from base64, or ValueError naming the setting (never the value)."""
    try:
        key = base64.b64decode(value.strip(), validate=True)
    except (binascii.Error, ValueError):
        raise ValueError(f"{name} must be base64") from None
    if len(key) != PAYMENT_ACCOUNT_KEY_BYTES:
        raise ValueError(f"{name} must decode to {PAYMENT_ACCOUNT_KEY_BYTES} bytes")
    return key


def parse_payment_account_keys(value: str) -> dict[int, bytes]:
    """``id:base64,id:base64`` to {key id: 32 bytes}; ids 1..32767, each once."""
    ring: dict[int, bytes] = {}
    for entry in value.split(","):
        key_id, sep, encoded = entry.strip().partition(":")
        if not sep or not key_id.isdigit():
            raise ValueError("payment_account_keys must be id:base64 pairs, comma-separated")
        number = int(key_id)
        if not 1 <= number <= PAYMENT_ACCOUNT_KEY_ID_MAX:
            raise ValueError(f"payment_account_keys ids must be 1 to {PAYMENT_ACCOUNT_KEY_ID_MAX}")
        if number in ring:
            raise ValueError("payment_account_keys lists a key id twice")
        ring[number] = decode_payment_account_key(encoded)
    return ring


def _looks_random(key: bytes) -> bool:
    return len(set(key)) >= PAYMENT_ACCOUNT_KEY_MIN_DISTINCT_BYTES


class Environment(StrEnum):
    LOCAL = "local"
    TEST = "test"
    STAGING = "staging"
    PRODUCTION = "production"


class SmtpSecurity(StrEnum):
    STARTTLS = "starttls"
    SSL = "ssl"
    # Plain text all the way: only for a local mail catcher.
    NONE = "none"


SMTP_DEFAULT_PORTS = {SmtpSecurity.STARTTLS: 587, SmtpSecurity.SSL: 465, SmtpSecurity.NONE: 25}


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="QRZA_",
        env_file=("../.env", ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # No default: a deployment that forgets to say what it is must not start as
    # "local", which relaxes several checks below.
    environment: Environment
    app_name: str = "QRZA API"
    log_level: str = "INFO"
    log_json: bool = False

    # Observability (SAD 10.1, docs/observability.md); every destination is optional.
    # Errors go to GlitchTip (Sentry-compatible) only when a DSN is set; events are
    # scrubbed to exception types and stack frames (qrza.core.telemetry).
    sentry_dsn: SecretStr | None = None
    # The deployed version, tagged on every error event.
    release: str | None = None
    # Prometheus metrics on their own port, off unless set. Binds to localhost
    # unless metrics_bind says otherwise (an address on the private network).
    metrics_port: int | None = Field(default=None, ge=1024, le=65535)
    metrics_bind: str = "127.0.0.1"

    # PostgreSQL. The API and workers connect as qrza_app (through PgBouncer when
    # deployed); migrations connect as qrza_migrator; only `qrza.cli bootstrap-db`
    # uses the admin (superuser) URL, to create the roles (SAD section 4.3).
    database_url: str = "postgresql+asyncpg://qrza_app:qrza-app-local@localhost:5432/qrza"
    migrator_database_url: str | None = None
    database_admin_url: str | None = None
    database_pool_size: int = Field(default=10, ge=1)
    database_max_overflow: int = Field(default=10, ge=0)
    # Logs every statement with its parameters (passwords hashes, tokens), so it is
    # refused outside local and test.
    database_echo: bool = False
    # Refuse to start if the connected role could bypass row-level security.
    # Cannot be turned off in production.
    database_startup_check: bool = True

    # Passwords that bootstrap-db gives the login roles. Local defaults only.
    database_app_password: SecretStr = SecretStr(LOCAL_APP_DB_PASSWORD)
    database_migrator_password: SecretStr = SecretStr(LOCAL_MIGRATOR_DB_PASSWORD)
    database_readonly_password: SecretStr = SecretStr(LOCAL_READONLY_DB_PASSWORD)

    # Redis: Celery broker and results, rate limits, short-lived caches. Staging
    # and production need a password in the URL (redis://:password@host:6379/0).
    redis_url: str = "redis://localhost:6379/0"

    # Object storage (RustFS, S3-compatible).
    s3_endpoint_url: str = "http://localhost:9000"
    # Local defaults only: staging and production refuse them.
    s3_access_key: str = LOCAL_S3_ACCESS_KEY
    s3_secret_key: SecretStr = SecretStr(LOCAL_S3_SECRET_KEY)
    s3_bucket: str = "qrza-local"
    s3_region: str = "us-east-1"
    # Base of the presigned upload and download URLs handed to clients, when the
    # endpoint the API reaches (e.g. http://rustfs:9000 inside compose) is not one
    # phones can reach. Unset: s3_endpoint_url. https outside local and test.
    s3_public_url: str | None = None

    # ES256 key pair for access tokens, as PEM (P-256). Required in staging and
    # production; local and test runs generate an ephemeral pair when unset. During a
    # rotation, put the old public key in jwt_previous_public_key so tokens it signed
    # stay valid until they expire (15 minutes).
    jwt_private_key: SecretStr | None = None
    jwt_public_key: str | None = None
    jwt_previous_public_key: str | None = None
    # When the previous key stops verifying (ISO 8601 with a time zone). Required
    # whenever jwt_previous_public_key is set: at least the access-token lifetime
    # after the rotation, and not much more. Staging and production refuse one more
    # than an hour ahead when they start.
    jwt_previous_public_key_expires_at: datetime | None = None

    # Encrypt payment account numbers and IBANs at rest (AES-256-GCM): a key ring of
    # "id:base64,id:base64", each key 32 random bytes (`openssl rand -base64 32`).
    # New values are sealed with payment_account_key_id (which may be left out when
    # the ring holds one key); each row stores the id of its key, so a retired key
    # stays in the ring until its rows are re-encrypted. Required in staging and
    # production; local and test runs fall back to a public key (id 1).
    payment_account_keys: SecretStr | None = None
    payment_account_key_id: int | None = Field(default=None, ge=1, le=PAYMENT_ACCOUNT_KEY_ID_MAX)
    # Keys the duplicate-account check (an HMAC of the number): 32 random bytes,
    # base64, separate from the ring and never rotated, or duplicates slip through.
    payment_account_index_key: SecretStr | None = None

    # Comma-separated list of origins allowed to call the API from a browser.
    cors_origins: Annotated[list[str], NoDecode] = Field(
        default_factory=lambda: ["http://localhost:3000"]
    )

    # Comma-separated addresses or networks of the reverse proxies whose
    # X-Forwarded-For gunicorn trusts (docker/gunicorn.conf.py). Empty: none, so
    # the client address is the TCP peer. Never "*".
    trusted_proxy_ips: Annotated[list[str], NoDecode] = Field(default_factory=list)

    # The oldest app versions that need no update, per X-Client platform, as
    # "ios=1.4.0,android=1.4.0,admin-web=1.0.0". Older clients get
    # X-Client-Update: recommended on every response; nothing is refused.
    client_minimum_versions: Annotated[dict[str, Version], NoDecode] = Field(default_factory=dict)

    # Argon2 hashing runs in worker threads; at most this many at once per process.
    # A request that cannot get a slot within password_hash_wait_seconds gets 503,
    # so a burst of sign-ins cannot starve the thread pool everything else uses.
    password_hash_concurrency: int = Field(default=4, ge=1, le=64)
    password_hash_wait_seconds: float = Field(default=5.0, gt=0, le=60)

    # Largest request body the API reads, in bytes; anything bigger gets 413 before
    # it is parsed. JSON bodies are small; files go to object storage, not here.
    max_request_body_bytes: int = Field(default=64 * 1024, ge=1024)

    # Where the IP-to-city database file is kept (qrza.core.ip_location): the worker
    # downloads it there each month and the API reads it to show the city next to
    # each signed-in device. Unset: nothing is downloaded and no city is shown.
    ip_city_db: Path | None = None

    # The ClamAV daemon (clamd) the file worker scans every upload with, over TCP.
    # With no host nothing is scanned (local and test only: staging and
    # production need QRZA_CLAMAV_HOST).
    clamav_host: str | None = None
    clamav_port: int = Field(default=3310, ge=1, le=65535)
    clamav_timeout_seconds: float = Field(default=30.0, gt=0, le=300)

    # Outgoing mail (verification and password reset links), sent by the worker.
    # With no host the API sends nothing (local and test only: staging and
    # production need QRZA_SMTP_HOST and QRZA_SMTP_FROM). No default points at a
    # real server.
    smtp_host: str | None = None
    # Default: 587 for starttls, 465 for ssl, 25 for none.
    smtp_port: int | None = Field(default=None, ge=1, le=65535)
    smtp_username: str | None = None
    smtp_password: SecretStr | None = None
    # The sender address, e.g. no-reply@example.com, optionally "QRZA <...>".
    smtp_from: str | None = None
    smtp_security: SmtpSecurity = SmtpSecurity.STARTTLS
    # Base of the links in mails: {base}/verify-email?token=... and
    # {base}/reset-password?token=... (the apps open those paths). https when deployed.
    app_base_url: str = LOCAL_APP_BASE_URL

    # Push notifications through Expo's push service, sent by the worker. Unset:
    # on in staging and production, off in local and test (no network there).
    push_enabled: bool | None = None
    # https outside local and test.
    expo_push_url: str = EXPO_PUSH_URL
    # Only needed when the Expo project requires access tokens for push.
    expo_access_token: SecretStr | None = None

    # Google sign-in. Comma-separated OAuth client IDs whose ID tokens the apps
    # may send to POST /auth/oauth/google (the token's aud must be one of them).
    # Empty: Google sign-in is off.
    google_client_ids: Annotated[list[str], NoDecode] = Field(default_factory=list)
    # The admin web's Authorization Code flow with PKCE: its OAuth client and the
    # redirect URI registered with Google (the admin app's callback page). All
    # three or none; the secret comes from the environment, never from code.
    google_web_client_id: str | None = None
    google_web_client_secret: SecretStr | None = None
    google_web_redirect_uri: str | None = None

    @field_validator(
        "smtp_host", "smtp_username", "smtp_from", "clamav_host", "ip_city_db", mode="before"
    )
    @classmethod
    def _blank_is_unset(cls, value: object) -> object:
        if isinstance(value, str) and not value.strip():
            return None
        return value.strip() if isinstance(value, str) else value

    @field_validator("smtp_host", "smtp_username", "smtp_from", "clamav_host")
    @classmethod
    def _single_line(cls, value: str | None) -> str | None:
        if value is not None and any(ch in value for ch in "\r\n\x00"):
            raise ValueError("must be a single line")
        return value

    @field_validator("app_base_url")
    @classmethod
    def _valid_base_url(cls, value: str) -> str:
        value = value.strip().rstrip("/")
        parts = urlsplit(value)
        if parts.scheme not in ("http", "https") or not parts.hostname:
            raise ValueError("app_base_url must be an http(s) URL")
        if parts.query or parts.fragment or parts.username or parts.password:
            raise ValueError("app_base_url must not have a query, fragment or credentials")
        return value

    @field_validator("s3_endpoint_url", "s3_public_url", mode="before")
    @classmethod
    def _valid_storage_url(cls, value: object) -> object:
        if value is None or (isinstance(value, str) and not value.strip()):
            return None
        if not isinstance(value, str):
            return value
        value = value.strip().rstrip("/")
        parts = urlsplit(value)
        if parts.scheme not in ("http", "https") or not parts.hostname:
            raise ValueError("object storage URLs must be http(s) URLs")
        if parts.path or parts.query or parts.fragment or parts.username or parts.password:
            raise ValueError("object storage URLs are a scheme, host and port only")
        return value

    @field_validator("expo_push_url")
    @classmethod
    def _valid_push_url(cls, value: str) -> str:
        parts = urlsplit(value.strip())
        if parts.scheme not in ("http", "https") or not parts.hostname:
            raise ValueError("expo_push_url must be an http(s) URL")
        if parts.query or parts.fragment or parts.username or parts.password:
            raise ValueError("expo_push_url must not have a query, fragment or credentials")
        return value.strip()

    @field_validator("google_web_client_id", "google_web_redirect_uri", mode="before")
    @classmethod
    def _blank_google_is_unset(cls, value: object) -> object:
        if isinstance(value, str):
            return value.strip() or None
        return value

    @field_validator("google_web_redirect_uri")
    @classmethod
    def _valid_redirect_uri(cls, value: str | None) -> str | None:
        if value is None:
            return None
        parts = urlsplit(value)
        if parts.scheme not in ("http", "https") or not parts.hostname:
            raise ValueError("google_web_redirect_uri must be an http(s) URL")
        if parts.query or parts.fragment or parts.username or parts.password:
            raise ValueError(
                "google_web_redirect_uri must not have a query, fragment or credentials"
            )
        return value

    @field_validator("cors_origins", "trusted_proxy_ips", "google_client_ids", mode="before")
    @classmethod
    def _split_list(cls, value: object) -> object:
        if isinstance(value, str):
            return [item.strip() for item in value.split(",") if item.strip()]
        return value

    @field_validator("client_minimum_versions", mode="before")
    @classmethod
    def _client_versions(cls, value: object) -> object:
        if not isinstance(value, str):
            return value
        found: dict[str, Version] = {}
        for item in value.split(","):
            if not item.strip():
                continue
            platform, _, text = item.strip().partition("=")
            version = parse_version(text.strip())
            if platform.strip() not in PLATFORMS or version is None:
                raise ValueError(
                    "client_minimum_versions takes platform=major.minor.patch items,"
                    " for platforms ios, android and admin-web"
                )
            found[platform.strip()] = version
        return found

    @field_validator("trusted_proxy_ips")
    @classmethod
    def _valid_proxies(cls, value: list[str]) -> list[str]:
        for item in value:
            if item == "*":
                continue  # refused below where it matters, with a clearer message
            try:
                ipaddress.ip_network(item, strict=True)
            except ValueError:
                raise ValueError("trusted_proxy_ips must be IP addresses or networks") from None
        return value

    @field_validator("jwt_previous_public_key_expires_at")
    @classmethod
    def _aware_expiry(cls, value: datetime | None) -> datetime | None:
        if value is not None and value.utcoffset() is None:
            raise ValueError("jwt_previous_public_key_expires_at needs a time zone")
        return value

    @field_validator("database_url", "migrator_database_url", "database_admin_url")
    @classmethod
    def _require_async_driver(cls, value: str | None) -> str | None:
        if value is not None and not value.startswith("postgresql+asyncpg://"):
            raise ValueError("database URLs must use the postgresql+asyncpg:// driver")
        return value

    @model_validator(mode="after")
    def _no_local_passwords_when_deployed(self) -> "Settings":
        if self.is_deployed:
            for name in ("database_url", "migrator_database_url", "database_admin_url"):
                url = getattr(self, name)
                if url is not None and make_url(url).password in LOCAL_DB_PASSWORDS:
                    raise ValueError(f"{name} uses a local default password in {self.environment}")
        return self

    @model_validator(mode="after")
    def _no_wildcards_when_deployed(self) -> "Settings":
        if self.is_deployed:
            if "*" in self.cors_origins:
                raise ValueError(f"cors_origins cannot be '*' in {self.environment}")
            if "*" in self.trusted_proxy_ips:
                raise ValueError(f"trusted_proxy_ips cannot be '*' in {self.environment}")
        return self

    @model_validator(mode="after")
    def _no_statement_echo_when_deployed(self) -> "Settings":
        if self.database_echo and self.environment not in (Environment.LOCAL, Environment.TEST):
            raise ValueError(f"database_echo cannot be turned on in {self.environment}")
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
            keys = load_configured_keys(
                private,
                self.jwt_public_key,
                self.jwt_previous_public_key,
                self.jwt_previous_public_key_expires_at,
            )
        except SigningKeyError as error:
            raise ValueError(str(error)) from None
        if keys is None and self.is_deployed:
            raise ValueError(
                f"jwt_private_key and jwt_public_key are required in {self.environment}"
            )
        return self

    @model_validator(mode="after")
    def _payment_account_keys_are_valid(self) -> "Settings":
        ring = self.payment_account_key_ring
        if self.payment_account_current_key_id not in ring:
            raise ValueError("payment_account_key_id must name a key in payment_account_keys")
        index_key = self.payment_account_index_key_bytes
        if not self.is_deployed:
            return self
        if self.payment_account_keys is None:
            raise ValueError(f"payment_account_keys is required in {self.environment}")
        if self.payment_account_index_key is None:
            raise ValueError(f"payment_account_index_key is required in {self.environment}")
        local = {
            base64.b64decode(LOCAL_PAYMENT_ACCOUNT_KEY),
            base64.b64decode(LOCAL_PAYMENT_ACCOUNT_INDEX_KEY),
        }
        if any(key in local for key in ring.values()):
            raise ValueError(f"payment_account_keys uses a local default in {self.environment}")
        if index_key in local:
            raise ValueError(
                f"payment_account_index_key uses a local default in {self.environment}"
            )
        if not all(_looks_random(key) for key in ring.values()):
            raise ValueError("payment_account_keys holds a key that is not random bytes")
        if not _looks_random(index_key):
            raise ValueError("payment_account_index_key is not random bytes")
        if index_key in ring.values():
            raise ValueError("payment_account_index_key must differ from every data key")
        return self

    @model_validator(mode="after")
    def _no_local_storage_keys_when_deployed(self) -> "Settings":
        if self.is_deployed:
            if self.s3_access_key == LOCAL_S3_ACCESS_KEY:
                raise ValueError(f"s3_access_key uses a local default in {self.environment}")
            secret = self.s3_secret_key.get_secret_value()
            if not secret or secret in LOCAL_S3_SECRET_KEYS:
                raise ValueError(f"s3_secret_key uses a local default in {self.environment}")
        return self

    @model_validator(mode="after")
    def _redis_password_when_deployed(self) -> "Settings":
        if self.is_deployed:
            try:
                # redis-py's own parser, so a password given as ?password= (TCP or
                # unix socket URLs) counts too. redis-py leaves it untyped.
                options: dict[str, object] = parse_url(self.redis_url)  # type: ignore[no-untyped-call]
                password = options.get("password")
            except ValueError:
                password = None
            if not password:
                raise ValueError(f"redis_url needs a password in {self.environment}")
        return self

    @model_validator(mode="after")
    def _previous_key_expires_soon_when_deployed(self) -> "Settings":
        expires = self.jwt_previous_public_key_expires_at
        if (
            self.is_deployed
            and expires is not None
            and expires > datetime.now(UTC) + PREVIOUS_KEY_MAX_AHEAD
        ):
            raise ValueError(
                "jwt_previous_public_key_expires_at cannot be more than an hour ahead"
                f" in {self.environment}"
            )
        return self

    @model_validator(mode="after")
    def _uploads_are_scanned(self) -> "Settings":
        if self.is_deployed and self.clamav_host is None:
            raise ValueError(f"clamav_host is required in {self.environment}")
        return self

    @model_validator(mode="after")
    def _mail_settings_are_complete(self) -> "Settings":
        if self.smtp_host is not None and self.smtp_from is None:
            raise ValueError("smtp_from is required when smtp_host is set")
        if (self.smtp_username is None) != (self.smtp_password is None):
            raise ValueError("smtp_username and smtp_password go together")
        if self.smtp_security is SmtpSecurity.NONE and self.environment not in (
            Environment.LOCAL,
            Environment.TEST,
        ):
            raise ValueError(f"smtp_security cannot be 'none' in {self.environment}")
        if self.is_deployed:
            if self.smtp_host is None:
                raise ValueError(f"smtp_host and smtp_from are required in {self.environment}")
            parts = urlsplit(self.app_base_url)
            if self.app_base_url == LOCAL_APP_BASE_URL or parts.scheme != "https":
                raise ValueError(f"app_base_url must be an https URL in {self.environment}")
        return self

    @model_validator(mode="after")
    def _push_over_https(self) -> "Settings":
        local = self.environment in (Environment.LOCAL, Environment.TEST)
        if not local and urlsplit(self.expo_push_url).scheme != "https":
            raise ValueError(f"expo_push_url must be https in {self.environment}")
        return self

    @model_validator(mode="after")
    def _google_web_settings_are_complete(self) -> "Settings":
        given = (
            self.google_web_client_id,
            self.google_web_client_secret,
            self.google_web_redirect_uri,
        )
        if any(value is None for value in given) and any(value is not None for value in given):
            raise ValueError(
                "google_web_client_id, google_web_client_secret and google_web_redirect_uri"
                " go together"
            )
        local = self.environment in (Environment.LOCAL, Environment.TEST)
        redirect = self.google_web_redirect_uri
        if redirect is not None and not local and urlsplit(redirect).scheme != "https":
            raise ValueError(f"google_web_redirect_uri must be https in {self.environment}")
        return self

    @model_validator(mode="after")
    def _storage_links_over_https(self) -> "Settings":
        local = self.environment in (Environment.LOCAL, Environment.TEST)
        if not local and urlsplit(self.s3_presign_url).scheme != "https":
            raise ValueError(
                f"s3_public_url (or s3_endpoint_url) must be https in {self.environment}"
            )
        return self

    @property
    def s3_presign_url(self) -> str:
        """Base of the presigned URLs clients get (QRZA_S3_PUBLIC_URL, else the endpoint)."""
        return self.s3_public_url or self.s3_endpoint_url

    @property
    def push_on(self) -> bool:
        """Whether the worker sends push notifications (QRZA_PUSH_ENABLED, else
        on only where deployed)."""
        return self.is_deployed if self.push_enabled is None else self.push_enabled

    @property
    def smtp_port_or_default(self) -> int:
        return self.smtp_port or SMTP_DEFAULT_PORTS[self.smtp_security]

    @property
    def is_production(self) -> bool:
        return self.environment is Environment.PRODUCTION

    @property
    def is_deployed(self) -> bool:
        return self.environment in (Environment.STAGING, Environment.PRODUCTION)

    @property
    def payment_account_key_ring(self) -> dict[int, bytes]:
        """{key id: key}: the configured ring, or the local key as id 1 where allowed."""
        given = self.payment_account_keys.get_secret_value() if self.payment_account_keys else None
        return parse_payment_account_keys(given or f"1:{LOCAL_PAYMENT_ACCOUNT_KEY}")

    @property
    def payment_account_current_key_id(self) -> int:
        """The key new values are sealed with: the one named, or the ring's only key."""
        if self.payment_account_key_id is not None:
            return self.payment_account_key_id
        ring = self.payment_account_key_ring
        if len(ring) != 1:
            raise ValueError("payment_account_key_id is required when the ring holds several keys")
        return next(iter(ring))

    @property
    def payment_account_index_key_bytes(self) -> bytes:
        """The duplicate-check key, or the local one where that is allowed."""
        secret = self.payment_account_index_key
        given = secret.get_secret_value() if secret else None
        return decode_payment_account_key(
            given or LOCAL_PAYMENT_ACCOUNT_INDEX_KEY, "payment_account_index_key"
        )


@lru_cache
def get_settings() -> Settings:
    return Settings()
