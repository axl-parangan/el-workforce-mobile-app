"""Go-live fixes (G3): a draft lists days that became incomplete after it was made, the
readiness report reads an existing run, and the lunch_not_fully_deducted warning."""

import csv
import io
import uuid
from datetime import date, datetime
from decimal import Decimal
from io import StringIO
from zoneinfo import ZoneInfo

import pytest
from django.core.management import call_command

from apps.accounts.models import Role
from apps.payroll.selectors.export import DETAIL_COLUMNS, run_csv
from apps.payroll.selectors.runs import calculate_period, preview_period, run_summary
from apps.payroll.services import runs
from apps.timekeeping.services import corrections as corrections_svc
from apps.timekeeping.services.attendance import AttendanceEvent, record_attendance
from common.pay_periods import period_for

pytestmark = pytest.mark.django_db

TORONTO = ZoneInfo("America/Toronto")
DAY = date(2026, 11, 24)
PERIOD = period_for(DAY)  # 2026-11-22 .. 2026-12-05
NEXT = PERIOD.next()  # 2026-12-06 .. 2026-12-19
REASON = "Stayed later than the phone says."


@pytest.fixture(autouse=True)
def clock(monkeypatch):
    monkeypatch.setattr(runs, "now", lambda: datetime(2026, 12, 20, 12, tzinfo=TORONTO))


def at(hhmm, day=DAY):
    hours, minutes = map(int, hhmm.split(":"))
    return datetime(day.year, day.month, day.day, hours, minutes, tzinfo=TORONTO)


@pytest.fixture
def manager(make_user):
    return make_user(role=Role.MANAGER)


@pytest.fixture
def ana(make_employee, make_assignment, make_job):
    employee = make_employee(role=Role.WORKER, name="Ana Crew", hourly_rate=Decimal("20.00"))
    make_assignment(employee=employee, job=make_job(job_number="J-1"))
    return employee


def punch(employee, action, hhmm, **extra):
    job = employee.job_assignments.first().job
    record_attendance(
        actor=employee.user,
        event=AttendanceEvent(
            event_id=uuid.uuid4(), action_type=action, job=job, captured_at=at(hhmm), **extra
        ),
    )


def work(employee, start, end, **finish):
    punch(employee, "clock_in", start)
    punch(employee, "clock_out", end, **finish)
    return employee.job_assignments.first().work_sessions.order_by("-id").first()


# --- A draft lists days that became incomplete after it was generated ------------------------


def test_a_draft_lists_a_day_held_back_by_a_correction_requested_after_it_was_made(ana, manager):
    session = work(ana, "08:00", "12:00")
    draft = runs.create_draft(PERIOD, manager)
    assert run_summary(draft)["excluded"] == []

    corrections_svc.request_correction(
        actor=ana.user,
        session_id=session.pk,
        kind="clock_out",
        requested_time=at("13:00"),
        reason=REASON,
    )

    excluded = run_summary(draft)["excluded"]
    assert [(e["employee_name"], e["work_date"], e["incomplete_reasons"]) for e in excluded] == [
        ("Ana Crew", DAY, ["correction_pending"])
    ]
    # The draft's stored lines are unchanged: it is stale, and says so on approval.
    with pytest.raises(runs.PayrollRunStaleError):
        runs.approve(draft, manager)


def test_a_draft_with_nothing_wrong_still_lists_nothing(ana, manager):
    work(ana, "08:00", "12:00")
    draft = runs.create_draft(PERIOD, manager)
    assert run_summary(draft)["excluded"] == []
    assert run_summary(draft)["totals"]["payable_seconds"] == 4 * 3600


# --- The lunch_not_fully_deducted warning ---------------------------------------------------


@pytest.fixture
def capped(ana, manager):
    """S1 (5 h) is paid in an approved run, without lunch. A late-synced S2 (20 min) then
    finishes the same day with an unpaid lunch: 30 min is due, only 20 can come off S2."""
    work(ana, "08:00", "13:00")
    runs.approve(runs.create_draft(PERIOD, manager), manager)
    late = work(ana, "14:00", "14:20", finish_workday=True, lunch="unpaid")
    return late


def warnings_of(summary):
    return {(w["employee_name"], w["work_date"]): w["warnings"] for w in summary["warnings"]}


def test_the_capped_case_warns_in_the_plan_the_preview_and_the_stored_run(capped, manager):
    plan = calculate_period(NEXT)
    (line,) = plan.lines
    assert (line.hours.lunch_deduction_seconds, line.lunch_shortfall_seconds) == (1200, 600)
    assert line.is_prior_period

    preview = preview_period(NEXT)
    assert warnings_of(preview) == {("Ana Crew", DAY): ["lunch_not_fully_deducted"]}

    draft = runs.create_draft(NEXT, manager)
    assert warnings_of(run_summary(draft)) == warnings_of(preview)  # the stored lines agree
    day = run_summary(draft)["employees"][0]["days"][0]
    assert day["warnings"] == ["lunch_not_fully_deducted"]


def test_the_warning_stays_on_an_approved_run_and_never_changes_pay(capped, manager):
    before = preview_period(NEXT)["totals"]
    draft = runs.create_draft(NEXT, manager)
    approved = runs.approve(draft, manager)
    summary = run_summary(approved)

    assert warnings_of(summary) == {("Ana Crew", DAY): ["lunch_not_fully_deducted"]}
    assert summary["totals"] == before
    assert summary["totals"]["lunch_deduction_seconds"] == 1200  # what was deducted, not 1800


def test_the_detail_csv_has_it_in_the_warnings_column(capped, manager):
    draft = runs.create_draft(NEXT, manager)
    rows = list(csv.reader(io.StringIO(run_csv(draft, "detail")[1])))
    assert dict(zip(DETAIL_COLUMNS, rows[2], strict=True))["warnings"] == "lunch_not_fully_deducted"


def test_the_detail_csv_preview_has_it_too(capped):
    from apps.payroll.selectors.export import preview_csv

    rows = list(csv.reader(io.StringIO(preview_csv(NEXT, "detail"))))
    assert dict(zip(DETAIL_COLUMNS, rows[2], strict=True))["warnings"] == "lunch_not_fully_deducted"


def test_a_normal_unpaid_lunch_day_has_no_warning(ana, manager):
    work(ana, "08:00", "16:30", finish_workday=True, lunch="unpaid")
    assert preview_period(PERIOD)["warnings"] == []
    draft = runs.create_draft(PERIOD, manager)
    assert run_summary(draft)["warnings"] == []
    assert run_summary(draft)["totals"]["lunch_deduction_seconds"] == 1800


def test_a_paid_lunch_day_has_no_warning(ana, manager):
    work(ana, "08:00", "16:30", finish_workday=True, lunch="paid")
    assert preview_period(PERIOD)["warnings"] == []


# --- payroll_readiness reads an existing run -----------------------------------------------------


def readiness(period="2026-11-22"):
    out = StringIO()
    status = 0
    try:
        call_command("payroll_readiness", "--period-start", period, stdout=out)
    except SystemExit as exit_:
        status = exit_.code
    return out.getvalue(), status


def test_without_a_run_the_report_uses_the_preview(ana):
    work(ana, "08:00", "16:00")
    text, status = readiness()
    assert "A payroll run already exists" not in text
    assert "Ana Crew: 8.00 h" in text
    assert status == 0


def test_with_a_draft_the_report_names_it_and_summarises_its_lines(ana, manager):
    work(ana, "08:00", "16:00")
    draft = runs.create_draft(PERIOD, manager)

    text, status = readiness()

    assert f"A payroll run already exists for this period: #{draft.pk} (draft)." in text
    assert "Ana Crew: 8.00 h · 160.00" in text  # the draft's lines, not an empty preview
    assert "Totals: 1 employees · 8.00 payable hours · gross 160.00" in text
    assert status == 0


def test_with_an_approved_run_it_names_the_status(ana, manager):
    work(ana, "08:00", "16:00")
    approved = runs.approve(runs.create_draft(PERIOD, manager), manager)

    text, _status = readiness()

    assert f"#{approved.pk} (approved)" in text
    assert "Ana Crew: 8.00 h · 160.00" in text


def test_a_cancelled_run_is_ignored(ana, manager):
    work(ana, "08:00", "16:00")
    runs.cancel(runs.create_draft(PERIOD, manager), manager)
    text, _status = readiness()
    assert "A payroll run already exists" not in text
    assert "Ana Crew: 8.00 h" in text


def test_a_correction_requested_after_the_draft_blocks_and_is_listed(ana, manager):
    session = work(ana, "08:00", "12:00")
    runs.create_draft(PERIOD, manager)
    corrections_svc.request_correction(
        actor=ana.user,
        session_id=session.pk,
        kind="clock_out",
        requested_time=at("13:00"),
        reason=REASON,
    )

    text, status = readiness()

    assert "pending correction: Ana Crew · 2026-11-24 · clock_out" in text
    assert status == 1


def test_the_report_shows_the_lunch_warning(capped):
    text, _status = readiness("2026-12-06")
    assert "unpaid lunch not fully deducted" in text
