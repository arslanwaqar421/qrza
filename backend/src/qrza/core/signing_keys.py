"""ES256 key pair that signs and verifies access tokens.

The private key signs; the current public key, and an optional previous one kept
during a rotation, verify. The previous key always comes with the time it stops
verifying, so a forgotten rotation cannot keep an old key trusted for ever. Only
P-256 keys in PEM form are accepted. Staging and
production must configure keys (checked in ``Settings``); local and test runs
generate an ephemeral pair at startup, so tokens die with the process.

Error messages never include key material.
"""

from dataclasses import dataclass
from datetime import datetime

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec


class SigningKeyError(ValueError):
    """A configured key is missing, malformed, on the wrong curve or does not match."""


@dataclass(frozen=True, slots=True)
class SigningKeys:
    private_key: ec.EllipticCurvePrivateKey
    public_key: ec.EllipticCurvePublicKey
    # During a rotation: the old public key, and when it stops verifying.
    previous_public_key: ec.EllipticCurvePublicKey | None = None
    previous_expires_at: datetime | None = None
    ephemeral: bool = False

    def __post_init__(self) -> None:
        if (self.previous_public_key is None) != (self.previous_expires_at is None):
            raise SigningKeyError(
                "jwt_previous_public_key and jwt_previous_public_key_expires_at"
                " must be set together"
            )
        if self.previous_expires_at is not None and self.previous_expires_at.utcoffset() is None:
            raise SigningKeyError("jwt_previous_public_key_expires_at needs a time zone")

    def verify_keys(self, now: datetime) -> tuple[ec.EllipticCurvePublicKey, ...]:
        """The keys that verify at ``now``: the current one, then the previous one
        until it expires."""
        if (
            self.previous_public_key is not None
            and self.previous_expires_at is not None
            and now < self.previous_expires_at
        ):
            return (self.public_key, self.previous_public_key)
        return (self.public_key,)


def _normalise_pem(pem: str) -> bytes:
    # .env files often carry a PEM on one line with literal \n separators.
    text = pem.strip()
    if "\\n" in text and "\n" not in text:
        text = text.replace("\\n", "\n")
    return text.encode()


def parse_private_key(pem: str, name: str = "jwt_private_key") -> ec.EllipticCurvePrivateKey:
    try:
        key = serialization.load_pem_private_key(_normalise_pem(pem), password=None)
    except (ValueError, TypeError, UnicodeError):
        raise SigningKeyError(f"{name} is not a readable unencrypted PEM private key") from None
    if not isinstance(key, ec.EllipticCurvePrivateKey) or not isinstance(key.curve, ec.SECP256R1):
        raise SigningKeyError(f"{name} must be an EC P-256 key (ES256)")
    return key


def parse_public_key(pem: str, name: str = "jwt_public_key") -> ec.EllipticCurvePublicKey:
    try:
        key = serialization.load_pem_public_key(_normalise_pem(pem))
    except (ValueError, TypeError, UnicodeError):
        raise SigningKeyError(f"{name} is not a readable PEM public key") from None
    if not isinstance(key, ec.EllipticCurvePublicKey) or not isinstance(key.curve, ec.SECP256R1):
        raise SigningKeyError(f"{name} must be an EC P-256 key (ES256)")
    return key


def load_configured_keys(
    private_pem: str | None,
    public_pem: str | None,
    previous_public_pem: str | None,
    previous_expires_at: datetime | None = None,
) -> SigningKeys | None:
    """Parse and cross-check configured keys; None when no key pair is configured."""
    if (private_pem is None) != (public_pem is None):
        raise SigningKeyError("jwt_private_key and jwt_public_key must be set together")
    if private_pem is None or public_pem is None:
        if previous_public_pem is not None or previous_expires_at is not None:
            raise SigningKeyError(
                "jwt_previous_public_key needs jwt_private_key and jwt_public_key"
            )
        return None
    private_key = parse_private_key(private_pem)
    public_key = parse_public_key(public_pem)
    if private_key.public_key().public_numbers() != public_key.public_numbers():
        raise SigningKeyError("jwt_public_key does not belong to jwt_private_key")
    previous = (
        parse_public_key(previous_public_pem, "jwt_previous_public_key")
        if previous_public_pem is not None
        else None
    )
    return SigningKeys(
        private_key=private_key,
        public_key=public_key,
        previous_public_key=previous,
        previous_expires_at=previous_expires_at,
    )


def generate_signing_keys() -> SigningKeys:
    """A fresh P-256 pair that lives only as long as this process (local and test only)."""
    private_key = ec.generate_private_key(ec.SECP256R1())
    return SigningKeys(private_key=private_key, public_key=private_key.public_key(), ephemeral=True)


def private_key_pem(key: ec.EllipticCurvePrivateKey) -> str:
    return key.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    ).decode()


def public_key_pem(key: ec.EllipticCurvePublicKey) -> str:
    return key.public_bytes(
        serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo
    ).decode()
