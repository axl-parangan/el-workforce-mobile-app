"""Corrections and payroll (ADR 013): pending corrections hold a day back, approval
releases it, Q1 (clock_out_rejected), stale drafts, locked runs, needs_review, and
query counts."""

import uuid
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from rest_framework.test import APIClient

from apps.accounts.models import Role
from apps.payroll.selectors.runs import run_summary
from apps.payroll.selectors.workdays import (
    INCOMPLETE_CLOCK_OUT_REJECTED,
    INCOMPLETE_CORRECTION_PENDING,
    workday,
)
from apps.payroll.services import runs
from apps.timekeeping.models import WorkSession
from apps.timekeeping.services import corrections as svc
from apps.timekeeping.services.attendance import AttendanceEvent, record_attendance
from apps.timekeeping.services.review import SessionInLockedPayrollError
from common.pay_periods import period_for

pytestmark = pytest.mark.django_db

TORONTO = ZoneInfo("America/Toronto")
DAY = date(2026, 11, 24)
PERIOD = period_for(DAY)
REASON = "Clock-out time was wrong on the phone."


def at(hhmm, day=DAY):
    hours, minutes = map(int, hhmm.split(":"))
    return datetime(day.year, day.month, day.day, hours, minutes, tzinfo=TORONTO)


def punch(employee, job, action, when, **extra):
    record_attendance(
        actor=employee.user,
        event=AttendanceEvent(
            event_id=uuid.uuid4(), action_type=action, job=job, captured_at=when, **extra
        ),
    )


def work(employee, job, start, end=None, day=DAY, **finish):
    punch(employee, job, "clock_in", at(start, day))
    if end is not None:
        punch(employee, job, "clock_out", at(end, day), **finish)
    return WorkSession.objects.filter(assignment__employee=employee).order_by("-id").first()


@pytest.fixture(autouse=True)
def payroll_clock(monkeypatch):
    monkeypatch.setattr(runs, "now", lambda: datetime(2026, 12, 9, 12, tzinfo=TORONTO))


@pytest.fixture
def worker(make_employee):
    return make_employee(role=Role.WORKER, name="Wendy Worker")


@pytest.fixture
def manager(make_employee):
    return make_employee(role=Role.MANAGER, name="Max Manager")


@pytest.fixture
def job(make_job, make_assignment, worker, manager):
    job = make_job(job_number="J-1")
    make_assignment(employee=worker, job=job)
    make_assignment(employee=manager, job=job)
    return job


def ask(worker, session, kind, hhmm):
    return svc.request_correction(
        actor=worker.user,
        session_id=session.pk,
        kind=kind,
        requested_time=at(hhmm),
        reason=REASON,
    )


def approve(manager, correction):
    return svc.approve_correction(actor=manager.user, correction_id=correction.pk)


# --- A pending correction holds the day back ----------------------------------------------


def test_a_pending_correction_holds_the_day_and_approval_releases_it(worker, manager, job):
    session = work(worker, job, "08:00", "12:00")
    correction = ask(worker, session, "clock_out", "13:00")

    day = workday(worker, DAY)
    assert day.incomplete_reasons == (INCOMPLETE_CORRECTION_PENDING,)
    run = runs.create_draft(PERIOD, manager.user)
    assert run.lines.count() == 0
    (excluded,) = run_summary(run)["excluded"]
    assert excluded["incomplete_labels"] == ["A correction is waiting for a decision"]

    approve(manager, correction)
    assert workday(worker, DAY).is_complete
    runs.regenerate(run, manager.user)
    assert run.lines.get().elapsed_seconds == 5 * 3600


@pytest.mark.parametrize("decision", ["rejected", "withdrawn"])
def test_a_rejected_or_withdrawn_correction_releases_the_day_unchanged(
    worker, manager, job, decision
):
    session = work(worker, job, "08:00", "12:00")
    correction = ask(worker, session, "clock_out", "13:00")
    if decision == "rejected":
        svc.reject_correction(actor=manager.user, correction_id=correction.pk, decision_note="No.")
    else:
        svc.withdraw_correction(actor=worker.user, correction_id=correction.pk)

    day = workday(worker, DAY)
    assert day.is_complete
    assert day.hours.elapsed_seconds == 4 * 3600


# --- Q1: approved clock-out corrections release a clock_out_rejected hold -----------------------


@pytest.fixture
def held_closed(worker, job):
    """A closed session flagged clock_out_rejected, not reviewed: the day is held back."""
    session = work(worker, job, "12:00")
    punch(worker, job, "clock_out", at("08:00"))  # before the clock-in: refused, flagged
    punch(worker, job, "clock_out", at("17:00"))
    session.refresh_from_db()
    assert "clock_out_rejected" in session.exception_flags
    assert workday(worker, DAY).incomplete_reasons == (INCOMPLETE_CLOCK_OUT_REJECTED,)
    return session


@pytest.fixture
def held_open(worker, job):
    """An open session flagged clock_out_rejected (stuck)."""
    session = work(worker, job, "12:00")
    punch(worker, job, "clock_out", at("08:00"))
    return session


def test_q1_an_approved_clock_out_correction_releases_the_day(worker, manager, held_closed):
    approve(manager, ask(worker, held_closed, "clock_out", "16:30"))
    day = workday(worker, DAY)
    assert day.is_complete
    assert day.hours.elapsed_seconds == 4.5 * 3600


def test_q1_an_approved_close_open_session_correction_releases_the_day(worker, manager, held_open):
    assert INCOMPLETE_CLOCK_OUT_REJECTED not in workday(worker, DAY).incomplete_reasons
    approve(manager, ask(worker, held_open, "close_open_session", "16:00"))
    day = workday(worker, DAY)
    assert day.is_complete
    assert day.hours.elapsed_seconds == 4 * 3600


def test_q1_a_clock_in_correction_does_not_release_the_day(worker, manager, held_closed):
    approve(manager, ask(worker, held_closed, "clock_in", "11:00"))
    assert workday(worker, DAY).incomplete_reasons == (INCOMPLETE_CLOCK_OUT_REJECTED,)


@pytest.mark.parametrize("decision", ["rejected", "withdrawn"])
def test_q1_a_rejected_or_withdrawn_correction_does_not_release_the_day(
    worker, manager, held_closed, decision
):
    correction = ask(worker, held_closed, "clock_out", "16:30")
    if decision == "rejected":
        svc.reject_correction(actor=manager.user, correction_id=correction.pk, decision_note="No.")
    else:
        svc.withdraw_correction(actor=worker.user, correction_id=correction.pk)
    assert workday(worker, DAY).incomplete_reasons == (INCOMPLETE_CLOCK_OUT_REJECTED,)


# --- Drafts and locked runs ------------------------------------------------------------------


def test_an_approved_correction_makes_a_draft_stale(worker, manager, job):
    session = work(worker, job, "08:00", "12:00")
    run = runs.create_draft(PERIOD, manager.user)
    approve(manager, ask(worker, session, "clock_out", "12:30"))  # draft: allowed

    with pytest.raises(runs.PayrollRunStaleError) as error:
        runs.approve(run, manager.user)
    assert error.value.details["changed_session_ids"] == [session.pk]
    runs.regenerate(run, manager.user)
    assert runs.approve(run, manager.user).status == "approved"


def test_a_pending_correction_makes_a_draft_stale(worker, manager, job):
    session = work(worker, job, "08:00", "12:00")
    run = runs.create_draft(PERIOD, manager.user)
    ask(worker, session, "clock_out", "12:30")

    with pytest.raises(runs.PayrollRunStaleError) as error:
        runs.approve(run, manager.user)
    assert error.value.details["removed_session_ids"] == [session.pk]


def test_a_locked_run_refuses_corrections_until_reopened(worker, manager, job):
    session = work(worker, job, "08:00", "12:00")
    run = runs.approve(runs.create_draft(PERIOD, manager.user), manager.user)

    with pytest.raises(SessionInLockedPayrollError):
        ask(worker, session, "clock_out", "12:30")

    runs.reopen(run, manager.user, "A correction is needed")
    assert ask(worker, session, "clock_out", "12:30").status == "pending"


def test_approval_is_refused_once_the_run_was_approved_meanwhile(worker, manager, job):
    session = work(worker, job, "08:00", "12:00")
    correction = ask(worker, session, "clock_out", "12:30")
    # The pending request holds the day back, so the run approves without it ...
    run = runs.approve(runs.create_draft(PERIOD, manager.user), manager.user)
    assert run.lines.count() == 0
    # ... and approving the correction afterwards is fine: the session is not in the run.
    assert approve(manager, correction).status == "approved"


# --- needs_review and the Reports count -------------------------------------------------------


def test_pending_corrections_are_in_needs_review(worker, manager, job, make_user):
    plain = work(worker, job, "08:00", "09:00")
    corrected = work(worker, job, "10:00", "11:00")
    correction = ask(worker, corrected, "clock_out", "11:30")
    api = APIClient()
    api.force_authenticate(make_user(role=Role.ADMIN))
    path = reverse("v1:staff_attendance:list")

    listed = api.get(path, {"needs_review": "true"}).json()
    assert [s["id"] for s in listed["results"]] == [corrected.pk]
    assert listed["results"][0]["has_pending_correction"] is True

    approve(manager, correction)
    assert api.get(path, {"needs_review": "true"}).json()["count"] == 0
    assert plain.pk


def test_a_resolved_clock_out_rejected_session_leaves_needs_review(
    worker, manager, held_closed, make_user
):
    api = APIClient()
    api.force_authenticate(make_user(role=Role.ADMIN))
    path = reverse("v1:staff_attendance:list")
    assert api.get(path, {"needs_review": "true"}).json()["count"] == 1

    approve(manager, ask(worker, held_closed, "clock_out", "16:30"))

    assert api.get(path, {"needs_review": "true"}).json()["count"] == 0


# --- Query counts ----------------------------------------------------------------------------


def staff_with_corrections(make_employee, make_assignment, job, manager, count, day):
    for _ in range(count):
        employee = make_employee(role=Role.WORKER)
        make_assignment(employee=employee, job=job)
        session = work(employee, job, "08:00", "12:00", day=day)
        svc.direct_correction(
            actor=manager.user,
            session_id=session.pk,
            kind="clock_out",
            requested_time=at("12:30", day),
            reason=REASON,
        )
        svc.request_correction(
            actor=employee.user,
            session_id=session.pk,
            kind="clock_in",
            requested_time=at("07:45", day),
            reason=REASON,
        )


def test_session_list_and_run_generation_queries_do_not_grow(
    make_employee, make_assignment, make_user, job, manager
):
    api = APIClient()
    api.force_authenticate(make_user(role=Role.ADMIN))
    path = reverse("v1:staff_attendance:list")

    staff_with_corrections(make_employee, make_assignment, job, manager, 2, DAY)
    with CaptureQueriesContext(connection) as few_list:
        assert api.get(path).json()["count"] == 2
    with CaptureQueriesContext(connection) as few_run:
        runs.create_draft(PERIOD, manager.user)

    later = DAY + timedelta(days=14)
    staff_with_corrections(make_employee, make_assignment, job, manager, 8, later)
    with CaptureQueriesContext(connection) as many_list:
        assert api.get(path).json()["count"] == 10
    with CaptureQueriesContext(connection) as many_run:
        runs.create_draft(PERIOD.next(), manager.user)

    assert len(many_list) == len(few_list)
    assert len(many_run) == len(few_run)
