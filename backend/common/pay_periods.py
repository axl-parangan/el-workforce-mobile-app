"""The company's pay periods (ADR 012 CB19/K8), defined once.

Biweekly: 14 days, Sunday to Saturday, anchored on Sunday 2026-11-22. Periods
are ranges of **work dates** (company timezone, ADR 008), so a period never
depends on the device's or the server's timezone. Dates before the anchor
follow the same schedule backwards.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta

from django.utils import timezone

from common.timezones import work_date_for

ANCHOR = date(2026, 11, 22)  # a Sunday
LENGTH_DAYS = 14


@dataclass(frozen=True, order=True)
class PayPeriod:
    start: date
    end: date

    def __post_init__(self) -> None:
        aligned = (self.start - ANCHOR).days % LENGTH_DAYS == 0
        if not aligned or self.end != self.start + timedelta(days=LENGTH_DAYS - 1):
            raise ValueError(f"{self.start}..{self.end} is not a pay period.")

    def __contains__(self, day: date) -> bool:
        return self.start <= day <= self.end

    def days(self) -> list[date]:
        return [self.start + timedelta(days=i) for i in range(LENGTH_DAYS)]

    def next(self) -> PayPeriod:
        return period_for(self.end + timedelta(days=1))

    def previous(self) -> PayPeriod:
        return period_for(self.start - timedelta(days=1))


def period_for(day: date) -> PayPeriod:
    """The pay period that contains the work date ``day``."""
    if isinstance(day, datetime):
        raise TypeError("Pass a work date, not a datetime; use current_period() for instants.")
    offset = (day - ANCHOR).days // LENGTH_DAYS  # floor division: correct before the anchor too
    start = ANCHOR + timedelta(days=offset * LENGTH_DAYS)
    return PayPeriod(start, start + timedelta(days=LENGTH_DAYS - 1))


def current_period(now: datetime | None = None) -> PayPeriod:
    """The pay period of today's work date in the company timezone."""
    return period_for(work_date_for(now or timezone.now()))
