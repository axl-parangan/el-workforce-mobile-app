# ruff: noqa: F811  (fixtures are imported from the timekeeping lunch tests)
"""Every reader of the lunch choice (ADR 013, lunch addendum), one test per row of the readers
table: each proves it uses the effective lunch, or deliberately the recorded one.

Plus the guard: nothing else may read ``WorkdayClosure``.
"""

import ast
import csv
import io
from datetime import date
from decimal import Decimal
from io import StringIO
from pathlib import Path

import pytest
from django.core.management import call_command

from apps.payroll.selectors.export import DETAIL_COLUMNS, TIMELOG_COLUMNS, run_csv
from apps.payroll.selectors.runs import (
    calculate_period,
    lunch_shortfall_days,
    preview_period,
    run_summary,
)
from apps.payroll.selectors.workdays import workday
from apps.payroll.services import runs
from apps.timekeeping.selectors.attendance import effective_workday_lunch
from apps.timekeeping.services.attendance import AttendanceEvent, record_attendance
from apps.timekeeping.services.workdays import blocks_clock_in, closure_for
from apps.timekeeping.tests.test_lunch_corrections import (  # noqa: F401
    DAY,
    PERIOD,
    REASON,
    approve,
    ask,
    at,
    finished,
    job,
    payroll_clock,
    people,
    punch,
    work,
)

pytestmark = pytest.mark.django_db


def lines_by_session(period=PERIOD):
    return {line.session_id: line for line in calculate_period(period).lines}


# --- Row: the payroll workday selector ------------------------------------------------------------


def test_the_payroll_workday_selector_uses_the_effective_lunch(people, job):
    worker, manager = people["worker"], people["manager"]
    finished(worker, job, "unpaid")
    assert workday(worker, DAY).lunch == "unpaid"

    approve(manager, ask(worker, "paid"))

    day = workday(worker, DAY)
    assert (day.lunch, day.hours.lunch_deduction_seconds) == ("paid", 0)


# --- Row: calculate_period (the lunch and the finishing session) ----------------------------------


def test_calculate_period_uses_the_effective_lunch_and_keeps_the_closures_finishing_session(
    people, job
):
    worker, manager = people["worker"], people["manager"]
    first = work(worker, job, "08:00", "12:00")
    final = work(worker, job, "13:00", "13:20", finish_workday=True, lunch="paid")  # closure's
    assert {line.hours.lunch_deduction_seconds for line in calculate_period(PERIOD).lines} == {0}

    approve(manager, ask(worker, "unpaid"))

    lines = lines_by_session()
    # R7 with the closure's session as the finishing one: it takes what it can (20 min).
    assert lines[final.pk].hours.lunch_deduction_seconds == 1200
    assert lines[first.pk].hours.lunch_deduction_seconds == 600


def test_calculate_period_takes_the_correction_session_as_the_finisher_when_never_finished(
    people, job
):
    worker, manager = people["worker"], people["manager"]
    first = work(worker, job, "08:00", "12:00")
    last = work(worker, job, "13:00", "17:00")  # the carrying session: 4 h, takes all 30 min
    approve(manager, ask(worker, "unpaid"))

    lines = lines_by_session()
    assert lines[last.pk].hours.lunch_deduction_seconds == 1800
    assert lines[first.pk].hours.lunch_deduction_seconds == 0


# --- Row: lunch_shortfall_days --------------------------------------------------------------------


def test_the_shortfall_check_treats_an_effective_unpaid_lunch_as_unpaid(people, job):
    worker, manager = people["worker"], people["manager"]
    session = work(worker, job, "08:00", "12:00")  # never finished: no lunch
    draft = runs.create_draft(PERIOD, manager.user)  # its line carries no lunch
    key = (worker.pk, DAY)
    assert lunch_shortfall_days({key}) == set()  # nothing was due

    approve(manager, ask(worker, "unpaid"))  # allowed on a draft; the stored line is now short

    assert lunch_shortfall_days({key}) == {key}
    assert draft.lines.get().session_id == session.pk
    runs.regenerate(draft, manager.user)  # the lines catch up
    assert lunch_shortfall_days({key}) == set()


# --- Rows: readiness, job view, run summary -------------------------------------------------------


def readiness(period="2026-11-22"):
    out = StringIO()
    status = 0
    try:
        call_command("payroll_readiness", "--period-start", period, stdout=out)
    except SystemExit as exit_:
        status = exit_.code
    return out.getvalue(), status


def test_readiness_lists_a_pending_lunch_correction_and_then_the_effective_figures(people, job):
    worker, manager = people["worker"], people["manager"]
    finished(worker, job, "unpaid")
    correction = ask(worker, "paid")

    text, status = readiness()
    assert "pending correction: Wendy Worker · 2026-11-24 · lunch" in text
    assert status == 1

    approve(manager, correction)
    text, status = readiness()
    assert "pending correction" not in text
    assert "Wendy Worker: 8.50 h · 170.00" in text  # paid lunch: nothing deducted
    assert status == 0


def test_the_job_view_and_the_run_summary_show_the_effective_lunch(people, job):
    worker, manager = people["worker"], people["manager"]
    finished(worker, job, "unpaid")
    approve(manager, ask(worker, "paid"))

    preview = preview_period(PERIOD)
    run = runs.create_draft(PERIOD, manager.user)

    for summary in (preview, run_summary(run)):
        assert summary["totals"]["lunch_deduction_seconds"] == 0
        assert summary["totals"]["payable_seconds"] == int(8.5 * 3600)
        (group,) = summary["jobs"]
        (session,) = group["employees"][0]["days"][0]["sessions"]
        assert session["lunch_deduction_seconds"] == 0
        assert session["corrected"] is True  # the carrying session


# --- Rows: the detail and TIME LOG CSVs -----------------------------------------------------------


def two_sessions_with_a_lunch_correction(people, job):
    worker, manager = people["worker"], people["manager"]
    first = work(worker, job, "08:00", "11:00")
    last = work(worker, job, "12:00", "16:00")
    approve(manager, ask(worker, "unpaid"))
    return first, last, runs.create_draft(PERIOD, manager.user)


def test_the_detail_csv_shows_the_effective_lunch_and_corrected_on_the_carrying_session(
    people, job
):
    _first, _last, run = two_sessions_with_a_lunch_correction(people, job)

    rows = list(csv.reader(io.StringIO(run_csv(run, "detail")[1])))
    by_start = {dict(zip(DETAIL_COLUMNS, r, strict=True))["clock_in"][11:16]: r for r in rows[2:]}
    early = dict(zip(DETAIL_COLUMNS, by_start["08:00"], strict=True))
    late = dict(zip(DETAIL_COLUMNS, by_start["12:00"], strict=True))

    assert (late["lunch_deducted_hours"], late["corrected"]) == ("0.5000", "true")
    assert (early["lunch_deducted_hours"], early["corrected"]) == ("0.0000", "false")


def test_the_time_log_shows_the_effective_lunch_and_corrected_on_the_carrying_session(people, job):
    first, last, run = two_sessions_with_a_lunch_correction(people, job)

    rows = list(csv.reader(io.StringIO(run_csv(run, "timelog")[1])))
    by_id = {dict(zip(TIMELOG_COLUMNS, r, strict=True))["Session ID"]: r for r in rows[1:]}
    carrying = dict(zip(TIMELOG_COLUMNS, by_id[str(last.pk)], strict=True))
    other = dict(zip(TIMELOG_COLUMNS, by_id[str(first.pk)], strict=True))

    assert (carrying["Lunch Deducted"], carrying["Work Hours"], carrying["Corrected"]) == (
        "0.50",
        "3.50",
        "true",
    )
    assert (other["Lunch Deducted"], other["Corrected"]) == ("0.00", "false")


# --- Rows left on the recorded choice, deliberately -----------------------------------------------


def test_the_finishing_clock_outs_own_record_and_retry_stay_on_the_recorded_choice(people, job):
    from uuid import uuid4

    from apps.timekeeping.api.serializers import item_result_data

    worker, manager = people["worker"], people["manager"]
    event_id = uuid4()
    first = punch(worker, job, "clock_in", "08:00")
    assert first.replayed is False
    out = record_attendance(
        actor=worker.user,
        event=AttendanceEvent(
            event_id=event_id,
            action_type="clock_out",
            job=job,
            captured_at=at("16:30"),
            finish_workday=True,
            lunch="unpaid",
        ),
    )
    approve(manager, ask(worker, "paid"))
    assert effective_workday_lunch(worker.pk, DAY) == "paid"

    # The retry of the same event is the same request: it replays, whatever was corrected since.
    again = record_attendance(
        actor=worker.user,
        event=AttendanceEvent(
            event_id=event_id,
            action_type="clock_out",
            job=job,
            captured_at=at("16:30"),
            finish_workday=True,
            lunch="unpaid",
        ),
    )
    assert again.replayed is True
    item = out.batch.items.get()
    assert item_result_data(item)["workday"]["lunch"] == "unpaid"  # what that request recorded
    closure = closure_for(worker, DAY)
    assert closure.lunch == "unpaid"
    assert blocks_clock_in(closure, at("17:00")) is True  # still finished


# --- A payroll run in a draft: stale, regenerate, approve (the lunch moved) -----------------------


def test_a_draft_run_goes_stale_on_an_approved_lunch_correction_then_regenerates(people, job):
    worker, manager = people["worker"], people["manager"]
    finished(worker, job, "unpaid")
    draft = runs.create_draft(PERIOD, manager.user)
    assert draft.lines.get().gross_pay == Decimal("160.00")  # 8 h x 20

    approve(manager, ask(worker, "paid"))
    with pytest.raises(runs.PayrollRunStaleError):
        runs.approve(draft, manager.user)

    runs.regenerate(draft, manager.user)
    approved = runs.approve(draft, manager.user)

    (line,) = approved.lines.all()
    assert (line.lunch_deduction_seconds, line.gross_pay) == (0, Decimal("170.00"))  # moved
    assert run_summary(approved)["totals"]["lunch_deduction_seconds"] == 0


# --- The guard: nothing else reads WorkdayClosure -------------------------------------------------


APPS = Path(__file__).resolve().parents[2]  # backend/apps
FORBIDDEN = {"WorkdayClosure", "closure_for", "workday_closure"}

#: Where the recorded closure may be read, and why. A new entry needs a reason: pay must come
#: from the effective lunch (``with_effective_lunch``), never from the closure.
ALLOWED = {
    "timekeeping/selectors/attendance.py": {  # the one place the effective lunch is worked out
        "WorkdayClosure",
        "workday_closure",
    },
    "timekeeping/services/workdays.py": {"WorkdayClosure"},  # finishing the day, and its blocks
    "timekeeping/services/sessions.py": {"closure_for"},  # blocks_clock_in
    "timekeeping/services/attendance.py": {"workday_closure"},  # idempotent retry (raw)
    "timekeeping/api/views.py": {"closure_for"},  # status: is today finished
    "timekeeping/api/serializers.py": {"workday_closure"},  # the finishing request's own result
}


def closure_usage() -> dict[str, set[str]]:
    found: dict[str, set[str]] = {}
    for path in sorted(APPS.rglob("*.py")):
        relative = path.relative_to(APPS).as_posix()
        if "/tests/" in f"/{relative}" or "/migrations/" in f"/{relative}":
            continue
        if relative.startswith("timekeeping/models/"):
            continue
        tree = ast.parse(path.read_text())
        names = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Name) and node.id in FORBIDDEN:
                names.add(node.id)
            elif isinstance(node, ast.Attribute) and node.attr in FORBIDDEN:
                names.add(node.attr)
            elif isinstance(node, ast.ImportFrom):
                names.update(a.name for a in node.names if a.name in FORBIDDEN)
            elif isinstance(node, ast.Constant) and node.value in FORBIDDEN:
                names.add(node.value)  # select_related("workday_closure")
        if names:
            found[relative] = names
    return found


def test_nothing_else_reads_the_workday_closure():
    assert closure_usage() == ALLOWED


def test_nothing_reads_a_closures_lunch_for_pay():
    """``closure.lunch`` / ``closure["lunch"]`` only appears where the raw record is wanted."""
    raw_readers = set()
    for path in sorted(APPS.rglob("*.py")):
        relative = path.relative_to(APPS).as_posix()
        if "/tests/" in f"/{relative}" or "/migrations/" in f"/{relative}":
            continue
        for node in ast.walk(ast.parse(path.read_text())):
            if (
                isinstance(node, ast.Attribute)
                and node.attr == "lunch"
                and isinstance(node.value, ast.Name)
                and "closure" in node.value.id
            ):
                raw_readers.add(relative)
    assert raw_readers == {
        "timekeeping/services/attendance.py",  # idempotent retry
        "timekeeping/api/serializers.py",  # the finishing request's own result
    }
    assert not any(r.startswith("payroll/") for r in raw_readers)
    assert isinstance(date(2026, 1, 1), date)
