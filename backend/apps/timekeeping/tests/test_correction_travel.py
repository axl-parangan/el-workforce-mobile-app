"""Travel on clock_out and close_open_session corrections (ADR 013): paid once approved,
never before; never on clock_in."""

import uuid
from datetime import date, datetime
from decimal import Decimal
from zoneinfo import ZoneInfo

import pytest
from django.db import IntegrityError, transaction
from django.urls import reverse
from rest_framework.test import APIClient

from apps.accounts.models import Role
from apps.payroll.selectors.export import DETAIL_COLUMNS, run_csv
from apps.payroll.selectors.workdays import facts_of, with_payroll_facts, workday
from apps.payroll.services import runs
from apps.timekeeping.models import AttendanceCorrection, WorkSession
from apps.timekeeping.services import corrections as svc
from apps.timekeeping.services.attendance import AttendanceEvent, record_attendance
from common.exceptions import ApplicationError
from common.pay_periods import period_for

pytestmark = pytest.mark.django_db

TORONTO = ZoneInfo("America/Toronto")
DAY = date(2026, 11, 24)
PERIOD = period_for(DAY)
REASON = "Forgot to clock out at the site."


def at(hhmm, day=DAY):
    hours, minutes = map(int, hhmm.split(":"))
    return datetime(day.year, day.month, day.day, hours, minutes, tzinfo=TORONTO)


@pytest.fixture(autouse=True)
def payroll_clock(monkeypatch):
    monkeypatch.setattr(runs, "now", lambda: datetime(2026, 12, 9, 12, tzinfo=TORONTO))


@pytest.fixture
def worker(make_employee):
    return make_employee(role=Role.WORKER, name="Wendy Worker", hourly_rate=Decimal("20.00"))


@pytest.fixture
def manager(make_employee):
    return make_employee(role=Role.MANAGER, name="Max Manager")


@pytest.fixture
def stuck(worker, manager, make_job, make_assignment):
    job = make_job(job_number="J-1")
    make_assignment(employee=worker, job=job)
    record_attendance(
        actor=worker.user,
        event=AttendanceEvent(
            event_id=uuid.uuid4(), action_type="clock_in", job=job, captured_at=at("08:00")
        ),
    )
    return WorkSession.objects.get(assignment__employee=worker)


def close(worker, session, travel=45, hhmm="16:00"):
    return svc.request_correction(
        actor=worker.user,
        session_id=session.pk,
        kind="close_open_session",
        requested_time=at(hhmm),
        reason=REASON,
        travel_minutes=travel,
    )


def facts(session):
    return facts_of(with_payroll_facts(WorkSession.objects.filter(pk=session.pk)).get())


def test_travel_on_a_close_request_is_paid_after_approval(worker, manager, stuck):
    correction = close(worker, stuck, travel=45)
    assert correction.travel_minutes == 45
    svc.approve_correction(actor=manager.user, correction_id=correction.pk)

    assert facts(stuck).travel_minutes == 45
    hours = workday(worker, DAY).hours
    assert (hours.elapsed_seconds, hours.travel_seconds) == (8 * 3600, 45 * 60)
    (line,) = runs.create_draft(PERIOD, manager.user).lines.all()
    assert (line.travel_seconds, line.payable_seconds) == (2700, 8 * 3600 + 2700)
    assert (line.hours_paid, line.gross_pay) == (Decimal("8.7500"), Decimal("175.00"))


def test_it_is_not_paid_while_pending(worker, manager, stuck):
    close(worker, stuck, travel=45)

    assert facts(stuck).travel_minutes is None
    assert workday(worker, DAY).hours is None  # held back, so nothing is paid
    assert runs.create_draft(PERIOD, manager.user).lines.count() == 0


def test_it_is_not_paid_after_a_rejection(worker, manager, stuck):
    correction = close(worker, stuck, travel=45)
    svc.reject_correction(actor=manager.user, correction_id=correction.pk, decision_note="No.")

    assert facts(stuck).travel_minutes is None
    assert runs.create_draft(PERIOD, manager.user).lines.count() == 0  # still open: held back


def test_a_withdrawn_request_pays_nothing_either(worker, manager, stuck):
    correction = close(worker, stuck, travel=45)
    svc.withdraw_correction(actor=worker.user, correction_id=correction.pk)
    assert facts(stuck).travel_minutes is None


def test_a_direct_correction_can_carry_travel(worker, manager, stuck):
    correction = svc.direct_correction(
        actor=manager.user,
        session_id=stuck.pk,
        kind="close_open_session",
        requested_time=at("16:00"),
        reason=REASON,
        travel_minutes=0,
    )
    assert (correction.status, correction.travel_minutes) == ("approved", 0)
    assert facts(stuck).travel_minutes == 0


def test_no_answer_means_no_travel(worker, manager, stuck):
    svc.approve_correction(actor=manager.user, correction_id=close(worker, stuck, None).pk)
    assert facts(stuck).travel_minutes is None
    assert workday(worker, DAY).hours.travel_seconds == 0


def test_a_clock_out_punch_still_supplies_travel_for_normal_sessions(worker, manager, stuck):
    # Not stuck: a session closed by a punch keeps its punch answer.
    record_attendance(
        actor=worker.user,
        event=AttendanceEvent(
            event_id=uuid.uuid4(),
            action_type="clock_out",
            job=stuck.assignment.job,
            captured_at=at("12:00"),
            travel_minutes=30,
        ),
    )
    assert facts(stuck).travel_minutes == 30


# --- Refusals ------------------------------------------------------------------------------


@pytest.mark.parametrize("kind", ["clock_in"])
def test_travel_is_refused_on_a_clock_in_correction(worker, manager, stuck, kind):
    body = {"kind": kind, "requested_time": at("07:30").isoformat(), "reason": REASON}
    api = APIClient()
    api.force_authenticate(worker.user)

    response = api.post(
        reverse("v1:timekeeping:session-corrections", args=[stuck.pk]),
        {**body, "travel_minutes": 15},
        format="json",
    )

    assert response.status_code == 400
    assert response.json()["error"]["code"] == "correction_travel_not_allowed"
    assert not AttendanceCorrection.objects.exists()
    staff = APIClient()
    staff.force_authenticate(manager.user)
    direct = staff.post(
        reverse("v1:staff_attendance:direct-correction", args=[stuck.pk]),
        {**body, "travel_minutes": 15},
        format="json",
    )
    assert direct.json()["error"]["code"] == "correction_travel_not_allowed"


@pytest.mark.parametrize("bad", [-5, 7, 485, 1000, "abc", 12.5])
def test_range_and_step_validation(worker, stuck, bad):
    api = APIClient()
    api.force_authenticate(worker.user)
    response = api.post(
        reverse("v1:timekeeping:session-corrections", args=[stuck.pk]),
        {
            "kind": "close_open_session",
            "requested_time": at("16:00").isoformat(),
            "reason": REASON,
            "travel_minutes": bad,
        },
        format="json",
    )
    assert response.status_code == 400
    assert "travel_minutes" in response.json()["error"]["details"]


@pytest.mark.parametrize("good", [0, 5, 480])
def test_the_limits_are_accepted(worker, stuck, good):
    assert close(worker, stuck, travel=good).travel_minutes == good


def test_the_service_refuses_bad_values_too(worker, stuck):
    with pytest.raises(svc.CorrectionError) as error:
        close(worker, stuck, travel=7)
    assert error.value.code == "validation_error"


def test_database_checks(worker, stuck):
    base = {
        "session": stuck,
        "requested_time": at("16:00"),
        "reason": REASON,
        "requested_by": worker.user,
    }
    cases = [
        (
            {"kind": "clock_in", "original_time": at("08:00"), "travel_minutes": 15},
            "only_on_clock_out_kinds",
        ),
        ({"kind": "close_open_session", "travel_minutes": 7}, "range_and_steps"),
        ({"kind": "close_open_session", "travel_minutes": 485}, "range_and_steps"),
    ]
    for fields, constraint in cases:
        with pytest.raises(IntegrityError, match=constraint), transaction.atomic():
            AttendanceCorrection.objects.create(**base, **fields)


# --- Payloads and the CSV -------------------------------------------------------------------------


def test_the_payloads_and_the_csv_show_it(worker, manager, stuck):
    correction = close(worker, stuck, travel=45)
    svc.approve_correction(actor=manager.user, correction_id=correction.pk)
    staff = APIClient()
    staff.force_authenticate(manager.user)

    session = staff.get(reverse("v1:staff_attendance:detail", args=[stuck.pk])).json()
    own = APIClient()
    own.force_authenticate(worker.user)
    own_session = own.get(reverse("v1:timekeeping:session-detail", args=[stuck.pk])).json()
    detail = staff.get(reverse("v1:staff_attendance:correction", args=[correction.pk])).json()
    listed = own.get(reverse("v1:timekeeping:corrections")).json()["results"][0]

    for payload in (session, own_session):
        assert payload["travel_minutes"] == 45
        assert payload["corrections"][0]["travel_minutes"] == 45
    assert detail["travel_minutes"] == listed["travel_minutes"] == 45
    run = runs.create_draft(PERIOD, manager.user)
    import csv
    import io

    _name, text = run_csv(run, "detail")
    row = dict(zip(DETAIL_COLUMNS, list(csv.reader(io.StringIO(text)))[2], strict=True))
    assert (row["travel_hours"], row["corrected"], row["payable_hours"]) == (
        "0.7500",
        "true",
        "8.7500",
    )


# --- Travel on clock_out corrections (G2) ---------------------------------------------------


def clock_out_at(worker, session, hhmm="12:00", *, travel=15):
    record_attendance(
        actor=worker.user,
        event=AttendanceEvent(
            event_id=uuid.uuid4(),
            action_type="clock_out",
            job=session.assignment.job,
            captured_at=at(hhmm),
            travel_minutes=travel,
        ),
    )


@pytest.fixture
def closed(worker, stuck):
    """08:00-12:00, with 15 minutes of travel answered at the clock-out."""
    clock_out_at(worker, stuck)
    return stuck


def ask(worker, session, hhmm="12:00", travel=None, kind="clock_out"):
    return svc.request_correction(
        actor=worker.user,
        session_id=session.pk,
        kind=kind,
        requested_time=at(hhmm),
        reason=REASON,
        travel_minutes=travel,
    )


def test_a_travel_only_correction_changes_the_payroll_line(worker, manager, closed):
    draft = runs.create_draft(PERIOD, manager.user)
    (line,) = draft.lines.all()
    assert (line.travel_seconds, line.payable_seconds) == (900, 4 * 3600 + 900)

    correction = ask(worker, closed, "12:00", travel=60)  # the same time, only the travel
    assert correction.original_time == at("12:00")
    assert facts(closed).travel_minutes == 15  # not paid while pending
    svc.approve_correction(actor=manager.user, correction_id=correction.pk)

    assert facts(closed).travel_minutes == 60
    with pytest.raises(runs.PayrollRunStaleError) as stale:
        runs.approve(draft, manager.user)
    assert stale.value.details["changed_session_ids"] == [closed.pk]
    runs.regenerate(draft, manager.user)
    (line,) = draft.lines.all()
    assert (line.travel_seconds, line.payable_seconds) == (3600, 4 * 3600 + 3600)
    assert (line.hours_paid, line.gross_pay) == (Decimal("5.0000"), Decimal("100.00"))
    assert runs.approve(draft, manager.user).status == "approved"


def test_a_pending_travel_correction_holds_the_day_back_and_a_rejection_keeps_the_punch_answer(
    worker, manager, closed
):
    correction = ask(worker, closed, travel=60)
    assert runs.create_draft(PERIOD, manager.user).lines.count() == 0  # a pending correction
    svc.reject_correction(actor=manager.user, correction_id=correction.pk, decision_note="No.")
    assert facts(closed).travel_minutes == 15


def test_time_and_travel_can_change_together(worker, manager, closed):
    correction = ask(worker, closed, "13:00", travel=30)
    svc.approve_correction(actor=manager.user, correction_id=correction.pk)

    f = facts(closed)
    assert (f.travel_minutes, f.clock_out_at) == (30, at("13:00"))
    hours = workday(worker, DAY).hours
    assert (hours.elapsed_seconds, hours.travel_seconds) == (5 * 3600, 1800)


def test_a_time_only_correction_leaves_the_punch_travel_alone(worker, manager, closed):
    svc.approve_correction(actor=manager.user, correction_id=ask(worker, closed, "13:00").pk)
    assert facts(closed).travel_minutes == 15


def test_no_change_is_refused_only_when_neither_time_nor_travel_changes(worker, closed):
    for travel in (None, 15):  # no travel given, or the travel already answered
        with pytest.raises(svc.CorrectionError) as error:
            ask(worker, closed, "12:00", travel=travel)
        assert error.value.code == "correction_no_change"
    assert ask(worker, closed, "12:00", travel=0).travel_minutes == 0  # a real change


def test_answering_unanswered_travel_with_the_same_time_is_a_change(worker, stuck):
    clock_out_at(worker, stuck, travel=None)
    assert ask(worker, stuck, "12:00", travel=0).travel_minutes == 0


def test_the_api_refuses_no_change_and_accepts_a_travel_only_request(worker, closed):
    api = APIClient()
    api.force_authenticate(worker.user)
    target = reverse("v1:timekeeping:session-corrections", args=[closed.pk])
    body = {"kind": "clock_out", "requested_time": at("12:00").isoformat(), "reason": REASON}

    same = api.post(target, {**body, "travel_minutes": 15}, format="json")
    assert (same.status_code, same.json()["error"]["code"]) == (400, "correction_no_change")
    changed = api.post(target, {**body, "travel_minutes": 45}, format="json")
    assert (changed.status_code, changed.json()["travel_minutes"]) == (201, 45)


def test_clock_in_with_travel_is_still_refused(worker, closed):
    with pytest.raises(svc.CorrectionError) as error:
        ask(worker, closed, "07:30", travel=15, kind="clock_in")
    assert error.value.code == "correction_travel_not_allowed"


def test_the_latest_approved_correction_with_travel_wins_over_the_punch(worker, manager, closed):
    assert facts(closed).travel_minutes == 15  # the punch's answer
    first = ask(worker, closed, "12:00", travel=60)
    svc.approve_correction(actor=manager.user, correction_id=first.pk)
    assert facts(closed).travel_minutes == 60  # a correction beats the punch

    second = ask(worker, closed, "12:30", travel=30)
    svc.approve_correction(actor=manager.user, correction_id=second.pk)
    assert facts(closed).travel_minutes == 30  # the latest wins

    third = ask(worker, closed, "12:45")  # no travel given: does not override
    svc.approve_correction(actor=manager.user, correction_id=third.pk)
    assert facts(closed).travel_minutes == 30

    rejected = ask(worker, closed, "13:00", travel=120)
    svc.reject_correction(actor=manager.user, correction_id=rejected.pk, decision_note="No.")
    assert facts(closed).travel_minutes == 30


def test_a_pending_or_withdrawn_request_never_overrides_the_punch(worker, closed):
    pending = ask(worker, closed, "12:00", travel=90)
    assert facts(closed).travel_minutes == 15
    svc.withdraw_correction(actor=worker.user, correction_id=pending.pk)
    assert facts(closed).travel_minutes == 15


def test_a_direct_correction_can_carry_travel_on_a_clock_out(worker, manager, closed):
    correction = svc.direct_correction(
        actor=manager.user,
        session_id=closed.pk,
        kind="clock_out",
        requested_time=at("12:00"),
        reason=REASON,
        travel_minutes=75,
    )
    assert (correction.status, correction.travel_minutes) == ("approved", 75)
    assert facts(closed).travel_minutes == 75
    with pytest.raises(svc.CorrectionError):
        svc.direct_correction(
            actor=manager.user,
            session_id=closed.pk,
            kind="clock_out",
            requested_time=at("12:00"),
            reason=REASON,
            travel_minutes=75,
        )


def test_range_and_steps_apply_to_clock_out_travel_too(worker, closed):
    for bad in (7, 485, -5):
        with pytest.raises((svc.CorrectionError, ApplicationError)):
            ask(worker, closed, "12:30", travel=bad)


def test_the_check_constraint_allows_clock_out_and_close_but_not_clock_in(worker, closed):
    base = {"session": closed, "reason": REASON, "requested_by": worker.user}
    with transaction.atomic():
        AttendanceCorrection.objects.create(
            **base,
            kind="clock_out",
            original_time=at("12:00"),
            requested_time=at("12:30"),
            travel_minutes=60,
            status="withdrawn",
            decided_at=at("12:40"),
        )
    for bad in ({"kind": "clock_in", "original_time": at("08:00"), "requested_time": at("07:30")},):
        with pytest.raises(IntegrityError, match="only_on_clock_out_kinds"), transaction.atomic():
            AttendanceCorrection.objects.create(**base, **bad, travel_minutes=15)
