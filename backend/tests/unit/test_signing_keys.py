"""Signing key settings: deployed environments need a valid P-256 pair."""

from datetime import UTC, datetime, timedelta

import pytest
from cryptography.hazmat.primitives.asymmetric import ec
from pydantic import ValidationError

from qrza.core.config import Environment, Settings
from qrza.core.signing_keys import SigningKeyError, load_configured_keys
from qrza.main import signing_keys

from ..signing import pem_pair

DEPLOYED_DATABASE_URL = "postgresql+asyncpg://qrza_app:app-secret-from-env@pgbouncer:6432/qrza"
DEPLOYED_SERVICES = {
    "redis_url": "redis://:redis-secret-from-env@redis:6379/0",
    "s3_access_key": "qrza-api",
    "s3_secret_key": "s3-secret-from-env",
    "s3_public_url": "https://files.qrza.example",
    "smtp_host": "smtp.mail.example",
    "smtp_from": "no-reply@qrza.example",
    "app_base_url": "https://app.qrza.example",
    "clamav_host": "clamav",
    # Not real keys: fixed test bytes, base64.
    "payment_account_keys": "1:AAECAwQFBgcICQoLDA0ODxAREhMUFRYXGBkaGxwdHh8=",
    "payment_account_index_key": "ICEiIyQlJicoKSorLC0uLzAxMjM0NTY3ODk6Ozw9Pj8=",
}


@pytest.fixture(autouse=True)
def _no_keys_from_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in (
        "QRZA_JWT_PRIVATE_KEY",
        "QRZA_JWT_PUBLIC_KEY",
        "QRZA_JWT_PREVIOUS_PUBLIC_KEY",
        "QRZA_JWT_PREVIOUS_PUBLIC_KEY_EXPIRES_AT",
        "QRZA_MIGRATOR_DATABASE_URL",
        "QRZA_DATABASE_ADMIN_URL",
    ):
        monkeypatch.delenv(name, raising=False)


def _settings(environment: Environment, **values: object) -> Settings:
    return Settings(
        environment=environment,
        database_url=DEPLOYED_DATABASE_URL,
        _env_file=None,  # type: ignore[call-arg]
        **{**DEPLOYED_SERVICES, **values},  # type: ignore[arg-type]
    )


@pytest.mark.parametrize("environment", [Environment.STAGING, Environment.PRODUCTION])
def test_deployed_environments_require_keys(environment: Environment) -> None:
    with pytest.raises(ValidationError, match="jwt_private_key and jwt_public_key are required"):
        _settings(environment)


@pytest.mark.parametrize("environment", [Environment.LOCAL, Environment.TEST])
def test_local_and_test_generate_an_ephemeral_pair(environment: Environment) -> None:
    keys = signing_keys(_settings(environment))
    assert keys.ephemeral
    assert isinstance(keys.private_key.curve, ec.SECP256R1)


def test_configured_pair_is_used_and_previous_key_verifies() -> None:
    private, public = pem_pair()
    _, previous = pem_pair()
    keys = signing_keys(
        _settings(
            Environment.PRODUCTION,
            jwt_private_key=private,
            jwt_public_key=public,
            jwt_previous_public_key=previous,
            jwt_previous_public_key_expires_at=datetime.now(UTC) + timedelta(minutes=20),
        )
    )
    assert not keys.ephemeral
    assert len(keys.verify_keys(datetime.now(UTC))) == 2
    assert len(keys.verify_keys(datetime.now(UTC) + timedelta(minutes=21))) == 1


def test_previous_key_without_an_expiry_is_refused_at_startup() -> None:
    private, public = pem_pair()
    with pytest.raises(ValidationError, match="expires_at must be set together"):
        _settings(
            Environment.PRODUCTION,
            jwt_private_key=private,
            jwt_public_key=public,
            jwt_previous_public_key=pem_pair()[1],
        )


def test_previous_key_expiry_needs_a_time_zone() -> None:
    private, public = pem_pair()
    with pytest.raises(ValidationError, match="time zone"):
        _settings(
            Environment.PRODUCTION,
            jwt_private_key=private,
            jwt_public_key=public,
            jwt_previous_public_key=pem_pair()[1],
            jwt_previous_public_key_expires_at="2027-01-01T00:00:00",
        )


def test_previous_key_expiry_is_read_from_the_environment(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    private, public = pem_pair()
    monkeypatch.setenv("QRZA_JWT_PREVIOUS_PUBLIC_KEY", pem_pair()[1])
    monkeypatch.setenv("QRZA_JWT_PREVIOUS_PUBLIC_KEY_EXPIRES_AT", "2020-01-01T00:00:00Z")
    keys = signing_keys(
        _settings(Environment.PRODUCTION, jwt_private_key=private, jwt_public_key=public)
    )
    # Long expired: only the current key verifies.
    assert keys.verify_keys(datetime.now(UTC)) == (keys.public_key,)


def test_pem_with_escaped_newlines_is_accepted() -> None:
    private, public = pem_pair()
    keys = load_configured_keys(private.replace("\n", "\\n"), public.replace("\n", "\\n"), None)
    assert keys is not None


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ({"jwt_private_key": "not a key"}, "readable"),
        (
            {"jwt_public_key": "-----BEGIN PUBLIC KEY-----\nAAAA\n-----END PUBLIC KEY-----"},
            "readable",
        ),
        ({"jwt_public_key": pem_pair()[1]}, "does not belong"),
        ({"jwt_private_key": pem_pair(ec.SECP384R1())[0]}, "P-256"),
        ({"jwt_public_key": None}, "set together"),
        (
            {
                "jwt_previous_public_key": pem_pair(ec.SECP384R1())[1],
                "jwt_previous_public_key_expires_at": datetime.now(UTC) + timedelta(minutes=30),
            },
            "P-256",
        ),
    ],
)
def test_invalid_keys_fail_at_startup(change: dict[str, object], message: str) -> None:
    private, public = pem_pair()
    values: dict[str, object] = {"jwt_private_key": private, "jwt_public_key": public}
    values.update(change)
    with pytest.raises(ValidationError, match=message) as caught:
        _settings(Environment.PRODUCTION, **values)
    assert "PRIVATE KEY-----\nMI" not in str(caught.value)


def test_previous_key_alone_is_refused() -> None:
    with pytest.raises(SigningKeyError, match="needs"):
        load_configured_keys(None, None, pem_pair()[1])


def test_private_key_is_not_printed() -> None:
    private, public = pem_pair()
    settings = _settings(Environment.PRODUCTION, jwt_private_key=private, jwt_public_key=public)
    assert "PRIVATE" not in repr(settings)
