"""Payment accounts as the API shows them: masked, unless revealed."""

import uuid
from dataclasses import dataclass
from datetime import datetime

BANK = "bank"
WALLET = "wallet"
ACCOUNT_TYPES = {BANK: "bank_account", WALLET: "mobile_wallet"}
ACTIVE = "active"
DEACTIVATED = "deactivated"
# Revealing a number for its owner needs a sign-in this recent (API spec 10).
REAUTH_SECONDS = 300
# Active accounts one user may keep.
MAX_ACTIVE_ACCOUNTS = 10
TITLE_MIN, TITLE_MAX = 2, 100
NICKNAME_MAX = 40


@dataclass(frozen=True, slots=True)
class Provider:
    id: uuid.UUID
    code: str
    name: str
    kind: str
    logo_key: str | None
    account_number_pattern: str
    iban_supported: bool
    iban_bank_code: str | None
    active: bool


@dataclass(frozen=True, slots=True)
class PaymentAccount:
    """An account with its number masked to the last four digits."""

    id: uuid.UUID
    user_id: uuid.UUID
    provider_id: uuid.UUID
    provider_code: str
    provider_name: str
    provider_kind: str
    account_type: str
    account_title: str
    last4: str
    has_iban: bool
    nickname: str | None
    is_default: bool
    status: str
    version: int
    created_at: datetime
    updated_at: datetime


@dataclass(frozen=True, slots=True)
class NewPaymentAccount:
    provider_id: uuid.UUID
    account_title: str
    account_number: str | None
    iban: str | None
    nickname: str | None


@dataclass(frozen=True, slots=True)
class AccountChanges:
    """Only what was sent; ``nickname_given`` with None clears it."""

    account_title: str | None = None
    nickname: str | None = None
    nickname_given: bool = False


@dataclass(frozen=True, slots=True)
class Revealed:
    id: uuid.UUID
    account_number: str
    iban: str | None
