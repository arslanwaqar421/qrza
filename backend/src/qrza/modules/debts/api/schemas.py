"""Response bodies for debts and balances (API spec section 9.1)."""

import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel

DebtStatus = Literal["open", "partially_settled", "settled", "superseded", "written_off"]


class MoneyResponse(BaseModel):
    amount: str
    currency: str


class PersonResponse(BaseModel):
    id: uuid.UUID
    display_name: str | None
    avatar_id: uuid.UUID | None  # GET /pictures/{avatar_id}


class DebtResponse(BaseModel):
    id: uuid.UUID
    group_id: uuid.UUID
    expense_id: uuid.UUID
    expense_title: str | None
    debtor: PersonResponse
    creditor: PersonResponse
    original: MoneyResponse
    current: MoneyResponse
    outstanding: MoneyResponse
    status: DebtStatus
    created_at: datetime
    settled_at: datetime | None


class LedgerEntryResponse(BaseModel):
    entry_type: Literal["origination", "settlement", "supersede", "write_off"]
    amount: str  # signed: "-50.00" pays the debt down
    outstanding_after: str
    settlement_id: uuid.UUID | None
    actor_id: uuid.UUID
    created_at: datetime


class DebtSettlementResponse(BaseModel):
    id: uuid.UUID
    amount: str
    method: str
    status: str
    created_at: datetime


class DebtDetailResponse(DebtResponse):
    entries: list[LedgerEntryResponse]
    settlements: list[DebtSettlementResponse]


class DebtListResponse(BaseModel):
    data: list[DebtResponse]
    next_cursor: str | None


class PersonNetResponse(BaseModel):
    person: PersonResponse
    net: str  # signed: positive when they owe you


class MyBalancesResponse(BaseModel):
    currency: str
    owed_to_me: str
    i_owe: str
    net: str
    people: list[PersonNetResponse]
