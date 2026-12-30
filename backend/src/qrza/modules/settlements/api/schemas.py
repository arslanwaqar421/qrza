"""Request and response bodies for settlements (API spec sections 9.2 and 9.3).

Money travels as text with at most the currency's decimals ("1500.00"); JSON
numbers are refused.
"""

import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, StrictStr, field_validator

from qrza.core.text import clean_multiline
from qrza.modules.attachments.public import AttachmentResponse
from qrza.modules.settlements.domain.model import BATCH_MAX, NOTE_MAX

_AMOUNT = r"^[0-9]{1,16}(\.[0-9]{1,2})?$"
_CURRENCY = r"^[A-Z]{3}$"

MethodName = Literal[
    "bank_transfer", "jazzcash", "easypaisa", "sadapay", "nayapay", "cash", "other"
]
StatusName = Literal["pending", "completed", "rejected", "cancelled"]


class _Body(BaseModel):
    model_config = ConfigDict(extra="forbid")


class MoneyBody(_Body):
    amount: StrictStr = Field(pattern=_AMOUNT, description='Digits as text, e.g. "1500.00"')
    currency: StrictStr = Field(pattern=_CURRENCY)


class RecordSettlementRequest(_Body):
    debt_id: uuid.UUID
    amount: MoneyBody
    method: MethodName
    note: StrictStr | None = Field(default=None, max_length=NOTE_MAX)

    _note = field_validator("note", mode="before")(clean_multiline)


class BatchItem(_Body):
    debt_id: uuid.UUID
    amount: MoneyBody


class RecordBatchRequest(_Body):
    """What one person paid another, spread over the debts between them."""

    items: list[BatchItem] = Field(min_length=1, max_length=BATCH_MAX)
    method: MethodName
    note: StrictStr | None = Field(default=None, max_length=NOTE_MAX)

    _note = field_validator("note", mode="before")(clean_multiline)


class AnswerBatchRequest(_Body):
    settlement_ids: list[uuid.UUID] = Field(min_length=1, max_length=BATCH_MAX)
    note: StrictStr | None = Field(
        default=None, max_length=NOTE_MAX, description="Why, when rejecting"
    )

    _note = field_validator("note", mode="before")(clean_multiline)


class RejectSettlementRequest(_Body):
    note: StrictStr | None = Field(default=None, max_length=NOTE_MAX)

    _note = field_validator("note", mode="before")(clean_multiline)


class MoneyResponse(BaseModel):
    amount: str
    currency: str


class PersonResponse(BaseModel):
    id: uuid.UUID
    display_name: str | None


class SettlementResponse(BaseModel):
    id: uuid.UUID
    group_id: uuid.UUID
    debt_id: uuid.UUID
    expense_id: uuid.UUID
    payer: PersonResponse
    recipient: PersonResponse
    recorded_by: uuid.UUID
    amount: MoneyResponse
    method: MethodName
    note: str | None
    status: StatusName
    policy_applied: Literal["automatic", "recipient_confirmation"]
    created_at: datetime
    completed_at: datetime | None
    responded_at: datetime | None
    response_note: str | None


class SettlementBatchResponse(BaseModel):
    data: list[SettlementResponse]


class StatusChangeResponse(BaseModel):
    from_status: StatusName | None
    to_status: StatusName
    actor_id: uuid.UUID
    note: str | None
    created_at: datetime


class SettlementDetailResponse(SettlementResponse):
    history: list[StatusChangeResponse]
    attachments: list[AttachmentResponse]


class SettlementListResponse(BaseModel):
    data: list[SettlementResponse]
    next_cursor: str | None
