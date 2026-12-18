"""Request and response bodies for expenses (API spec sections 8.2 and 8.3).

Money travels as text with at most the currency's decimals ("6000.00"); JSON
numbers are refused. Percentages and share counts are text too ("33.3333").
"""

import re
import unicodedata
import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Literal, Self

from pydantic import BaseModel, ConfigDict, Field, StrictStr, field_validator, model_validator

from qrza.modules.expenses.domain.drafts import DESCRIPTION_MAX, REASON_MAX, TITLE_MAX

# API spec 8.2: 1 to 50 people sharing, 1 to 10 payers.
MAX_PARTICIPANTS = 50
MAX_PAYERS = 10

_AMOUNT = r"^[0-9]{1,16}(\.[0-9]{1,2})?$"
_WEIGHT = re.compile(r"^[0-9]{1,8}(\.[0-9]{1,4})?$")
_CURRENCY = r"^[A-Z]{3}$"

SplitMethodName = Literal["equal", "exact", "percentage", "shares"]


# Bidirectional embeddings, overrides and isolates: they can make text read
# differently from what it holds.
_BIDI_CONTROLS = frozenset("\u202a\u202b\u202c\u202d\u202e\u2066\u2067\u2068\u2069")
# Control, surrogate, private-use and unassigned characters. Other format
# characters (Cf) stay allowed: Urdu needs the zero-width non-joiner (U+200C)
# and emoji sequences the zero-width joiner (U+200D).
_REFUSED_CATEGORIES = frozenset({"Cc", "Cs", "Co", "Cn"})


def _refuse_controls(value: str, allowed: str = "") -> None:
    for ch in value:
        if ch in allowed:
            continue
        if ch in _BIDI_CONTROLS or unicodedata.category(ch) in _REFUSED_CATEGORIES:
            raise ValueError("must not contain control characters")


def clean_text(value: object) -> object:
    """Strip surrounding space; refuse control characters (newlines are allowed
    only where ``multiline`` validators say so)."""
    if not isinstance(value, str):
        return value
    value = value.strip()
    _refuse_controls(value)
    return value


def clean_multiline(value: object) -> object:
    """Like ``clean_text`` but keeps line breaks, with "\\r\\n" and "\\r" read as "\\n"."""
    if not isinstance(value, str):
        return value
    value = value.replace("\r\n", "\n").replace("\r", "\n").strip()
    _refuse_controls(value, allowed="\n")
    return value


def _weight(value: str) -> Decimal:
    if not _WEIGHT.fullmatch(value):
        raise ValueError("must be a positive number with at most 4 decimal places, as text")
    weight = Decimal(value)
    if weight <= 0:
        raise ValueError("must be above zero")
    return weight


class _Body(BaseModel):
    model_config = ConfigDict(extra="forbid")


class MoneyBody(_Body):
    amount: StrictStr = Field(pattern=_AMOUNT, description='Digits as text, e.g. "6000.00"')
    currency: StrictStr = Field(pattern=_CURRENCY)


class PayerBody(_Body):
    user_id: uuid.UUID
    amount: StrictStr = Field(pattern=_AMOUNT)


class ParticipantBody(_Body):
    """One person sharing; set only the input the split method uses."""

    user_id: uuid.UUID
    amount: StrictStr | None = Field(default=None, pattern=_AMOUNT)
    percent: StrictStr | None = None
    shares: StrictStr | None = None

    @field_validator("percent", "shares")
    @classmethod
    def _positive_weight(cls, value: str | None) -> str | None:
        if value is not None:
            _weight(value)
        return value


class SplitBody(_Body):
    method: SplitMethodName
    participants: list[ParticipantBody] = Field(min_length=1, max_length=MAX_PARTICIPANTS)

    @model_validator(mode="after")
    def _inputs_match_method(self) -> Self:
        wanted = {
            "equal": (False, False, False),
            "exact": (True, False, False),
            "percentage": (False, True, False),
            "shares": (False, False, True),
        }[self.method]
        for p in self.participants:
            given = (p.amount is not None, p.percent is not None, p.shares is not None)
            if given != wanted:
                raise ValueError(f"each participant of a {self.method} split needs only its input")
        if len({p.user_id for p in self.participants}) != len(self.participants):
            raise ValueError("a person can appear only once in a split")
        return self


class LedgerBody(_Body):
    """Who paid and how the amount is shared."""

    amount: MoneyBody
    payers: list[PayerBody] = Field(min_length=1, max_length=MAX_PAYERS)
    split: SplitBody

    @model_validator(mode="after")
    def _unique_payers(self) -> Self:
        if len({p.user_id for p in self.payers}) != len(self.payers):
            raise ValueError("a person can appear only once among the payers")
        return self


class ExpenseBody(LedgerBody):
    title: str = Field(min_length=1, max_length=TITLE_MAX)
    description: str | None = Field(default=None, max_length=DESCRIPTION_MAX)
    category_id: uuid.UUID
    expense_date: date

    _clean_title = field_validator("title", mode="before")(clean_text)
    _clean_description = field_validator("description", mode="before")(clean_multiline)


class CreateExpenseRequest(ExpenseBody):
    pass


class EditExpenseRequest(ExpenseBody):
    reason: str | None = Field(default=None, max_length=REASON_MAX)

    _clean_reason = field_validator("reason", mode="before")(clean_multiline)


class PreviewSplitRequest(LedgerBody):
    group_id: uuid.UUID


class ReverseExpenseRequest(_Body):
    reason: str = Field(min_length=1, max_length=REASON_MAX)

    _clean_reason = field_validator("reason", mode="before")(clean_multiline)


# ---------------------------------------------------------------- responses


class MoneyResponse(BaseModel):
    amount: str
    currency: str


class PersonResponse(BaseModel):
    id: uuid.UUID
    display_name: str | None


class CategoryRef(BaseModel):
    id: uuid.UUID
    name: str | None


class PayerResponse(BaseModel):
    user_id: uuid.UUID
    amount: str


class SplitResponse(BaseModel):
    user_id: uuid.UUID
    share: str
    amount: str | None = None
    percent: str | None = None
    shares: str | None = None


class DebtResponse(BaseModel):
    id: uuid.UUID
    debtor_id: uuid.UUID
    creditor_id: uuid.UUID
    original: str
    outstanding: str
    status: str


class ExpenseSummaryResponse(BaseModel):
    id: uuid.UUID
    group_id: uuid.UUID
    status: Literal["active", "reversed"]
    title: str
    amount: MoneyResponse
    category: CategoryRef
    expense_date: date
    split_method: SplitMethodName
    revision_no: int
    version: int
    created_by: PersonResponse
    my_share: str
    my_net: str = Field(description="What you paid minus your share; negative when you owe")
    created_at: datetime
    updated_at: datetime


class ExpenseResponse(ExpenseSummaryResponse):
    description: str | None
    payers: list[PayerResponse]
    splits: list[SplitResponse]
    debts: list[DebtResponse]
    has_completed_settlements: bool = Field(
        description="Money has moved against this expense (a settlement or write-off), "
        "so it can no longer be edited or reversed"
    )
    attachments: list[uuid.UUID] = Field(default_factory=list)


class ExpenseListResponse(BaseModel):
    items: list[ExpenseSummaryResponse]
    next_offset: int | None


class RevisionResponse(BaseModel):
    revision_no: int
    kind: Literal["original", "edit", "correction", "reversal"]
    title: str
    description: str | None
    amount: MoneyResponse
    category_id: uuid.UUID
    expense_date: date
    split_method: SplitMethodName
    reason: str | None
    created_by: PersonResponse
    created_at: datetime
    payers: list[PayerResponse]
    splits: list[SplitResponse]


class HistoryResponse(BaseModel):
    items: list[RevisionResponse]


class PreviewShare(BaseModel):
    user_id: uuid.UUID
    share: str


class PreviewDebt(BaseModel):
    debtor_id: uuid.UUID
    creditor_id: uuid.UUID
    amount: str


class SplitPreviewResponse(BaseModel):
    currency: str
    shares: list[PreviewShare]
    debts: list[PreviewDebt]
