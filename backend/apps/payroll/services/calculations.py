"""Pay calculations, one function per compensation type (ADR 005).

Functions take already-approved inputs and return a Decimal amount. They do
not read the database or decide what is approved.

TODO: daily and fixed/task calculations. Pending business rules: what makes
a qualifying day, how fixed tasks are approved, breaks and overtime
(see docs/development/open-questions.md).
"""

from collections.abc import Iterable
from dataclasses import dataclass
from datetime import timedelta
from decimal import Decimal

from .money import round_money

ONE_HOUR = Decimal(1)
SECONDS_PER_HOUR = Decimal(3600)
LUNCH_PAID = "paid"
LUNCH_UNPAID = "unpaid"


def calculate_hourly_pay(*, approved_hours: Decimal, hourly_rate: Decimal) -> Decimal:
    """Approved payable hours x hourly rate, rounded once at the end."""
    for name, value in (("approved_hours", approved_hours), ("hourly_rate", hourly_rate)):
        if not isinstance(value, Decimal):
            raise TypeError(f"{name} must be a Decimal, got {type(value).__name__}")
        if value < 0:
            raise ValueError(f"{name} must not be negative")
    return round_money(approved_hours * hourly_rate)


@dataclass(frozen=True)
class WorkdayHours:
    """One employee's hours for one workday, with every component kept separate.

    - ``elapsed_hours``: actual attendance, summed over all of the day's
      sessions (every job). Punch and session times are never altered.
    - ``lunch_deduction_hours``: one hour on a finished workday, capped at the
      elapsed time so payable hours never go negative. Zero without a closure.
    - ``worked_hours`` = elapsed - lunch deduction.
    - ``paid_lunch_credit_hours``: one hour when the lunch was paid, else zero.
    - ``payable_hours`` = worked + paid-lunch credit.
    """

    elapsed_hours: Decimal
    lunch_deduction_hours: Decimal
    worked_hours: Decimal
    paid_lunch_credit_hours: Decimal
    payable_hours: Decimal


def calculate_workday_hours(
    *, session_durations: Iterable[timedelta], lunch: str | None
) -> WorkdayHours:
    """Payable hours for one workday (approved 2026-11-21).

    ``lunch`` is the WorkdayClosure choice, or None when the day was never
    explicitly finished; such days keep the earlier behaviour (elapsed time,
    no deduction). The deduction and credit apply once per workday, however
    many sessions or jobs it had.

        payable = elapsed - min(1 h, elapsed) + (1 h if lunch is paid)
    """
    if lunch not in (None, LUNCH_PAID, LUNCH_UNPAID):
        raise ValueError(f"Unknown lunch choice: {lunch!r}")
    seconds = 0
    for duration in session_durations:
        if not isinstance(duration, timedelta):
            raise TypeError(f"session durations must be timedelta, got {type(duration).__name__}")
        if duration < timedelta(0):
            raise ValueError("session durations must not be negative")
        seconds += int(duration.total_seconds())
    elapsed = Decimal(seconds) / SECONDS_PER_HOUR
    deduction = min(ONE_HOUR, elapsed) if lunch is not None else Decimal(0)
    worked = elapsed - deduction
    credit = ONE_HOUR if lunch == LUNCH_PAID else Decimal(0)
    return WorkdayHours(
        elapsed_hours=elapsed,
        lunch_deduction_hours=deduction,
        worked_hours=worked,
        paid_lunch_credit_hours=credit,
        payable_hours=worked + credit,
    )
