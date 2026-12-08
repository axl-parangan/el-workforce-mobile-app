"""Payroll runs (CP-3a): the hand-calculated scenarios, the lifecycle, guards and queries.

Attendance is recorded through the real ``record_attendance`` service (with
travel and the finishing lunch), and reviews through ``review_session``, so
the lines are built from exactly what production stores.

Period under test: 2026-11-22 to 2026-12-05 (anchor 2026-11-22, CB19).
"""

import threading
import uuid
from datetime import date, datetime
from decimal import Decimal
from zoneinfo import ZoneInfo

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext

from apps.accounts.models import Role
from apps.clients.models import Client
from apps.payroll.models import (
    PayrollLine,
    PayrollLockedError,
    PayrollRun,
    PayrollRunStatus,
)
from apps.payroll.selectors.runs import preview_period, run_summary
from apps.payroll.services import runs
from apps.payroll.services.calculations import day_hours_paid
from apps.timekeeping.models import WorkSession
from apps.timekeeping.services.attendance import AttendanceEvent, record_attendance
from apps.timekeeping.services.review import review_session
from common.pay_periods import period_for

pytestmark = pytest.mark.django_db

TORONTO = ZoneInfo("America/Toronto")
PERIOD = period_for(date(2026, 11, 24))  # 2026-11-22 to 2026-12-05
NEXT = PERIOD.next()  # 2026-12-06 to 2026-12-19
TUE = date(2026, 11, 24)
WED = date(2026, 11, 25)
PRIOR = date(2026, 11, 18)  # in the previous period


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


def work(employee, job, day, start, end=None, *, lunch=None, travel=None) -> WorkSession:
    """Clock in at ``start``; clock out at ``end`` (if given) with travel and lunch."""
    punch(employee, job, "clock_in", at(day, start))
    if end is not None:
        punch(employee, job, "clock_out", at(day, end), lunch=lunch, travel=travel)
    return WorkSession.objects.filter(assignment__employee=employee).order_by("-id").first()


@pytest.fixture(autouse=True)
def after_the_period(monkeypatch):
    """Approval needs the period to be over (F2): pin "now" to 2026-12-09, Toronto."""
    monkeypatch.setattr(runs, "now", lambda: datetime(2026, 12, 9, 12, tzinfo=TORONTO))


@pytest.fixture
def manager(make_user):
    return make_user(role=Role.MANAGER)


@pytest.fixture
def jobs(make_job):
    acme = Client.objects.create(name="Acme Construction")
    return {"A": make_job(job_number="J-A", client=acme), "B": make_job(job_number="J-B")}


@pytest.fixture
def hire(make_employee, make_assignment, jobs):
    def _hire(rate="25.00", name=None, **fields):
        employee = make_employee(
            role=Role.WORKER, hourly_rate=Decimal(rate), name=name or f"E{uuid.uuid4().hex[:6]}"
        )
        for job in jobs.values():
            make_assignment(employee=employee, job=job)
        return employee

    return _hire


def lines_of(employee):
    return list(
        PayrollLine.objects.filter(session__assignment__employee=employee).order_by(
            "work_date", "session__id"
        )
    )


def values(line):
    return (
        line.elapsed_seconds,
        line.lunch_deduction_seconds,
        line.travel_seconds,
        line.payable_seconds,
        line.hours_paid,
        line.gross_pay,
    )


# --- The hand-calculated scenario table ------------------------------------------------------
#
# Each case: the rate, the attendance (day, job, start, end, travel minutes, lunch on the
# finishing clock-out, rejected?), and the expected lines in clock-in order:
# (elapsed s, lunch s, travel s, payable s, hours_paid, gross). Gross = round half-up to
# cents of hours_paid x rate. ``excluded`` lists the reasons when the day is held back.

SCENARIOS = {
    "unpaid lunch, one session": {
        # 08:00-16:30 = 8.5 h; 30 min unpaid lunch -> 8 h x 25.00
        "rate": "25.00",
        "work": [(TUE, "A", "08:00", "16:30", None, "unpaid", False)],
        "lines": [(30600, 1800, 0, 28800, "8.0000", "200.00")],
    },
    "unpaid lunch, three sessions, two jobs, short closing session": {
        # A 07:00-11:00, B 11:00-15:00, A 15:00-15:20 finishing (20 min < 30): 20 min off
        # the closing session, the other 10 min off the latest earlier one (B).
        "rate": "25.00",
        "work": [
            (TUE, "A", "07:00", "11:00", None, None, False),
            (TUE, "B", "11:00", "15:00", None, None, False),
            (TUE, "A", "15:00", "15:20", None, "unpaid", False),
        ],
        "lines": [
            (14400, 0, 0, 14400, "4.0000", "100.00"),
            (14400, 600, 0, 13800, "3.8333", "95.83"),  # 3.8333 x 25 = 95.8325
            (1200, 1200, 0, 0, "0.0000", "0.00"),
        ],
    },
    "paid lunch with travel": {
        # 08:00-17:00 = 9 h, paid lunch (nothing deducted), 45 min travel -> 9.75 h x 30.00
        "rate": "30.00",
        "work": [(TUE, "A", "08:00", "17:00", 45, "paid", False)],
        "lines": [(32400, 0, 2700, 35100, "9.7500", "292.50")],
    },
    "no closure with travel": {
        # 09:00-13:00 plain clock-out (day not finished), 30 min travel -> 4.5 h x 22.50
        "rate": "22.50",
        "work": [(TUE, "B", "09:00", "13:00", 30, None, False)],
        "lines": [(14400, 0, 1800, 16200, "4.5000", "101.25")],
    },
    "rejected session with travel": {
        # 08:00-12:00 with 15 min travel is rejected: no line, its travel is not paid.
        # 13:00-17:00 finishing, unpaid, 30 min travel: 4 h - 0.5 + 0.5 = 4 h x 25.00
        "rate": "25.00",
        "work": [
            (TUE, "A", "08:00", "12:00", 15, None, True),
            (TUE, "A", "13:00", "17:00", 30, "unpaid", False),
        ],
        "lines": [(14400, 1800, 1800, 14400, "4.0000", "100.00")],
    },
    "day held back as incomplete": {
        # 08:00-12:00 closed, 13:00 still open: the whole day is excluded.
        "rate": "25.00",
        "work": [
            (TUE, "A", "08:00", "12:00", None, None, False),
            (TUE, "B", "13:00", None, None, None, False),
        ],
        "lines": [],
        "excluded": (["incomplete"], ["open_session"]),
    },
    "prior-period session picked up": {
        # 2026-11-18 is in the previous period; nothing paid it yet, so this run takes it.
        "rate": "25.00",
        "work": [(PRIOR, "A", "08:00", "12:00", None, None, False)],
        "lines": [(14400, 0, 0, 14400, "4.0000", "100.00")],
        "prior": True,
    },
    "a rate that does not divide evenly": {
        # Two days of 08:00-14:05 = 6 h 05 min = 6.0833 h at 17.3333: each line is
        # 105.4447... -> 105.44, total 210.88. Total hours x rate (12.1666 x 17.3333 =
        # 210.8893...) would be 210.89: the employee total is one cent lower (ADR 005).
        "rate": "17.3333",
        "work": [
            (TUE, "B", "08:00", "14:05", None, None, False),
            (WED, "B", "08:00", "14:05", None, None, False),
        ],
        "lines": [
            (21900, 0, 0, 21900, "6.0833", "105.44"),
            (21900, 0, 0, 21900, "6.0833", "105.44"),
        ],
        "employee_total": "210.88",
    },
}


@pytest.mark.parametrize("name", SCENARIOS)
def test_scenario(name, hire, jobs, manager):
    case = SCENARIOS[name]
    employee = hire(case["rate"])
    for day, job, start, end, travel, lunch, rejected in case["work"]:
        session = work(employee, jobs[job], day, start, end, lunch=lunch, travel=travel)
        if rejected:
            review_session(
                session_id=session.pk, reviewer=manager, decision="rejected", reason="Not worked."
            )

    run = runs.create_draft(PERIOD, manager)

    got = lines_of(employee)
    expected = [(e, lunch, t, p, Decimal(h), Decimal(g)) for e, lunch, t, p, h, g in case["lines"]]
    assert [values(line) for line in got] == expected
    assert all(line.payroll_run_id == run.pk for line in got)
    assert all(line.hourly_rate_applied == Decimal(case["rate"]) for line in got)
    assert all(line.final_amount == line.gross_pay for line in got)
    assert all(line.is_prior_period is case.get("prior", False) for line in got)

    summary = run_summary(run)
    excluded = [e for e in summary["excluded"] if e["employee_id"] == employee.pk]
    if "excluded" in case:
        reasons, incomplete = case["excluded"]
        assert [(e["reasons"], e["incomplete_reasons"]) for e in excluded] == [
            (reasons, incomplete)
        ]
    else:
        assert excluded == []
    if "employee_total" in case:
        (row,) = [e for e in summary["employees"] if e["employee_id"] == employee.pk]
        assert row["final_amount"] == Decimal(case["employee_total"])


def test_every_scenario_together_in_one_run(hire, jobs, manager):
    """The same cases side by side: each employee's lines are unaffected by the others."""
    for name, case in SCENARIOS.items():
        employee = hire(case["rate"], name=name)
        for day, job, start, end, travel, lunch, rejected in case["work"]:
            session = work(employee, jobs[job], day, start, end, lunch=lunch, travel=travel)
            if rejected:
                review_session(
                    session_id=session.pk, reviewer=manager, decision="rejected", reason="No."
                )

    run = runs.create_draft(PERIOD, manager)

    summary = run_summary(run)
    totals = {e["employee_name"]: e for e in summary["employees"]}
    for name, case in SCENARIOS.items():
        expected = sum((Decimal(line[5]) for line in case["lines"]), Decimal(0))
        if case["lines"]:
            assert totals[name]["gross_pay"] == expected, name
        else:
            assert name not in totals
    assert summary["totals"]["final_amount"] == sum(
        (e["final_amount"] for e in summary["employees"]), Decimal(0)
    )


# --- Day totals, per-job subtotals and the preview ------------------------------------------------


def test_each_days_hours_add_up_to_its_payable_hours_rounded(hire, jobs, manager):
    employee = hire("25.00")
    # Stored attendance: three 3-hour sessions with 5 minutes of travel each, and a 7-minute
    # finishing session that cannot absorb the whole 30-minute lunch (so it spills).
    # (Drift correction itself is shown in test_workday_lines.py with 3 h 00 min 01 s.)
    for start, end in (("06:00", "09:00"), ("09:00", "12:00"), ("12:00", "15:00")):
        work(employee, jobs["A"], TUE, start, end, travel=5)
    punch(employee, jobs["A"], "clock_in", at(TUE, "15:00"))
    punch(employee, jobs["A"], "clock_out", at(TUE, "15:07"), lunch="unpaid", travel=0)

    runs.create_draft(PERIOD, manager)

    day = lines_of(employee)
    payable = sum(line.payable_seconds for line in day)
    assert payable == 3 * (10800 + 300) + 420 - 1800
    assert sum((line.hours_paid for line in day), Decimal(0)) == day_hours_paid(payable)


def test_summary_groups_by_employee_job_and_day(hire, jobs, manager):
    employee = hire("20.00", name="Ana")
    work(employee, jobs["A"], TUE, "08:00", "12:00", travel=15)
    work(employee, jobs["B"], TUE, "12:00", "16:00", lunch="unpaid")
    work(employee, jobs["A"], WED, "08:00", "10:00")

    summary = run_summary(runs.create_draft(PERIOD, manager))

    (ana,) = summary["employees"]
    assert [(j["job_number"], j["client_name"]) for j in ana["jobs"]] == [
        ("J-A", "Acme Construction"),
        ("J-B", ""),
    ]
    job_a, job_b = ana["jobs"]
    assert (job_a["payable_seconds"], job_a["travel_seconds"]) == (14400 + 900 + 7200, 900)
    assert (job_b["payable_seconds"], job_b["lunch_deduction_seconds"]) == (12600, 1800)
    assert [(d["work_date"], d["payable_seconds"]) for d in ana["days"]] == [
        (TUE, 14400 + 900 + 12600),
        (WED, 7200),
    ]
    assert ana["payable_seconds"] == sum(d["payable_seconds"] for d in ana["days"])
    assert ana["final_amount"] == sum((j["final_amount"] for j in ana["jobs"]), Decimal(0))


def test_preview_matches_what_a_run_stores_and_writes_nothing(hire, jobs, manager):
    employee = hire("25.00")
    work(employee, jobs["A"], TUE, "08:00", "16:30", lunch="unpaid", travel=20)

    preview = preview_period(PERIOD)

    assert not PayrollRun.objects.exists()
    stored = run_summary(runs.create_draft(PERIOD, manager))
    assert preview["employees"] == stored["employees"]
    assert preview["totals"] == stored["totals"]


def test_inactive_employees_are_paid_for_the_sessions_they_worked(hire, jobs, manager):
    """F3: eligibility never depends on Employee.is_active."""
    employee = hire("25.00")
    work(employee, jobs["A"], TUE, "08:00", "12:00")
    type(employee).objects.filter(pk=employee.pk).update(is_active=False)

    run = runs.create_draft(PERIOD, manager)

    assert [values(line) for line in lines_of(employee)] == [
        (14400, 0, 0, 14400, Decimal("4.0000"), Decimal("100.00"))
    ]
    assert run_summary(run)["excluded"] == []


def test_a_missing_rate_is_excluded_with_a_label(hire, jobs, manager):
    employee = hire("25.00")
    work(employee, jobs["A"], TUE, "08:00", "12:00")
    type(employee).objects.filter(pk=employee.pk).update(hourly_rate=Decimal("0"))

    run = runs.create_draft(PERIOD, manager)

    assert lines_of(employee) == []
    (excluded,) = run_summary(run)["excluded"]
    assert (excluded["work_date"], excluded["reasons"]) == (TUE, ["no_hourly_rate"])
    assert excluded["reason_labels"] == ["No hourly rate set"]


def test_incomplete_days_carry_labels(hire, jobs, manager):
    employee = hire("25.00")
    work(employee, jobs["A"], TUE, "08:00")

    (excluded,) = run_summary(runs.create_draft(PERIOD, manager))["excluded"]

    assert excluded["reason_labels"] == ["Incomplete day"]
    assert excluded["incomplete_labels"] == ["A session is still open"]


@pytest.mark.parametrize("status", ["approved", "paid"])
def test_exclusions_are_only_reported_for_drafts(hire, jobs, manager, status):
    """F4: approved and paid runs leave the key out instead of an empty list."""
    held = hire("25.00")
    work(held, jobs["A"], TUE, "08:00")  # still open: held back
    paid = hire("25.00")
    work(paid, jobs["A"], TUE, "08:00", "12:00")
    run = runs.create_draft(PERIOD, manager)
    assert len(run_summary(run)["excluded"]) == 1

    runs.approve(run, manager)
    if status == "paid":
        runs.mark_paid(run, manager)
    run.refresh_from_db()

    summary = run_summary(run)
    assert "excluded" not in summary
    assert summary["status"] == status
    assert summary["totals"]["final_amount"] == Decimal("100.00")


def test_an_unreviewed_rejected_clock_out_holds_the_day(hire, jobs, manager):
    employee = hire()
    session = work(employee, jobs["A"], TUE, "12:00")
    punch(employee, jobs["A"], "clock_out", at(TUE, "08:00"))  # refused: before the clock-in
    punch(employee, jobs["A"], "clock_out", at(TUE, "17:00"), lunch="unpaid")

    run = runs.create_draft(PERIOD, manager)
    assert lines_of(employee) == []
    assert run_summary(run)["excluded"][0]["incomplete_reasons"] == ["clock_out_rejected"]

    review_session(session_id=session.pk, reviewer=manager, decision="approved", reason="OK")
    runs.regenerate(run, manager)
    assert [values(line)[3] for line in lines_of(employee)] == [5 * 3600 - 1800]


def test_sessions_after_the_period_end_wait_for_their_run(hire, jobs, manager):
    employee = hire()
    work(employee, jobs["A"], date(2026, 12, 7), "08:00", "12:00")

    runs.create_draft(PERIOD, manager)
    assert lines_of(employee) == []

    runs.create_draft(NEXT, manager)
    assert [line.is_prior_period for line in lines_of(employee)] == [False]


# --- Lifecycle ---


@pytest.fixture
def paid_week(hire, jobs):
    employee = hire("25.00")
    work(employee, jobs["A"], TUE, "08:00", "16:30", lunch="unpaid", travel=15)
    work(employee, jobs["B"], WED, "08:00", "12:00")
    return employee


def test_lifecycle_draft_approved_paid(paid_week, manager):
    run = runs.create_draft(PERIOD, manager)
    assert (run.status, run.created_by, run.period_start, run.period_end) == (
        "draft",
        manager,
        PERIOD.start,
        PERIOD.end,
    )

    runs.approve(run, manager)  # the approver may be the creator (R8)
    run.refresh_from_db()
    assert (run.status, run.approved_by, run.approved_at is not None) == ("approved", manager, True)

    runs.mark_paid(run, manager)
    run.refresh_from_db()
    assert run.status == "paid"
    assert run.paid_at is not None


@pytest.mark.parametrize(
    ("status", "operation", "code"),
    [
        ("approved", "regenerate", "payroll_run_not_draft"),
        ("approved", "approve", "payroll_run_not_draft"),
        ("approved", "cancel", "payroll_run_not_draft"),
        ("paid", "regenerate", "payroll_run_not_draft"),
        ("paid", "mark_paid", "payroll_run_not_approved"),
        ("paid", "cancel", "payroll_run_not_draft"),
        ("draft", "mark_paid", "payroll_run_not_approved"),
        ("cancelled", "approve", "payroll_run_not_draft"),
        ("cancelled", "regenerate", "payroll_run_not_draft"),
    ],
)
def test_wrong_status_operations_are_refused(paid_week, manager, status, operation, code):
    run = runs.create_draft(PERIOD, manager)
    if status in ("approved", "paid"):
        runs.approve(run, manager)
    if status == "paid":
        runs.mark_paid(run, manager)
    if status == "cancelled":
        runs.cancel(run, manager)
    before = [values(line) for line in lines_of(paid_week)]

    with pytest.raises(runs.PayrollRunStateError) as error:
        getattr(runs, operation)(run, manager)

    assert error.value.code == code
    assert [values(line) for line in lines_of(paid_week)] == before


def test_one_non_cancelled_run_per_period(paid_week, manager):
    first = runs.create_draft(PERIOD, manager)
    with pytest.raises(runs.PayrollRunExistsError) as error:
        runs.create_draft(PERIOD, manager)
    assert error.value.details == {"run_id": first.pk, "status": "draft"}

    runs.approve(first, manager)
    with pytest.raises(runs.PayrollRunExistsError):
        runs.create_draft(PERIOD, manager)


def test_regenerate_is_idempotent(paid_week, manager):
    run = runs.create_draft(PERIOD, manager)
    first = sorted((line.session_id, *values(line)) for line in run.lines.all())

    runs.regenerate(run, manager)
    runs.regenerate(run, manager)

    again = sorted((line.session_id, *values(line)) for line in run.lines.all())
    assert again == first
    assert PayrollLine.objects.count() == len(first)


def test_regenerate_picks_up_changes(paid_week, jobs, manager):
    run = runs.create_draft(PERIOD, manager)
    work(paid_week, jobs["A"], date(2026, 11, 26), "08:00", "09:00")

    runs.regenerate(run, manager)

    assert len(lines_of(paid_week)) == 3


def test_a_session_is_never_in_two_lines(paid_week, jobs, manager):
    first = runs.create_draft(PERIOD, manager)
    work(paid_week, jobs["A"], date(2026, 12, 8), "08:00", "09:00")

    second = runs.create_draft(NEXT, manager)  # also looks back: must skip paid sessions

    session_ids = list(PayrollLine.objects.values_list("session_id", flat=True))
    assert len(session_ids) == len(set(session_ids)) == 3
    assert second.lines.count() == 1
    assert first.lines.count() == 2


def test_cancel_frees_the_sessions_for_the_next_run(paid_week, manager):
    run = runs.create_draft(PERIOD, manager)
    sessions = set(run.lines.values_list("session_id", flat=True))

    runs.cancel(run, manager)

    run.refresh_from_db()
    assert run.status == "cancelled"
    assert not run.lines.exists()
    again = runs.create_draft(PERIOD, manager)  # allowed: the other run is cancelled
    assert set(again.lines.values_list("session_id", flat=True)) == sessions


def test_a_draft_releases_sessions_to_a_later_run_only_when_cancelled(paid_week, jobs, manager):
    draft = runs.create_draft(PERIOD, manager)
    later = runs.create_draft(NEXT, manager)
    assert later.lines.count() == 0  # the draft holds them

    runs.cancel(draft, manager)
    runs.regenerate(later, manager)

    assert later.lines.count() == 2
    assert all(line.is_prior_period for line in later.lines.all())


# --- Rates ---


def test_a_rate_change_applies_only_when_a_draft_is_regenerated(paid_week, manager):
    run = runs.create_draft(PERIOD, manager)
    type(paid_week).objects.filter(pk=paid_week.pk).update(hourly_rate=Decimal("30.00"))

    assert {line.hourly_rate_applied for line in lines_of(paid_week)} == {Decimal("25.0000")}

    runs.regenerate(run, manager)
    assert {line.hourly_rate_applied for line in lines_of(paid_week)} == {Decimal("30.0000")}

    runs.approve(run, manager)
    approved = [values(line) for line in lines_of(paid_week)]
    type(paid_week).objects.filter(pk=paid_week.pk).update(hourly_rate=Decimal("99.00"))
    with pytest.raises(runs.PayrollRunStateError):
        runs.regenerate(run, manager)
    assert [values(line) for line in lines_of(paid_week)] == approved
    assert {line.hourly_rate_applied for line in lines_of(paid_week)} == {Decimal("30.0000")}


# --- Model guards ---


@pytest.fixture(params=["approved", "paid"])
def locked_run(request, paid_week, manager):
    run = runs.create_draft(PERIOD, manager)
    runs.approve(run, manager)
    if request.param == "paid":
        runs.mark_paid(run, manager)
    run.refresh_from_db()
    return run


def test_lines_of_locked_runs_cannot_be_changed_or_deleted(locked_run):
    line = locked_run.lines.first()

    line.adjustment_amount = Decimal("5.00")
    line.final_amount = line.gross_pay + Decimal("5.00")
    with pytest.raises(PayrollLockedError):
        line.save()
    with pytest.raises(PayrollLockedError):
        line.delete()
    with pytest.raises(PayrollLockedError):
        PayrollLine.objects.filter(pk=line.pk).update(adjustment_amount=Decimal("1.00"))
    with pytest.raises(PayrollLockedError):
        PayrollLine.objects.filter(payroll_run=locked_run).delete()
    with pytest.raises(PayrollLockedError):
        locked_run.lines.all().delete()


def test_locked_runs_cannot_be_changed_or_deleted(locked_run, make_user):
    for field, value in (
        ("period_end", date(2026, 12, 6)),
        ("status", PayrollRunStatus.DRAFT),
        ("approved_by", make_user(role=Role.ADMIN)),
    ):
        run = PayrollRun.objects.get(pk=locked_run.pk)
        setattr(run, field, value)
        with pytest.raises(PayrollLockedError):
            run.save()
    with pytest.raises(PayrollLockedError):
        PayrollRun.objects.get(pk=locked_run.pk).delete()


def test_a_new_line_cannot_be_added_to_a_locked_run(locked_run, hire, jobs):
    other = hire()
    session = work(other, jobs["A"], TUE, "08:00", "09:00")
    with pytest.raises(PayrollLockedError):
        PayrollLine.objects.create(
            payroll_run=locked_run,
            session=session,
            work_date=TUE,
            elapsed_seconds=3600,
            lunch_deduction_seconds=0,
            travel_seconds=0,
            payable_seconds=3600,
            hours_paid=Decimal("1.0000"),
            hourly_rate_applied=Decimal("25"),
            gross_pay=Decimal("25.00"),
            final_amount=Decimal("25.00"),
        )


def test_draft_lines_remain_editable_at_model_level(paid_week, manager):
    run = runs.create_draft(PERIOD, manager)
    line = run.lines.first()
    line.adjustment_amount = Decimal("1.00")
    line.final_amount = line.gross_pay + Decimal("1.00")
    line.save()
    assert PayrollLine.objects.get(pk=line.pk).final_amount == line.gross_pay + Decimal("1.00")


# --- Concurrency ---


@pytest.mark.django_db(transaction=True)
def test_concurrent_create_draft_makes_exactly_one_run(hire, jobs, manager):
    employee = hire()
    work(employee, jobs["A"], TUE, "08:00", "12:00")
    barrier = threading.Barrier(4)
    outcomes: list[object] = [None] * 4

    def create(index):
        try:
            barrier.wait()
            outcomes[index] = runs.create_draft(PERIOD, manager)
        except Exception as error:  # collected for the assertions below
            outcomes[index] = error
        finally:
            connection.close()

    threads = [threading.Thread(target=create, args=(i,)) for i in range(4)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    created = [o for o in outcomes if isinstance(o, PayrollRun)]
    refused = [o for o in outcomes if isinstance(o, runs.PayrollRunExistsError)]
    assert (len(created), len(refused)) == (1, 3)
    assert PayrollRun.objects.count() == 1
    assert PayrollLine.objects.count() == 1


# --- Query count ---


def staff(hire, jobs, count, day):
    for _ in range(count):
        employee = hire()
        work(employee, jobs["A"], day, "08:00", "12:00", travel=15)
        work(employee, jobs["B"], day, "12:00", "16:00", lunch="unpaid")


def test_generation_queries_do_not_grow_with_employees(hire, jobs, manager):
    staff(hire, jobs, 2, TUE)
    with CaptureQueriesContext(connection) as small:
        first = runs.create_draft(PERIOD, manager)
    staff(hire, jobs, 8, date(2026, 12, 8))
    with CaptureQueriesContext(connection) as large:
        second = runs.create_draft(NEXT, manager)

    assert (first.lines.count(), second.lines.count()) == (4, 16)
    assert len(large) == len(small)
    assert len(large) <= 10

    with CaptureQueriesContext(connection) as summary_small:
        run_summary(first)
    with CaptureQueriesContext(connection) as summary_large:
        run_summary(second)
    assert len(summary_large) == len(summary_small)
