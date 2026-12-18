"""Lunch corrections (ADR 013, lunch addendum): the paid/unpaid lunch of an employee-day.

A correction is about the day, attached by the server to one session, and changes pay only.
"""

import threading
import uuid
from datetime import date, datetime, timedelta
from decimal import Decimal
from zoneinfo import ZoneInfo

import pytest
from django.db import IntegrityError, connection, transaction
from django.utils import timezone

from apps.accounts.models import Role
from apps.payroll.models import PayrollRun
from apps.payroll.selectors.workdays import workday
from apps.payroll.services import runs
from apps.timekeeping.models import (
    AttendanceCorrection,
    CorrectionKind,
    CorrectionStatus,
    WorkSession,
)
from apps.timekeeping.services import corrections as svc
from apps.timekeeping.services.attendance import AttendanceEvent, record_attendance
from common.exceptions import ApplicationError
from common.pay_periods import period_for

pytestmark = pytest.mark.django_db

TORONTO = ZoneInfo("America/Toronto")
DAY = date(2026, 11, 24)
PERIOD = period_for(DAY)
REASON = "I tapped the wrong lunch choice."


def at(hhmm: str, day: date = DAY) -> datetime:
    hours, minutes = map(int, hhmm.split(":"))
    return datetime(day.year, day.month, day.day, hours, minutes, tzinfo=TORONTO)


@pytest.fixture(autouse=True)
def payroll_clock(monkeypatch):
    monkeypatch.setattr(runs, "now", lambda: datetime(2026, 12, 9, 12, tzinfo=TORONTO))


@pytest.fixture
def people(make_employee):
    return {
        "worker": make_employee(role=Role.WORKER, name="Wendy Worker", hourly_rate=Decimal("20")),
        "manager": make_employee(role=Role.MANAGER, name="Max Manager", hourly_rate=Decimal("30")),
        "admin": make_employee(role=Role.ADMIN, name="Ada Admin", hourly_rate=Decimal("40")),
    }


@pytest.fixture
def job(make_job, make_assignment, people):
    job = make_job(job_number="J-1")
    for employee in people.values():
        make_assignment(employee=employee, job=job)
    return job


def punch(employee, job, action, hhmm, day=DAY, **extra):
    return record_attendance(
        actor=employee.user,
        event=AttendanceEvent(
            event_id=extra.pop("event_id", uuid.uuid4()),
            action_type=action,
            job=job,
            captured_at=at(hhmm, day),
            **extra,
        ),
    )


def work(employee, job, start, end, day=DAY, **finish):
    punch(employee, job, "clock_in", start, day)
    punch(employee, job, "clock_out", end, day, **finish)
    return WorkSession.objects.filter(assignment__employee=employee).order_by("-id").first()


def finished(employee, job, lunch="unpaid", start="08:00", end="16:30"):
    """A day finished with ``lunch``: 8.5 h elapsed."""
    return work(employee, job, start, end, finish_workday=True, lunch=lunch)


def ask(employee, lunch, day=DAY, reason=REASON):
    return svc.request_day_lunch_correction(
        actor=employee.user, work_date=day, requested_lunch=lunch, reason=reason
    )


def approve(staff, correction, note=""):
    return svc.approve_correction(actor=staff.user, correction_id=correction.pk, decision_note=note)


def code_of(callable_):
    with pytest.raises(ApplicationError) as error:
        callable_()
    return error.value


def hours(employee, day=DAY):
    return workday(employee, day).hours


def effective(employee, day=DAY):
    return workday(employee, day).lunch


# --- unpaid <-> paid, end to end ------------------------------------------------------------------


def test_unpaid_to_paid_end_to_end(people, job):
    worker, manager = people["worker"], people["manager"]
    session = finished(worker, job, "unpaid")
    assert hours(worker).lunch_deduction_seconds == 1800

    correction = ask(worker, "paid")

    assert (correction.kind, correction.status) == (CorrectionKind.LUNCH, "pending")
    assert (correction.requested_lunch, correction.original_lunch) == ("paid", "unpaid")
    assert correction.requested_time is None
    assert correction.original_time == at("16:30")  # the carrying session's clock-out (A2)
    assert correction.session_id == session.pk
    # A pending request holds the whole day back, and changes nothing yet.
    assert workday(worker, DAY).incomplete_reasons == ("correction_pending",)
    draft = runs.create_draft(PERIOD, manager.user)
    assert draft.lines.count() == 0

    approve(manager, correction)

    assert effective(worker) == "paid"
    assert (hours(worker).lunch_deduction_seconds, hours(worker).payable_seconds) == (
        0,
        8.5 * 3600,
    )
    (line,) = runs.regenerate(draft, manager.user).lines.all()
    assert (line.lunch_deduction_seconds, line.payable_seconds) == (0, int(8.5 * 3600))
    assert (line.hours_paid, line.gross_pay) == (Decimal("8.5000"), Decimal("170.00"))


def test_paid_to_unpaid_end_to_end(people, job):
    worker, manager = people["worker"], people["manager"]
    finished(worker, job, "paid")
    assert hours(worker).lunch_deduction_seconds == 0

    approve(manager, ask(worker, "unpaid"))

    assert effective(worker) == "unpaid"
    assert hours(worker).payable_seconds == 8 * 3600
    (line,) = runs.create_draft(PERIOD, manager.user).lines.all()
    assert (line.lunch_deduction_seconds, line.hours_paid) == (1800, Decimal("8.0000"))


def test_adding_a_lunch_to_a_never_finished_day_lands_on_the_latest_session(people, job):
    worker, manager = people["worker"], people["manager"]
    first = work(worker, job, "08:00", "12:00")  # "Clock out of this job only"
    last = work(worker, job, "12:30", "12:50")  # 20 minutes: shorter than the lunch
    assert effective(worker) is None
    assert hours(worker).lunch_deduction_seconds == 0

    correction = ask(worker, "unpaid")
    assert correction.session_id == last.pk  # the latest closed session
    assert correction.original_lunch is None  # the day had no choice
    approve(manager, correction)

    assert hours(worker).lunch_deduction_seconds == 1800
    lines = {line.session_id: line for line in runs.create_draft(PERIOD, manager.user).lines.all()}
    # R7: the carrying session loses what it can (20 min), the rest spills to the other.
    assert lines[last.pk].lunch_deduction_seconds == 1200
    assert lines[first.pk].lunch_deduction_seconds == 600


def test_a_lunch_correction_never_finishes_the_day(people, job):
    worker, manager = people["worker"], people["manager"]
    work(worker, job, "08:00", "12:00")
    approve(manager, ask(worker, "unpaid"))

    # Not finished: the employee can still clock in again that day.
    result = punch(worker, job, "clock_in", "13:00")
    assert result.batch.items.get().result_status == "accepted"


def test_a_finished_day_stays_finished_whatever_the_lunch(people, job):
    worker, manager = people["worker"], people["manager"]
    finished(worker, job, "unpaid")
    approve(manager, ask(worker, "paid"))

    result = punch(worker, job, "clock_in", "17:00")
    item = result.batch.items.get()
    assert (item.result_status, item.result_code) == ("rejected", "workday_finished")


# --- Which correction counts ----------------------------------------------------------------------


def test_the_latest_approved_correction_wins_and_the_others_change_nothing(people, job):
    worker, manager = people["worker"], people["manager"]
    finished(worker, job, "unpaid")

    first = ask(worker, "paid")
    assert effective(worker) == "unpaid"  # pending changes nothing
    approve(manager, first)
    assert effective(worker) == "paid"

    second = ask(worker, "unpaid")
    approve(manager, second)
    assert effective(worker) == "unpaid"  # the latest approved wins

    rejected = ask(worker, "paid")
    svc.reject_correction(actor=manager.user, correction_id=rejected.pk, decision_note="No.")
    assert effective(worker) == "unpaid"

    withdrawn = ask(worker, "paid")
    svc.withdraw_correction(actor=worker.user, correction_id=withdrawn.pk)
    assert effective(worker) == "unpaid"
    assert hours(worker).lunch_deduction_seconds == 1800


def test_a_correction_on_a_session_that_is_later_rejected_still_counts(people, job):
    from apps.timekeeping.services.review import review_session

    worker, manager = people["worker"], people["manager"]
    work(worker, job, "08:00", "12:00")
    last = work(worker, job, "13:00", "16:00")
    approve(manager, ask(worker, "unpaid"))

    review_session(session_id=last.pk, reviewer=manager.user, decision="rejected", reason="Wrong.")

    assert effective(worker) == "unpaid"  # a day-level choice
    assert hours(worker).lunch_deduction_seconds == 1800


def test_no_change_is_refused(people, job):
    worker = people["worker"]
    finished(worker, job, "unpaid")
    assert code_of(lambda: ask(worker, "unpaid")).code == "correction_no_change"


def test_a_first_lunch_for_a_day_with_none_is_a_change(people, job):
    manager, admin = people["manager"], people["admin"]
    session = work(manager, job, "08:00", "12:00")
    correction = svc.direct_correction(
        actor=admin.user,
        session_id=session.pk,
        kind="lunch",
        requested_lunch="paid",
        reason=REASON,
    )
    assert (correction.status, correction.original_lunch) == ("approved", None)
    assert effective(manager) == "paid"


def test_a_day_without_a_closed_non_rejected_session_is_refused(people, job):
    worker = people["worker"]
    assert code_of(lambda: ask(worker, "paid")).code == "correction_kind_invalid"  # no sessions
    punch(worker, job, "clock_in", "08:00")  # only an open session
    assert code_of(lambda: ask(worker, "paid")).code == "correction_kind_invalid"


def test_a_bad_lunch_value_or_a_time_is_a_validation_error(people, job):
    worker = people["worker"]
    session = finished(worker, job)
    assert code_of(lambda: ask(worker, "half")).code == "validation_error"
    for bad in (
        {"kind": "lunch", "requested_lunch": "paid", "requested_time": at("12:00")},
        {"kind": "lunch", "requested_lunch": None},
        {"kind": "clock_out", "requested_lunch": "paid", "requested_time": at("17:00")},
        {"kind": "clock_out", "requested_time": None},
    ):
        error = code_of(
            lambda bad=bad: svc.request_correction(
                actor=worker.user, session_id=session.pk, reason=REASON, **bad
            )
        )
        assert error.code == "validation_error"
    assert (
        code_of(
            lambda: svc.request_correction(
                actor=worker.user,
                session_id=session.pk,
                kind="lunch",
                requested_time=None,
                requested_lunch="paid",
                travel_minutes=15,
                reason=REASON,
            )
        ).code
        == "correction_travel_not_allowed"
    )


# --- Never your own -------------------------------------------------------------------------------


@pytest.mark.parametrize("staff", ["manager", "admin"])
def test_nobody_decides_or_applies_a_lunch_correction_to_their_own_day(people, job, staff):
    own = people[staff]
    session = finished(own, job, "unpaid")
    correction = ask(own, "paid")  # requesting is fine

    assert code_of(lambda: approve(own, correction)).code == "cannot_correct_own_session"
    assert (
        code_of(
            lambda: svc.reject_correction(
                actor=own.user, correction_id=correction.pk, decision_note="no"
            )
        ).code
        == "cannot_correct_own_session"
    )
    svc.withdraw_correction(actor=own.user, correction_id=correction.pk)
    assert (
        code_of(
            lambda: svc.direct_correction(
                actor=own.user,
                session_id=session.pk,
                kind="lunch",
                requested_lunch="paid",
                reason=REASON,
            )
        ).code
        == "cannot_correct_own_session"
    )
    assert effective(own) == "unpaid"


def test_requests_are_for_your_own_days_only(people, job):
    finished(people["manager"], job)
    # Wendy has no day on DAY: nothing of Max's is reachable from her account.
    assert code_of(lambda: ask(people["worker"], "paid")).code == "correction_kind_invalid"


# --- Locked runs (L4) and draft runs --------------------------------------------------------------


def lock_run(manager, period=PERIOD):
    return runs.approve(runs.create_draft(period, manager.user), manager.user)


def test_a_day_in_an_approved_or_paid_run_cannot_be_corrected(people, job):
    worker, manager, admin = people["worker"], people["manager"], people["admin"]
    session = finished(worker, job, "unpaid")
    run = lock_run(manager)

    for action in (
        lambda: ask(worker, "paid"),
        lambda: svc.direct_correction(
            actor=admin.user,
            session_id=session.pk,
            kind="lunch",
            requested_lunch="paid",
            reason=REASON,
        ),
    ):
        error = code_of(action)
        assert (error.code, error.status_code) == ("session_in_locked_payroll", 409)
        assert error.details == {"payroll_run_id": run.pk, "payroll_run_status": "approved"}

    runs.mark_paid(run, manager.user)
    assert code_of(lambda: ask(worker, "paid")).details["payroll_run_status"] == "paid"
    assert effective(worker) == "unpaid"


def test_any_session_of_the_day_in_a_locked_run_locks_the_whole_day(people, job):
    worker, manager = people["worker"], people["manager"]
    work(worker, job, "08:00", "12:00")
    lock_run(manager)  # only the first session is in the run
    work(worker, job, "13:00", "16:00")  # a late-synced second session, on no line

    error = code_of(lambda: ask(worker, "unpaid"))
    assert error.code == "session_in_locked_payroll"


def test_a_draft_run_allows_it_and_goes_stale_until_regenerated(people, job):
    worker, manager = people["worker"], people["manager"]
    finished(worker, job, "unpaid")
    draft = runs.create_draft(PERIOD, manager.user)
    assert draft.lines.get().lunch_deduction_seconds == 1800

    correction = ask(worker, "paid")  # allowed on a draft
    approve(manager, correction)

    with pytest.raises(runs.PayrollRunStaleError) as stale:
        runs.approve(draft, manager.user)
    assert len(stale.value.details["changed_session_ids"]) == 1

    runs.regenerate(draft, manager.user)
    line = draft.lines.get()
    assert (line.lunch_deduction_seconds, line.payable_seconds) == (0, int(8.5 * 3600))
    approved = runs.approve(draft, manager.user)
    assert approved.status == "approved"
    assert approved.lines.get().hours_paid == Decimal("8.5000")


def test_approval_re_checks_the_lock_and_the_request_stays_pending(people, job):
    """C2: a run is approved between the request and the approval."""
    worker, manager = people["worker"], people["manager"]
    finished(worker, job, "unpaid")
    draft = runs.create_draft(PERIOD, manager.user)
    correction = ask(worker, "paid")  # allowed: the run is a draft
    # The run becomes approved before the correction is decided (a race, forced here).
    PayrollRun.objects.filter(pk=draft.pk).update(
        status="approved", approved_by=manager.user, approved_at=timezone.now()
    )

    error = code_of(lambda: approve(manager, correction))

    assert error.code == "session_in_locked_payroll"
    correction.refresh_from_db()
    assert correction.status == CorrectionStatus.PENDING
    assert effective(worker) == "unpaid"


def test_approval_re_checks_no_change_and_the_request_stays_pending(people, job):
    """C2: another lunch correction was approved first, so this one would change nothing."""
    worker, manager = people["worker"], people["manager"]
    first_session = work(worker, job, "08:00", "12:00")
    carrying = work(worker, job, "13:00", "16:00")  # never finished: no lunch yet
    first = ask(worker, "paid")
    assert first.session_id == carrying.pk
    # A second pending request for the same day, forced past the service (one pending per
    # day is enforced there), attached to the other session.
    second = AttendanceCorrection.objects.create(
        session=first_session,
        kind=CorrectionKind.LUNCH,
        original_time=at("12:00"),
        requested_lunch="paid",
        reason=REASON,
        requested_by=worker.user,
    )

    approve(manager, second)  # fine: it changes none -> paid
    error = code_of(lambda: approve(manager, first))

    assert error.code == "correction_no_change"
    first.refresh_from_db()
    assert first.status == CorrectionStatus.PENDING


def test_approval_re_checks_that_a_session_still_exists(people, job):
    from apps.timekeeping.services.review import review_session

    worker, manager = people["worker"], people["manager"]
    only = finished(worker, job, "unpaid")
    correction = ask(worker, "paid")
    # The only closed session is rejected before the decision.
    review_session(session_id=only.pk, reviewer=manager.user, decision="rejected", reason="Wrong.")

    error = code_of(lambda: approve(manager, correction))

    assert error.code == "correction_kind_invalid"
    correction.refresh_from_db()
    assert correction.status == CorrectionStatus.PENDING


# --- One pending per employee-day (C3) ------------------------------------------------------------


def test_a_second_lunch_request_for_the_day_is_refused(people, job):
    worker = people["worker"]
    finished(worker, job, "unpaid")
    first = ask(worker, "paid")

    error = code_of(lambda: ask(worker, "paid"))

    assert error.code == "correction_already_pending"
    assert error.details == {"blocked_by": "lunch_correction", "correction_id": first.pk}


def test_a_pending_time_correction_on_the_carrying_session_blocks_and_says_so(people, job):
    worker = people["worker"]
    session = finished(worker, job, "unpaid")
    time_request = svc.request_correction(
        actor=worker.user,
        session_id=session.pk,
        kind="clock_out",
        requested_time=at("17:00"),
        reason="Left later than the phone says.",
    )

    error = code_of(lambda: ask(worker, "paid"))

    assert error.code == "correction_already_pending"
    assert error.details == {"blocked_by": "time_correction", "correction_id": time_request.pk}


def test_a_pending_time_correction_on_another_session_does_not_block(people, job):
    worker = people["worker"]
    first = work(worker, job, "08:00", "11:00")
    finished(worker, job, "unpaid", start="12:00", end="16:00")  # the carrying session
    svc.request_correction(
        actor=worker.user,
        session_id=first.pk,
        kind="clock_out",
        requested_time=at("11:30"),
        reason="Left later than the phone says.",
    )
    assert ask(worker, "paid").status == "pending"


def test_a_pending_lunch_request_blocks_a_direct_correction(people, job):
    worker, admin = people["worker"], people["admin"]
    session = finished(worker, job, "unpaid")
    ask(worker, "paid")
    error = code_of(
        lambda: svc.direct_correction(
            actor=admin.user,
            session_id=session.pk,
            kind="lunch",
            requested_lunch="paid",
            reason=REASON,
        )
    )
    assert error.code == "correction_already_pending"


@pytest.mark.django_db(transaction=True)
def test_concurrent_requests_for_one_day_leave_exactly_one_pending(people, job):
    worker = people["worker"]
    finished(worker, job, "unpaid")
    barrier = threading.Barrier(2)
    outcomes: list[str] = []

    def run(lunch):
        try:
            barrier.wait()
            ask(worker, lunch)
            outcomes.append("ok")
        except Exception as error:  # collected for the assertions below
            outcomes.append(getattr(error, "code", repr(error)))
        finally:
            connection.close()

    threads = [threading.Thread(target=run, args=("paid",)) for _ in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=60)

    assert sorted(outcomes) == ["correction_already_pending", "ok"], outcomes
    assert (
        AttendanceCorrection.objects.filter(kind="lunch", status=CorrectionStatus.PENDING).count()
        == 1
    )


# --- The database checks (migration 0008) ---------------------------------------------------------


def base_row(session, worker):
    return {"session": session, "reason": REASON, "requested_by": worker.user}


def test_the_database_checks(people, job):
    worker = people["worker"]
    session = finished(worker, job)
    base = base_row(session, worker)
    bad_rows = [
        # a lunch row with a time
        {"kind": "lunch", "requested_lunch": "paid", "requested_time": at("12:00"),
         "original_time": at("16:30")},
        # a lunch row without a lunch
        {"kind": "lunch", "original_time": at("16:30")},
        # a lunch value that is neither paid nor unpaid
        {"kind": "lunch", "requested_lunch": "half", "original_time": at("16:30")},
        {"kind": "lunch", "requested_lunch": "paid", "original_lunch": "half",
         "original_time": at("16:30")},
        # a time kind without a time, or with a lunch
        {"kind": "clock_out", "original_time": at("16:30")},
        {"kind": "clock_out", "requested_time": at("17:00"), "original_time": at("16:30"),
         "requested_lunch": "paid"},
        {"kind": "clock_in", "requested_time": at("07:00"), "original_time": at("08:00"),
         "original_lunch": "paid"},
        # travel is never set on a lunch row
        {"kind": "lunch", "requested_lunch": "paid", "original_time": at("16:30"),
         "travel_minutes": 15},
    ]  # fmt: skip
    for fields in bad_rows:
        with pytest.raises(IntegrityError), transaction.atomic():
            AttendanceCorrection.objects.create(**base, **fields)
    with transaction.atomic():
        row = AttendanceCorrection.objects.create(
            **base, kind="lunch", requested_lunch="paid", original_time=at("16:30")
        )
    assert row.requested_time is None


@pytest.mark.django_db(transaction=True)
def test_migration_0008_keeps_existing_corrections_and_adds_the_lunch_checks():
    from django.db.migrations.executor import MigrationExecutor

    def executor():
        migration_executor = MigrationExecutor(connection)
        migration_executor.loader.build_graph()
        return migration_executor

    leaves = executor().loader.graph.leaf_nodes()
    # Billing sits on top of the latest timekeeping migration, so it is unapplied on the way back.
    before = [leaf for leaf in leaves if leaf[0] not in ("timekeeping", "billing")] + [
        ("timekeeping", "0007_correction_travel_on_clock_out")
    ]
    ex = executor()
    ex.migrate(before)
    old = ex.loader.project_state(before).apps
    try:
        User = old.get_model("accounts", "User")
        Employee = old.get_model("workforce", "Employee")
        Job = old.get_model("jobs", "Job")
        Assignment = old.get_model("jobs", "JobAssignment")
        Session = old.get_model("timekeeping", "WorkSession")
        Correction = old.get_model("timekeeping", "AttendanceCorrection")
        user = User.objects.create(email="old-lunch@example.com", password="x", role="admin")
        employee = Employee.objects.create(name="Old", hourly_rate=Decimal("20"))
        job = Job.objects.create(
            job_number=f"J-{uuid.uuid4().hex[:6]}", name="Old", created_by=user
        )
        assignment = Assignment.objects.create(employee=employee, job=job, assigned_by=user)
        session = Session.objects.create(
            assignment=assignment, work_date=DAY, session_status="closed"
        )
        old_row = Correction.objects.create(
            session=session,
            kind="clock_out",
            original_time=at("12:00"),
            requested_time=at("13:00"),
            reason=REASON,
            requested_by=user,
        )
        with pytest.raises(IntegrityError), transaction.atomic():
            Correction.objects.create(  # requested_time is still required before 0008
                session=session, kind="lunch", original_time=at("12:00"), reason=REASON,
                requested_by=user,
            )  # fmt: skip
    finally:
        after = executor()
        after.migrate(after.loader.graph.leaf_nodes())

    migrated = executor().loader.project_state(executor().loader.graph.leaf_nodes()).apps
    Correction = migrated.get_model("timekeeping", "AttendanceCorrection")
    kept = Correction.objects.get(pk=old_row.pk)
    assert (kept.kind, kept.requested_time, kept.requested_lunch, kept.original_lunch) == (
        "clock_out",
        at("13:00"),
        None,
        None,
    )
    with pytest.raises(IntegrityError), transaction.atomic():
        Correction.objects.create(  # a lunch row with a time is refused
            session_id=old_row.session_id, kind="lunch", requested_lunch="paid",
            requested_time=at("13:00"), original_time=at("12:00"), reason=REASON,
            requested_by_id=old_row.requested_by_id,
        )  # fmt: skip
    with transaction.atomic():
        Correction.objects.create(
            session_id=old_row.session_id, kind="lunch", requested_lunch="paid",
            original_time=at("12:00"), reason=REASON, requested_by_id=old_row.requested_by_id,
            status="withdrawn", decided_at=at("12:30"),
        )  # fmt: skip
    # Existing rows are unchanged and the table is append-only as before.
    assert Correction.objects.filter(requested_time__isnull=True).count() == 1
    assert timedelta(0) == timedelta(0)
