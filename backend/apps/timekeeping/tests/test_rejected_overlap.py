"""Rejected sessions and overlaps (G1): a rejected mistaken punch must not block the real
fix, and a rejection can only be reversed while it would not double-pay the same time."""

import threading
import uuid
from datetime import date, datetime
from zoneinfo import ZoneInfo

import pytest
from django.db import connection
from django.urls import reverse
from rest_framework.test import APIClient

from apps.accounts.models import Role
from apps.timekeeping.models import ReviewStatus, WorkSession
from apps.timekeeping.services import corrections as svc
from apps.timekeeping.services.attendance import AttendanceEvent, record_attendance
from apps.timekeeping.services.review import (
    SessionOverlapsSessionError,
    review_session,
)

pytestmark = pytest.mark.django_db

TORONTO = ZoneInfo("America/Toronto")
DAY = date(2026, 11, 24)
REASON = "The earlier punch was a mistake."


def at(hhmm: str, day: date = DAY) -> datetime:
    hours, minutes = map(int, hhmm.split(":"))
    return datetime(day.year, day.month, day.day, hours, minutes, tzinfo=TORONTO)


@pytest.fixture
def people(make_employee):
    return {
        "worker": make_employee(role=Role.WORKER, name="Wendy Worker"),
        "manager": make_employee(role=Role.MANAGER, name="Max Manager"),
        "admin": make_employee(role=Role.ADMIN, name="Ada Admin"),
    }


@pytest.fixture
def job(make_job, make_assignment, people):
    job = make_job(job_number="J-1")
    for employee in people.values():
        make_assignment(employee=employee, job=job)
    return job


def work(employee, job, start, end, day=DAY) -> WorkSession:
    for action, hhmm in (("clock_in", start), ("clock_out", end)):
        record_attendance(
            actor=employee.user,
            event=AttendanceEvent(
                event_id=uuid.uuid4(), action_type=action, job=job, captured_at=at(hhmm, day)
            ),
        )
    return WorkSession.objects.filter(assignment__employee=employee).order_by("-id").first()


def decide(session, reviewer, decision):
    return review_session(
        session_id=session.pk, reviewer=reviewer.user, decision=decision, reason="Checked."
    )


@pytest.fixture
def slots(people, job):
    """S1 08:00-12:00 is a rejected mistake; S2 13:00-17:00 is the real work."""
    worker = people["worker"]
    mistaken = work(worker, job, "08:00", "12:00")
    real = work(worker, job, "13:00", "17:00")
    decide(mistaken, people["manager"], "rejected")
    return mistaken, real


def move_real_start(people, real, hhmm="11:00"):
    return svc.direct_correction(
        actor=people["manager"].user,
        session_id=real.pk,
        kind="clock_in",
        requested_time=at(hhmm),
        reason=REASON,
    )


def test_correcting_into_a_rejected_sessions_slot_succeeds(people, slots):
    _mistaken, real = slots

    correction = move_real_start(people, real)

    assert correction.status == "approved"
    assert svc_effective_in(real) == at("11:00")


def svc_effective_in(session):
    from apps.timekeeping.selectors.attendance import with_session_times

    return with_session_times(WorkSession.objects.filter(pk=session.pk)).get().clock_in_at


def test_an_employee_request_into_a_rejected_slot_is_accepted_and_approved(people, slots):
    _mistaken, real = slots
    request = svc.request_correction(
        actor=people["worker"].user,
        session_id=real.pk,
        kind="clock_in",
        requested_time=at("11:00"),
        reason=REASON,
    )
    approved = svc.approve_correction(actor=people["manager"].user, correction_id=request.pk)
    assert approved.status == "approved"


def test_a_correction_into_a_non_rejected_sessions_slot_is_still_refused(people, job, slots):
    _mistaken, real = slots
    work(people["worker"], job, "12:30", "13:00")  # a real, non-rejected session

    with pytest.raises(svc.CorrectionConflictError) as error:
        move_real_start(people, real, "11:00")
    assert error.value.code == "correction_overlaps_session"


def test_reapproving_the_rejected_session_is_then_refused(people, slots):
    mistaken, real = slots
    move_real_start(people, real)

    with pytest.raises(SessionOverlapsSessionError) as error:
        decide(mistaken, people["manager"], "approved")

    assert error.value.code == "session_overlaps_session"
    assert error.value.status_code == 409
    assert error.value.details == {"overlapping_session_id": real.pk}
    mistaken.refresh_from_db()
    assert mistaken.review_status == ReviewStatus.REJECTED
    assert mistaken.reviews.count() == 1  # no review was recorded


def test_the_api_answers_409_with_the_other_session(people, slots):
    mistaken, real = slots
    move_real_start(people, real)
    api = APIClient()
    api.force_authenticate(people["manager"].user)

    response = api.post(
        reverse("v1:staff_attendance:review", args=[mistaken.pk]),
        {"decision": "approved", "reason": "Actually fine."},
        format="json",
    )

    assert response.status_code == 409
    error = response.json()["error"]
    assert error["code"] == "session_overlaps_session"
    assert error["details"] == {"overlapping_session_id": real.pk}


def test_reapproval_with_no_overlap_still_works(people, slots):
    mistaken, _real = slots  # 08:00-12:00 does not touch 13:00-17:00

    review = decide(mistaken, people["manager"], "approved")

    assert review.decision == "approved"
    mistaken.refresh_from_db()
    assert mistaken.review_status == ReviewStatus.APPROVED


def test_touching_sessions_are_not_an_overlap(people, job):
    worker = people["worker"]
    first = work(worker, job, "08:00", "12:00")
    work(worker, job, "12:00", "16:00")
    decide(first, people["manager"], "rejected")
    assert decide(first, people["manager"], "approved").decision == "approved"


def test_the_guard_only_applies_to_reversing_a_rejection(people, job):
    worker = people["worker"]
    a = work(worker, job, "08:00", "12:00")
    decide(a, people["manager"], "approved")
    decide(a, people["manager"], "rejected")  # approved -> rejected: fine
    decide(a, people["manager"], "rejected")  # rejected -> rejected: fine


def test_the_guard_uses_effective_times(people, job):
    """The rejected session's own correction counts: its punches alone would not overlap."""
    worker = people["worker"]
    mistaken = work(worker, job, "08:00", "09:00")
    real = work(worker, job, "13:00", "17:00")
    decide(mistaken, people["manager"], "rejected")
    svc.direct_correction(
        actor=people["manager"].user,
        session_id=mistaken.pk,
        kind="clock_out",
        requested_time=at("12:00"),
        reason=REASON,
    )
    move_real_start(people, real, "11:00")  # clashes only with the rejected session

    with pytest.raises(SessionOverlapsSessionError) as error:
        decide(mistaken, people["manager"], "approved")
    assert error.value.details["overlapping_session_id"] == real.pk


def test_another_employees_sessions_do_not_count(people, job, make_employee, make_assignment):
    other = make_employee(role=Role.WORKER, name="Otto Other")
    make_assignment(employee=other, job=job)
    mine = work(people["worker"], job, "08:00", "12:00")
    work(other, job, "08:00", "12:00")
    decide(mine, people["manager"], "rejected")
    assert decide(mine, people["manager"], "approved").decision == "approved"


@pytest.mark.django_db(transaction=True)
def test_a_correction_and_a_review_decision_never_both_succeed(people, slots):
    mistaken, real = slots
    request = svc.request_correction(
        actor=people["worker"].user,
        session_id=real.pk,
        kind="clock_in",
        requested_time=at("11:00"),
        reason=REASON,
    )
    barrier = threading.Barrier(2)
    outcomes: dict[str, str] = {}

    def run(name, action):
        try:
            barrier.wait()
            action()
            outcomes[name] = "ok"
        except Exception as error:  # collected for the assertions below
            outcomes[name] = getattr(error, "code", repr(error))
        finally:
            connection.close()

    threads = [
        threading.Thread(
            target=run,
            args=(
                "correction",
                lambda: svc.approve_correction(
                    actor=people["manager"].user, correction_id=request.pk
                ),
            ),
        ),
        threading.Thread(
            target=run, args=("review", lambda: decide(mistaken, people["admin"], "approved"))
        ),
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=60)

    assert not any(thread.is_alive() for thread in threads), "deadlock"
    assert sorted(outcomes.values()).count("ok") == 1, outcomes
    refused = next(v for v in outcomes.values() if v != "ok")
    assert refused in ("session_overlaps_session", "correction_overlaps_session"), outcomes
    mistaken.refresh_from_db()
    real_in = svc_effective_in(real)
    both = mistaken.review_status == ReviewStatus.APPROVED and real_in == at("11:00")
    assert not both, "approved and overlapping: the same time would be paid twice"


# --- Punches ignore rejected sessions too (T2) ---------------------------------------------


def punch(employee, job, action, hhmm):
    from apps.timekeeping.models import AttendanceBatchItem

    record_attendance(
        actor=employee.user,
        event=AttendanceEvent(
            event_id=uuid.uuid4(), action_type=action, job=job, captured_at=at(hhmm)
        ),
    )
    item = AttendanceBatchItem.objects.order_by("-id").first()
    return item.result_status, item.result_code


def test_a_late_clock_in_inside_a_rejected_sessions_window_is_accepted(people, job):
    worker = people["worker"]
    mistaken = work(worker, job, "08:00", "12:00")
    decide(mistaken, people["manager"], "rejected")

    assert punch(worker, job, "clock_in", "09:00") == ("accepted", "clocked_in")
    assert punch(worker, job, "clock_out", "10:00") == ("accepted", "clocked_out")

    replacement = WorkSession.objects.filter(assignment__employee=worker).order_by("-id").first()
    assert replacement.pk != mistaken.pk
    # The rejection cannot now be reversed over the new time.
    with pytest.raises(SessionOverlapsSessionError) as error:
        decide(mistaken, people["manager"], "approved")
    assert error.value.code == "session_overlaps_session"
    assert error.value.details == {"overlapping_session_id": replacement.pk}
    mistaken.refresh_from_db()
    assert mistaken.review_status == ReviewStatus.REJECTED


def test_a_clock_out_that_spans_a_rejected_session_is_accepted(people, job):
    worker = people["worker"]
    mistaken = work(worker, job, "08:00", "12:00")
    decide(mistaken, people["manager"], "rejected")

    assert punch(worker, job, "clock_in", "07:00") == ("accepted", "clocked_in")
    assert punch(worker, job, "clock_out", "13:00") == ("accepted", "clocked_out")  # spans 08-12

    with pytest.raises(SessionOverlapsSessionError):
        decide(mistaken, people["manager"], "approved")


def test_overlap_with_a_non_rejected_session_is_still_refused(people, job):
    worker = people["worker"]
    kept = work(worker, job, "08:00", "12:00")
    decide(kept, people["manager"], "approved")  # approved, not rejected

    assert punch(worker, job, "clock_in", "09:00") == ("rejected", "overlaps_existing_session")
    assert punch(worker, job, "clock_in", "07:00") == ("accepted", "clocked_in")
    assert punch(worker, job, "clock_out", "13:00") == ("rejected", "overlaps_existing_session")


def test_a_session_that_was_never_reviewed_still_blocks_punches(people, job):
    work(people["worker"], job, "08:00", "12:00")  # not_required
    assert punch(people["worker"], job, "clock_in", "09:00") == (
        "rejected",
        "overlaps_existing_session",
    )


def test_rejecting_it_afterwards_frees_the_slot(people, job):
    worker = people["worker"]
    mistaken = work(worker, job, "08:00", "12:00")
    assert punch(worker, job, "clock_in", "09:00")[0] == "rejected"
    decide(mistaken, people["manager"], "rejected")
    assert punch(worker, job, "clock_in", "09:00")[0] == "accepted"
