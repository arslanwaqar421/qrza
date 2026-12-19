"""Access tokens (ES256 JWTs) and opaque refresh tokens.

Access tokens live 15 minutes and carry sub, sid (auth session), tv (the user's
token_version), jti, iat, nbf, exp, iss and aud, and their header names the
signing key (kid, the key's JWK thumbprint). jti only makes each token
unique; nothing looks it up, and revocation goes through sid and tv.
Verification accepts ES256 only, requires every claim and allows a small clock
skew; any failure is one ``NotAuthenticatedError``. Refresh tokens are 32 bytes in
base64url; the database keeps only their SHA-256. A sign-in's first refresh token
is random; each rotation's successor is an HMAC of the token it replaces, under a
key derived from the access-token signing key, so a repeat of a just-rotated
token can be answered with the same successor without storing it. Email
verification and password reset tokens are 32 random bytes made and hashed the
same way as a first refresh token.
"""

import base64
import binascii
import hashlib
import hmac
import re
import secrets
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

import jwt

from qrza.core.signing_keys import SigningKeys, key_id
from qrza.modules.auth.domain.errors import NotAuthenticatedError

ALGORITHM = "ES256"
ISSUER = "qrza"
AUDIENCE = "qrza-api"
ACCESS_TOKEN_TTL = timedelta(minutes=15)
REFRESH_TOKEN_TTL = timedelta(days=30)
LEEWAY_SECONDS = 30
REQUIRED_CLAIMS = ("sub", "iat", "nbf", "exp", "jti", "iss", "aud", "tv", "sid")
MAX_ACCESS_TOKEN_LENGTH = 2048

REFRESH_TOKEN_BYTES = 32
SUCCESSOR_KEY_LABEL = b"qrza.refresh-successor.v1"
_REFRESH_TOKEN_FORMAT = re.compile(r"^[A-Za-z0-9_-]{43}$")


@dataclass(frozen=True, slots=True)
class AccessClaims:
    user_id: uuid.UUID
    session_id: uuid.UUID
    token_version: int


def issue_access_token(
    keys: SigningKeys,
    user_id: uuid.UUID,
    session_id: uuid.UUID,
    token_version: int,
    now: datetime | None = None,
) -> str:
    issued = now or datetime.now(UTC)
    claims: dict[str, Any] = {
        "sub": str(user_id),
        "sid": str(session_id),
        "tv": token_version,
        "jti": str(uuid.uuid4()),
        "iat": issued,
        "nbf": issued,
        "exp": issued + ACCESS_TOKEN_TTL,
        "iss": ISSUER,
        "aud": AUDIENCE,
    }
    return jwt.encode(
        claims, keys.private_key, algorithm=ALGORITHM, headers={"kid": key_id(keys.public_key)}
    )


def verify_access_token(keys: SigningKeys, token: str) -> AccessClaims:
    """Return the token's claims, or raise ``NotAuthenticatedError`` for any fault."""
    if not token or len(token) > MAX_ACCESS_TOKEN_LENGTH:
        raise NotAuthenticatedError
    for key in keys.verify_keys(datetime.now(UTC)):
        try:
            claims = jwt.decode(
                token,
                key,
                algorithms=[ALGORITHM],
                audience=AUDIENCE,
                issuer=ISSUER,
                leeway=LEEWAY_SECONDS,
                options={"require": list(REQUIRED_CLAIMS)},
            )
        except jwt.InvalidSignatureError:
            continue  # maybe signed by the other key during a rotation
        except jwt.PyJWTError:
            raise NotAuthenticatedError from None
        return _claims(claims)
    raise NotAuthenticatedError


def _claims(claims: dict[str, Any]) -> AccessClaims:
    tv = claims["tv"]
    if not isinstance(tv, int) or isinstance(tv, bool) or tv < 1:
        raise NotAuthenticatedError
    try:
        return AccessClaims(
            user_id=uuid.UUID(str(claims["sub"])),
            session_id=uuid.UUID(str(claims["sid"])),
            token_version=tv,
        )
    except ValueError:
        raise NotAuthenticatedError from None


def _encode_refresh_token(raw: bytes) -> tuple[str, bytes]:
    token = base64.urlsafe_b64encode(raw).rstrip(b"=").decode()
    return token, hashlib.sha256(raw).digest()


def new_refresh_token() -> tuple[str, bytes]:
    """A fresh refresh token and the SHA-256 digest the database keeps."""
    return _encode_refresh_token(secrets.token_bytes(REFRESH_TOKEN_BYTES))


def _successor_key(keys: SigningKeys) -> bytes:
    secret = keys.private_key.private_numbers().private_value.to_bytes(32, "big")
    return hmac.new(secret, SUCCESSOR_KEY_LABEL, hashlib.sha256).digest()


def successor_refresh_token(keys: SigningKeys, token: str) -> tuple[str, bytes]:
    """The token that replaces ``token`` when it rotates, and its digest.

    Always the same for the same token and signing key, and unguessable without
    the key. ``token`` must be well formed (``refresh_token_hash`` is not None).
    """
    raw = _decode_refresh_token(token)
    if raw is None:
        raise ValueError("not a refresh token")
    return _encode_refresh_token(hmac.new(_successor_key(keys), raw, hashlib.sha256).digest())


def _decode_refresh_token(token: str) -> bytes | None:
    if not _REFRESH_TOKEN_FORMAT.match(token):
        return None
    try:
        raw = base64.urlsafe_b64decode(token + "=")
    except (binascii.Error, ValueError):
        return None
    if len(raw) != REFRESH_TOKEN_BYTES:
        return None
    return raw


def refresh_token_hash(token: str) -> bytes | None:
    """The digest of a well-formed refresh token, or None if it cannot be one of ours."""
    raw = _decode_refresh_token(token)
    return None if raw is None else hashlib.sha256(raw).digest()


def new_single_use_token() -> tuple[str, bytes]:
    """A fresh email verification or password reset token (256 random bits, base64url)
    and the SHA-256 digest the database keeps."""
    return new_refresh_token()


def single_use_token_hash(token: str) -> bytes | None:
    """The digest of a well-formed single-use token, or None if it cannot be one of ours."""
    return refresh_token_hash(token)
