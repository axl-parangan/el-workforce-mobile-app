"""calculate_workday_hours: the unpaid-lunch deduction (approved 2026-12-09).

Replaces the 2026-11-21 rule (a 1-hour deduction plus a 1-hour paid-lunch
credit). Now: an unpaid lunch deducts 30 minutes once per workday, capped at the
elapsed time; a paid lunch deducts nothing and credits nothing.
"""

from datetime import timedelta
from decimal import Decimal

import pytest

from apps.payroll.services.calculations import (
    UNPAID_LUNCH_DEDUCTION_SECONDS,
    WorkdayHours,
    calculate_hourly_pay,
    calculate_workday_hours,
)

H = timedelta(hours=1)
M = timedelta(minutes=1)


def hours(durations, lunch):
    return calculate_workday_hours(session_durations=durations, lunch=lunch)


# Hand-calculated: (session durations, lunch) -> (elapsed, deduction, payable) in hours.
TABLE = [
    pytest.param([9 * H], "unpaid", "9", "0.5", "8.5", id="unpaid-9h"),
    pytest.param([9 * H], "paid", "9", "0", "9", id="paid-9h"),
    pytest.param([9 * H], None, "9", "0", "9", id="no-closure-9h"),
    pytest.param([3 * H, 3 * H, 3 * H], "unpaid", "9", "0.5", "8.5", id="three-sessions-unpaid"),
    pytest.param([3 * H, 3 * H, 3 * H], "paid", "9", "0", "9", id="three-sessions-paid"),
    pytest.param([20 * M], "unpaid", "1/3", "1/3", "0", id="shorter-than-lunch"),
    pytest.param([20 * M], "paid", "1/3", "0", "1/3", id="short-paid"),
    pytest.param([30 * M], "unpaid", "0.5", "0.5", "0", id="exactly-lunch"),
    pytest.param([], "unpaid", "0", "0", "0", id="no-sessions"),
    # 22:00 to 06:30 the next morning: one 8.5-hour session on its clock-in date.
    pytest.param([8 * H + 30 * M], "unpaid", "8.5", "0.5", "8", id="overnight"),
    pytest.param([8 * H + 20 * M], "unpaid", "25/3", "0.5", "47/6", id="partial-hours"),
]


def as_decimal(text: str) -> Decimal:
    if "/" in text:
        numerator, denominator = text.split("/")
        return Decimal(numerator) / Decimal(denominator)
    return Decimal(text)


@pytest.mark.parametrize(("durations", "lunch", "elapsed", "deduction", "payable"), TABLE)
def test_hand_calculated_table(durations, lunch, elapsed, deduction, payable):
    result = hours(durations, lunch)

    assert result.elapsed_hours == as_decimal(elapsed)
    assert result.lunch_deduction_hours == as_decimal(deduction)
    assert result.payable_hours == as_decimal(payable)
    assert result.payable_seconds == result.elapsed_seconds - result.lunch_deduction_seconds
    assert result.travel_seconds == 0


def test_the_deduction_is_thirty_minutes_and_only_for_an_unpaid_lunch():
    assert UNPAID_LUNCH_DEDUCTION_SECONDS == 1800
    assert hours([9 * H], "unpaid").lunch_deduction_seconds == 1800
    assert hours([9 * H], "paid").lunch_deduction_seconds == 0
    assert hours([9 * H], None).lunch_deduction_seconds == 0


def test_there_is_no_paid_lunch_credit_any_more():
    assert set(WorkdayHours.__dataclass_fields__) == {
        "elapsed_seconds",
        "lunch_deduction_seconds",
        "travel_seconds",
        "payable_seconds",
    }
    assert hours([20 * M], "paid").payable_hours < 1  # the old rule paid a fixed 1 hour


def test_payable_never_goes_negative():
    for minutes in range(0, 61):
        assert hours([minutes * M], "unpaid").payable_seconds >= 0


def test_fractions_of_a_second_are_dropped_per_session():
    result = hours([timedelta(seconds=10, microseconds=900_000)] * 2, None)
    assert result.elapsed_seconds == 20


def test_payable_hours_feed_the_existing_hourly_calculation():
    payable = hours([9 * H], "unpaid").payable_hours
    assert calculate_hourly_pay(approved_hours=payable, hourly_rate=Decimal("25.00")) == Decimal(
        "212.50"
    )


def test_travel_is_added_after_the_lunch_deduction():
    result = calculate_workday_hours(
        session_durations=[20 * M], lunch="unpaid", travel_seconds=45 * 60
    )
    # The deduction is capped at the elapsed time only; travel is never deducted from.
    assert (result.elapsed_seconds, result.lunch_deduction_seconds) == (1200, 1200)
    assert result.travel_hours == Decimal("0.75")
    assert result.payable_seconds == 45 * 60


@pytest.mark.parametrize("travel", [-60, 1.5])
def test_invalid_travel(travel):
    with pytest.raises(ValueError, match="travel_seconds"):
        calculate_workday_hours(session_durations=[H], lunch=None, travel_seconds=travel)


@pytest.mark.parametrize(
    ("durations", "lunch", "error"),
    [
        ([H], "free", ValueError),
        ([-H], None, ValueError),
        ([3600], None, TypeError),
    ],
)
def test_invalid_input(durations, lunch, error):
    with pytest.raises(error):
        hours(durations, lunch)
