"""Request and response bodies for recurring expenses (API spec 11.4)."""

import datetime as dt
import uuid
from typing import Any, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

from qrza.modules.expenses.public import ExpenseFields
from qrza.modules.recurring.domain.schedule import INTERVAL_MAX

RuleName = Literal["once", "daily", "weekly", "monthly", "yearly"]


class _Body(BaseModel):
    model_config = ConfigDict(extra="forbid")


class CreateRecurringRequest(_Body):
    """``template`` is the create-expense body without ``expense_date``; each
    occurrence posts it dated that day. ``once`` posts it on ``start_date``
    only, then ends; it takes ``interval`` 1 and no ``end_date``."""

    template: ExpenseFields
    rule: RuleName
    interval: int = Field(ge=1, le=INTERVAL_MAX)
    start_date: dt.date
    end_date: dt.date | None = None


class EditRecurringRequest(_Body):
    """Only the fields sent change; ``end_date`` null removes the end."""

    template: ExpenseFields | None = None
    rule: RuleName | None = None
    interval: int | None = Field(default=None, ge=1, le=INTERVAL_MAX)
    start_date: dt.date | None = None
    end_date: dt.date | None = None

    @model_validator(mode="after")
    def _something(self) -> Self:
        if not self.model_fields_set:
            raise ValueError("send at least one field to change")
        for name in ("template", "rule", "interval", "start_date"):
            if name in self.model_fields_set and getattr(self, name) is None:
                raise ValueError(f"{name} cannot be null")
        return self


class SkipRequest(_Body):
    date: dt.date


class RecurringExpenseResponse(BaseModel):
    id: uuid.UUID
    group_id: uuid.UUID
    created_by: uuid.UUID
    template: dict[str, Any]
    rule: RuleName
    interval: int
    start_date: dt.date
    end_date: dt.date | None
    next_occurrence: dt.date | None = Field(description="None once ended")
    status: Literal["active", "paused", "ended"]
    skipped_dates: list[dt.date]
    failure_count: int = Field(description="Refusals in a row; the third pauses it")
    last_error_code: str | None
    version: int
    created_at: dt.datetime
    updated_at: dt.datetime


class RecurringListResponse(BaseModel):
    items: list[RecurringExpenseResponse]
    next_offset: int | None
