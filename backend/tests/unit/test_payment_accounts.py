"""Payment account numbers: validation, encryption at rest and the blind index."""

import uuid

import pytest

from qrza.modules.payment_accounts.domain.validation import (
    iban_checksum_ok,
    normalize_account_number,
    normalize_mobile_number,
    normalize_pk_iban,
)
from qrza.modules.payment_accounts.service.crypto import (
    IBAN,
    NUMBER,
    PaymentCipher,
    UndecryptableError,
)

KEY = bytes(range(32))


def make_iban(bank_code: str, account: str) -> str:
    """A PK IBAN with correct check digits (ISO 13616)."""
    digits = "".join(str(int(c, 36)) for c in f"{bank_code}{account}PK00")
    return f"PK{98 - int(digits) % 97:02d}{bank_code}{account}"


def test_iban_checksum() -> None:
    good = make_iban("MEZN", "0000001234567890")
    assert iban_checksum_ok(good)
    flipped = good[:-1] + str((int(good[-1]) + 1) % 10)
    assert not iban_checksum_ok(flipped)


def test_pk_iban_is_normalised_and_bound_to_its_bank() -> None:
    good = make_iban("HABB", "0012345678901234")
    spaced = " ".join(good[i : i + 4] for i in range(0, 24, 4)).lower()
    assert normalize_pk_iban(spaced, "HABB") == good
    assert normalize_pk_iban(good, "MEZN") is None  # another bank's IBAN
    assert normalize_pk_iban(good[:-1], "HABB") is None
    assert normalize_pk_iban("GB" + good[2:], "HABB") is None
    assert normalize_pk_iban("x" * 200, "HABB") is None


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("03001234567", "03001234567"),
        ("0300-1234567", "03001234567"),
        ("+92 300 1234567", "03001234567"),
        ("923001234567", "03001234567"),
        ("3001234567", None),
        ("04001234567", None),
        ("030012345678", None),
        ("0300123456a", None),
    ],
)
def test_mobile_numbers(raw: str, expected: str | None) -> None:
    assert normalize_mobile_number(raw) == expected


def test_account_numbers_follow_the_provider_pattern() -> None:
    assert normalize_account_number("0101 2345-6789", "^[0-9]{6,20}$") == "010123456789"
    assert normalize_account_number("12ab34", "^[0-9]{6,20}$") is None


def test_encryption_round_trips_and_is_bound_to_owner_field_and_key() -> None:
    cipher = PaymentCipher(KEY, 1)
    owner, other = uuid.uuid4(), uuid.uuid4()
    sealed = cipher.encrypt("03001234567", owner=owner, field=NUMBER)
    assert b"03001234567" not in sealed
    assert cipher.decrypt(sealed, owner=owner, field=NUMBER, key_id=1) == "03001234567"
    assert cipher.encrypt("03001234567", owner=owner, field=NUMBER) != sealed  # fresh nonce
    for kwargs in (
        {"owner": other, "field": NUMBER, "key_id": 1},
        {"owner": owner, "field": IBAN, "key_id": 1},
        {"owner": owner, "field": NUMBER, "key_id": 2},
    ):
        with pytest.raises(UndecryptableError):
            cipher.decrypt(sealed, **kwargs)  # type: ignore[arg-type]
    with pytest.raises(UndecryptableError):
        PaymentCipher(bytes(32), 1).decrypt(sealed, owner=owner, field=NUMBER, key_id=1)
    tampered = sealed[:-1] + bytes([sealed[-1] ^ 1])
    with pytest.raises(UndecryptableError):
        cipher.decrypt(tampered, owner=owner, field=NUMBER, key_id=1)
    assert "KEY" not in repr(cipher) and str(KEY) not in repr(cipher)


def test_blind_index_is_keyed_and_per_owner() -> None:
    cipher = PaymentCipher(KEY, 1)
    owner, provider = uuid.uuid4(), uuid.uuid4()
    first = cipher.blind_index(owner, provider, "03001234567")
    assert first == cipher.blind_index(owner, provider, "03001234567")
    assert len(first) == 32
    assert first != cipher.blind_index(uuid.uuid4(), provider, "03001234567")
    assert first != cipher.blind_index(owner, uuid.uuid4(), "03001234567")
    assert first != PaymentCipher(bytes(32), 1).blind_index(owner, provider, "03001234567")


def test_the_key_must_be_32_bytes() -> None:
    with pytest.raises(ValueError, match="32 bytes"):
        PaymentCipher(b"short", 1)
