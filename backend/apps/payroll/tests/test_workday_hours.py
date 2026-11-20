"""calculate_workday_hours: lunch deduction and paid-lunch credit (approved 2026-11-21)."""

from datetime import timedelta
from decimal import Decimal

import pytest

from apps.payroll.services.calculations import calculate_hourly_pay, calculate_workday_hours

H = timedelta(hours=1)


def hours(durations, lunch):
    return calculate_workday_hours(session_durations=durations, lunch=lunch)


def test_unpaid_lunch_on_a_nine_hour_day():
    result = hours([9 * H], "unpaid")
    assert result.elapsed_hours == Decimal(9)
    assert result.lunch_deduction_hours == Decimal(1)
    assert result.worked_hours == Decimal(8)
    assert result.paid_lunch_credit_hours == Decimal(0)
    assert result.payable_hours == Decimal(8)


def test_paid_lunch_on_a_nine_hour_day():
    result = hours([9 * H], "paid")
    assert result.worked_hours == Decimal(8)
    assert result.paid_lunch_credit_hours == Decimal(1)
    assert result.payable_hours == Decimal(9)


def test_days_without_a_closure_keep_the_previous_behaviour():
    result = hours([9 * H], None)
    assert result.lunch_deduction_hours == Decimal(0)
    assert result.paid_lunch_credit_hours == Decimal(0)
    assert result.payable_hours == Decimal(9)


def test_several_sessions_get_one_deduction_and_one_credit():
    # 08:00-11:00 at job A, 11:00-14:00 at B, 14:00-17:00 back at A.
    result = hours([3 * H, 3 * H, 3 * H], "paid")
    assert result.elapsed_hours == Decimal(9)
    assert result.lunch_deduction_hours == Decimal(1)
    assert result.paid_lunch_credit_hours == Decimal(1)
    assert result.payable_hours == Decimal(9)


def test_deduction_is_capped_so_payable_hours_never_go_negative():
    short = hours([timedelta(minutes=30)], "unpaid")
    assert short.lunch_deduction_hours == Decimal("0.5")
    assert short.payable_hours == Decimal(0)
    assert hours([], "unpaid").payable_hours == Decimal(0)
    # Paid lunch: the credit is a fixed hour (approved formula).
    assert hours([timedelta(minutes=30)], "paid").payable_hours == Decimal(1)


def test_partial_hours_keep_full_precision():
    result = hours([timedelta(hours=8, minutes=20)], "unpaid")
    assert result.payable_hours == Decimal(7 * 3600 + 20 * 60) / Decimal(3600)


def test_payable_hours_feed_the_existing_hourly_calculation():
    payable = hours([9 * H], "paid").payable_hours
    assert calculate_hourly_pay(approved_hours=payable, hourly_rate=Decimal("25.00")) == Decimal(
        "225.00"
    )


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
