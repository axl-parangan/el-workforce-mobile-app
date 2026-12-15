"""The read-only payroll_readiness command (CP-6b)."""

import uuid
from datetime import date, datetime
from decimal import Decimal
from io import StringIO
from zoneinfo import ZoneInfo

import pytest
from django.apps import apps
from django.core.management import call_command
from django.core.management.base import CommandError
from django.utils import timezone

from apps.accounts.models import Role
from apps.timekeeping.models import WorkSession
from apps.timekeeping.services import corrections as corrections_svc
from apps.timekeeping.services.attendance import AttendanceEvent, record_attendance
from apps.timekeeping.services.review import review_session
from common.pay_periods import period_for

pytestmark = pytest.mark.django_db

TORONTO = ZoneInfo("America/Toronto")
START = date(2026, 12, 6)
PERIOD = period_for(START)  # 2026-12-06 .. 2026-12-19
MON = date(2026, 12, 7)
TUE = date(2026, 12, 8)


@pytest.fixture(autouse=True)
def start_date(settings):
    settings.PAYROLL_START_DATE = START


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


def punch(employee, job, action, day, hhmm, **extra):
    record_attendance(
        actor=employee.user,
        event=AttendanceEvent(
            event_id=uuid.uuid4(),
            action_type=action,
            job=job,
            captured_at=at(day, hhmm),
            **extra,
        ),
    )


def work(employee, job, day, start="08:00", end="16:00", **finish):
    punch(employee, job, "clock_in", day, start)
    if end is not None:
        punch(employee, job, "clock_out", day, end, **finish)
    return WorkSession.objects.filter(assignment__employee=employee).order_by("-id").first()


def run(*args) -> tuple[str, int]:
    """The report and the exit status (0 READY, 1 NOT READY)."""
    out = StringIO()
    try:
        call_command("payroll_readiness", "--period-start", "2026-12-06", *args, stdout=out)
    except SystemExit as exit_:
        return out.getvalue(), exit_.code
    return out.getvalue(), 0


def report(*args) -> str:
    return run(*args)[0]


def row_counts() -> dict[str, int]:
    return {m._meta.label: m._base_manager.count() for m in apps.get_models()}


# --- READY ------------------------------------------------------------------------------------


def test_a_clean_period_is_ready_with_figures_and_totals(hire, job):
    ana = hire("Ana Crew")
    ben = hire("Ben Crew", rate="25.00")
    work(ana, job, MON)  # 8 h x 20.00
    work(
        ben, job, MON, "07:00", "15:30", finish_workday=True, lunch="unpaid"
    )  # 8 h x 25.00 after lunch

    text = report()

    assert text.splitlines()[0] == "Payroll readiness: period 2026-12-06 to 2026-12-19"
    assert "Employees with sessions but no hourly rate: none" in text
    assert "Open sessions: none" in text
    assert "Pending corrections and days held back by a refused clock-out: none" in text
    assert "Days with review warnings (information only): none" in text
    assert "  Ana Crew: 8.00 h · 160.00" in text
    assert "  Ben Crew: 8.00 h · 200.00" in text
    assert "Totals: 2 employees · 16.00 payable hours · gross 360.00" in text
    assert text.rstrip().endswith("\nREADY")
    assert "NOT READY" not in text


def test_an_empty_period_is_ready(hire):
    text = report()
    assert "Totals: 0 employees · 0.00 payable hours · gross 0.00" in text
    assert text.rstrip().endswith("\nREADY")


# --- NOT READY, one cause at a time --------------------------------------------------------------


def test_an_employee_without_a_rate_blocks(hire, job):
    nora = hire("Nora NoRate", rate="0.00")
    work(nora, job, MON)
    hire("Idle Zero", rate="0.00")  # no sessions: not listed

    text = report()

    assert "Employees with sessions but no hourly rate: 1\n  Nora NoRate\n" in text
    assert "Idle Zero" not in text
    assert text.rstrip().endswith("NOT READY")


def test_an_open_session_blocks_and_says_how_long_it_has_been_open(hire, job, monkeypatch):
    olga = hire("Olga Open")
    work(olga, job, MON, end=None)
    monkeypatch.setattr(timezone, "now", lambda: at(date(2026, 12, 9), "10:30"))

    text = report()

    assert "Open sessions: 1\n  Olga Open · J-1 · 2026-12-07 · open for 2 d 2 h\n" in text
    assert text.rstrip().endswith("NOT READY")


def test_an_open_session_shows_hours_and_minutes_when_recent(hire, job, monkeypatch):
    olga = hire("Olga Open")
    work(olga, job, MON, end=None)
    monkeypatch.setattr(timezone, "now", lambda: at(MON, "10:05"))
    assert "open for 2 h 05 min" in report()


def test_a_pending_correction_blocks(hire, job):
    ana = hire("Ana Crew")
    session = work(ana, job, MON)
    corrections_svc.request_correction(
        actor=ana.user,
        session_id=session.pk,
        kind="clock_out",
        requested_time=at(MON, "17:00"),
        reason="Stayed later than the phone says.",
    )

    text = report()

    assert "Pending corrections and days held back by a refused clock-out: 1" in text
    assert "  pending correction: Ana Crew · 2026-12-07 · clock_out" in text
    assert text.rstrip().endswith("NOT READY")


def test_a_day_held_back_by_a_refused_clock_out_blocks_until_it_is_reviewed(hire, job, manager):
    ana = hire("Ana Crew")
    session = work(ana, job, MON, "12:00", end=None)
    punch(ana, job, "clock_out", MON, "08:00")  # before the clock-in: refused, flagged
    punch(ana, job, "clock_out", MON, "17:00")
    session.refresh_from_db()
    assert "clock_out_rejected" in session.exception_flags

    held = report()

    assert "Pending corrections and days held back by a refused clock-out: 1" in held
    assert "  refused clock-out not reviewed: Ana Crew · 2026-12-07" in held
    assert "Open sessions: none" in held
    assert held.rstrip().endswith("NOT READY")

    review_session(reviewer=manager, session_id=session.pk, decision="approved", reason="Checked.")
    released = report()
    assert "refused clock-out not reviewed" not in released
    assert released.rstrip().endswith("\nREADY")


# --- Warnings and figures never block ------------------------------------------------------------


def test_review_warnings_are_listed_but_do_not_block(hire, job):
    ana = hire("Ana Crew")
    work(ana, job, MON, "05:00", "20:00", travel_minutes=200)  # 15 h, 200 min of travel

    text = report()

    assert "Days with review warnings (information only): 1" in text
    line = next(ln for ln in text.splitlines() if ln.startswith("  Ana Crew · 2026-12-07"))
    assert "travel over 3 hours" in line
    assert "payable time over 14 hours" in line
    assert "a session over 16 hours" not in line
    assert text.rstrip().endswith("\nREADY")


def test_only_attendance_from_the_start_date_is_looked_at(hire, job):
    old = hire("Old Open", rate="0.00")
    work(old, job, date(2026, 12, 3), end=None)  # open and unrated, but before the start
    ben = hire("Ben Crew")
    work(ben, job, START)  # the start date itself counts

    text = report()

    assert "Old Open" not in text
    assert "Ben Crew: 8.00 h" in text
    assert text.rstrip().endswith("\nREADY")


def test_rejected_sessions_do_not_count_as_sessions_of_an_unrated_employee(hire, job, manager):
    nora = hire("Nora NoRate", rate="0.00")
    session = work(nora, job, MON)
    review_session(
        reviewer=manager, session_id=session.pk, decision="rejected", reason="Wrong job."
    )

    assert "Nora NoRate" not in report()


# --- It changes nothing --------------------------------------------------------------------------


def test_it_changes_nothing(hire, job):
    nora = hire("Nora NoRate", rate="0.00")
    work(nora, job, MON)
    olga = hire("Olga Open")
    work(olga, job, MON, end=None)
    ana = hire("Ana Crew")
    session = work(ana, job, TUE)
    corrections_svc.request_correction(
        actor=ana.user,
        session_id=session.pk,
        kind="clock_out",
        requested_time=at(TUE, "17:00"),
        reason="Stayed later than the phone says.",
    )
    before = row_counts()

    text = report()

    assert text.rstrip().endswith("NOT READY")
    assert row_counts() == before
    assert before["payroll.PayrollRun"] == 0
    assert before["payroll.PayrollLine"] == 0


# --- Input --------------------------------------------------------------------------------------


def test_it_validates_its_input():
    with pytest.raises(CommandError, match="does not start a pay period"):
        call_command("payroll_readiness", "--period-start", "2026-12-07", stdout=StringIO())
    with pytest.raises(CommandError, match="YYYY-MM-DD"):
        call_command("payroll_readiness", "--period-start", "soon", stdout=StringIO())
    with pytest.raises(CommandError, match="Payroll starts with the period beginning 2026-12-06"):
        call_command("payroll_readiness", "--period-start", "2026-11-22", stdout=StringIO())


# --- Exit status --------------------------------------------------------------------------------


def test_it_exits_0_when_ready(hire, job):
    work(hire("Ana Crew"), job, MON)
    text, status = run()
    assert text.rstrip().endswith("\nREADY")
    assert status == 0


def test_an_empty_period_exits_0():
    assert run()[1] == 0


@pytest.mark.parametrize("cause", ["no_rate", "open", "pending_correction"])
def test_it_exits_1_when_not_ready_and_still_writes_the_report(hire, job, cause):
    ana = hire("Ana Crew", rate="0.00" if cause == "no_rate" else "20.00")
    session = work(ana, job, MON, end=None if cause == "open" else "16:00")
    if cause == "pending_correction":
        corrections_svc.request_correction(
            actor=ana.user,
            session_id=session.pk,
            kind="clock_out",
            requested_time=at(MON, "17:00"),
            reason="Stayed later than the phone says.",
        )

    text, status = run()

    assert status == 1
    assert text.rstrip().endswith("NOT READY")
    assert "Payroll readiness: period 2026-12-06 to 2026-12-19" in text


def test_it_exits_1_for_a_refused_clock_out(hire, job):
    ana = hire("Ana Crew")
    work(ana, job, MON, "12:00", end=None)
    punch(ana, job, "clock_out", MON, "08:00")
    punch(ana, job, "clock_out", MON, "17:00")
    assert run()[1] == 1


def test_warnings_alone_exit_0(hire, job):
    work(hire("Ana Crew"), job, MON, "05:00", "20:00", travel_minutes=200)
    text, status = run()
    assert "Days with review warnings (information only): 1" in text
    assert status == 0


def test_as_a_process_the_exit_status_is_the_commands(hire, job):
    """Through ``run_from_argv``, as ``manage.py`` calls it."""
    from django.core.management import load_command_class

    hire("Nora NoRate", rate="0.00")
    work(apps.get_model("workforce", "Employee").objects.get(name="Nora NoRate"), job, MON)
    command = load_command_class("apps.payroll", "payroll_readiness")
    with pytest.raises(SystemExit) as exit_:
        command.run_from_argv(["manage.py", "payroll_readiness", "--period-start", "2026-12-06"])
    assert exit_.value.code == 1
