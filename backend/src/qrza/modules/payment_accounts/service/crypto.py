"""Encryption of account numbers and IBANs at rest, and their blind index.

Values are sealed with AES-256-GCM under a key ring (QRZA_PAYMENT_ACCOUNT_KEYS):
new values use the current key, and each row stores the id of the key that
sealed it, so a key can be rotated while rows sealed with older keys still open
as long as those keys stay in the ring. Each AES key is derived (HKDF-SHA256)
from its ring entry. Each ciphertext is the 12-byte random nonce followed by the
sealed value and its tag, bound (as associated data) to its owner, its account,
its field and the key id, so a value copied to another row or column does not
open.

The blind index, an HMAC-SHA256 that finds a duplicate account without the
plaintext, has its own key (QRZA_PAYMENT_ACCOUNT_INDEX_KEY) that never rotates:
an index computed under a retired key would no longer match new ones. Plaintexts
never leave this module except as return values.

Re-encrypting old rows under the current key, so a retired key can leave the
ring, is a separate job (see ``reencryption``).
"""

import hashlib
import hmac
import os
import uuid
from collections.abc import Mapping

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
    """A ciphertext written with a key not in the ring, or changed; never shows the value."""


def _derive(master: bytes, info: bytes) -> bytes:
    if len(master) != KEY_BYTES:
        raise ValueError("payment account keys must be 32 bytes")
    return HKDF(algorithm=hashes.SHA256(), length=32, salt=None, info=info).derive(master)


class PaymentCipher:
    """Built once at startup from the validated settings."""

    def __init__(self, keys: Mapping[int, bytes], current_key_id: int, index_key: bytes) -> None:
        if current_key_id not in keys:
            raise ValueError("the current payment account key id is not in the ring")
        self._aeads = {
            key_id: AESGCM(_derive(key, _ENCRYPTION_INFO)) for key_id, key in keys.items()
        }
        self._index_key = _derive(index_key, _INDEX_INFO)
        self.key_id = current_key_id

    def __repr__(self) -> str:
        return f"PaymentCipher(key_id={self.key_id}, key_ids={sorted(self._aeads)})"

    @staticmethod
    def _aad(owner: uuid.UUID, account_id: uuid.UUID, field: str, key_id: int) -> bytes:
        return f"qrza:payment_account:{owner}:{account_id}:{field}:{key_id}".encode()

    def encrypt(
        self, plaintext: str, *, owner: uuid.UUID, account_id: uuid.UUID, field: str
    ) -> bytes:
        nonce = os.urandom(NONCE_BYTES)
        aad = self._aad(owner, account_id, field, self.key_id)
        return nonce + self._aeads[self.key_id].encrypt(nonce, plaintext.encode(), aad)

    def decrypt(
        self, blob: bytes, *, owner: uuid.UUID, account_id: uuid.UUID, field: str, key_id: int
    ) -> str:
        aead = self._aeads.get(key_id)
        if aead is None:
            raise UndecryptableError
        nonce, sealed = blob[:NONCE_BYTES], blob[NONCE_BYTES:]
        try:
            return aead.decrypt(nonce, sealed, self._aad(owner, account_id, field, key_id)).decode()
        except (InvalidTag, ValueError):
            raise UndecryptableError from None

    def blind_index(self, owner: uuid.UUID, provider_id: uuid.UUID, value: str) -> bytes:
        """The same for the same owner, provider and normalised value, whichever data
        key is current; nothing else can be learned from it without the index key."""
        message = f"{owner}:{provider_id}:{value}".encode()
        return hmac.new(self._index_key, message, hashlib.sha256).digest()
