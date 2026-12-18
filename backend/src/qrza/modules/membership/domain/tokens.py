"""Invitation tokens: 32 random bytes in base64url; only their SHA-256 is stored."""

import base64
import binascii
import hashlib
import re
import secrets

TOKEN_BYTES = 32
TOKEN_LENGTH = 43
_FORMAT = re.compile(r"^[A-Za-z0-9_-]{43}$")


def new_token() -> tuple[str, bytes]:
    """A fresh token and its hash."""
    raw = secrets.token_bytes(TOKEN_BYTES)
    token = base64.urlsafe_b64encode(raw).rstrip(b"=").decode()
    return token, hashlib.sha256(raw).digest()


def token_hash(token: str) -> bytes | None:
    """The hash of a presented token, or None when it is not one of ours."""
    if not _FORMAT.match(token):
        return None
    try:
        raw = base64.urlsafe_b64decode(token + "=")
    except (binascii.Error, ValueError):  # pragma: no cover - the pattern rules these out
        return None
    if len(raw) != TOKEN_BYTES:  # pragma: no cover - 43 characters are 32 bytes
        return None
    return hashlib.sha256(raw).digest()
