import base64
import runpy
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from qrza.core.config import (
    LOCAL_APP_BASE_URL,
    LOCAL_MIGRATOR_DB_PASSWORD,
    LOCAL_PAYMENT_ACCOUNT_INDEX_KEY,
    LOCAL_PAYMENT_ACCOUNT_KEY,
    LOCAL_READONLY_DB_PASSWORD,
    LOCAL_S3_ACCESS_KEY,
    LOCAL_S3_SECRET_KEY,
    Environment,
    Settings,
    SmtpSecurity,
    get_settings,
)
from qrza.core.db import create_engine
from qrza.core.db_bootstrap import bootstrap_database
from qrza.main import create_app

from .signing import pem_pair

DEPLOYED_DATABASE_URL = "postgresql+asyncpg://qrza_app:app-secret-from-env@pgbouncer:6432/qrza"
DEPLOYED_SERVICES = {
    "redis_url": "redis://:redis-secret-from-env@redis:6379/0",
    "s3_access_key": "qrza-api",
    "s3_secret_key": "s3-secret-from-env",
    "s3_public_url": "https://files.qrza.example",
    "smtp_host": "smtp.mail.example",
    "clamav_host": "clamav",
    "smtp_from": "QRZA <no-reply@qrza.example>",
    "app_base_url": "https://app.qrza.example",
    # Not real keys: fixed test bytes, base64.
    "payment_account_keys": f"1:{base64.b64encode(bytes(range(32))).decode()}",
    "payment_account_index_key": base64.b64encode(bytes(range(32, 64))).decode(),
}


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
        "QRZA_REDIS_URL",
        "QRZA_S3_ACCESS_KEY",
        "QRZA_S3_SECRET_KEY",
        "QRZA_S3_ENDPOINT_URL",
        "QRZA_S3_PUBLIC_URL",
        "QRZA_JWT_PREVIOUS_PUBLIC_KEY",
        "QRZA_JWT_PREVIOUS_PUBLIC_KEY_EXPIRES_AT",
        "QRZA_SMTP_HOST",
        "QRZA_CLAMAV_HOST",
        "QRZA_CLAMAV_PORT",
        "QRZA_CLAMAV_TIMEOUT_SECONDS",
        "QRZA_SMTP_PORT",
        "QRZA_SMTP_USERNAME",
        "QRZA_SMTP_PASSWORD",
        "QRZA_SMTP_FROM",
        "QRZA_SMTP_SECURITY",
        "QRZA_APP_BASE_URL",
        "QRZA_PAYMENT_ACCOUNT_KEYS",
        "QRZA_PAYMENT_ACCOUNT_KEY_ID",
        "QRZA_PAYMENT_ACCOUNT_INDEX_KEY",
        "QRZA_GOOGLE_CLIENT_IDS",
        "QRZA_GOOGLE_WEB_CLIENT_ID",
        "QRZA_GOOGLE_WEB_CLIENT_SECRET",
        "QRZA_GOOGLE_WEB_REDIRECT_URI",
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
    for name, value in DEPLOYED_SERVICES.items():
        monkeypatch.setenv(f"QRZA_{name.upper()}", value)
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
            **_deployed_secrets(),  # type: ignore[arg-type]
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
            **_deployed_secrets(),  # type: ignore[arg-type]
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


def _deployed_secrets() -> dict[str, str]:
    """Everything a deployed environment needs besides its database URL."""
    private, public = pem_pair()
    return {"jwt_private_key": private, "jwt_public_key": public, **DEPLOYED_SERVICES}


@pytest.mark.parametrize("environment", [Environment.STAGING, Environment.PRODUCTION])
def test_api_docs_hidden_when_deployed(environment: Environment) -> None:
    settings = Settings(
        environment=environment,
        database_url=DEPLOYED_DATABASE_URL,
        **_deployed_secrets(),  # type: ignore[arg-type]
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
        **_deployed_secrets(),  # type: ignore[arg-type]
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


def _deployed(environment: Environment, **values: object) -> Settings:
    return Settings(
        environment=environment,
        database_url=DEPLOYED_DATABASE_URL,
        _env_file=None,  # type: ignore[call-arg]
        **{**_deployed_secrets(), **values},  # type: ignore[arg-type]
    )


@pytest.mark.parametrize("environment", [Environment.STAGING, Environment.PRODUCTION])
@pytest.mark.parametrize(
    ("values", "message"),
    [
        ({"s3_access_key": LOCAL_S3_ACCESS_KEY}, "s3_access_key uses a local default"),
        ({"s3_secret_key": LOCAL_S3_SECRET_KEY}, "s3_secret_key uses a local default"),
        ({"s3_secret_key": "qrza-local-secret"}, "s3_secret_key uses a local default"),
        ({"s3_secret_key": ""}, "s3_secret_key uses a local default"),
    ],
)
def test_deployed_environments_reject_local_storage_keys(
    environment: Environment, values: dict[str, str], message: str
) -> None:
    with pytest.raises(ValidationError, match=message) as caught:
        _deployed(environment, **values)
    assert "qrza-local-secret" not in str(caught.value)


@pytest.mark.parametrize("environment", [Environment.STAGING, Environment.PRODUCTION])
def test_deployed_presigned_links_are_https(environment: Environment) -> None:
    with pytest.raises(ValidationError, match="must be https"):
        _deployed(environment, s3_public_url="http://files.qrza.example")
    with pytest.raises(ValidationError, match="must be https"):
        _deployed(environment, s3_public_url=None, s3_endpoint_url="http://rustfs:9000")
    internal = _deployed(environment, s3_endpoint_url="http://rustfs:9000")
    assert internal.s3_presign_url == "https://files.qrza.example"
    direct = _deployed(environment, s3_public_url="", s3_endpoint_url="https://s3.qrza.example/")
    assert direct.s3_presign_url == "https://s3.qrza.example"


@pytest.mark.parametrize(
    "url",
    ["ftp://files.example", "https://", "https://files.example/bucket", "https://u:p@x.example"],
)
def test_storage_urls_are_a_scheme_host_and_port(url: str) -> None:
    with pytest.raises(ValidationError, match="object storage URLs"):
        _local(s3_public_url=url)


def test_the_storage_defaults_are_the_local_ones() -> None:
    settings = _local()
    assert settings.s3_access_key == LOCAL_S3_ACCESS_KEY
    assert settings.s3_secret_key.get_secret_value() == LOCAL_S3_SECRET_KEY


@pytest.mark.parametrize("environment", [Environment.STAGING, Environment.PRODUCTION])
@pytest.mark.parametrize(
    "url",
    [
        "redis://redis:6379/0",
        "rediss://redis:6380/0",
        "redis://qrza@redis:6379/0",
        "redis://qrza:@redis:6379/0",
        "redis://redis:6379/0?password=",
        "unix:///run/redis/redis.sock",
    ],
)
def test_deployed_environments_need_a_redis_password(environment: Environment, url: str) -> None:
    with pytest.raises(ValidationError, match="redis_url needs a password"):
        _deployed(environment, redis_url=url)


@pytest.mark.parametrize(
    "url",
    [
        "redis://:secret@redis:6379/0",
        "rediss://qrza:secret@redis:6380/0",
        "redis://redis:6379/0?password=secret",
        "unix:///run/redis/redis.sock?password=secret",
    ],
)
def test_a_redis_url_with_a_password_is_accepted_when_deployed(url: str) -> None:
    assert _deployed(Environment.PRODUCTION, redis_url=url).redis_url == url


def test_local_runs_keep_their_defaults() -> None:
    settings = _local()
    assert settings.redis_url == "redis://localhost:6379/0"


@pytest.mark.parametrize("environment", [Environment.STAGING, Environment.PRODUCTION])
def test_a_previous_key_expiry_far_ahead_is_refused_when_deployed(
    environment: Environment,
) -> None:
    with pytest.raises(ValidationError, match="more than an hour ahead"):
        _deployed(
            environment,
            jwt_previous_public_key=pem_pair()[1],
            jwt_previous_public_key_expires_at=datetime.now(UTC) + timedelta(hours=2),
        )


def test_a_previous_key_expiring_within_the_hour_is_accepted_when_deployed() -> None:
    expires = datetime.now(UTC) + timedelta(minutes=50)
    settings = _deployed(
        Environment.PRODUCTION,
        jwt_previous_public_key=pem_pair()[1],
        jwt_previous_public_key_expires_at=expires,
    )
    assert settings.jwt_previous_public_key_expires_at == expires


# ---------------------------------------------------------------- mail


def test_mail_is_off_locally_by_default() -> None:
    settings = _local()
    assert settings.smtp_host is None
    assert settings.smtp_security is SmtpSecurity.STARTTLS
    assert settings.app_base_url == LOCAL_APP_BASE_URL


@pytest.mark.parametrize("environment", [Environment.STAGING, Environment.PRODUCTION])
@pytest.mark.parametrize(
    ("values", "message"),
    [
        ({"smtp_host": None}, "smtp_host and smtp_from are required"),
        ({"smtp_host": ""}, "smtp_host and smtp_from are required"),
        ({"smtp_from": None}, "smtp_from is required"),
        ({"app_base_url": LOCAL_APP_BASE_URL}, "app_base_url must be an https URL"),
        ({"app_base_url": "http://app.qrza.example"}, "app_base_url must be an https URL"),
        ({"smtp_security": "none"}, "smtp_security cannot be 'none'"),
    ],
)
def test_deployed_environments_need_real_mail_settings(
    environment: Environment, values: dict[str, object], message: str
) -> None:
    with pytest.raises(ValidationError, match=message):
        _deployed(environment, **values)


def test_deployed_mail_settings_are_accepted() -> None:
    settings = _deployed(
        Environment.PRODUCTION,
        smtp_security="ssl",
        smtp_username="qrza",
        smtp_password="smtp-secret-from-env",  # noqa: S106 - a test value
        app_base_url="https://app.qrza.example/",
    )
    assert settings.smtp_port_or_default == 465
    assert settings.app_base_url == "https://app.qrza.example"


@pytest.mark.parametrize(
    ("values", "message"),
    [
        ({"smtp_username": "qrza"}, "smtp_username and smtp_password go together"),
        ({"smtp_password": "secret"}, "smtp_username and smtp_password go together"),
        ({"smtp_from": "a@b.example\r\nBcc: x@y.example"}, "single line"),
        ({"app_base_url": "ftp://files.example"}, "http\\(s\\) URL"),
        ({"app_base_url": "https://app.example/?next=evil"}, "query"),
    ],
)
def test_mail_settings_are_checked(values: dict[str, object], message: str) -> None:
    with pytest.raises(ValidationError, match=message):
        _local(**{"smtp_host": "localhost", "smtp_from": "dev@qrza.example", **values})


def test_plain_smtp_is_allowed_for_a_local_mail_catcher() -> None:
    settings = _local(smtp_host="localhost", smtp_from="dev@qrza.example", smtp_security="none")
    assert settings.smtp_port_or_default == 25


# ---------------------------------------------------------------- push


def test_push_is_off_locally_and_on_when_deployed_by_default() -> None:
    assert _local().push_on is False
    assert _local(push_enabled=True).push_on is True
    deployed = _deployed(Environment.PRODUCTION)
    assert deployed.push_on is True
    assert deployed.expo_push_url == "https://exp.host/--/api/v2/push/send"
    assert deployed.expo_access_token is None
    assert _deployed(Environment.STAGING, push_enabled=False).push_on is False


@pytest.mark.parametrize("environment", [Environment.STAGING, Environment.PRODUCTION])
def test_deployed_push_goes_over_https(environment: Environment) -> None:
    with pytest.raises(ValidationError, match="expo_push_url must be https"):
        _deployed(environment, expo_push_url="http://exp.host/--/api/v2/push/send")


@pytest.mark.parametrize(
    "url", ["ftp://exp.host/x", "https://user:pw@exp.host/x", "https://exp.host/x?y=1", "exp.host"]
)
def test_push_urls_are_checked(url: str) -> None:
    with pytest.raises(ValidationError, match="expo_push_url"):
        _local(expo_push_url=url)


def test_the_expo_access_token_is_not_printed() -> None:
    settings = _local(expo_access_token="expo-secret-token")  # noqa: S106 - a test value
    assert "expo-secret-token" not in repr(settings)


def _b64(key: bytes) -> str:
    return base64.b64encode(key).decode()


def _deployed(environment: Environment, **changes: object) -> Settings:
    values = {**_deployed_secrets(), **changes}
    return Settings(
        environment=environment,
        database_url=DEPLOYED_DATABASE_URL,
        **values,  # type: ignore[arg-type]
        _env_file=None,  # type: ignore[call-arg]
    )


RANDOM_A = bytes(range(64, 96))
RANDOM_B = bytes(range(96, 128))


@pytest.mark.parametrize("environment", [Environment.STAGING, Environment.PRODUCTION])
@pytest.mark.parametrize(
    ("changes", "named"),
    [
        ({"payment_account_keys": None}, "payment_account_keys"),
        ({"payment_account_index_key": None}, "payment_account_index_key"),
        ({"payment_account_keys": f"1:{LOCAL_PAYMENT_ACCOUNT_KEY}"}, "payment_account_keys"),
        # The local key with other padding or spacing is still the local key.
        ({"payment_account_keys": f"2: {LOCAL_PAYMENT_ACCOUNT_KEY} "}, "payment_account_keys"),
        (
            {
                "payment_account_keys": f"1:{_b64(RANDOM_A)},2:{LOCAL_PAYMENT_ACCOUNT_KEY}",
                "payment_account_key_id": 1,
            },
            "payment_account_keys",
        ),
        ({"payment_account_index_key": LOCAL_PAYMENT_ACCOUNT_INDEX_KEY}, "index_key"),
        ({"payment_account_index_key": LOCAL_PAYMENT_ACCOUNT_KEY}, "index_key"),
        # Low entropy: a typed phrase or a repeated byte.
        ({"payment_account_keys": f"1:{_b64(bytes(32))}"}, "payment_account_keys"),
        ({"payment_account_keys": f"1:{_b64(b'ab' * 16)}"}, "payment_account_keys"),
        ({"payment_account_index_key": _b64(b"x" * 32)}, "index_key"),
        # The duplicate check needs its own key.
        ({"payment_account_index_key": _b64(bytes(range(32)))}, "index_key"),
    ],
)
def test_payment_account_keys_are_required_random_and_never_local_when_deployed(
    environment: Environment, changes: dict[str, object], named: str
) -> None:
    with pytest.raises(ValidationError, match=named):
        _deployed(environment, **changes)


def test_deployed_settings_take_a_ring_with_a_current_key() -> None:
    settings = _deployed(
        Environment.PRODUCTION,
        payment_account_keys=f"1:{_b64(bytes(range(32)))}, 2:{_b64(RANDOM_A)}",
        payment_account_key_id=2,
    )
    assert settings.payment_account_key_ring == {1: bytes(range(32)), 2: RANDOM_A}
    assert settings.payment_account_current_key_id == 2
    assert settings.payment_account_index_key_bytes == bytes(range(32, 64))
    assert _b64(RANDOM_A) not in repr(settings)


@pytest.mark.parametrize(
    "ring",
    [
        "not base64!",
        f"1:{_b64(b'too short')}",
        f"1:{_b64(bytes(33))}",
        _b64(RANDOM_A),  # no id
        f"0:{_b64(RANDOM_A)}",
        f"32768:{_b64(RANDOM_A)}",
        f"x:{_b64(RANDOM_A)}",
        f"1:{_b64(RANDOM_A)},1:{_b64(RANDOM_B)}",
    ],
)
def test_payment_account_keys_must_be_ids_with_32_bytes_of_base64(ring: str) -> None:
    with pytest.raises(ValidationError, match="payment_account_keys"):
        _local(payment_account_keys=ring)


def test_payment_account_index_key_must_be_32_bytes_of_base64() -> None:
    with pytest.raises(ValidationError, match="payment_account_index_key"):
        _local(payment_account_index_key=_b64(b"short"))


def test_the_current_key_id_must_be_in_the_ring_and_named_when_it_holds_several() -> None:
    ring = f"1:{_b64(RANDOM_A)},2:{_b64(RANDOM_B)}"
    with pytest.raises(ValidationError, match="payment_account_key_id"):
        _local(payment_account_keys=ring)
    with pytest.raises(ValidationError, match="payment_account_key_id"):
        _local(payment_account_keys=ring, payment_account_key_id=3)
    assert _local(payment_account_keys=f"7:{_b64(RANDOM_A)}").payment_account_current_key_id == 7


def test_local_runs_fall_back_to_the_public_payment_account_keys() -> None:
    settings = _local()
    assert settings.payment_account_key_ring == {1: base64.b64decode(LOCAL_PAYMENT_ACCOUNT_KEY)}
    assert settings.payment_account_current_key_id == 1
    assert settings.payment_account_index_key_bytes == base64.b64decode(
        LOCAL_PAYMENT_ACCOUNT_INDEX_KEY
    )


GOOGLE_WEB = {
    "google_web_client_id": "web.apps.googleusercontent.com",
    "google_web_client_secret": "google-secret-from-env",
    "google_web_redirect_uri": "https://admin.qrza.example/auth/google/callback",
}


def test_google_sign_in_is_off_by_default_and_reads_its_client_ids(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    assert _local().google_client_ids == []
    monkeypatch.setenv("QRZA_GOOGLE_CLIENT_IDS", " android.apps.example , ios.apps.example,")
    settings = _local()
    assert settings.google_client_ids == ["android.apps.example", "ios.apps.example"]


@pytest.mark.parametrize("missing", list(GOOGLE_WEB))
def test_the_google_web_client_settings_go_together(missing: str) -> None:
    with pytest.raises(ValidationError, match="go together"):
        _local(**{**GOOGLE_WEB, missing: None})


@pytest.mark.parametrize("environment", [Environment.STAGING, Environment.PRODUCTION])
def test_the_google_redirect_uri_is_https_when_deployed(environment: Environment) -> None:
    plain = {**GOOGLE_WEB, "google_web_redirect_uri": "http://admin.qrza.example/callback"}
    with pytest.raises(ValidationError, match="google_web_redirect_uri must be https"):
        _deployed(environment, **plain)
    assert (
        _deployed(environment, **GOOGLE_WEB).google_web_client_id
        == GOOGLE_WEB["google_web_client_id"]
    )
    assert _local(**plain).google_web_redirect_uri == plain["google_web_redirect_uri"]


@pytest.mark.parametrize(
    "url", ["ftp://admin.example/cb", "https://admin.example/cb?x=1", "https://u:p@admin.example"]
)
def test_the_google_redirect_uri_is_a_plain_url(url: str) -> None:
    with pytest.raises(ValidationError, match="google_web_redirect_uri"):
        _local(**{**GOOGLE_WEB, "google_web_redirect_uri": url})


def test_the_google_client_secret_is_not_printed() -> None:
    settings = _local(**GOOGLE_WEB)
    assert "google-secret-from-env" not in repr(settings)


@pytest.mark.parametrize("environment", [Environment.STAGING, Environment.PRODUCTION])
@pytest.mark.parametrize("host", [None, "", "   "])
def test_uploads_must_be_scanned_when_deployed(environment: Environment, host: str | None) -> None:
    with pytest.raises(ValidationError, match="clamav_host is required"):
        _deployed(environment, clamav_host=host)


def test_scanning_is_optional_locally_and_the_host_is_one_line() -> None:
    settings = _local()
    assert (settings.clamav_host, settings.clamav_port) == (None, 3310)
    assert _local(clamav_host=" clamav ").clamav_host == "clamav"
    with pytest.raises(ValidationError, match="single line"):
        _local(clamav_host="clamav\nevil")
