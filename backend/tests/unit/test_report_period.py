from datetime import UTC, date, datetime

import pytest

from qrza.modules.reporting.domain.errors import InvalidPeriodError
from qrza.modules.reporting.domain.reports import Period, day_bounds, report_period


def test_day_bounds_are_pakistan_days() -> None:
    since, until = day_bounds(Period(date(2026, 3, 1), date(2026, 3, 31)))
    assert since.astimezone(UTC) == datetime(2026, 2, 28, 19, 0, tzinfo=UTC)
    assert until.astimezone(UTC) == datetime(2026, 3, 31, 19, 0, tzinfo=UTC)


@pytest.mark.parametrize(
    ("date_from", "date_to"),
    [
        (date(9999, 12, 1), date(9999, 12, 31)),
        (None, date.max),
        (date.max, None),
        (date.min, date(1, 1, 2)),
        (None, date(1, 1, 2)),
    ],
)
def test_far_dates_are_refused(date_from: date | None, date_to: date | None) -> None:
    with pytest.raises(InvalidPeriodError):
        report_period(date_from, date_to, date(2026, 12, 18))


def test_the_latest_period_still_has_room_for_its_day_bounds() -> None:
    period = report_period(date(9999, 12, 1), date(9999, 12, 20), date(2026, 12, 18))
    assert day_bounds(period)[1].date() == date(9999, 12, 21)
