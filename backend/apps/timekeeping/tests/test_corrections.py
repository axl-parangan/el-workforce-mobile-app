"""Attendance corrections (ADR 013): each kind end to end, every rule and error code,
privacy (A1), requested_after_seconds (A2), late refused clock-outs (A3),
concurrency, and that original punches are never touched."""

import json
import threading
import uuid
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest
from django.db import IntegrityError, connection, transaction
from django.urls import reverse
from rest_framework.test import APIClient

from apps.accounts.models import Role
from apps.payroll.selectors.workdays import workday
from apps.payroll.services import runs
from apps.timekeeping.models import (
    AttendanceBatch,
    AttendanceBatchItem,
    AttendanceCorrection,
    CorrectionStatus,
    TimePunch,
    WorkSession,
)
from apps.timekeeping.services import corrections as svc
from apps.timekeeping.services.attendance import AttendanceEvent, record_attendance
from apps.timekeeping.services.review import SessionInLockedPayrollError
from common.exceptions import ApplicationError
from common.pay_periods import period_for

pytestmark = pytest.mark.django_db

TORONTO = ZoneInfo("America/Toronto")
DAY = date(2026, 11, 24)
PERIOD = period_for(DAY)
REASON = "Forgot to clock out at the site."


def at(hhmm: str, day: date = DAY) -> datetime:
    hours, minutes = map(int, hhmm.split(":"))
    return datetime(day.year, day.month, day.day, hours, minutes, tzinfo=TORONTO)


def punch(actor_user, job, action, when, employees=None, **extra):
    return record_attendance(
        actor=actor_user,
        event=AttendanceEvent(
            event_id=uuid.uuid4(),
            action_type=action,
            job=job,
            captured_at=when,
            employees=tuple(employees) if employees else None,
            **extra,
        ),
    )


def work(employee, job, start, end=None, day=DAY, **finish):
    punch(employee.user, job, "clock_in", at(start, day))
    if end is not None:
        punch(employee.user, job, "clock_out", at(end, day), **finish)
    return WorkSession.objects.filter(assignment__employee=employee).order_by("-id").first()


@pytest.fixture(autouse=True)
def payroll_clock(monkeypatch):
    monkeypatch.setattr(runs, "now", lambda: datetime(2026, 12, 9, 12, tzinfo=TORONTO))


@pytest.fixture
def people(make_employee, make_user):
    return {
        "worker": make_employee(role=Role.WORKER, name="Wendy Worker"),
        "lead": make_employee(role=Role.LEADHAND, name="Lee Lead"),
        "manager": make_employee(role=Role.MANAGER, name="Max Manager"),
        "admin": make_employee(role=Role.ADMIN, name="Ada Admin"),
    }


@pytest.fixture
def job(make_job, make_assignment, people):
    job = make_job(job_number="J-1", lead_hand=people["lead"])
    for employee in people.values():
        make_assignment(employee=employee, job=job)
    return job


def api_for(employee_or_user):
    user = getattr(employee_or_user, "user", employee_or_user)
    client = APIClient()
    client.force_authenticate(user)
    return client


def url(name, **kwargs):
    return reverse(f"v1:timekeeping:{name}", kwargs=kwargs or None)


def staff_url(name, **kwargs):
    return reverse(f"v1:staff_attendance:{name}", kwargs=kwargs or None)


def request(employee, session, kind, hhmm, day=DAY, reason=REASON):
    return svc.request_correction(
        actor=employee.user,
        session_id=session.pk,
        kind=kind,
        requested_time=at(hhmm, day),
        reason=reason,
    )


def approve(staff, correction, note=""):
    return svc.approve_correction(actor=staff.user, correction_id=correction.pk, decision_note=note)


def code_of(callable_):
    with pytest.raises(ApplicationError) as error:
        callable_()
    return error.value.code


# --- Each kind, end to end ---


def test_clock_in_correction_end_to_end(people, job):
    worker, manager = people["worker"], people["manager"]
    session = work(worker, job, "08:00", "16:30", finish_workday=True, lunch="unpaid")
    assert workday(worker, DAY).hours.payable_seconds == 8 * 3600

    correction = request(worker, session, "clock_in", "07:00")
    assert (correction.status, correction.original_time) == ("pending", at("08:00"))
    approve(manager, correction)

    assert workday(worker, DAY).hours.payable_seconds == 9 * 3600  # 9.5 h - 30 min
    run = runs.create_draft(PERIOD, manager.user)
    (line,) = run.lines.all()
    assert (line.elapsed_seconds, line.payable_seconds) == (34200, 32400)


def test_clock_out_correction_end_to_end(people, job):
    worker, admin = people["worker"], people["admin"]
    session = work(worker, job, "08:00", "12:00")
    correction = request(worker, session, "clock_out", "13:30")
    assert correction.original_time == at("12:00")

    approve(admin, correction, note="Checked with the site.")

    assert workday(worker, DAY).hours.elapsed_seconds == 5.5 * 3600
    (line,) = runs.create_draft(PERIOD, admin.user).lines.all()
    assert line.payable_seconds == 19800


def test_close_open_session_end_to_end_and_clocking_in_again(people, job):
    worker, manager = people["worker"], people["manager"]
    session = work(worker, job, "08:00")  # forgot to clock out: stuck
    refused = punch(worker.user, job, "clock_in", at("08:00", DAY + timedelta(days=1)))
    assert refused.batch.items.get().result_code == "already_clocked_in"

    correction = request(worker, session, "close_open_session", "16:00")
    assert correction.original_time is None
    approve(manager, correction)

    session.refresh_from_db()
    assert session.session_status == "closed"
    assert not session.punches.filter(punch_type="clock_out").exists()  # no punch invented
    assert workday(worker, DAY).hours.elapsed_seconds == 8 * 3600
    assert runs.create_draft(PERIOD, manager.user).lines.get().elapsed_seconds == 8 * 3600
    again = punch(worker.user, job, "clock_in", at("08:00", DAY + timedelta(days=1)))
    assert again.batch.items.get().result_code == "clocked_in"


def test_a_direct_correction_is_applied_at_once_and_recorded_as_approved(people, job):
    worker, manager = people["worker"], people["manager"]
    session = work(worker, job, "08:00")

    correction = svc.direct_correction(
        actor=manager.user,
        session_id=session.pk,
        kind="close_open_session",
        requested_time=at("15:00"),
        reason="Phone died; confirmed by the crew leader.",
    )

    assert (correction.status, correction.requested_by, correction.decided_by) == (
        "approved",
        manager.user,
        manager.user,
    )
    session.refresh_from_db()
    assert session.session_status == "closed"


def test_withdrawing_and_rejecting_change_nothing(people, job):
    worker, manager = people["worker"], people["manager"]
    session = work(worker, job, "08:00", "12:00")
    withdrawn = request(worker, session, "clock_out", "13:00")
    svc.withdraw_correction(actor=worker.user, correction_id=withdrawn.pk)
    rejected = request(worker, session, "clock_out", "14:00")
    svc.reject_correction(
        actor=manager.user, correction_id=rejected.pk, decision_note="Left at noon."
    )

    assert workday(worker, DAY).hours.elapsed_seconds == 4 * 3600
    statuses = dict(AttendanceCorrection.objects.values_list("pk", "status"))
    assert statuses == {withdrawn.pk: "withdrawn", rejected.pk: "rejected"}


def test_the_latest_approved_correction_wins(people, job):
    worker, manager = people["worker"], people["manager"]
    session = work(worker, job, "08:00", "12:00")
    approve(manager, request(worker, session, "clock_out", "13:00"))
    approve(manager, request(worker, session, "clock_out", "12:30"))
    assert workday(worker, DAY).hours.elapsed_seconds == 4.5 * 3600


# --- Punches and batches are never touched ---


def snapshot():
    return json.dumps(
        [
            list(TimePunch.objects.order_by("pk").values()),
            list(AttendanceBatch.objects.order_by("pk").values()),
            list(AttendanceBatchItem.objects.order_by("pk").values()),
        ],
        default=str,
        sort_keys=True,
    )


def test_original_punches_are_byte_for_byte_untouched(people, job):
    worker, manager = people["worker"], people["manager"]
    closed = work(worker, job, "07:00", "11:00")
    stuck = work(worker, job, "12:00")
    before = snapshot()

    approve(manager, request(worker, closed, "clock_in", "06:30"))
    approve(manager, request(worker, closed, "clock_out", "11:30"))
    approve(manager, request(worker, stuck, "close_open_session", "16:00"))
    request(worker, closed, "clock_out", "11:45")

    assert snapshot() == before


# --- Who may do what ---


def test_requests_are_for_your_own_sessions_only(people, job):
    worker, lead = people["worker"], people["lead"]
    crew_session = work(worker, job, "08:00", "12:00")

    for outsider in (lead, people["manager"]):
        response = api_for(outsider).post(
            url("session-corrections", pk=crew_session.pk),
            {"kind": "clock_out", "requested_time": at("13:00").isoformat(), "reason": REASON},
            format="json",
        )
        assert response.status_code == 404
    with pytest.raises(svc.CorrectionNotFoundError):
        request(lead, crew_session, "clock_out", "13:00")
    assert not AttendanceCorrection.objects.exists()


@pytest.mark.parametrize("role", ["worker", "lead"])
def test_employees_and_crew_leaders_cannot_decide_or_apply(people, job, role):
    session = work(people["manager"], job, "08:00", "12:00")
    correction = request(people["manager"], session, "clock_out", "13:00")
    client = api_for(people[role])
    for path, body in (
        (staff_url("correction-approve", pk=correction.pk), {}),
        (staff_url("correction-reject", pk=correction.pk), {"decision_note": "no"}),
        (
            staff_url("direct-correction", pk=session.pk),
            {"kind": "clock_out", "requested_time": at("13:00").isoformat(), "reason": REASON},
        ),
    ):
        response = client.post(path, body, format="json")
        assert (response.status_code, response.json()["error"]["code"]) == (
            403,
            "permission_denied",
        )
    for path in (staff_url("corrections"), staff_url("correction", pk=correction.pk)):
        assert client.get(path).status_code == 403


@pytest.mark.parametrize("staff", ["manager", "admin"])
def test_nobody_decides_or_applies_a_correction_to_their_own_session(people, job, staff):
    own = people[staff]
    session = work(own, job, "08:00", "12:00")
    correction = request(own, session, "clock_out", "13:00")  # requesting is fine

    for action in (
        lambda: approve(own, correction),
        lambda: svc.reject_correction(
            actor=own.user, correction_id=correction.pk, decision_note="no"
        ),
    ):
        assert code_of(action) == "cannot_correct_own_session"
    svc.withdraw_correction(actor=own.user, correction_id=correction.pk)
    assert (
        code_of(
            lambda: svc.direct_correction(
                actor=own.user,
                session_id=session.pk,
                kind="clock_out",
                requested_time=at("13:00"),
                reason=REASON,
            )
        )
        == "cannot_correct_own_session"
    )
    other = people["admin" if staff == "manager" else "manager"]
    response = api_for(own).post(
        staff_url("direct-correction", pk=session.pk),
        {"kind": "clock_out", "requested_time": at("13:00").isoformat(), "reason": REASON},
        format="json",
    )
    assert (response.status_code, response.json()["error"]["code"]) == (
        403,
        "cannot_correct_own_session",
    )
    approve(other, request(own, session, "clock_out", "13:00"))  # someone else may


def test_only_the_requester_withdraws(people, job):
    worker, manager = people["worker"], people["manager"]
    correction = request(worker, work(worker, job, "08:00", "12:00"), "clock_out", "13:00")
    assert (
        code_of(lambda: svc.withdraw_correction(actor=manager.user, correction_id=correction.pk))
        == "correction_not_requester"
    )
    # Through the API, someone else's correction is not even visible.
    response = api_for(people["lead"]).post(url("correction-withdraw", pk=correction.pk))
    assert response.status_code == 404


# --- Pending and decided states ---


def test_one_pending_request_per_session(people, job):
    worker, manager = people["worker"], people["manager"]
    session = work(worker, job, "08:00", "12:00")
    request(worker, session, "clock_out", "13:00")

    assert code_of(lambda: request(worker, session, "clock_in", "07:00")) == (
        "correction_already_pending"
    )
    direct = lambda: svc.direct_correction(  # noqa: E731
        actor=manager.user,
        session_id=session.pk,
        kind="clock_in",
        requested_time=at("07:00"),
        reason=REASON,
    )
    assert code_of(direct) == "correction_already_pending"
    with pytest.raises(IntegrityError), transaction.atomic():
        AttendanceCorrection.objects.create(
            session=session,
            kind="clock_in",
            original_time=at("08:00"),
            requested_time=at("07:00"),
            reason=REASON,
            requested_by=worker.user,
        )


def test_decided_requests_cannot_be_decided_again(people, job):
    worker, manager = people["worker"], people["manager"]
    session = work(worker, job, "08:00", "12:00")
    approved = request(worker, session, "clock_out", "13:00")
    approve(manager, approved)
    rejected = request(worker, session, "clock_out", "14:00")
    svc.reject_correction(actor=manager.user, correction_id=rejected.pk, decision_note="No.")
    withdrawn = request(worker, session, "clock_out", "15:00")
    svc.withdraw_correction(actor=worker.user, correction_id=withdrawn.pk)

    for correction in (approved, rejected, withdrawn):
        for action in (
            lambda c=correction: approve(manager, c),
            lambda c=correction: svc.reject_correction(
                actor=manager.user, correction_id=c.pk, decision_note="x"
            ),
            lambda c=correction: svc.withdraw_correction(actor=worker.user, correction_id=c.pk),
        ):
            assert code_of(action) == "correction_not_pending"


def test_decided_corrections_are_immutable(people, job):
    worker, manager = people["worker"], people["manager"]
    correction = approve(
        manager, request(worker, work(worker, job, "08:00", "12:00"), "clock_out", "13:00")
    )
    correction.reason = "Rewritten after the fact"
    with pytest.raises(ValueError, match="cannot be changed"):
        correction.save()
    with pytest.raises(ValueError, match="append-only"):
        correction.delete()
    with pytest.raises(ValueError, match="in bulk"):
        AttendanceCorrection.objects.filter(pk=correction.pk).update(reason="x" * 20)
    with pytest.raises(ValueError, match="append-only"):
        AttendanceCorrection.objects.all().delete()


@pytest.mark.parametrize(
    ("fields", "constraint"),
    [
        ({"reason": "too short"}, "reason_min_length"),
        ({"reason": "   short    "}, "reason_min_length"),
        ({"kind": "move"}, "kind_valid"),
        # An unknown status breaks both checks; PostgreSQL may report either first.
        ({"status": "maybe"}, "status_valid|decision_fields"),
        ({"kind": "close_open_session"}, "original_matches_kind"),
        ({"original_time": None}, "original_matches_kind"),
        ({"status": "approved"}, "decision_fields"),
        ({"status": "withdrawn"}, "decision_fields"),
        ({"decided_at": "now"}, "decision_fields"),
    ],
)
def test_database_constraints(people, job, fields, constraint):
    worker, manager = people["worker"], people["manager"]
    session = work(worker, job, "08:00", "12:00")
    values = {
        "session": session,
        "kind": "clock_out",
        "original_time": at("12:00"),
        "requested_time": at("13:00"),
        "reason": REASON,
        "requested_by": worker.user,
        **fields,
    }
    if values.get("decided_at") == "now":
        values["decided_at"] = at("14:00")
    with pytest.raises(IntegrityError, match=constraint), transaction.atomic():
        AttendanceCorrection.objects.create(**values)
    with pytest.raises(IntegrityError, match="reject_needs_note"), transaction.atomic():
        AttendanceCorrection.objects.create(
            **{
                **values,
                **{
                    "kind": "clock_out",
                    "original_time": at("12:00"),
                    "reason": REASON,
                    "status": "rejected",
                    "decided_by": manager.user,
                    "decided_at": at("14:00"),
                    "decision_note": "  ",
                },
            }
        )


# --- Time rules ---


@pytest.fixture
def day_with_two_sessions(people, job):
    worker = people["worker"]
    first = work(worker, job, "08:00", "12:00")
    second = work(worker, job, "13:00", "17:00")
    return worker, first, second


@pytest.mark.parametrize(
    ("which", "kind", "when", "day", "code"),
    [
        ("first", "close_open_session", "12:30", DAY, "correction_kind_invalid"),
        ("first", "clock_out", "12:00", DAY, "correction_no_change"),
        ("first", "clock_in", "08:00", DAY, "correction_no_change"),
        ("first", "clock_in", "12:30", DAY, "correction_out_of_order"),
        ("first", "clock_out", "07:30", DAY, "correction_out_of_order"),
        ("first", "clock_in", "23:00", DAY - timedelta(days=1), "correction_changes_work_date"),
        ("first", "clock_out", "13:30", DAY, "correction_overlaps_session"),
        ("second", "clock_in", "11:00", DAY, "correction_overlaps_session"),
        ("second", "clock_in", "11:59", DAY, "correction_overlaps_session"),
    ],
)
def test_time_rules(day_with_two_sessions, which, kind, when, day, code):
    worker, first, second = day_with_two_sessions
    session = first if which == "first" else second
    assert code_of(lambda: request(worker, session, kind, when, day)) == code
    assert not AttendanceCorrection.objects.exists()


def test_touching_another_session_is_allowed(day_with_two_sessions):
    worker, first, _second = day_with_two_sessions
    assert request(worker, first, "clock_out", "13:00").status == "pending"


def test_a_session_may_not_exceed_16_hours(people, job):
    worker = people["worker"]
    session = work(worker, job, "07:00", "15:00")
    assert code_of(lambda: request(worker, session, "clock_out", "23:01")) == (
        "correction_too_long"
    )
    assert request(worker, session, "clock_out", "23:00").status == "pending"  # 16 h exactly


def test_the_requested_time_cannot_be_in_the_future(people, job):
    worker = people["worker"]
    session = work(worker, job, "08:00")
    future = datetime.now(TORONTO) + timedelta(hours=1)
    with pytest.raises(svc.CorrectionError) as error:
        svc.request_correction(
            actor=worker.user,
            session_id=session.pk,
            kind="close_open_session",
            requested_time=future,
            reason=REASON,
        )
    assert error.value.code == "correction_time_in_future"


def test_clock_out_corrections_are_for_closed_sessions(people, job):
    worker = people["worker"]
    session = work(worker, job, "08:00")
    assert code_of(lambda: request(worker, session, "clock_out", "12:00")) == (
        "correction_kind_invalid"
    )
    assert request(worker, session, "clock_in", "07:30").status == "pending"  # open: allowed


@pytest.mark.parametrize("reason", ["", "Too short", "         x         "])
def test_a_reason_of_at_least_ten_characters_is_required(people, job, reason):
    worker = people["worker"]
    session = work(worker, job, "08:00", "12:00")
    with pytest.raises(svc.CorrectionError) as error:
        request(worker, session, "clock_out", "13:00", reason=reason)
    assert (error.value.code, error.value.status_code) == ("validation_error", 400)
    assert "reason" in error.value.details


def test_a_rejection_needs_a_note(people, job):
    worker, manager = people["worker"], people["manager"]
    correction = request(worker, work(worker, job, "08:00", "12:00"), "clock_out", "13:00")
    response = api_for(manager).post(
        staff_url("correction-reject", pk=correction.pk), {"decision_note": " "}, format="json"
    )
    assert (response.status_code, response.json()["error"]["code"]) == (400, "validation_error")
    assert "decision_note" in response.json()["error"]["details"]


def test_rules_are_checked_again_at_approval(people, job):
    worker, manager = people["worker"], people["manager"]
    first = work(worker, job, "08:00", "12:00")
    correction = request(worker, first, "clock_out", "13:30")
    work(worker, job, "13:00", "17:00")  # a later session now overlaps the request

    assert code_of(lambda: approve(manager, correction)) == "correction_overlaps_session"
    correction.refresh_from_db()
    assert correction.status == "pending"


def test_a_locked_payroll_session_cannot_be_corrected(people, job):
    worker, manager, admin = people["worker"], people["manager"], people["admin"]
    session = work(worker, job, "08:00", "12:00")
    runs.approve(runs.create_draft(PERIOD, admin.user), admin.user)

    with pytest.raises(SessionInLockedPayrollError):
        request(worker, session, "clock_out", "13:00")
    with pytest.raises(SessionInLockedPayrollError) as error:
        svc.direct_correction(
            actor=manager.user,
            session_id=session.pk,
            kind="clock_out",
            requested_time=at("13:00"),
            reason=REASON,
        )
    assert error.value.code == "session_in_locked_payroll"


# --- API, privacy (A1), requested_after_seconds (A2) ---


def test_request_list_and_withdraw_through_the_api(people, job):
    worker = people["worker"]
    session = work(worker, job, "08:00", "12:00")
    client = api_for(worker)

    created = client.post(
        url("session-corrections", pk=session.pk),
        {"kind": "clock_out", "requested_time": at("13:15").isoformat(), "reason": REASON},
        format="json",
    )
    assert created.status_code == 201
    body = created.json()
    assert (body["status"], body["kind"], body["original_time"]) == (
        "pending",
        "clock_out",
        "2026-11-24T12:00:00-05:00",
    )
    assert client.get(url("corrections")).json()["count"] == 1
    withdrawn = client.post(url("correction-withdraw", pk=body["id"]))
    assert withdrawn.json()["status"] == "withdrawn"
    bad = client.post(
        url("session-corrections", pk=session.pk),
        {"kind": "move", "requested_time": "noon", "reason": REASON},
        format="json",
    )
    assert bad.status_code == 400


def test_payloads_name_people_without_contact_details(people, job):
    worker, manager = people["worker"], people["manager"]
    session = work(worker, job, "08:00", "12:00")
    correction = approve(manager, request(worker, session, "clock_out", "13:00"), "Confirmed")
    staff = api_for(people["admin"])

    payloads = [
        staff.get(staff_url("corrections")).json()["results"][0],
        staff.get(staff_url("correction", pk=correction.pk)).json(),
        api_for(worker).get(url("corrections")).json()["results"][0],
        api_for(worker).get(url("session-detail", pk=session.pk)).json()["corrections"][0],
        staff.get(staff_url("detail", pk=session.pk)).json()["corrections"][0],
    ]
    for payload in payloads:
        assert payload["requested_by"] == {"id": worker.user.pk, "name": "Wendy Worker"}
        assert payload["decided_by"]["id"] == manager.user.pk
        assert set(payload["requested_by"]) == set(payload["decided_by"]) == {"id", "name"}
        assert "@" not in json.dumps(payload)


@pytest.mark.parametrize(
    ("kind", "start", "end", "requested", "reference"),
    [
        ("clock_in", "08:00", "12:00", "07:30", "08:00"),  # after the original clock-in
        ("clock_out", "08:00", "12:00", "12:45", "12:00"),  # after the original clock-out
        ("close_open_session", "09:15", None, "15:00", "09:15"),  # after the effective clock-in
    ],
)
def test_requested_after_seconds(people, job, kind, start, end, requested, reference):
    worker = people["worker"]
    session = work(worker, job, start, end)
    if kind == "close_open_session":  # the effective clock-in, not the punch
        approve(people["admin"], request(worker, session, "clock_in", "08:45"))
        reference = "08:45"
    correction = request(worker, session, kind, requested)

    payload = api_for(people["manager"]).get(staff_url("correction", pk=correction.pk)).json()

    expected = int((correction.created_at - at(reference)).total_seconds())
    assert payload["requested_after_seconds"] == expected
    assert expected > 0


# --- Late refused clock-outs (A3) ------------------------------------------------------------


def test_late_refused_clock_outs_are_listed_for_the_manager(people, job, make_job, make_assignment):
    worker, manager = people["worker"], people["manager"]
    other_job = make_job(job_number="J-2")
    make_assignment(employee=worker, job=other_job)
    session = work(worker, job, "08:00")
    punch(worker.user, other_job, "clock_out", at("08:30"))  # refused before the request
    correction = request(worker, session, "close_open_session", "16:00")
    approve(manager, correction)
    # The phone syncs its offline clock-out after the session was closed by correction.
    late = punch(worker.user, job, "clock_out", at("16:05"))
    punch(worker.user, other_job, "clock_out", at("16:10"))  # another job: not listed

    payload = api_for(manager).get(staff_url("correction", pk=correction.pk)).json()

    assert late.batch.items.get().result_code == "no_open_session"
    assert payload["late_refused_clock_outs"] == [
        {
            "captured_at": "2026-11-24T16:05:00-05:00",
            "received_at": payload["late_refused_clock_outs"][0]["received_at"],
            "code": "no_open_session",
        }
    ]
    assert payload["session"]["session_status"] == "closed"


# --- Concurrency ---


@pytest.mark.django_db(transaction=True)
def test_concurrent_approve_reject_withdraw_exactly_one_wins(people, job):
    worker, manager, admin = people["worker"], people["manager"], people["admin"]
    correction = request(worker, work(worker, job, "08:00", "12:00"), "clock_out", "13:00")
    barrier = threading.Barrier(3)
    outcomes = {}

    def run(name, action):
        try:
            barrier.wait()
            outcomes[name] = action().status
        except Exception as error:  # collected for the assertions below
            outcomes[name] = getattr(error, "code", repr(error))
        finally:
            connection.close()

    actions = {
        "approve": lambda: approve(manager, correction),
        "reject": lambda: svc.reject_correction(
            actor=admin.user, correction_id=correction.pk, decision_note="No."
        ),
        "withdraw": lambda: svc.withdraw_correction(actor=worker.user, correction_id=correction.pk),
    }
    threads = [threading.Thread(target=run, args=item) for item in actions.items()]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    winners = [v for v in outcomes.values() if v in ("approved", "rejected", "withdrawn")]
    assert len(winners) == 1, outcomes
    assert (
        sorted(v for v in outcomes.values() if v not in winners) == ["correction_not_pending"] * 2
    )
    correction.refresh_from_db()
    assert correction.status == winners[0]
    assert correction.status != CorrectionStatus.PENDING


def test_the_staff_list_names_the_employee_and_job(people, job):
    worker = people["worker"]
    session = work(worker, job, "08:00", "12:00")
    request(worker, session, "clock_out", "13:00")

    (row,) = api_for(people["manager"]).get(staff_url("corrections")).json()["results"]

    assert row["session"] == {
        "id": session.pk,
        "employee": {"id": worker.pk, "name": "Wendy Worker"},
        "job": {"id": job.pk, "job_number": "J-1", "name": job.name},
        "work_date": "2026-11-24",
        "session_status": "closed",
    }
    own = api_for(worker).get(url("corrections")).json()["results"][0]
    assert "session" not in own  # the employee's own list has no staff block
