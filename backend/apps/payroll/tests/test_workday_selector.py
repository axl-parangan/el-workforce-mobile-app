"""payroll.selectors.workdays: eligibility (closed and not rejected) and incomplete days.

Attendance is recorded through the real ``record_attendance`` service, so
sessions, punches and closures are exactly what production stores.
"""

import uuid
from datetime import date, datetime, timedelta
from decimal import Decimal
from zoneinfo import ZoneInfo

import pytest
from django.utils import timezone

from apps.accounts.models import Role
from apps.payroll.selectors.workdays import (
    INCOMPLETE_CLOCK_OUT_REJECTED,
    INCOMPLETE_OPEN_SESSION,
    SessionFacts,
    evaluate_workday,
    workday,
)
from apps.timekeeping.models import ReviewStatus, SessionStatus, WorkSession
from apps.timekeeping.services.attendance import AttendanceEvent, record_attendance
from apps.timekeeping.services.review import review_session

pytestmark = pytest.mark.django_db

TORONTO = ZoneInfo("America/Toronto")
DAY = date(2026, 11, 24)  # a fixed past Tuesday (EST), never in the future


def at(hour: int, minute: int = 0, day: date = DAY) -> datetime:
    return datetime(day.year, day.month, day.day, hour, minute, tzinfo=TORONTO)


@pytest.fixture
def worker(make_employee):
    return make_employee(role=Role.WORKER)


@pytest.fixture
def reviewer(make_user):
    return make_user(role=Role.MANAGER)


@pytest.fixture
def jobs(make_job, make_assignment, worker):
    made = [make_job(), make_job()]
    for job in made:
        make_assignment(employee=worker, job=job)
    return made


def punch(worker, job, action, when, lunch=None):
    record_attendance(
        actor=worker.user,
        event=AttendanceEvent(
            event_id=uuid.uuid4(),
            action_type=action,
            job=job,
            captured_at=when,
            finish_workday=lunch is not None,
            lunch=lunch,
        ),
    )


def session(worker, job, start, end, lunch=None):
    punch(worker, job, "clock_in", start)
    if end is not None:
        punch(worker, job, "clock_out", end, lunch)
    return WorkSession.objects.filter(assignment__employee=worker).order_by("-id").first()


def decide(reviewer, s, decision):
    review_session(session_id=s.pk, reviewer=reviewer, decision=decision, reason="Checked.")


# --- Hand-calculated days, from stored attendance -----------------------------------------


def test_unpaid_lunch_single_job(worker, jobs):
    session(worker, jobs[0], at(8), at(17), "unpaid")

    day = workday(worker, DAY)

    assert day.is_complete
    assert day.lunch == "unpaid"
    assert (day.hours.elapsed_hours, day.hours.payable_hours) == (Decimal(9), Decimal("8.5"))


def test_paid_lunch_and_no_closure(worker, jobs):
    session(worker, jobs[0], at(8), at(17), "paid")
    assert workday(worker, DAY).hours.payable_hours == Decimal(9)

    other_day = DAY + timedelta(days=1)
    session(worker, jobs[0], at(8, day=other_day), at(17, day=other_day))
    assert workday(worker, other_day).lunch is None
    assert workday(worker, other_day).hours.payable_hours == Decimal(9)


def test_multi_job_day_deducts_once(worker, jobs):
    session(worker, jobs[0], at(8), at(11))
    session(worker, jobs[1], at(11), at(14))
    session(worker, jobs[0], at(14), at(17), "unpaid")

    day = workday(worker, DAY)

    assert len(day.eligible_session_ids) == 3
    assert day.hours.lunch_deduction_hours == Decimal("0.5")
    assert day.hours.payable_hours == Decimal("8.5")


def test_a_session_shorter_than_the_lunch(worker, jobs):
    session(worker, jobs[0], at(8), at(8, 20), "unpaid")

    assert workday(worker, DAY).hours.payable_seconds == 0


def test_an_overnight_session_counts_on_its_clock_in_date(worker, jobs):
    session(worker, jobs[0], at(22), at(6, 30, day=DAY + timedelta(days=1)), "unpaid")

    assert workday(worker, DAY).hours.payable_hours == Decimal(8)
    next_day = workday(worker, DAY + timedelta(days=1))
    assert next_day.eligible_session_ids == ()
    assert next_day.hours.payable_seconds == 0


# --- Eligibility by review status ----------------------------------------------------------


@pytest.mark.parametrize(
    ("status", "counted"),
    [
        (ReviewStatus.NOT_REQUIRED, True),
        (ReviewStatus.PENDING, True),  # approval is not required
        (ReviewStatus.APPROVED, True),
        (ReviewStatus.REJECTED, False),
    ],
)
def test_every_review_status(worker, jobs, reviewer, status, counted):
    first = session(worker, jobs[0], at(8), at(12))
    session(worker, jobs[1], at(13), at(17), "unpaid")
    if status in (ReviewStatus.APPROVED, ReviewStatus.REJECTED):
        decide(reviewer, first, status)
    elif status == ReviewStatus.PENDING:  # left pending from before flags became informational
        WorkSession.objects.filter(pk=first.pk).update(review_status=status)

    day = workday(worker, DAY)

    assert day.is_complete
    assert (first.pk in day.eligible_session_ids) is counted
    assert (first.pk in day.rejected_session_ids) is not counted
    assert day.hours.payable_hours == (Decimal("7.5") if counted else Decimal("3.5"))


def test_a_rejected_day_gets_no_lunch(worker, jobs, reviewer):
    only = session(worker, jobs[0], at(8), at(17), "unpaid")
    decide(reviewer, only, ReviewStatus.REJECTED)

    day = workday(worker, DAY)

    assert day.is_complete
    assert day.eligible_session_ids == ()
    assert day.lunch == "unpaid"  # what was recorded
    assert (day.hours.elapsed_seconds, day.hours.lunch_deduction_seconds) == (0, 0)


def test_location_flags_do_not_affect_eligibility(worker, make_job, make_assignment):
    no_site = make_job()  # no geofence: every punch is location_unavailable
    make_assignment(employee=worker, job=no_site)
    flagged = session(worker, no_site, at(8), at(17), "unpaid")

    flagged.refresh_from_db()
    assert flagged.exception_flags
    assert flagged.review_status == ReviewStatus.NOT_REQUIRED
    assert workday(worker, DAY).hours.payable_hours == Decimal("8.5")


# --- Incomplete days ---------------------------------------------------------------------------


def test_a_day_with_an_open_session_is_held_back(worker, jobs):
    session(worker, jobs[0], at(8), at(12))
    session(worker, jobs[1], at(13), None)

    day = workday(worker, DAY)

    assert not day.is_complete
    assert day.incomplete_reasons == (INCOMPLETE_OPEN_SESSION,)
    assert day.hours is None


def test_an_open_session_with_a_rejected_clock_out_is_held_back(worker, jobs):
    session(worker, jobs[0], at(12), None)
    punch(worker, jobs[0], "clock_out", at(8))  # before the clock-in: rejected, flagged

    day = workday(worker, DAY)

    assert day.incomplete_reasons == (INCOMPLETE_OPEN_SESSION,)
    assert day.hours is None


@pytest.fixture
def closed_after_rejected_clock_out(worker, jobs):
    s = session(worker, jobs[0], at(12), None)
    punch(worker, jobs[0], "clock_out", at(8))  # rejected: clock_out_rejected
    punch(worker, jobs[0], "clock_out", at(17), "unpaid")  # a later, valid clock-out
    s.refresh_from_db()
    assert s.session_status == SessionStatus.CLOSED
    assert "clock_out_rejected" in s.exception_flags
    return s


def test_a_closed_session_with_a_rejected_clock_out_holds_the_day_until_reviewed(
    worker, closed_after_rejected_clock_out
):
    day = workday(worker, DAY)

    assert day.incomplete_reasons == (INCOMPLETE_CLOCK_OUT_REJECTED,)
    assert day.hours is None


def test_approving_it_releases_the_day(worker, reviewer, closed_after_rejected_clock_out):
    decide(reviewer, closed_after_rejected_clock_out, ReviewStatus.APPROVED)

    day = workday(worker, DAY)

    assert day.is_complete
    assert day.hours.payable_hours == Decimal("4.5")


def test_rejecting_it_excludes_the_session(worker, reviewer, closed_after_rejected_clock_out):
    decide(reviewer, closed_after_rejected_clock_out, ReviewStatus.REJECTED)

    day = workday(worker, DAY)

    assert day.is_complete
    assert day.eligible_session_ids == ()
    assert day.hours.payable_seconds == 0


def test_a_historical_pending_clock_out_rejected_session_is_still_held(
    worker, closed_after_rejected_clock_out
):
    WorkSession.objects.filter(pk=closed_after_rejected_clock_out.pk).update(
        review_status=ReviewStatus.PENDING
    )
    assert workday(worker, DAY).incomplete_reasons == (INCOMPLETE_CLOCK_OUT_REJECTED,)


def test_an_empty_day(worker):
    day = workday(worker, DAY)
    assert day.is_complete
    assert day.hours.payable_seconds == 0


# --- The pure rule ------------------------------------------------------------------------------


def facts(i, *, status="closed", review="not_required", flags=(), minutes=60):
    start = timezone.now()
    return SessionFacts(
        id=i,
        session_status=status,
        review_status=review,
        exception_flags=tuple(flags),
        clock_in_at=start,
        clock_out_at=start + timedelta(minutes=minutes) if status == "closed" else None,
    )


def test_reasons_are_listed_once_and_sorted():
    day = evaluate_workday(
        employee_id=1,
        work_date=DAY,
        sessions=[
            facts(1, status="open"),
            facts(2, flags=["clock_out_rejected"]),
            facts(3, status="open", flags=["clock_out_rejected"]),
        ],
        lunch="unpaid",
    )
    assert day.incomplete_reasons == (INCOMPLETE_CLOCK_OUT_REJECTED, INCOMPLETE_OPEN_SESSION)


@pytest.mark.parametrize("flag", ["outside_geofence", "future_timestamp", "location_unavailable"])
def test_other_flags_never_hold_a_day(flag):
    day = evaluate_workday(
        employee_id=1, work_date=DAY, sessions=[facts(1, flags=[flag])], lunch="unpaid"
    )
    assert day.is_complete
    assert day.hours.payable_seconds == 1800
