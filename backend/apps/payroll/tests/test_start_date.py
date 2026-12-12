"""The payroll start date (CP-6a): attendance before it was paid outside this system,
so payroll ignores it completely (no lines, no exclusions, no prior-period pickup)."""

import csv
import io
import uuid
from datetime import date, datetime
from decimal import Decimal
from io import StringIO
from zoneinfo import ZoneInfo

import pytest
from django.apps import apps
from django.core.exceptions import ImproperlyConfigured
from django.core.management import call_command
from django.core.management.base import CommandError
from django.urls import reverse
from rest_framework.test import APIClient

from apps.accounts.models import Role
from apps.payroll.selectors.runs import calculate_period, preview_period
from apps.payroll.services import runs
from apps.payroll.start_date import PayrollPeriodBeforeStartError, check_payroll_start_date
from apps.timekeeping.models import WorkSession
from apps.timekeeping.services import corrections as corrections_svc
from apps.timekeeping.services.attendance import AttendanceEvent, record_attendance
from apps.timekeeping.services.review import review_session
from common.exceptions import ApplicationError
from common.pay_periods import period_for

pytestmark = pytest.mark.django_db

TORONTO = ZoneInfo("America/Toronto")
START = date(2026, 12, 6)  # a Sunday: the first period paid through this system
FIRST = period_for(START)  # 2026-12-06 .. 2026-12-19
SECOND = FIRST.next()
OLD_A = period_for(date(2026, 11, 10))  # 2026-11-08 .. 2026-11-21
OLD_B = period_for(date(2026, 11, 24))  # 2026-11-22 .. 2026-12-05


@pytest.fixture(autouse=True)
def start_date(settings, monkeypatch):
    settings.PAYROLL_START_DATE = START
    monkeypatch.setattr(runs, "now", lambda: datetime(2027, 1, 20, 12, tzinfo=TORONTO))


def at(day: date, hhmm: str) -> datetime:
    hours, minutes = map(int, hhmm.split(":"))
    return datetime(day.year, day.month, day.day, hours, minutes, tzinfo=TORONTO)


@pytest.fixture
def job(make_job):
    return make_job(job_number="J-1")


@pytest.fixture
def manager(make_user):
    return make_user(role=Role.MANAGER)


@pytest.fixture
def hire(make_employee, make_assignment, job):
    def _hire(name, rate="20.00"):
        employee = make_employee(role=Role.WORKER, name=name, hourly_rate=Decimal(rate))
        make_assignment(employee=employee, job=job)
        return employee

    return _hire


def work(employee, job, day, start="08:00", end="16:00"):
    """A closed session of 8 h on ``day`` (unpaid lunch is not chosen: no deduction)."""
    for action, hhmm in (("clock_in", start), ("clock_out", end)):
        if action == "clock_out" and end is None:
            break
        record_attendance(
            actor=employee.user,
            event=AttendanceEvent(
                event_id=uuid.uuid4(), action_type=action, job=job, captured_at=at(day, hhmm)
            ),
        )
    return WorkSession.objects.filter(assignment__employee=employee).order_by("-id").first()


def history(hire, job):
    """Closed, unpaid sessions in two earlier periods, plus the problems payroll would
    otherwise list: an open session and an employee without a rate."""
    ana = hire("Ana Old")
    work(ana, job, date(2026, 11, 10))
    work(ana, job, date(2026, 11, 24))
    open_one = hire("Ola Open")
    work(open_one, job, date(2026, 11, 25), end=None)
    no_rate = hire("Nora NoRate", rate="0.00")
    work(no_rate, job, date(2026, 12, 3))
    return ana


# --- Nothing before the start date is judged -----------------------------------------------------


def test_history_before_the_start_date_produces_no_lines_and_no_exclusions(hire, job, manager):
    ana = history(hire, job)
    ben = hire("Ben New")
    work(ben, job, date(2026, 12, 7))

    plan = calculate_period(FIRST)
    assert [(line.employee_name, line.work_date) for line in plan.lines] == [
        ("Ben New", date(2026, 12, 7))
    ]
    assert plan.exclusions == []
    assert not any(line.is_prior_period for line in plan.lines)

    preview = preview_period(FIRST)  # before the draft takes the sessions
    assert preview["excluded"] == []
    assert [e["employee_name"] for e in preview["employees"]] == ["Ben New"]

    run = runs.create_draft(FIRST, manager)
    assert [
        (line.session.assignment.employee, line.is_prior_period) for line in run.lines.all()
    ] == [(ben, False)]
    assert not run.lines.filter(session__assignment__employee=ana).exists()


def test_a_session_on_the_start_date_is_included(hire, job):
    ana = hire("Ana Start")
    session = work(ana, job, START)

    (line,) = calculate_period(FIRST).lines
    assert (line.session_id, line.work_date, line.is_prior_period) == (session.pk, START, False)
    assert line.hours.hours_paid == Decimal("8.0000")


def test_the_day_before_the_start_date_is_not(hire, job):
    ana = hire("Ana Eve")
    work(ana, job, date(2026, 12, 5))
    assert calculate_period(FIRST).lines == []


def test_a_late_session_after_the_start_date_is_still_picked_up_as_prior_period(hire, job, manager):
    # Held back in the first run (no rate yet); once fixed it is paid in the next run.
    late = hire("Lena Late", rate="0.00")
    session = work(late, job, date(2026, 12, 8))
    first = runs.create_draft(FIRST, manager)
    assert first.lines.count() == 0
    late.hourly_rate = Decimal("20.00")
    late.save()

    second = runs.create_draft(SECOND, manager)

    (line,) = second.lines.all()
    assert (line.session_id, line.is_prior_period) == (session.pk, True)
    assert line.gross_pay == Decimal("160.00")


def test_old_history_stays_out_of_every_later_run_too(hire, job, manager):
    history(hire, job)
    assert runs.create_draft(SECOND, manager).lines.count() == 0
    assert calculate_period(SECOND).exclusions == []


# --- Periods before the start date are refused ------------------------------------------------


@pytest.mark.parametrize("period", [OLD_A, OLD_B])
def test_the_service_and_the_preview_refuse_a_period_before_the_start(period, manager):
    with pytest.raises(PayrollPeriodBeforeStartError) as error:
        runs.create_draft(period, manager)
    assert error.value.code == "payroll_period_before_start"
    with pytest.raises(PayrollPeriodBeforeStartError):
        preview_period(period)


@pytest.mark.parametrize("period", [OLD_A, OLD_B])
def test_the_api_refuses_create_and_preview_with_400(period, manager):
    api = APIClient()
    api.force_authenticate(manager)

    created = api.post(
        reverse("v1:payroll:runs"), {"period_start": period.start.isoformat()}, format="json"
    )
    previewed = api.get(reverse("v1:payroll:preview"), {"period_start": period.start.isoformat()})

    for response in (created, previewed):
        assert response.status_code == 400
        error = response.json()["error"]
        assert error["code"] == "payroll_period_before_start"
        assert error["details"]["payroll_start_date"] == "2026-12-06"
    assert not runs.PayrollRun.objects.exists()


def test_the_first_period_is_accepted(manager):
    assert runs.create_draft(FIRST, manager).period_start == START


def test_periods_say_which_can_be_used(manager):
    api = APIClient()
    api.force_authenticate(manager)
    body = api.get(reverse("v1:payroll:periods"), {"around": "2026-12-09"}).json()

    assert {p["period_start"]: p["available"] for p in body["results"]} == {
        "2026-10-25": False,
        "2026-11-08": False,
        "2026-11-22": False,
        "2026-12-06": True,
        "2026-12-20": True,
        "2027-01-03": True,
    }


def test_an_existing_run_before_the_start_is_still_listed_and_readable(manager, settings):
    settings.PAYROLL_START_DATE = date(2025, 1, 5)
    run = runs.create_draft(OLD_B, manager)
    settings.PAYROLL_START_DATE = START
    api = APIClient()
    api.force_authenticate(manager)

    body = api.get(reverse("v1:payroll:periods"), {"around": "2026-12-09"}).json()
    row = next(p for p in body["results"] if p["period_start"] == "2026-11-22")
    assert (row["available"], row["run"]["id"]) == (False, run.pk)
    assert api.get(reverse("v1:payroll:run-detail", args=[run.pk])).status_code == 200


# --- Reviews and corrections before the start date stay allowed ----------------------------------


def test_reviews_and_corrections_before_the_start_still_work(hire, job, manager):
    ana = hire("Ana Old")
    session = work(ana, job, date(2026, 11, 24))

    review_session(
        reviewer=manager, session_id=session.pk, decision="approved", reason="Looks fine."
    )
    correction = corrections_svc.request_correction(
        actor=ana.user,
        session_id=session.pk,
        kind="clock_out",
        requested_time=at(date(2026, 11, 24), "17:00"),
        reason="Left later than the phone says.",
    )
    corrections_svc.approve_correction(actor=manager, correction_id=correction.pk)

    assert calculate_period(FIRST).lines == []
    assert calculate_period(FIRST).exclusions == []


# --- The system check ---------------------------------------------------------------------------


def test_the_check_passes_on_a_period_start():
    assert check_payroll_start_date(None) == []


@pytest.mark.parametrize("bad", [date(2026, 12, 7), date(2026, 12, 13), date(2026, 11, 23)])
def test_the_check_fails_on_a_misaligned_date(settings, bad):
    settings.PAYROLL_START_DATE = bad
    (error,) = check_payroll_start_date(None)
    assert error.id == "payroll.E001"
    assert "does not start a pay period" in error.msg
    assert "starts on" in error.msg


def test_the_check_is_registered_and_the_app_refuses_to_start(settings):
    from django.core.checks import run_checks

    settings.PAYROLL_START_DATE = date(2026, 12, 7)
    assert "payroll.E001" in [m.id for m in run_checks()]
    with pytest.raises(ImproperlyConfigured, match="does not start a pay period"):
        apps.get_app_config("payroll").ready()


def test_the_default_is_the_start_of_the_first_period():
    import importlib

    from config.settings import base

    assert date(2026, 12, 6) == importlib.reload(base).PAYROLL_START_DATE


def test_a_bad_environment_value_stops_startup(monkeypatch):
    import importlib

    from config.settings import base

    monkeypatch.setenv("PAYROLL_START_DATE", "soon")
    try:
        with pytest.raises(ImproperlyConfigured, match="YYYY-MM-DD"):
            importlib.reload(base)
    finally:
        monkeypatch.delenv("PAYROLL_START_DATE")
        importlib.reload(base)


# --- The payroll_preview command ----------------------------------------------------------------


def row_counts() -> dict[str, int]:
    return {m._meta.label: m._base_manager.count() for m in apps.get_models()}


def test_payroll_preview_ignores_sessions_before_the_start_date(hire, job):
    history(hire, job)
    ben = hire("Ben New")
    work(ben, job, date(2026, 12, 7))
    before = row_counts()
    out = StringIO()

    call_command("payroll_preview", "--period-start", "2026-12-06", "--kind", "detail", stdout=out)

    rows = list(csv.reader(io.StringIO(out.getvalue())))
    names = {r[2] for r in rows[2:] if len(r) > 2}
    assert "Ben New" in out.getvalue()
    assert "Ana Old" not in out.getvalue()
    assert "Nora NoRate" not in out.getvalue()
    assert names  # data rows exist
    assert row_counts() == before


def test_payroll_preview_refuses_a_period_before_the_start_date(hire, job):
    with pytest.raises(CommandError, match="Payroll starts with the period beginning 2026-12-06"):
        call_command("payroll_preview", "--period-start", "2026-11-22", stdout=StringIO())


def test_the_error_is_an_application_error():
    assert issubclass(PayrollPeriodBeforeStartError, ApplicationError)
