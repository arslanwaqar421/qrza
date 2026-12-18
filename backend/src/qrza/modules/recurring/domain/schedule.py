"""When a recurring expense falls due: pure date arithmetic, UTC days.

Occurrence ``n`` (from 0) is ``start`` plus ``n * interval`` days, weeks,
months or years. Months and years count from ``start`` itself, so the day of
the month is kept where the month has it and clamped to the month's last day
where it does not: the 31st falls on Feb 28 (29 in a leap year), Apr 30, then
May 31 again; Feb 29 falls on Feb 28 in common years. A ``once`` schedule has a
single occurrence, ``start``: ``start`` is its last day, and the first occurrence
on or after a later day is the day after ``start``, beyond its end.
"""

import calendar
from collections.abc import Collection
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Literal

Rule = Literal["once", "daily", "weekly", "monthly", "yearly"]
RULES: tuple[Rule, ...] = ("once", "daily", "weekly", "monthly", "yearly")
INTERVAL_MAX = 12
# Missed occurrences older than this many days are skipped, not posted (catch-up).
CATCH_UP_DAYS = 30
MAX_SKIPS = 24


@dataclass(frozen=True, slots=True)
class Schedule:
    rule: Rule
    interval: int
    start: date
    end: date | None = None

    @property
    def last(self) -> date | None:
        """The last day an occurrence may fall on, None for no end."""
        return self.start if self.rule == "once" else self.end

    def occurrence(self, n: int) -> date:
        """Occurrence number ``n``, counted from 0 at ``start``."""
        if self.rule == "once":
            if n != 0:
                raise ValueError("a one-off expense has a single occurrence")
            return self.start
        steps = n * self.interval
        if self.rule == "daily":
            return self.start + timedelta(days=steps)
        if self.rule == "weekly":
            return self.start + timedelta(weeks=steps)
        return add_months(self.start, steps * (12 if self.rule == "yearly" else 1))

    def first_on_or_after(self, day: date) -> date:
        """The first occurrence on or after ``day`` (the end date aside)."""
        if day <= self.start:
            return self.start
        if self.rule == "once":
            return self.start + timedelta(days=1)
        if self.rule in ("daily", "weekly"):
            step = self.interval * (7 if self.rule == "weekly" else 1)
            return self.occurrence(-(-(day - self.start).days // step))
        months = (day.year - self.start.year) * 12 + day.month - self.start.month
        n = max(0, months // (self.interval * (12 if self.rule == "yearly" else 1)) - 1)
        while self.occurrence(n) < day:
            n += 1
        return self.occurrence(n)

    def is_occurrence(self, day: date) -> bool:
        if self.rule == "once":
            return day == self.start
        return day >= self.start and self.first_on_or_after(day) == day

    def within_end(self, day: date) -> bool:
        return self.last is None or day <= self.last

    def next_unskipped(self, day: date, skipped: Collection[date]) -> date:
        """The first occurrence on or after ``day`` that is not skipped (may be past the end)."""
        found = self.first_on_or_after(day)
        while found in skipped:
            found = self.first_on_or_after(found + timedelta(days=1))
        return found

    def due(self, first: date, today: date, skipped: Collection[date]) -> list[date]:
        """Occurrences from ``first`` to ``today`` to post: not skipped, not past the
        end, and none older than ``CATCH_UP_DAYS`` before ``today``."""
        found: list[date] = []
        day = self.first_on_or_after(max(first, today - timedelta(days=CATCH_UP_DAYS)))
        while day <= today and self.within_end(day):
            if day not in skipped:
                found.append(day)
            day = self.first_on_or_after(day + timedelta(days=1))
        return found


def add_months(anchor: date, months: int) -> date:
    """``anchor`` moved by whole months, its day clamped to the target month's length."""
    total = anchor.month - 1 + months
    year, month = anchor.year + total // 12, total % 12 + 1
    return date(year, month, min(anchor.day, calendar.monthrange(year, month)[1]))
