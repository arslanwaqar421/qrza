"""Report responses. Amounts are decimal text in the workspace currency, signed
where they are a net."""

import uuid
from datetime import date, datetime
from typing import Literal, Self

from pydantic import BaseModel, ConfigDict, Field, StrictBool, model_validator

from qrza.modules.audit.public import ActivityResponse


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


class ExportFilters(BaseModel):
    """What to export: ``group_id`` for, and only for, a group export; the
    period as for the report; ``oversight`` as for the group and workspace
    reports (a personal export never uses it)."""

    model_config = ConfigDict(extra="forbid")

    group_id: uuid.UUID | None = None
    date_from: date | None = Field(default=None, alias="from")
    date_to: date | None = Field(default=None, alias="to")
    oversight: StrictBool = False


class ExportRequest(BaseModel):
    """A report to export (API spec 11.3); ``filters`` may be left out."""

    model_config = ConfigDict(extra="forbid")

    scope: Literal["personal", "group", "workspace"]
    format: Literal["csv", "pdf"]
    filters: ExportFilters = Field(default_factory=ExportFilters)

    @model_validator(mode="after")
    def _matches_scope(self) -> Self:
        if (self.scope == "group") != (self.filters.group_id is not None):
            raise ValueError("filters.group_id goes with a group export, and only with one")
        if self.scope == "personal" and self.filters.oversight:
            raise ValueError("a personal export never uses oversight")
        return self


class ExportCreated(BaseModel):
    export_id: uuid.UUID


class ExportResponse(BaseModel):
    id: uuid.UUID
    scope: str
    format: str
    status: str = Field(description="queued, running, ready, failed, or expired")
    created_at: datetime
    finished_at: datetime | None
    error_code: str | None
    download_url: str | None = Field(default=None, description="Valid 5 minutes")
    download_expires_at: datetime | None = None


class DashboardResponse(BaseModel):
    """GET {ws}/dashboard: the home screen's totals for the caller."""

    currency: str
    outstanding: OutstandingResponse = Field(description="Open now, netted per person")
    pending_to_confirm: int = Field(description="Payments to you waiting for your confirmation")
    pending_awaiting: int = Field(description="Your payments waiting for the recipient")
    recent_activity: list[ActivityResponse] = Field(description="Newest first, your groups")


class TotalResponse(OutstandingResponse):
    """Open now in one currency; ``net`` is signed."""

    currency: str


class MoneyResponse(BaseModel):
    amount: str
    currency: str


class PayerResponse(BaseModel):
    id: uuid.UUID
    display_name: str | None
    avatar_id: uuid.UUID | None


class WaitingPaymentResponse(BaseModel):
    """A payment to the caller that waits for them to confirm it."""

    settlement_id: uuid.UUID
    workspace_id: uuid.UUID
    group_id: uuid.UUID
    group_name: str
    payer: PayerResponse
    amount: MoneyResponse
    created_at: datetime


class HomeGroupResponse(BaseModel):
    workspace_id: uuid.UUID
    workspace_name: str
    workspace_status: str
    role: str = Field(description="In the workspace; external for a guest")
    shared_by: str | None = Field(description="Who invited a guest; null for a member")
    group_id: uuid.UUID
    group_name: str
    group_status: str
    image_id: uuid.UUID | None
    currency: str
    net: str = Field(description="The caller's own, signed: positive when they are owed")
    last_activity_at: datetime


class HomeResponse(BaseModel):
    """GET /me/home: the caller's money and groups across workspaces."""

    totals: list[TotalResponse] = Field(description="One per currency, the main one first")
    waiting: list[WaitingPaymentResponse] = Field(description="Newest first, at most 20")
    groups: list[HomeGroupResponse] = Field(description="Every group, the last used first")


class HomeActivityResponse(ActivityResponse):
    workspace_id: uuid.UUID
    group_id: uuid.UUID | None
    group_name: str


class HomeActivityListResponse(BaseModel):
    data: list[HomeActivityResponse]
    next_cursor: str | None
