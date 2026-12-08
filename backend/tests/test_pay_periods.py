"""common.pay_periods: biweekly Sunday-to-Saturday periods anchored on 2026-11-22 (CB19/K8)."""

from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from common.pay_periods import ANCHOR, LENGTH_DAYS, PayPeriod, current_period, period_for

TORONTO = ZoneInfo("America/Toronto")


def p(start: str, end: str) -> PayPeriod:
    return PayPeriod(date.fromisoformat(start), date.fromisoformat(end))


@pytest.mark.parametrize(
    ("day", "expected"),
    [
        ("2026-11-22", ("2026-11-22", "2026-12-05")),  # the anchor, a Sunday
        ("2026-12-05", ("2026-11-22", "2026-12-05")),  # its last day, a Saturday
        ("2026-12-06", ("2026-12-06", "2026-12-19")),  # the next period starts
        ("2026-12-09", ("2026-12-06", "2026-12-19")),
        ("2026-12-19", ("2026-12-06", "2026-12-19")),
        ("2026-12-20", ("2026-12-20", "2027-01-02")),  # across the new year
        ("2026-11-21", ("2026-11-08", "2026-11-21")),  # before the anchor
        ("2026-03-08", ("2026-03-01", "2026-03-14")),  # spring daylight-saving change
        ("2026-11-01", ("2026-10-25", "2026-11-07")),  # autumn daylight-saving change
    ],
)
def test_period_for(day, expected):
    assert period_for(date.fromisoformat(day)) == p(*expected)


def test_every_period_is_sunday_to_saturday_and_fourteen_days():
    period = period_for(date(2025, 1, 1))
    for _ in range(80):
        assert period.start.weekday() == 6  # Sunday
        assert period.end.weekday() == 5  # Saturday
        assert len(period.days()) == LENGTH_DAYS
        assert period.next().start == period.end + timedelta(days=1)
        assert period.next().previous() == period
        period = period.next()


def test_every_day_belongs_to_exactly_one_period():
    for offset in range(-60, 60):
        day = ANCHOR + timedelta(days=offset)
        period = period_for(day)
        assert day in period
        assert day not in period.next()
        assert day not in period.previous()


def test_current_period_uses_the_company_timezone():
    # 23:30 on Saturday 2026-12-05 in Toronto is already Sunday in UTC.
    late_saturday = datetime(2026, 12, 5, 23, 30, tzinfo=TORONTO)
    assert current_period(late_saturday) == p("2026-11-22", "2026-12-05")
    assert current_period(late_saturday + timedelta(minutes=31)) == p("2026-12-06", "2026-12-19")


def test_the_current_period_on_2026_12_09():
    assert current_period(datetime(2026, 12, 9, 12, tzinfo=TORONTO)) == p(
        "2026-12-06", "2026-12-19"
    )


@pytest.mark.parametrize(
    ("start", "end"),
    [("2026-11-23", "2026-12-06"), ("2026-11-22", "2026-12-04"), ("2026-11-29", "2026-12-12")],
)
def test_misaligned_periods_are_refused(start, end):
    with pytest.raises(ValueError, match="not a pay period"):
        p(start, end)


def test_a_datetime_is_not_a_work_date():
    with pytest.raises(TypeError):
        period_for(datetime(2026, 12, 9, tzinfo=TORONTO))
