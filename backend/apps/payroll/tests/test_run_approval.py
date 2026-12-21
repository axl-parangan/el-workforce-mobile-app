"""Approval guards (F1, F2) and review warnings (F5)."""

import uuid
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from zoneinfo import ZoneInfo

import pytest

from apps.accounts.models import Role
from apps.payroll.models import PayrollRunStatus
from apps.payroll.selectors.runs import preview_period, run_summary
from apps.payroll.services import calculations, runs
from apps.payroll.services.calculations import (
    PAYABLE_WARNING_SECONDS,
    SESSION_WARNING_SECONDS,
    TRAVEL_WARNING_SECONDS,
    workday_warnings,
)
from apps.timekeeping.models import WorkSession
from apps.timekeeping.services.attendance import AttendanceEvent, record_attendance
from apps.timekeeping.services.review import review_session
from common.pay_periods import PayPeriod, period_for

pytestmark = pytest.mark.django_db

TORONTO = ZoneInfo("America/Toronto")
PERIOD = period_for(date(2026, 11, 24))  # 2026-11-22 to 2026-12-05
TUE = date(2026, 11, 24)


def at(day: date, hhmm: str) -> datetime:
    hours, minutes = map(int, hhmm.split(":"))
    return datetime(day.year, day.month, day.day, hours, minutes, tzinfo=TORONTO)


def punch(employee, job, action, when, *, lunch=None, travel=None):
    record_attendance(
        actor=employee.user,
        event=AttendanceEvent(
            event_id=uuid.uuid4(),
            action_type=action,
            job=job,
            captured_at=when,
            finish_workday=lunch is not None,
            lunch=lunch,
            travel_minutes=travel,
        ),
    )


def work(employee, job, day, start, end=None, *, lunch=None, travel=None, end_day=None):
    punch(employee, job, "clock_in", at(day, start))
    if end is not None:
        punch(employee, job, "clock_out", at(end_day or day, end), lunch=lunch, travel=travel)
    return WorkSession.objects.filter(assignment__employee=employee).order_by("-id").first()


@pytest.fixture
def manager(make_user):
    return make_user(role=Role.MANAGER)


@pytest.fixture
def job(make_job):
    return make_job(job_number="J-A")


@pytest.fixture
def hire(make_employee, make_assignment, job):
    def _hire(rate="25.00"):
        employee = make_employee(role=Role.WORKER, hourly_rate=Decimal(rate))
        make_assignment(employee=employee, job=job)
        return employee

    return _hire


@pytest.fixture
def now(monkeypatch):
    """Set the service's clock: ``now(datetime)``. Defaults to 2026-12-09 noon, Toronto."""
    current = {"value": datetime(2026, 12, 9, 12, tzinfo=TORONTO)}
    monkeypatch.setattr(runs, "now", lambda: current["value"])

    def _set(value):
        current["value"] = value

    return _set


# --- F1: a stale draft is refused ---


@pytest.fixture
def draft(hire, job, manager, now):
    employee = hire()
    first = work(employee, job, TUE, "08:00", "12:00")
    work(employee, job, TUE, "13:00", "17:00", lunch="unpaid")
    run = runs.create_draft(PERIOD, manager)
    return {"run": run, "employee": employee, "first": first}


def refused_as_stale(run, manager):
    lines_before = sorted(run.lines.values_list("pk", "session_id", "gross_pay"))
    with pytest.raises(runs.PayrollRunStaleError) as error:
        runs.approve(run, manager)
    run.refresh_from_db()
    assert run.status == PayrollRunStatus.DRAFT
    assert (run.approved_by, run.approved_at) == (None, None)
    assert sorted(run.lines.values_list("pk", "session_id", "gross_pay")) == lines_before
    return error.value


def test_a_session_rejected_after_generation_makes_the_draft_stale(draft, manager):
    review_session(
        session_id=draft["first"].pk, reviewer=manager, decision="rejected", reason="Not worked."
    )

    error = refused_as_stale(draft["run"], manager)

    assert error.code == "payroll_run_stale"
    assert error.details["removed_session_ids"] == [draft["first"].pk]


def test_a_rate_change_makes_the_draft_stale(draft, make_user):
    employee = draft["employee"]
    type(employee).objects.filter(pk=employee.pk).update(hourly_rate=Decimal("26.00"))

    error = refused_as_stale(draft["run"], make_user(role=Role.ADMIN))

    assert len(error.details["changed_session_ids"]) == 2


def test_a_newly_closed_session_makes_the_draft_stale(draft, job, manager):
    work(draft["employee"], job, date(2026, 11, 26), "08:00", "10:00")

    error = refused_as_stale(draft["run"], manager)

    assert len(error.details["added_session_ids"]) == 1


def test_a_released_held_day_makes_the_draft_stale(hire, job, manager, now):
    employee = hire()
    session = work(employee, job, TUE, "12:00")
    punch(employee, job, "clock_out", at(TUE, "08:00"))  # refused: holds the day
    punch(employee, job, "clock_out", at(TUE, "17:00"), lunch="unpaid")
    run = runs.create_draft(PERIOD, manager)
    assert run.lines.count() == 0

    review_session(session_id=session.pk, reviewer=manager, decision="approved", reason="OK")

    error = refused_as_stale(run, manager)
    assert error.details["added_session_ids"] == [session.pk]


def test_regenerate_then_approve_succeeds(draft, job, manager):
    review_session(
        session_id=draft["first"].pk, reviewer=manager, decision="rejected", reason="Not worked."
    )
    work(draft["employee"], job, date(2026, 11, 26), "08:00", "10:00")
    refused_as_stale(draft["run"], manager)

    runs.regenerate(draft["run"], manager)
    runs.approve(draft["run"], manager)

    draft["run"].refresh_from_db()
    assert draft["run"].status == PayrollRunStatus.APPROVED
    assert draft["run"].lines.count() == 2


def test_an_unchanged_draft_is_approved(draft, manager):
    assert runs.approve(draft["run"], manager).status == PayrollRunStatus.APPROVED


def test_a_session_of_another_run_does_not_make_this_draft_stale(draft, hire, job, manager):
    """Sessions after the period's end belong to a later run: not a change to this one."""
    work(draft["employee"], job, date(2026, 12, 7), "08:00", "10:00")
    assert runs.approve(draft["run"], manager).status == PayrollRunStatus.APPROVED


# --- F2: approval waits for the end of the period ---


@pytest.mark.parametrize(
    ("period", "before", "after"),
    [
        # 2026-11-22..12-05 (EST, UTC-5): from 2026-12-06 00:00 Toronto = 05:00 UTC.
        (
            PERIOD,
            datetime(2026, 12, 6, 4, 59, 59, tzinfo=UTC),
            datetime(2026, 12, 6, 5, 0, tzinfo=UTC),
        ),
        # 2026-03-01..03-14, across the spring daylight-saving change (EDT, UTC-4 at the
        # boundary): from 2026-03-15 00:00 Toronto = 04:00 UTC, not 05:00.
        (
            period_for(date(2026, 3, 8)),
            datetime(2026, 3, 15, 3, 59, 59, tzinfo=UTC),
            datetime(2026, 3, 15, 4, 0, tzinfo=UTC),
        ),
        # 2026-10-25..11-07, across the autumn change (EST again): 2026-11-08 05:00 UTC.
        (
            period_for(date(2026, 11, 1)),
            datetime(2026, 11, 8, 4, 59, 59, tzinfo=UTC),
            datetime(2026, 11, 8, 5, 0, tzinfo=UTC),
        ),
    ],
    ids=["regular", "spring-dst", "autumn-dst"],
)
def test_approval_waits_for_midnight_after_the_period(manager, now, period, before, after):
    run = runs.create_draft(period, manager)  # drafts may be created at any time

    now(before)
    with pytest.raises(runs.PayrollPeriodNotEndedError) as error:
        runs.approve(run, manager)
    assert error.value.code == "payroll_period_not_ended"
    assert error.value.details["period_end"] == period.end.isoformat()
    assert datetime.fromisoformat(error.value.details["approvable_from"]) == after
    run.refresh_from_db()
    assert run.status == PayrollRunStatus.DRAFT

    now(after)
    assert runs.approve(run, manager).status == PayrollRunStatus.APPROVED


def test_drafts_of_current_and_future_periods_can_be_created_and_regenerated(manager, now):
    current = runs.create_draft(period_for(date(2026, 12, 9)), manager)
    future = runs.create_draft(period_for(date(2027, 1, 20)), manager)
    runs.regenerate(current, manager)
    runs.regenerate(future, manager)
    for run in (current, future):
        with pytest.raises(runs.PayrollPeriodNotEndedError):
            runs.approve(run, manager)


def test_approvable_from_is_midnight_toronto():
    assert runs.approvable_from(date(2026, 12, 5)) == datetime(2026, 12, 6, tzinfo=TORONTO)


# --- F5: review warnings ---


def test_the_thresholds_are_the_approved_ones():
    assert TRAVEL_WARNING_SECONDS == 180 * 60
    assert PAYABLE_WARNING_SECONDS == 14 * 3600
    assert SESSION_WARNING_SECONDS == 16 * 3600


@pytest.mark.parametrize(
    ("travel", "payable", "sessions", "expected"),
    [
        (180 * 60, 0, [], []),
        (180 * 60 + 1, 0, [], ["travel_over_3h"]),
        (0, 14 * 3600, [], []),
        (0, 14 * 3600 + 1, [], ["payable_over_14h"]),
        (0, 0, [16 * 3600], []),
        (0, 0, [3600, 16 * 3600 + 1], ["session_over_16h"]),
        (999_999, 999_999, [999_999], ["travel_over_3h", "payable_over_14h", "session_over_16h"]),
    ],
)
def test_each_warning_fires_only_over_its_threshold(travel, payable, sessions, expected):
    assert (
        workday_warnings(
            travel_seconds=travel, payable_seconds=payable, session_elapsed_seconds=sessions
        )
        == expected
    )


def day_warnings(summary, employee):
    (row,) = [e for e in summary["employees"] if e["employee_id"] == employee.pk]
    return {day["work_date"]: day["warnings"] for day in row["days"]}


@pytest.mark.parametrize(
    ("travel_minutes", "warned"),
    [((90, 90), False), ((90, 95), True)],  # 180 minutes exactly, then 185
)
def test_travel_over_3h_on_stored_attendance(hire, job, manager, now, travel_minutes, warned):
    employee = hire()
    work(employee, job, TUE, "08:00", "10:00", travel=travel_minutes[0])
    work(employee, job, TUE, "10:00", "12:00", travel=travel_minutes[1])

    preview = preview_period(PERIOD)
    summary = run_summary(runs.create_draft(PERIOD, manager))

    expected = ["travel_over_3h"] if warned else []
    assert day_warnings(preview, employee)[TUE] == expected
    assert day_warnings(summary, employee)[TUE] == expected
    listed = [w for w in summary["warnings"] if w["employee_id"] == employee.pk]
    assert listed == ([{**listed[0], "warnings": expected}] if warned else [])


@pytest.mark.parametrize(("end", "warned"), [("20:00", False), ("20:01", True)])
def test_payable_over_14h_on_stored_attendance(hire, job, manager, now, end, warned):
    employee = hire()
    work(employee, job, TUE, "06:00", end)  # 14 h exactly, then 14 h 01 min; no lunch rule

    summary = run_summary(runs.create_draft(PERIOD, manager))

    assert day_warnings(summary, employee)[TUE] == (["payable_over_14h"] if warned else [])


@pytest.mark.parametrize(("end", "warned"), [("22:00", False), ("22:01", True)])
def test_session_over_16h_on_stored_attendance(hire, job, manager, now, end, warned):
    employee = hire()
    work(employee, job, TUE, "06:00", end, lunch="unpaid")  # 16 h elapsed, 15.5 h payable

    summary = run_summary(runs.create_draft(PERIOD, manager))

    expected = ["payable_over_14h"] + (["session_over_16h"] if warned else [])
    assert day_warnings(summary, employee)[TUE] == expected


def test_warnings_never_change_pay(hire, job, manager, now):
    employee = hire()
    work(employee, job, TUE, "06:00", "23:00", travel=240)  # every warning

    summary = run_summary(runs.create_draft(PERIOD, manager))

    (row,) = summary["employees"]
    assert row["days"][0]["warnings"] == [
        "travel_over_3h",
        "payable_over_14h",
        "session_over_16h",
    ]
    assert row["payable_seconds"] == 17 * 3600 + 240 * 60
    assert row["final_amount"] == Decimal("525.00")  # 21 h x 25.00
    assert calculations.WARNING_TRAVEL_OVER_3H in summary["warnings"][0]["warnings"]


def test_a_period_object_must_be_aligned():
    with pytest.raises(ValueError, match="not a pay period"):
        PayPeriod(date(2026, 11, 23), date(2026, 11, 23) + timedelta(days=13))
