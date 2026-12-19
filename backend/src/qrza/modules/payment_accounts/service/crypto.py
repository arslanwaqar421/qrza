"""Encryption of account numbers and IBANs at rest, and their blind index.

Two keys are derived (HKDF-SHA256) from QRZA_PAYMENT_ACCOUNT_KEY: one for
AES-256-GCM, one for the HMAC-SHA256 blind index that finds a duplicate account
without the plaintext. Each ciphertext is the 12-byte random nonce followed by
the sealed value and its tag, bound (as associated data) to its owner, its
field and the key id, so a value copied to another row or column does not open.
Plaintexts never leave this module except as return values.
"""

import hashlib
import hmac
import os
import uuid

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

NONCE_BYTES = 12
KEY_BYTES = 32
NUMBER = "account_number"
IBAN = "iban"
_ENCRYPTION_INFO = b"qrza payment accounts aes-256-gcm v1"
_INDEX_INFO = b"qrza payment accounts blind index v1"


class UndecryptableError(Exception):
    """A ciphertext written with another key, or changed; never shows the value."""


def _derive(master: bytes, info: bytes) -> bytes:
    return HKDF(algorithm=hashes.SHA256(), length=32, salt=None, info=info).derive(master)


class PaymentCipher:
    """Built once at startup from the validated settings."""

    def __init__(self, master_key: bytes, key_id: int) -> None:
        if len(master_key) != KEY_BYTES:
            raise ValueError("the payment account key must be 32 bytes")
        self._aead = AESGCM(_derive(master_key, _ENCRYPTION_INFO))
        self._index_key = _derive(master_key, _INDEX_INFO)
        self.key_id = key_id

    def __repr__(self) -> str:
        return f"PaymentCipher(key_id={self.key_id})"

    @staticmethod
    def _aad(owner: uuid.UUID, field: str, key_id: int) -> bytes:
        return f"qrza:payment_account:{owner}:{field}:{key_id}".encode()

    def encrypt(self, plaintext: str, *, owner: uuid.UUID, field: str) -> bytes:
        nonce = os.urandom(NONCE_BYTES)
        sealed = self._aead.encrypt(nonce, plaintext.encode(), self._aad(owner, field, self.key_id))
        return nonce + sealed

    def decrypt(self, blob: bytes, *, owner: uuid.UUID, field: str, key_id: int) -> str:
        if key_id != self.key_id:
            raise UndecryptableError
        nonce, sealed = blob[:NONCE_BYTES], blob[NONCE_BYTES:]
        try:
            return self._aead.decrypt(nonce, sealed, self._aad(owner, field, key_id)).decode()
        except (InvalidTag, ValueError):
            raise UndecryptableError from None

    def blind_index(self, owner: uuid.UUID, provider_id: uuid.UUID, value: str) -> bytes:
        """The same for the same owner, provider and normalised value; nothing else
        can be learned from it without the key."""
        message = f"{owner}:{provider_id}:{value}".encode()
        return hmac.new(self._index_key, message, hashlib.sha256).digest()
