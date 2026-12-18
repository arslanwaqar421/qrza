"""Access token issue and verification, and refresh token format."""

import base64
import hashlib
import hmac
import json
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import jwt
import pytest

from qrza.core.signing_keys import (
    SigningKeyError,
    SigningKeys,
    generate_signing_keys,
    public_key_pem,
)
from qrza.modules.auth.domain.errors import NotAuthenticatedError
from qrza.modules.auth.service import tokens

USER = uuid.uuid4()
SESSION = uuid.uuid4()


@pytest.fixture(scope="module")
def keys() -> SigningKeys:
    return generate_signing_keys()


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def _claims(**changes: Any) -> dict[str, Any]:
    now = datetime.now(UTC)
    claims: dict[str, Any] = {
        "sub": str(USER),
        "sid": str(SESSION),
        "tv": 1,
        "jti": str(uuid.uuid4()),
        "iat": now,
        "nbf": now,
        "exp": now + timedelta(minutes=15),
        "iss": "qrza",
        "aud": "qrza-api",
    }
    claims.update(changes)
    return {k: v for k, v in claims.items() if v is not None}


def _signed(keys: SigningKeys, **changes: Any) -> str:
    return jwt.encode(_claims(**changes), keys.private_key, algorithm="ES256")


def _unsigned(header: dict[str, Any], claims: dict[str, Any], secret: bytes | None) -> str:
    payload = json.loads(json.dumps(claims, default=lambda d: int(d.timestamp())))
    signing_input = f"{_b64(json.dumps(header).encode())}.{_b64(json.dumps(payload).encode())}"
    if secret is None:
        return signing_input + "."
    signature = hmac.new(secret, signing_input.encode(), hashlib.sha256).digest()
    return f"{signing_input}.{_b64(signature)}"


def test_issued_token_verifies_with_all_claims(keys: SigningKeys) -> None:
    token = tokens.issue_access_token(keys, USER, SESSION, 3)
    claims = jwt.decode(token, options={"verify_signature": False})
    assert set(claims) == set(tokens.REQUIRED_CLAIMS)
    assert claims["exp"] - claims["iat"] == 15 * 60
    assert jwt.get_unverified_header(token)["alg"] == "ES256"
    assert tokens.verify_access_token(keys, token) == tokens.AccessClaims(USER, SESSION, 3)


def test_tampered_payload_is_rejected(keys: SigningKeys) -> None:
    header, _, signature = tokens.issue_access_token(keys, USER, SESSION, 1).split(".")
    forged = _b64(json.dumps(_claims(tv=99), default=lambda d: int(d.timestamp())).encode())
    with pytest.raises(NotAuthenticatedError):
        tokens.verify_access_token(keys, f"{header}.{forged}.{signature}")


def test_alg_none_is_rejected(keys: SigningKeys) -> None:
    token = _unsigned({"alg": "none", "typ": "JWT"}, _claims(), None)
    with pytest.raises(NotAuthenticatedError):
        tokens.verify_access_token(keys, token)


def test_hs256_signed_with_the_public_key_is_rejected(keys: SigningKeys) -> None:
    secret = public_key_pem(keys.public_key).encode()
    token = _unsigned({"alg": "HS256", "typ": "JWT"}, _claims(), secret)
    with pytest.raises(NotAuthenticatedError):
        tokens.verify_access_token(keys, token)


def test_token_from_another_key_is_rejected(keys: SigningKeys) -> None:
    with pytest.raises(NotAuthenticatedError):
        tokens.verify_access_token(keys, _signed(generate_signing_keys()))


def _rotated(old: SigningKeys, expires_at: datetime) -> SigningKeys:
    new = generate_signing_keys()
    return SigningKeys(
        new.private_key,
        new.public_key,
        previous_public_key=old.public_key,
        previous_expires_at=expires_at,
    )


def test_previous_key_still_verifies_during_rotation(keys: SigningKeys) -> None:
    rotated = _rotated(keys, datetime.now(UTC) + timedelta(minutes=20))
    assert tokens.verify_access_token(rotated, _signed(keys)).user_id == USER
    assert tokens.verify_access_token(rotated, _signed(rotated)).user_id == USER


def test_previous_key_stops_verifying_when_it_expires(keys: SigningKeys) -> None:
    rotated = _rotated(keys, datetime.now(UTC) - timedelta(seconds=1))
    with pytest.raises(NotAuthenticatedError):
        tokens.verify_access_token(rotated, _signed(keys))
    assert tokens.verify_access_token(rotated, _signed(rotated)).user_id == USER


def test_previous_key_needs_an_expiry(keys: SigningKeys) -> None:
    with pytest.raises(SigningKeyError, match="together"):
        SigningKeys(keys.private_key, keys.public_key, previous_public_key=keys.public_key)


@pytest.mark.parametrize(
    "changes",
    [
        # Offsets from the moment the test runs, not from collection time: a
        # long suite would otherwise outrun the 30 s leeway.
        {"exp": -timedelta(minutes=5)},
        {"nbf": timedelta(minutes=5)},
        {"aud": "someone-else"},
        {"iss": "not-qrza"},
        {"tv": "1"},
        {"tv": True},
        {"sub": "not-a-uuid"},
        *({claim: None} for claim in tokens.REQUIRED_CLAIMS),
    ],
)
def test_bad_claims_are_rejected(keys: SigningKeys, changes: dict[str, Any]) -> None:
    now = datetime.now(UTC)
    changes = {k: now + v if isinstance(v, timedelta) else v for k, v in changes.items()}
    with pytest.raises(NotAuthenticatedError):
        tokens.verify_access_token(keys, _signed(keys, **changes))


def test_small_clock_skew_is_allowed(keys: SigningKeys) -> None:
    token = _signed(keys, exp=datetime.now(UTC) - timedelta(seconds=5))
    assert tokens.verify_access_token(keys, token).session_id == SESSION


@pytest.mark.parametrize("token", ["", "abc", "a.b.c", "x" * 5000])
def test_garbage_is_rejected(keys: SigningKeys, token: str) -> None:
    with pytest.raises(NotAuthenticatedError):
        tokens.verify_access_token(keys, token)


def test_refresh_tokens_are_random_and_hashed() -> None:
    token, digest = tokens.new_refresh_token()
    other, _ = tokens.new_refresh_token()
    assert token != other
    assert len(token) == 43
    assert tokens.refresh_token_hash(token) == digest
    assert len(digest) == 32


@pytest.mark.parametrize("token", ["", "short", "+" * 43, "A" * 44, "A" * 42 + "="])
def test_malformed_refresh_tokens_have_no_hash(token: str) -> None:
    assert tokens.refresh_token_hash(token) is None


def test_a_successor_is_derived_from_the_token_and_the_signing_key(keys: SigningKeys) -> None:
    token, _ = tokens.new_refresh_token()
    successor, digest = tokens.successor_refresh_token(keys, token)
    assert tokens.successor_refresh_token(keys, token) == (successor, digest)
    assert successor != token
    assert tokens.refresh_token_hash(successor) == digest
    # Another token or another key gives an unrelated successor.
    other, _ = tokens.new_refresh_token()
    assert tokens.successor_refresh_token(keys, other)[0] != successor
    assert tokens.successor_refresh_token(generate_signing_keys(), token)[0] != successor
    # A chain of successors never repeats a token.
    chain = [token, successor]
    for _ in range(3):
        chain.append(tokens.successor_refresh_token(keys, chain[-1])[0])
    assert len(set(chain)) == len(chain)


def test_a_malformed_token_has_no_successor(keys: SigningKeys) -> None:
    with pytest.raises(ValueError, match="not a refresh token"):
        tokens.successor_refresh_token(keys, "short")
