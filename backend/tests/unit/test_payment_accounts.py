"""Payment account numbers: validation, encryption at rest and the blind index."""

import uuid

import pytest

from qrza.modules.payment_accounts.domain.validation import (
    iban_checksum_ok,
    normalize_account_number,
    normalize_mobile_number,
    normalize_pk_iban,
    same_account,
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


OLD_KEY = bytes(range(32))
NEW_KEY = bytes(range(64, 96))
INDEX_KEY = bytes(range(32, 64))
KEY = OLD_KEY


def cipher_with(
    keys: dict[int, bytes], current: int, index_key: bytes = INDEX_KEY
) -> PaymentCipher:
    return PaymentCipher(keys, current, index_key)


def test_encryption_round_trips_and_is_bound_to_owner_account_field_and_key() -> None:
    cipher = cipher_with({1: KEY}, 1)
    owner, other, account = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    sealed = cipher.encrypt("03001234567", owner=owner, account_id=account, field=NUMBER)
    assert b"03001234567" not in sealed
    opened = cipher.decrypt(sealed, owner=owner, account_id=account, field=NUMBER, key_id=1)
    assert opened == "03001234567"
    again = cipher.encrypt("03001234567", owner=owner, account_id=account, field=NUMBER)
    assert again != sealed  # fresh nonce
    for kwargs in (
        {"owner": other, "account_id": account, "field": NUMBER, "key_id": 1},
        # Copied to another account row of the same owner, it does not open.
        {"owner": owner, "account_id": uuid.uuid4(), "field": NUMBER, "key_id": 1},
        {"owner": owner, "account_id": account, "field": IBAN, "key_id": 1},
        {"owner": owner, "account_id": account, "field": NUMBER, "key_id": 2},
    ):
        with pytest.raises(UndecryptableError):
            cipher.decrypt(sealed, **kwargs)  # type: ignore[arg-type]
    with pytest.raises(UndecryptableError):
        cipher_with({1: NEW_KEY}, 1).decrypt(
            sealed, owner=owner, account_id=account, field=NUMBER, key_id=1
        )
    tampered = sealed[:-1] + bytes([sealed[-1] ^ 1])
    with pytest.raises(UndecryptableError):
        cipher.decrypt(tampered, owner=owner, account_id=account, field=NUMBER, key_id=1)
    assert str(KEY) not in repr(cipher) and KEY.hex() not in repr(cipher)


def test_rotation_seals_with_the_current_key_and_still_opens_older_rows() -> None:
    owner, account = uuid.uuid4(), uuid.uuid4()
    before = cipher_with({1: OLD_KEY}, 1)
    old_row = before.encrypt("03001234567", owner=owner, account_id=account, field=NUMBER)

    after = cipher_with({1: OLD_KEY, 2: NEW_KEY}, 2)
    assert after.key_id == 2
    assert (
        after.decrypt(old_row, owner=owner, account_id=account, field=NUMBER, key_id=1)
        == "03001234567"
    )
    new_row = after.encrypt("03009999999", owner=owner, account_id=account, field=NUMBER)
    assert (
        after.decrypt(new_row, owner=owner, account_id=account, field=NUMBER, key_id=2)
        == "03009999999"
    )
    # The old key alone cannot open what the new key sealed, and the row's key id
    # decides which key is tried.
    with pytest.raises(UndecryptableError):
        before.decrypt(new_row, owner=owner, account_id=account, field=NUMBER, key_id=2)
    with pytest.raises(UndecryptableError):
        after.decrypt(new_row, owner=owner, account_id=account, field=NUMBER, key_id=1)
    # Once the old key is retired from the ring, its rows no longer open.
    retired = cipher_with({2: NEW_KEY}, 2)
    with pytest.raises(UndecryptableError):
        retired.decrypt(old_row, owner=owner, account_id=account, field=NUMBER, key_id=1)


def test_the_blind_index_does_not_change_when_the_data_key_rotates() -> None:
    owner, provider = uuid.uuid4(), uuid.uuid4()
    before = cipher_with({1: OLD_KEY}, 1)
    after = cipher_with({1: OLD_KEY, 2: NEW_KEY}, 2)
    assert before.blind_index(owner, provider, "03001234567") == after.blind_index(
        owner, provider, "03001234567"
    )
    other_index = cipher_with({1: OLD_KEY}, 1, index_key=NEW_KEY)
    assert before.blind_index(owner, provider, "03001234567") != other_index.blind_index(
        owner, provider, "03001234567"
    )


def test_blind_index_is_keyed_and_per_owner() -> None:
    cipher = cipher_with({1: KEY}, 1)
    owner, provider = uuid.uuid4(), uuid.uuid4()
    first = cipher.blind_index(owner, provider, "03001234567")
    assert first == cipher.blind_index(owner, provider, "03001234567")
    assert len(first) == 32
    assert first != cipher.blind_index(uuid.uuid4(), provider, "03001234567")
    assert first != cipher.blind_index(owner, uuid.uuid4(), "03001234567")


def test_keys_must_be_32_bytes_and_the_current_one_in_the_ring() -> None:
    with pytest.raises(ValueError, match="32 bytes"):
        cipher_with({1: b"short"}, 1)
    with pytest.raises(ValueError, match="32 bytes"):
        cipher_with({1: KEY}, 1, index_key=b"short")
    with pytest.raises(ValueError, match="not in the ring"):
        cipher_with({1: KEY}, 2)


@pytest.mark.parametrize(
    ("number", "matches"),
    [
        ("0000001234567890", True),
        ("1234567890", True),  # the bank prints it without the IBAN's zero padding
        ("001234567890", True),
        ("1234567891", False),
        ("12345678900", False),
        ("9991234567890", False),
    ],
)
def test_a_typed_bank_number_must_be_the_ibans_account(number: str, matches: bool) -> None:
    iban = make_iban("MEZN", "0000001234567890")
    assert same_account(number, iban) is matches
