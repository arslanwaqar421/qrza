"""Request and response bodies of the payment account endpoints. Responses carry
only the last four digits, except the reveal answers."""

import uuid
from datetime import datetime
from typing import Literal, Self

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from qrza.core.text import clean_text
from qrza.modules.payment_accounts.domain.model import NICKNAME_MAX, TITLE_MAX, TITLE_MIN
from qrza.modules.payment_accounts.domain.validation import RAW_MAX


class _Body(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ProviderResponse(BaseModel):
    id: uuid.UUID
    code: str
    name: str
    kind: Literal["bank", "wallet"]
    logo_key: str | None
    account_number_pattern: str
    iban_supported: bool


class ProviderListResponse(BaseModel):
    items: list[ProviderResponse]


class AddPaymentAccountRequest(_Body):
    """A bank needs its PK IBAN (the account number is optional); a wallet needs
    its mobile number (03XXXXXXXXX) and takes no IBAN."""

    provider_id: uuid.UUID
    account_title: str = Field(min_length=TITLE_MIN, max_length=TITLE_MAX)
    account_number: str | None = Field(default=None, min_length=1, max_length=RAW_MAX)
    iban: str | None = Field(default=None, min_length=1, max_length=RAW_MAX)
    nickname: str | None = Field(default=None, min_length=1, max_length=NICKNAME_MAX)

    _clean = field_validator("account_title", "nickname", mode="before")(clean_text)


class ChangePaymentAccountRequest(_Body):
    """Only the fields sent change; ``nickname: null`` clears it."""

    account_title: str | None = Field(default=None, min_length=TITLE_MIN, max_length=TITLE_MAX)
    nickname: str | None = Field(default=None, min_length=1, max_length=NICKNAME_MAX)

    _clean = field_validator("account_title", "nickname", mode="before")(clean_text)

    @model_validator(mode="after")
    def _something_to_change(self) -> Self:
        if not self.model_fields_set:
            raise ValueError("send account_title or nickname")
        if "account_title" in self.model_fields_set and self.account_title is None:
            raise ValueError("account_title cannot be null")
        return self


class AccountProviderResponse(BaseModel):
    id: uuid.UUID
    code: str
    name: str
    kind: Literal["bank", "wallet"]


class PaymentAccountResponse(BaseModel):
    """Masked: ``masked_number`` shows the last four digits only."""

    id: uuid.UUID
    user_id: uuid.UUID
    provider: AccountProviderResponse
    account_type: Literal["bank_account", "mobile_wallet"]
    account_title: str
    masked_number: str
    last4: str
    has_iban: bool
    nickname: str | None
    is_default: bool
    status: Literal["active", "deactivated"]
    version: int
    created_at: datetime
    updated_at: datetime


class PaymentAccountListResponse(BaseModel):
    items: list[PaymentAccountResponse]


class RevealedAccountResponse(BaseModel):
    id: uuid.UUID
    account_number: str
    iban: str | None
