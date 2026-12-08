"""Run history (PayrollRunEvent) and reopen (CP-4a)."""

import uuid
from datetime import date, datetime
from decimal import Decimal
from zoneinfo import ZoneInfo

import pytest
from django.db import IntegrityError, transaction
from django.urls import reverse
from rest_framework.test import APIClient

from apps.accounts.models import Role
from apps.payroll.models import (
    PayrollLockedError,
    PayrollRun,
    PayrollRunAction,
    PayrollRunEvent,
    PayrollRunStatus,
)
from apps.payroll.services import runs
from apps.timekeeping.models import WorkSession
from apps.timekeeping.services.attendance import AttendanceEvent, record_attendance
from apps.timekeeping.services.review import SessionInLockedPayrollError, review_session
from common.exceptions import ApplicationError
from common.pay_periods import period_for

pytestmark = pytest.mark.django_db

TORONTO = ZoneInfo("America/Toronto")
PERIOD = period_for(date(2026, 11, 24))
TUE = date(2026, 11, 24)


@pytest.fixture(autouse=True)
def clock(monkeypatch):
    current = {"value": datetime(2026, 12, 9, 12, tzinfo=TORONTO)}
    monkeypatch.setattr(runs, "now", lambda: current["value"])

    def _set(value):
        current["value"] = value

    return _set


@pytest.fixture
def manager(make_user):
    return make_user(role=Role.MANAGER)


@pytest.fixture
def reviewer(make_user):
    return make_user(role=Role.ADMIN)


@pytest.fixture
def worked(make_employee, make_assignment, make_job):
    employee = make_employee(role=Role.WORKER, hourly_rate=Decimal("25.00"))
    job = make_job()
    make_assignment(employee=employee, job=job)
    for action, hhmm, extra in (
        ("clock_in", "08:00", {}),
        ("clock_out", "16:30", {"finish_workday": True, "lunch": "unpaid", "travel_minutes": 15}),
    ):
        hours, minutes = map(int, hhmm.split(":"))
        record_attendance(
            actor=employee.user,
            event=AttendanceEvent(
                event_id=uuid.uuid4(),
                action_type=action,
                job=job,
                captured_at=datetime(2026, 11, 24, hours, minutes, tzinfo=TORONTO),
                **extra,
            ),
        )
    return {"employee": employee, "session": WorkSession.objects.get(assignment__employee=employee)}


def actions(run):
    return list(run.events.order_by("at", "id").values_list("action", flat=True))


ONE_LINE = {"line_count": 1, "payable_hours": "8.2500", "final_amount": "206.25"}
NO_LINES = {"line_count": 0, "payable_hours": "0.0000", "final_amount": "0.00"}


def test_every_action_writes_exactly_one_event(worked, manager):
    run = runs.create_draft(PERIOD, manager)
    assert actions(run) == ["created"]
    runs.regenerate(run, manager)
    runs.approve(run, manager)
    runs.reopen(run, manager, "Wrong rate for Ana")
    runs.approve(run, manager)
    runs.mark_paid(run, manager)
    assert actions(run) == ["created", "regenerated", "approved", "reopened", "approved", "paid"]

    other = runs.create_draft(PERIOD.next(), manager)
    runs.cancel(other, manager)
    assert actions(other) == ["created", "cancelled"]

    events = list(run.events.order_by("at", "id"))
    assert all(e.user == manager for e in events)
    assert all(e.summary_totals == ONE_LINE for e in events)
    assert [e.reason for e in events] == ["", "", "", "Wrong rate for Ana", "", ""]
    assert [e.summary_totals for e in other.events.order_by("at", "id")] == [NO_LINES, NO_LINES]


def test_refused_actions_write_no_event(worked, manager):
    run = runs.create_draft(PERIOD, manager)
    for operation in (runs.mark_paid, lambda r, u: runs.reopen(r, u, "x")):
        with pytest.raises(runs.PayrollRunStateError):
            operation(run, manager)
    with pytest.raises(runs.PayrollRunExistsError):
        runs.create_draft(PERIOD, manager)
    assert actions(run) == ["created"]
    assert PayrollRunEvent.objects.count() == 1


def test_cancel_records_the_totals_after_the_lines_are_gone(worked, manager):
    run = runs.create_draft(PERIOD, manager)
    runs.cancel(run, manager)
    created, cancelled = run.events.order_by("at", "id")
    assert (created.summary_totals, cancelled.summary_totals) == (ONE_LINE, NO_LINES)


# --- Immutability ------------------------------------------------------------------------


def test_events_are_immutable(worked, manager):
    run = runs.create_draft(PERIOD, manager)
    event = run.events.get()

    event.reason = "rewritten"
    with pytest.raises(ValueError, match="append-only"):
        event.save()
    with pytest.raises(ValueError, match="append-only"):
        event.delete()
    with pytest.raises(ValueError, match="append-only"):
        PayrollRunEvent.objects.filter(pk=event.pk).update(reason="x")
    with pytest.raises(ValueError, match="append-only"):
        PayrollRunEvent.objects.all().delete()
    with pytest.raises(ValueError, match="append-only"):
        run.events.all().delete()
    assert PayrollRunEvent.objects.get(pk=event.pk).reason == ""


@pytest.mark.parametrize("reason", ["", "   "])
def test_the_database_requires_a_reason_to_reopen(worked, manager, reason):
    run = runs.create_draft(PERIOD, manager)
    with pytest.raises(IntegrityError), transaction.atomic():
        PayrollRunEvent.objects.create(
            run=run, action=PayrollRunAction.REOPENED, user=manager, reason=reason
        )


def test_the_database_refuses_unknown_actions(worked, manager):
    run = runs.create_draft(PERIOD, manager)
    with pytest.raises(IntegrityError), transaction.atomic():
        PayrollRunEvent.objects.create(run=run, action="deleted", user=manager)


# --- Reopen ----------------------------------------------------------------------------------


def test_reopen_returns_an_approved_run_to_draft(worked, manager, reviewer):
    run = runs.approve(runs.create_draft(PERIOD, manager), manager)

    reopened = runs.reopen(run, reviewer, "  Rate was wrong  ")

    reopened.refresh_from_db()
    assert (reopened.status, reopened.approved_by, reopened.approved_at) == ("draft", None, None)
    event = reopened.events.order_by("-at", "-id").first()
    assert (event.action, event.user, event.reason) == ("reopened", reviewer, "Rate was wrong")
    assert reopened.lines.count() == 1  # lines are kept, and editable again


def test_reopen_then_approve_applies_the_checks_again(worked, manager, clock):
    run = runs.approve(runs.create_draft(PERIOD, manager), manager)
    runs.reopen(run, manager, "Rate was wrong")
    employee = worked["employee"]
    type(employee).objects.filter(pk=employee.pk).update(hourly_rate=Decimal("26.00"))

    with pytest.raises(runs.PayrollRunStaleError):  # F1
        runs.approve(run, manager)
    runs.regenerate(run, manager)
    clock(datetime(2026, 12, 5, 23, 0, tzinfo=TORONTO))
    with pytest.raises(runs.PayrollPeriodNotEndedError):  # F2
        runs.approve(run, manager)
    clock(datetime(2026, 12, 9, 12, tzinfo=TORONTO))

    approved = runs.approve(run, manager)

    assert approved.status == "approved"
    assert {line.hourly_rate_applied for line in approved.lines.all()} == {Decimal("26.0000")}
    assert actions(run) == ["created", "approved", "reopened", "regenerated", "approved"]


@pytest.mark.parametrize("status", ["draft", "paid", "cancelled"])
def test_reopen_is_refused_unless_approved(worked, manager, status):
    run = runs.create_draft(PERIOD, manager)
    if status == "paid":
        runs.mark_paid(runs.approve(run, manager), manager)
    if status == "cancelled":
        runs.cancel(run, manager)

    with pytest.raises(runs.PayrollRunStateError) as error:
        runs.reopen(run, manager, "Please")

    assert error.value.code == "payroll_run_not_approved"
    assert error.value.details == {"status": status}
    run.refresh_from_db()
    assert run.status == status


@pytest.mark.parametrize("reason", ["", "   ", None])
def test_reopen_needs_a_reason(worked, manager, reason):
    run = runs.approve(runs.create_draft(PERIOD, manager), manager)

    with pytest.raises(ApplicationError) as error:
        runs.reopen(run, manager, reason)

    assert (error.value.code, error.value.status_code) == ("validation_error", 400)
    assert "reason" in error.value.details
    run.refresh_from_db()
    assert run.status == "approved"


def test_the_review_guard_releases_sessions_after_a_reopen(worked, manager, reviewer):
    run = runs.approve(runs.create_draft(PERIOD, manager), manager)
    session = worked["session"]
    with pytest.raises(SessionInLockedPayrollError):
        review_session(session_id=session.pk, reviewer=reviewer, decision="rejected", reason="x")

    runs.reopen(run, manager, "Check Tuesday")
    review_session(session_id=session.pk, reviewer=reviewer, decision="rejected", reason="x")

    with pytest.raises(runs.PayrollRunStaleError):
        runs.approve(run, manager)


def test_the_model_allows_reopening_only_with_the_approval_cleared(worked, manager):
    run = runs.approve(runs.create_draft(PERIOD, manager), manager)
    half = PayrollRun.objects.get(pk=run.pk)
    half.status = PayrollRunStatus.DRAFT  # approval left in place
    with pytest.raises(PayrollLockedError):
        half.save()


# --- API ------------------------------------------------------------------------------------


def url(name, **kwargs):
    return reverse(f"v1:payroll:{name}", kwargs=kwargs)


def api_for(user):
    client = APIClient()
    client.force_authenticate(user)
    return client


def test_reopen_endpoint_and_history_in_the_detail(worked, manager, reviewer):
    run = runs.approve(runs.create_draft(PERIOD, manager), manager)
    api = api_for(reviewer)

    blank = api.post(url("run-reopen", pk=run.pk), {"reason": " "}, format="json")
    missing = api.post(url("run-reopen", pk=run.pk), {}, format="json")
    reopened = api.post(url("run-reopen", pk=run.pk), {"reason": "Rate fix"}, format="json")
    again = api.post(url("run-reopen", pk=run.pk), {"reason": "Again"}, format="json")

    assert (blank.status_code, blank.json()["error"]["code"]) == (400, "validation_error")
    assert "reason" in blank.json()["error"]["details"]
    assert missing.status_code == 400
    assert reopened.status_code == 200
    body = reopened.json()
    assert (body["status"], body["approved_by"]) == ("draft", None)
    assert [e["action"] for e in body["events"]] == ["reopened", "approved", "created"]
    newest = body["events"][0]
    assert newest["reason"] == "Rate fix"
    assert newest["user"]["id"] == reviewer.pk
    assert newest["summary_totals"] == ONE_LINE
    assert set(newest) == {"id", "action", "user", "at", "reason", "summary_totals"}
    assert (again.status_code, again.json()["error"]["code"]) == (409, "payroll_run_not_approved")
    assert "excluded" in body  # a draft again


@pytest.mark.parametrize("role", [Role.WORKER, Role.LEADHAND])
def test_reopen_needs_payroll_manage(worked, manager, make_employee, role):
    run = runs.approve(runs.create_draft(PERIOD, manager), manager)
    api = api_for(make_employee(role=role).user)
    response = api.post(url("run-reopen", pk=run.pk), {"reason": "x"}, format="json")
    assert response.status_code == 403
    run.refresh_from_db()
    assert run.status == "approved"
