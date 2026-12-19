"""When recurring expenses fall due: pure date arithmetic."""

from datetime import date, timedelta

import pytest

from qrza.modules.recurring.domain.schedule import CATCH_UP_DAYS, Schedule, add_months


def occurrences(schedule: Schedule, count: int) -> list[date]:
    return [schedule.occurrence(n) for n in range(count)]


def test_monthly_on_the_31st_clamps_and_keeps_its_anchor() -> None:
    monthly = Schedule("monthly", 1, date(2027, 1, 31))
    assert occurrences(monthly, 5) == [
        date(2027, 1, 31),
        date(2027, 2, 28),
        date(2027, 3, 31),
        date(2027, 4, 30),
        date(2027, 5, 31),
    ]
    assert Schedule("monthly", 1, date(2028, 1, 31)).occurrence(1) == date(2028, 2, 29)


def test_every_other_month_across_a_year_end() -> None:
    assert occurrences(Schedule("monthly", 2, date(2026, 11, 30)), 3) == [
        date(2026, 11, 30),
        date(2027, 1, 30),
        date(2027, 3, 30),
    ]


def test_yearly_on_feb_29_falls_on_feb_28_in_common_years() -> None:
    yearly = Schedule("yearly", 1, date(2028, 2, 29))
    assert occurrences(yearly, 5) == [
        date(2028, 2, 29),
        date(2029, 2, 28),
        date(2030, 2, 28),
        date(2031, 2, 28),
        date(2032, 2, 29),
    ]
    assert Schedule("yearly", 4, date(2028, 2, 29)).occurrence(1) == date(2032, 2, 29)


def test_daily_and_weekly_intervals() -> None:
    assert occurrences(Schedule("daily", 3, date(2026, 12, 30)), 3) == [
        date(2026, 12, 30),
        date(2027, 1, 2),
        date(2027, 1, 5),
    ]
    weekly = Schedule("weekly", 2, date(2026, 12, 18))
    assert occurrences(weekly, 3) == [date(2026, 12, 18), date(2027, 1, 1), date(2027, 1, 15)]
    assert weekly.is_occurrence(date(2027, 1, 1))
    assert not weekly.is_occurrence(date(2026, 12, 25))
    assert not weekly.is_occurrence(date(2026, 12, 4))  # before the start


@pytest.mark.parametrize(
    ("schedule", "day", "expected"),
    [
        (Schedule("daily", 1, date(2027, 1, 1)), date(2026, 6, 1), date(2027, 1, 1)),
        (Schedule("weekly", 1, date(2027, 1, 1)), date(2027, 1, 2), date(2027, 1, 8)),
        (Schedule("weekly", 1, date(2027, 1, 1)), date(2027, 1, 8), date(2027, 1, 8)),
        (Schedule("monthly", 1, date(2027, 1, 31)), date(2027, 3, 1), date(2027, 3, 31)),
        (Schedule("monthly", 1, date(2027, 1, 31)), date(2027, 2, 28), date(2027, 2, 28)),
        (Schedule("monthly", 3, date(2027, 1, 15)), date(2027, 1, 16), date(2027, 4, 15)),
        (Schedule("yearly", 1, date(2028, 2, 29)), date(2029, 1, 1), date(2029, 2, 28)),
        (Schedule("yearly", 2, date(2027, 6, 1)), date(2027, 6, 2), date(2029, 6, 1)),
    ],
)
def test_first_on_or_after(schedule: Schedule, day: date, expected: date) -> None:
    assert schedule.first_on_or_after(day) == expected


def test_first_on_or_after_matches_counting_one_by_one() -> None:
    for schedule in (
        Schedule("monthly", 1, date(2027, 1, 31)),
        Schedule("monthly", 5, date(2027, 8, 30)),
        Schedule("yearly", 1, date(2028, 2, 29)),
        Schedule("weekly", 3, date(2027, 1, 6)),
    ):
        listed = occurrences(schedule, 40)
        day = schedule.start
        while day < listed[-1]:
            assert schedule.first_on_or_after(day) == min(d for d in listed if d >= day)
            day += timedelta(days=5)


def test_end_date_skipped_dates_and_the_catch_up_window() -> None:
    daily = Schedule("daily", 1, date(2026, 10, 1), end=date(2026, 12, 10))
    today = date(2026, 12, 18)
    due = daily.due(date(2026, 10, 1), today, skipped={date(2026, 12, 1)})
    # Only the last 30 days, none past the end, none skipped.
    assert due[0] == today - timedelta(days=CATCH_UP_DAYS)
    assert due[-1] == date(2026, 12, 10)
    assert date(2026, 12, 1) not in due
    assert len(due) == 22
    assert not daily.within_end(date(2026, 12, 11))
    assert daily.due(date(2026, 12, 19), today, skipped=set()) == []


def test_next_unskipped_steps_over_skipped_occurrences() -> None:
    weekly = Schedule("weekly", 1, date(2027, 1, 1))
    skipped = {date(2027, 1, 8), date(2027, 1, 15)}
    assert weekly.next_unskipped(date(2027, 1, 2), skipped) == date(2027, 1, 22)


def test_add_months_backwards_and_forwards() -> None:
    assert add_months(date(2027, 3, 31), -1) == date(2027, 2, 28)
    assert add_months(date(2027, 12, 15), 1) == date(2028, 1, 15)
    assert add_months(date(2027, 1, 31), 13) == date(2028, 2, 29)


def test_once_has_a_single_occurrence_on_its_start() -> None:
    start = date(2027, 3, 10)
    once = Schedule("once", 1, start)
    assert once.last == start
    assert once.first_on_or_after(start - timedelta(days=3)) == start
    assert once.is_occurrence(start)
    assert not once.is_occurrence(start + timedelta(days=1))
    assert not once.is_occurrence(start - timedelta(days=1))
    assert not once.within_end(once.next_unskipped(start + timedelta(days=1), ()))
    assert once.due(start, start + timedelta(days=5), skipped=set()) == [start]
    assert once.due(start, start - timedelta(days=1), skipped=set()) == []
    # Catch-up stays bounded: a date more than 30 days back is not posted.
    late = start + timedelta(days=CATCH_UP_DAYS + 1)
    assert once.due(start, late, skipped=set()) == []


def test_once_has_nothing_after_its_start() -> None:
    start = date(2027, 3, 10)
    once = Schedule("once", 1, start)
    after = start + timedelta(days=1)
    # Any later day lands on the day after start, past its end, however far on.
    for day in (after, start + timedelta(days=40), date(2030, 1, 1)):
        assert once.first_on_or_after(day) == after
        assert not once.within_end(once.first_on_or_after(day))
    assert once.occurrence(0) == start
    for n in (1, 5):
        with pytest.raises(ValueError, match="single occurrence"):
            once.occurrence(n)
