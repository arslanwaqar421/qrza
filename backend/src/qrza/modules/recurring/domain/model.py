"""A recurring expense as the API shows it."""

import uuid
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any, Literal

from qrza.modules.recurring.domain.schedule import Rule, Schedule

Status = Literal["active", "paused", "ended"]
# Templates that have not ended, per group.
MAX_PER_GROUP = 50


@dataclass(frozen=True, slots=True)
class RecurringExpense:
    id: uuid.UUID
    workspace_id: uuid.UUID
    group_id: uuid.UUID
    created_by: uuid.UUID
    template: dict[str, Any]
    rule: Rule
    interval: int
    start_date: date
    end_date: date | None
    next_occurrence: date
    status: Status
    skipped_dates: list[date]
    failure_count: int
    last_error_code: str | None
    version: int
    created_at: datetime
    updated_at: datetime

    @property
    def schedule(self) -> Schedule:
        return Schedule(self.rule, self.interval, self.start_date, self.end_date)
