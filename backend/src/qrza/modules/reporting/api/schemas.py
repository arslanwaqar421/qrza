"""Report responses. Amounts are decimal text in the workspace currency, signed
where they are a net."""

import uuid
from datetime import date

from pydantic import BaseModel, Field


class CategoryRef(BaseModel):
    id: uuid.UUID
    name: str | None


class PersonRef(BaseModel):
    id: uuid.UUID
    display_name: str | None


class PaidShareResponse(BaseModel):
    paid: str
    share: str
    net: str


class MonthPaidShare(PaidShareResponse):
    month: str = Field(description="YYYY-MM")


class CategoryPaidShare(PaidShareResponse):
    category: CategoryRef


class PersonPaidShare(PaidShareResponse):
    person: PersonRef


class SpentResponse(BaseModel):
    expense_count: int
    amount: str


class MonthSpent(SpentResponse):
    month: str = Field(description="YYYY-MM")


class CategorySpent(SpentResponse):
    category: CategoryRef


class SettledResponse(BaseModel):
    paid: str
    received: str


class OutstandingResponse(BaseModel):
    owed_to_me: str
    i_owe: str
    net: str


class _Report(BaseModel):
    date_from: date = Field(serialization_alias="from")
    date_to: date = Field(serialization_alias="to")
    currency: str


class PersonalReportResponse(_Report):
    totals: PaidShareResponse
    by_month: list[MonthPaidShare]
    by_category: list[CategoryPaidShare]
    settled: SettledResponse = Field(description="Payments completed in the period")
    outstanding: OutstandingResponse = Field(description="Open now, netted per person")


class GroupReportResponse(_Report):
    group_id: uuid.UUID
    totals: SpentResponse
    by_month: list[MonthSpent]
    by_category: list[CategorySpent]
    people: list[PersonPaidShare]


class WorkspaceReportResponse(_Report):
    totals: SpentResponse
    by_month: list[MonthSpent]
    by_category: list[CategorySpent]
    open_balances: str = Field(description="Outstanding on open debts of these groups")
