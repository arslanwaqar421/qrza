"""Checking and normalising what a user types for an account (API spec 10,
PRD open decision 6). Pure functions: nothing here is logged or stored."""

import re

IBAN_LENGTH = 24
_PK_IBAN = re.compile(r"PK[0-9]{2}[A-Z]{4}[0-9]{16}")
_MOBILE = re.compile(r"03[0-9]{9}")
_SEPARATORS = re.compile(r"[\s-]")
_COUNTRY_CODE_LENGTH = 12  # 92 3XX XXXXXXX
RAW_MAX = 64


def _strip(raw: str) -> str:
    return _SEPARATORS.sub("", raw)


def iban_checksum_ok(iban: str) -> bool:
    """ISO 13616 mod-97: move the first four characters to the end, letters to
    numbers (A=10 ... Z=35); the number mod 97 must be 1."""
    rearranged = iban[4:] + iban[:4]
    digits = "".join(str(int(c, 36)) for c in rearranged)
    return int(digits) % 97 == 1


def normalize_pk_iban(raw: str, bank_code: str) -> str | None:
    """The IBAN without spaces in upper case, if it is a PK IBAN with a valid
    checksum issued by the bank with ``bank_code``; else None."""
    if len(raw) > RAW_MAX:
        return None
    iban = _strip(raw).upper()
    if not _PK_IBAN.fullmatch(iban) or iban[4:8] != bank_code:
        return None
    return iban if iban_checksum_ok(iban) else None


def normalize_mobile_number(raw: str) -> str | None:
    """A Pakistani mobile number as 03XXXXXXXXX (also from +92 3XX... or 92 3XX...)."""
    if len(raw) > RAW_MAX:
        return None
    number = _strip(raw)
    if number.startswith("+92"):
        number = "0" + number[3:]
    elif number.startswith("92") and len(number) == _COUNTRY_CODE_LENGTH:
        number = "0" + number[2:]
    return number if _MOBILE.fullmatch(number) else None


def normalize_account_number(raw: str, pattern: str) -> str | None:
    """The number without spaces or dashes, if it matches the provider's pattern."""
    if len(raw) > RAW_MAX:
        return None
    number = _strip(raw)
    return number if re.fullmatch(pattern, number) else None


def iban_account_digits(iban: str) -> str:
    """The 16-digit account part of a PK IBAN."""
    return iban[8:]


def same_account(account_number: str, iban: str) -> bool:
    """Whether a separately typed bank account number is the account a PK IBAN
    names: its 16-digit account part, compared without leading zeros (banks
    print shorter numbers that the IBAN pads with zeros)."""
    return account_number.lstrip("0") == iban_account_digits(iban).lstrip("0")
