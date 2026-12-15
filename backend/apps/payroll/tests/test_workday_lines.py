"""calculate_workday_lines and round_hours_within_day (R7 and the CP-3 rounding rule). Pure."""

import random
from datetime import UTC, date, datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal

import pytest

from apps.payroll.services.calculations import (
    INCOMPLETE_OPEN_SESSION,
    PaidShare,
    SessionFacts,
    calculate_workday_lines,
    day_hours_paid,
    round_hours_within_day,
)

DAY = date(2026, 11, 24)
START = datetime(2026, 11, 24, 12, tzinfo=UTC)


def s(i, start_min, minutes, *, travel=None, review="not_required", status="closed", flags=()):
    clock_in = START + timedelta(minutes=start_min)
    return SessionFacts(
        id=i,
        session_status=status,
        review_status=review,
        exception_flags=tuple(flags),
        clock_in_at=clock_in,
        clock_out_at=clock_in + timedelta(minutes=minutes) if status == "closed" else None,
        travel_minutes=travel,
    )


def lines(sessions, lunch=None, final=None, paid=()):
    return calculate_workday_lines(
        employee_id=1,
        work_date=DAY,
        sessions=sessions,
        lunch=lunch,
        final_session_id=final,
        paid=paid,
    )


def by_id(result):
    return {line.session_id: line for line in result.lines}


# --- Lunch: finishing session first, then latest first -------------------------------------


def test_the_deduction_comes_off_the_finishing_session():
    result = by_id(lines([s(1, 0, 240), s(2, 240, 240)], lunch="unpaid", final=2))
    assert (result[1].lunch_deduction_seconds, result[2].lunch_deduction_seconds) == (0, 1800)


def test_a_short_finishing_session_spills_to_the_latest_other_session():
    # 07:00-11:00, 11:00-15:00, 15:00-15:20 (finishing): 20 min off S3, 10 min off S2.
    result = by_id(lines([s(1, 0, 240), s(2, 240, 240), s(3, 480, 20)], "unpaid", final=3))
    assert [result[i].lunch_deduction_seconds for i in (1, 2, 3)] == [0, 600, 1200]
    assert [result[i].payable_seconds for i in (1, 2, 3)] == [14400, 13800, 0]


def test_spilling_goes_latest_first_even_when_the_finishing_session_is_earlier():
    # The finishing session (2) is short; the remainder goes to the latest other (3), not 1.
    result = by_id(
        lines([s(1, 0, 60), s(2, 60, 10), s(3, 120, 15), s(4, 200, 60)], "unpaid", final=2)
    )
    assert [result[i].lunch_deduction_seconds for i in (1, 2, 3, 4)] == [0, 600, 0, 1200]


def test_a_rejected_finishing_session_leaves_the_deduction_to_the_others():
    result = by_id(lines([s(1, 0, 240), s(2, 240, 240, review="rejected")], "unpaid", final=2))
    assert set(result) == {1}
    assert result[1].lunch_deduction_seconds == 1800


def test_paid_lunch_and_no_closure_deduct_nothing():
    for lunch in ("paid", None):
        result = lines([s(1, 0, 240), s(2, 240, 240)], lunch, final=2 if lunch else None)
        assert all(line.lunch_deduction_seconds == 0 for line in result.lines)


# --- Travel ----------------------------------------------------------------------------------


def test_travel_stays_on_its_session_and_is_never_deducted_from():
    result = by_id(lines([s(1, 0, 240, travel=30), s(2, 240, 20, travel=45)], "unpaid", final=2))
    assert (result[1].travel_seconds, result[2].travel_seconds) == (1800, 2700)
    # 30 min lunch: 20 min off session 2 (its elapsed), 10 min off session 1.
    assert (result[2].lunch_deduction_seconds, result[2].payable_seconds) == (1200, 2700)
    assert (result[1].lunch_deduction_seconds, result[1].payable_seconds) == (600, 15600)


def test_travel_on_a_rejected_session_is_not_paid():
    result = lines([s(1, 0, 240, travel=15, review="rejected"), s(2, 300, 240, travel=30)])
    assert [line.session_id for line in result.lines] == [2]
    assert result.workday.hours.travel_seconds == 1800


# --- Incomplete days, paid sessions ---


def test_an_incomplete_day_has_no_lines():
    result = lines([s(1, 0, 240), s(2, 300, 0, status="open")], "unpaid")
    assert result.lines == ()
    assert result.workday.incomplete_reasons == (INCOMPLETE_OPEN_SESSION,)


def test_paid_sessions_get_no_new_line_and_their_lunch_counts():
    # Session 2 finished the day and was paid with the full 30 minutes; a late session 1
    # (earlier the same day) is picked up later and gets no further deduction.
    result = lines([s(1, 0, 120), s(2, 240, 240)], "unpaid", final=2, paid=[PaidShare(2, 1800)])
    assert [(line.session_id, line.lunch_deduction_seconds) for line in result.lines] == [(1, 0)]


def test_a_late_session_takes_what_a_short_paid_day_could_not():
    # The paid day had only 20 minutes, so only 20 minutes were deducted; with the late
    # session the day reaches the full 30, and the extra 10 minutes come off the late one.
    result = lines([s(1, 0, 120), s(2, 240, 20)], "unpaid", final=2, paid=[PaidShare(2, 1200)])
    assert [(line.session_id, line.lunch_deduction_seconds) for line in result.lines] == [(1, 600)]


def test_nothing_to_pay_when_every_eligible_session_is_paid():
    assert lines([s(1, 0, 60)], paid=[PaidShare(1, 0)]).lines == ()


# --- Rounding hours within the day ----------------------------------------------------------------


def test_per_line_half_up_when_there_is_no_drift():
    assert round_hours_within_day([13800, 14400, 0]) == [
        Decimal("3.8333"),
        Decimal("4.0000"),
        Decimal("0.0000"),
    ]


def test_drift_is_corrected_by_largest_remainder():
    # Three sessions of 3 h 00 min 01 s: each is 3.000278 h, so per-line half-up gives
    # 3.0003 x 3 = 9.0009, but the day is 9.000833 h -> 9.0008. One line gives back 0.0001.
    hours = round_hours_within_day([10801, 10801, 10801])
    assert hours == [Decimal("3.0003"), Decimal("3.0003"), Decimal("3.0002")]
    assert sum(hours) == day_hours_paid(3 * 10801) == Decimal("9.0008")


def test_ties_go_to_the_earliest_line():
    assert round_hours_within_day([1, 1, 1]) == [
        Decimal("0.0003"),
        Decimal("0.0003"),
        Decimal("0.0002"),
    ]


def exact_half_up(seconds: int) -> Decimal:
    return (Decimal(seconds) / Decimal(3600)).quantize(Decimal("0.0001"), ROUND_HALF_UP)


@pytest.mark.parametrize("seed", range(200))
def test_property_lines_add_up_to_the_day(seed):
    rng = random.Random(seed)
    sessions, minute = [], 0
    for i in range(1, rng.randint(1, 6) + 1):
        length = rng.randint(1, 300) + rng.random()  # fractions of a minute too
        clock_in = START + timedelta(minutes=minute)
        sessions.append(
            SessionFacts(
                id=i,
                session_status="closed",
                review_status=rng.choice(["not_required", "approved", "pending", "rejected"]),
                exception_flags=(),
                clock_in_at=clock_in,
                clock_out_at=clock_in + timedelta(minutes=length),
                travel_minutes=rng.choice([None, 0, 5, 15, 30, 45, 60, 90, 480]),
            )
        )
        minute += int(length) + rng.randint(0, 30)
    lunch = rng.choice([None, "paid", "unpaid"])
    final = rng.choice([s.id for s in sessions]) if lunch else None

    result = lines(sessions, lunch, final)
    day = result.workday.hours

    # Seconds: exactly the day's payable time, component by component.
    assert sum(line.payable_seconds for line in result.lines) == day.payable_seconds
    lunch_total = sum(line.lunch_deduction_seconds for line in result.lines)
    assert lunch_total == day.lunch_deduction_seconds
    assert sum(line.travel_seconds for line in result.lines) == day.travel_seconds
    assert sum(line.elapsed_seconds for line in result.lines) == day.elapsed_seconds
    for line in result.lines:
        assert line.payable_seconds == (
            line.elapsed_seconds - line.lunch_deduction_seconds + line.travel_seconds
        )
        assert 0 <= line.lunch_deduction_seconds <= line.elapsed_seconds
        # Each line is within one unit (0.0001 h) of its exact hours.
        assert abs(line.hours_paid - Decimal(line.payable_seconds) / 3600) < Decimal("0.0001")
    # Hours: the day's lines add up to the day's payable hours rounded half-up.
    assert sum((line.hours_paid for line in result.lines), Decimal(0)) == exact_half_up(
        day.payable_seconds
    )
    assert day_hours_paid(day.payable_seconds) == exact_half_up(day.payable_seconds)


# --- lunch_shortfall_seconds (G3): part of the day was already paid ---------------------------


def test_a_normal_day_loses_all_its_lunch():
    assert lines([s(1, 0, 240), s(2, 240, 240)], "unpaid", final=2).lunch_shortfall_seconds == 0
    assert lines([s(1, 0, 20)], "unpaid", final=1).lunch_shortfall_seconds == 0  # min(30, elapsed)
    assert lines([s(1, 0, 240)], "paid", final=1).lunch_shortfall_seconds == 0
    assert lines([s(1, 0, 240)], None).lunch_shortfall_seconds == 0


def test_the_remaining_deduction_is_capped_by_the_unpaid_sessions_elapsed_time():
    # S1 (5 h) was paid without lunch. S2 (20 min) finishes the day: 30 min is due, only 20 fit.
    result = lines([s(1, 0, 300), s(2, 300, 20)], "unpaid", final=2, paid=[PaidShare(1, 0)])
    assert by_id(result)[2].lunch_deduction_seconds == 1200
    assert result.lunch_shortfall_seconds == 600


def test_a_deduction_partly_carried_by_a_paid_session_is_only_short_by_the_rest():
    result = lines([s(1, 0, 300), s(2, 300, 10)], "unpaid", final=2, paid=[PaidShare(1, 1200)])
    assert by_id(result)[2].lunch_deduction_seconds == 600
    assert result.lunch_shortfall_seconds == 0  # 20 min already taken + 10 min = 30


def test_no_unpaid_session_to_carry_the_deduction():
    result = lines(
        [s(1, 0, 240), s(2, 240, 240)],
        "unpaid",
        final=2,
        paid=[PaidShare(1, 0), PaidShare(2, 0)],
    )
    assert result.lines == ()
    assert result.lunch_shortfall_seconds == 1800


def test_a_fully_paid_day_with_its_lunch_taken_has_no_shortfall():
    result = lines(
        [s(1, 0, 240), s(2, 240, 240)],
        "unpaid",
        final=2,
        paid=[PaidShare(1, 0), PaidShare(2, 1800)],
    )
    assert result.lunch_shortfall_seconds == 0


def test_an_incomplete_day_has_no_shortfall_to_report():
    assert lines([s(1, 0, 240, status="open")], "unpaid").lunch_shortfall_seconds == 0


def test_the_lunch_warning_is_added_after_the_others_and_only_when_asked():
    from apps.payroll.services.calculations import workday_warnings

    base = {"travel_seconds": 0, "payable_seconds": 3600, "session_elapsed_seconds": [3600]}
    assert workday_warnings(**base) == []
    assert workday_warnings(**base, lunch_not_fully_deducted=True) == ["lunch_not_fully_deducted"]
    busy = {
        "travel_seconds": 200 * 60,
        "payable_seconds": 15 * 3600,
        "session_elapsed_seconds": [17 * 3600],
    }
    assert workday_warnings(**busy, lunch_not_fully_deducted=True) == [
        "travel_over_3h",
        "payable_over_14h",
        "session_over_16h",
        "lunch_not_fully_deducted",
    ]
