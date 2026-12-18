"""Which start dates a schedule takes, with the clock frozen (no database)."""

from datetime import UTC, date, datetime, timedelta

import pytest

from qrza.modules.recurring.domain.errors import InvalidScheduleError
from qrza.modules.recurring.domain.schedule import Schedule
from qrza.modules.recurring.service import templates

YESTERDAY = date(2027, 3, 9)


def frozen_at(hour: int) -> type[datetime]:
    """``datetime`` whose now() is 2027-03-10 at ``hour`` UTC."""

    class Frozen(datetime):
        @classmethod
        def now(cls, tz: object = None) -> "Frozen":
            return cls(2027, 3, 10, hour, tzinfo=UTC)

    return Frozen


@pytest.mark.parametrize("rule", ["once", "daily"])
def test_early_in_the_utc_day_yesterday_is_still_today_somewhere(
    monkeypatch: pytest.MonkeyPatch, rule: str
) -> None:
    # 03:00 UTC is still the 9th west of UTC-3: a one-off takes it as a daily one does.
    monkeypatch.setattr(templates, "datetime", frozen_at(3))
    templates._check_schedule(Schedule(rule, 1, YESTERDAY), new_start=True)  # type: ignore[arg-type]
    with pytest.raises(InvalidScheduleError):
        templates._check_schedule(
            Schedule(rule, 1, YESTERDAY - timedelta(days=1)),  # type: ignore[arg-type]
            new_start=True,
        )


@pytest.mark.parametrize("rule", ["once", "daily"])
def test_late_in_the_utc_day_yesterday_has_passed_everywhere(
    monkeypatch: pytest.MonkeyPatch, rule: str
) -> None:
    monkeypatch.setattr(templates, "datetime", frozen_at(15))
    with pytest.raises(InvalidScheduleError):
        templates._check_schedule(Schedule(rule, 1, YESTERDAY), new_start=True)  # type: ignore[arg-type]


def test_a_one_off_is_checked_even_when_its_date_did_not_move(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(templates, "datetime", frozen_at(15))
    templates._check_schedule(Schedule("daily", 1, YESTERDAY), new_start=False)
    with pytest.raises(InvalidScheduleError):
        templates._check_schedule(Schedule("once", 1, YESTERDAY), new_start=False)
