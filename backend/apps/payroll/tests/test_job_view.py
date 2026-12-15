"""The job view of a payroll summary, sessions per day, and the TIME LOG CSV (CP-7).

Every figure is built from the same lines as the employee view, so the totals must
agree whichever way they are added up.
"""

import csv
import io
import uuid
from datetime import date, datetime
from decimal import Decimal
from io import StringIO
from zoneinfo import ZoneInfo

import pytest
from django.core.management import call_command
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from rest_framework.test import APIClient

from apps.accounts.models import Role
from apps.clients.models import Client
from apps.payroll.selectors.export import (
    TIMELOG_COLUMNS,
    preview_csv,
    run_csv,
)
from apps.payroll.selectors.runs import preview_period, run_summary
from apps.payroll.services import runs
from apps.timekeeping.services import corrections as corrections_svc
from apps.timekeeping.services.attendance import AttendanceEvent, record_attendance
from common.pay_periods import period_for

pytestmark = pytest.mark.django_db

TORONTO = ZoneInfo("America/Toronto")
PERIOD = period_for(date(2026, 11, 24))  # 2026-11-22 .. 2026-12-05
TUE, WED, THU = date(2026, 11, 24), date(2026, 11, 25), date(2026, 11, 26)
TOTAL_KEYS = (
    "elapsed_seconds",
    "lunch_deduction_seconds",
    "travel_seconds",
    "payable_seconds",
    "hours_paid",
    "gross_pay",
    "final_amount",
)


@pytest.fixture(autouse=True)
def clock(monkeypatch):
    monkeypatch.setattr(runs, "now", lambda: datetime(2026, 12, 9, 12, tzinfo=TORONTO))


@pytest.fixture
def manager(make_user):
    return make_user(role=Role.MANAGER)


def at(day: date, hhmm: str) -> datetime:
    hours, minutes = map(int, hhmm.split(":"))
    return datetime(day.year, day.month, day.day, hours, minutes, tzinfo=TORONTO)


def work(employee, job, day, start, end, *, end_day=None, **finish):
    """Clock in on ``day`` at ``start``; clock out at ``end`` (on ``end_day`` if given)."""
    for action, when, extra in (
        ("clock_in", at(day, start), {}),
        ("clock_out", at(end_day or day, end), finish),
    ):
        record_attendance(
            actor=employee.user,
            event=AttendanceEvent(
                event_id=uuid.uuid4(), action_type=action, job=job, captured_at=when, **extra
            ),
        )


@pytest.fixture
def site(make_employee, make_assignment, make_job):
    acme = Client.objects.create(name="Acme Construction")
    beta = Client.objects.create(name="beta builders")
    jobs = {
        "A": make_job(job_number="J-A", client=acme),
        "A2": make_job(job_number="J-A2", client=acme),
        "B": make_job(job_number="J-B", client=beta),
        "N": make_job(job_number="J-N"),  # no client
    }
    people = {
        name: make_employee(
            role=Role.WORKER, name=name, employee_number=f"E-{i}", hourly_rate=Decimal(rate)
        )
        for i, (name, rate) in enumerate(
            [("Ana Crew", "25.00"), ("Bo Field", "17.3333"), ("Cy Night", "20.00")], start=1
        )
    }
    for employee in people.values():
        for job in jobs.values():
            make_assignment(employee=employee, job=job)
    ana, bo, cy = people["Ana Crew"], people["Bo Field"], people["Cy Night"]
    # Ana, Tue: A 07:00-11:00 (+15 travel), B 11:00-15:30 finishing with an unpaid lunch.
    work(ana, jobs["A"], TUE, "07:00", "11:00", travel_minutes=15)
    work(ana, jobs["B"], TUE, "11:00", "15:30", finish_workday=True, lunch="unpaid")
    # Ana, Wed: A 08:00-12:00 (corrected below to 12:30).
    work(ana, jobs["A"], WED, "08:00", "12:00")
    # Bo: two 6 h 05 min days (cent rounding) on B and A2, no client job on Thursday.
    work(bo, jobs["B"], TUE, "08:00", "14:05")
    work(bo, jobs["A2"], WED, "08:00", "14:05", travel_minutes=45)
    work(bo, jobs["N"], THU, "09:00", "12:00")
    # Cy: overnight on A, Tue 22:00 to Wed 06:00 (the work date is Tuesday).
    work(cy, jobs["A"], TUE, "22:00", "06:00", end_day=WED)
    wed_session = ana.job_assignments.get(job=jobs["A"]).work_sessions.get(work_date=WED)
    correction = corrections_svc.request_correction(
        actor=ana.user,
        session_id=wed_session.pk,
        kind="clock_out",
        requested_time=at(WED, "12:30"),
        reason="Stayed half an hour longer.",
    )
    corrections_svc.approve_correction(actor=_approver(), correction_id=correction.pk)
    return {"jobs": jobs, "people": people, "wed_session": wed_session}


def _approver():
    from apps.accounts.models import User

    return User.objects.create_user(email="approver@example.com", password="x", role=Role.MANAGER)


def agree(summary: dict) -> None:
    """Employee view, job view and the sessions all add up to the same totals."""
    totals = summary["totals"]
    for key in TOTAL_KEYS:
        assert sum(j[key] for j in summary["jobs"]) == totals[key], key
        assert sum(e[key] for e in summary["employees"]) == totals[key], key
    by_employee_job = {
        (e["employee_id"], j["job_id"]): j for e in summary["employees"] for j in e["jobs"]
    }
    for group in summary["jobs"]:
        for employee in group["employees"]:
            twin = by_employee_job[(employee["employee_id"], group["job_id"])]
            for key in TOTAL_KEYS:
                assert employee[key] == twin[key], (group["job_number"], key)
            for day in employee["days"]:
                for key in TOTAL_KEYS:
                    assert sum(s[key] for s in day["sessions"]) == day[key], key
    for employee in summary["employees"]:
        for day in employee["days"]:
            for key in TOTAL_KEYS:
                assert sum(s[key] for s in day["sessions"]) == day[key], key
    jobs_total = sum(
        len(d["sessions"]) for g in summary["jobs"] for e in g["employees"] for d in e["days"]
    )
    employee_total = sum(len(d["sessions"]) for e in summary["employees"] for d in e["days"])
    assert jobs_total == employee_total


# --- The job view ----------------------------------------------------------------------------


def test_the_preview_job_view_agrees_with_the_employee_view(site):
    summary = preview_period(PERIOD)
    agree(summary)
    assert summary["totals"]["payable_seconds"] > 0


def test_a_stored_run_job_view_agrees_with_the_employee_view(site, manager):
    run = runs.create_draft(PERIOD, manager)
    summary = run_summary(run)
    agree(summary)
    assert run.lines.count() == 7


def test_a_run_and_its_preview_have_the_same_job_view(site, manager):
    before = preview_period(PERIOD)["jobs"]
    run = runs.create_draft(PERIOD, manager)
    assert run_summary(run)["jobs"] == before


def test_job_groups_are_listed_by_client_then_job_with_the_pair_key(site):
    groups = preview_period(PERIOD)["jobs"]

    assert [(g["client_name"], g["job_number"]) for g in groups] == [
        ("", "J-N"),
        ("Acme Construction", "J-A"),
        ("Acme Construction", "J-A2"),
        ("beta builders", "J-B"),
    ]
    assert {g["client_manager"] for g in groups} == {None}
    first = next(g for g in groups if g["job_number"] == "J-A")
    assert first["client_id"] == site["jobs"]["A"].client_id
    assert [e["employee_name"] for e in first["employees"]] == ["Ana Crew", "Cy Night"]


def test_a_job_group_holds_the_hours_payroll_attributes_to_its_lines(site):
    groups = {g["job_number"]: g for g in preview_period(PERIOD)["jobs"]}

    # J-A: Ana Tue 4 h + 15 min travel, Ana Wed 4.5 h (corrected), Cy 8 h overnight.
    assert groups["J-A"]["elapsed_seconds"] == (4 + 4.5 + 8) * 3600
    assert groups["J-A"]["travel_seconds"] == 15 * 60
    # J-B: Ana 4.5 h with the 30 min lunch on this session (it finished her day), Bo 6 h 05.
    assert groups["J-B"]["lunch_deduction_seconds"] == 1800
    assert groups["J-B"]["payable_seconds"] == 4 * 3600 + (6 * 3600 + 300)


def test_the_job_view_has_no_pay_rate_or_client_manager_contact_data(site):
    group = preview_period(PERIOD)["jobs"][0]
    assert "hourly_rate" not in group
    assert "hourly_rates" not in group
    assert group["client_manager"] is None


# --- Sessions per employee-day ------------------------------------------------------------


def test_each_day_lists_its_sessions_with_effective_times(site):
    summary = preview_period(PERIOD)
    ana = next(e for e in summary["employees"] if e["employee_name"] == "Ana Crew")
    days = {d["work_date"]: d for d in ana["days"]}

    tue = days[TUE]["sessions"]
    assert [(s["job_number"], s["corrected"]) for s in tue] == [("J-A", False), ("J-B", False)]
    assert tue[0]["clock_in"] == at(TUE, "07:00")
    assert tue[0]["clock_out"] == at(TUE, "11:00")
    assert (tue[0]["elapsed_seconds"], tue[0]["travel_seconds"]) == (4 * 3600, 900)
    assert (tue[1]["lunch_deduction_seconds"], tue[1]["payable_seconds"]) == (1800, 4 * 3600)
    assert tue[0]["client_name"] == "Acme Construction"
    assert {"session_id", "job_id"} <= set(tue[0])


def test_a_corrected_session_shows_its_effective_times_and_the_flag(site):
    summary = preview_period(PERIOD)
    ana = next(e for e in summary["employees"] if e["employee_name"] == "Ana Crew")
    (wed,) = next(d for d in ana["days"] if d["work_date"] == WED)["sessions"]

    assert wed["corrected"] is True
    assert wed["session_id"] == site["wed_session"].pk
    assert wed["clock_out"] == at(WED, "12:30")
    assert wed["elapsed_seconds"] == int(4.5 * 3600)


def test_an_overnight_session_belongs_to_its_clock_in_date(site):
    summary = preview_period(PERIOD)
    cy = next(e for e in summary["employees"] if e["employee_name"] == "Cy Night")
    assert [d["work_date"] for d in cy["days"]] == [TUE]
    (session,) = cy["days"][0]["sessions"]
    assert session["clock_in"] == at(TUE, "22:00")
    assert session["clock_out"] == at(WED, "06:00")


def test_sessions_are_in_the_payload_as_company_time(site, manager):
    api = APIClient()
    api.force_authenticate(manager)
    body = api.get(reverse("v1:payroll:preview"), {"period_start": "2026-11-22"}).json()

    ana = next(e for e in body["employees"] if e["employee_name"] == "Ana Crew")
    first = ana["days"][0]["sessions"][0]
    assert first["clock_in"] == "2026-11-24T07:00:00-05:00"
    assert first["corrected"] is False
    group = body["jobs"][1]
    assert (group["job_number"], group["client_manager"]) == ("J-A", None)
    assert group["hours_paid"].count(".") == 1  # a 4-decimal string


# --- Query count --------------------------------------------------------------------------------


def _count(call) -> int:
    with CaptureQueriesContext(connection) as queries:
        call()
    return len(queries)


def test_the_query_count_stays_flat_as_employees_grow(
    make_employee, make_assignment, make_job, manager
):
    job = make_job(job_number="J-1", client=Client.objects.create(name="Acme"))

    def add(n):
        for _ in range(n):
            employee = make_employee(
                role=Role.WORKER, name=f"Worker {uuid.uuid4().hex[:6]}", hourly_rate=Decimal("20")
            )
            make_assignment(employee=employee, job=job)
            work(employee, job, TUE, "08:00", "16:00")

    add(2)
    run = runs.create_draft(PERIOD, manager)
    few = (_count(lambda: preview_period(PERIOD)), _count(lambda: run_summary(run)))
    cancelled = runs.cancel(run, manager)
    add(10)
    run = runs.create_draft(PERIOD, manager)
    many = (_count(lambda: preview_period(PERIOD)), _count(lambda: run_summary(run)))

    assert cancelled.status == "cancelled"
    assert many == few
    assert len(run_summary(run)["employees"]) == 12


# --- The TIME LOG CSV -----------------------------------------------------------------------


def rows_of(text: str) -> list[list[str]]:
    return list(csv.reader(io.StringIO(text)))


def timelog(manager, run=None):
    run = run or runs.create_draft(PERIOD, manager)
    name, text = run_csv(run, "timelog")
    return name, rows_of(text)


def test_the_columns_are_the_spreadsheets_then_the_extras(site, manager):
    _name, rows = timelog(manager)
    assert rows[0] == [
        "Date", "Day", "Month", "Year", "Client", "Manager", "Job#", "Employee", "Start",
        "Finish", "Travel", "Work Hours", "Total Hours", "Notes",
        "Lunch Deducted", "Corrected", "Session ID",
    ]  # fmt: skip
    assert tuple(rows[0]) == TIMELOG_COLUMNS


def test_a_full_row(site, manager):
    _name, rows = timelog(manager)
    ana_a = site["jobs"]["A"].assignments.get(employee=site["people"]["Ana Crew"])
    session = ana_a.work_sessions.get(work_date=TUE)

    row = next(r for r in rows[1:] if r[-1] == str(session.pk))

    assert row == [
        "2026-11-24", "Tue", "November", "2026", "Acme Construction", "", "J-A", "Ana Crew",
        "07:00", "11:00", "0.25", "4.00", "4.25", "", "0.00", "false", str(session.pk),
    ]  # fmt: skip


def test_lunch_is_on_the_session_that_finished_the_day_and_comes_off_work_hours(site, manager):
    _name, rows = timelog(manager)
    row = next(r for r in rows[1:] if r[7] == "Ana Crew" and r[6] == "J-B")
    # 11:00-15:30 = 4.5 h elapsed; 30 min lunch: Work Hours 4.00 = Total Hours, Lunch 0.50.
    assert (row[8], row[9], row[10], row[11], row[12], row[14]) == (
        "11:00", "15:30", "0.00", "4.00", "4.00", "0.50",
    )  # fmt: skip


def test_a_corrected_session_row(site, manager):
    _name, rows = timelog(manager)
    row = next(r for r in rows[1:] if r[-1] == str(site["wed_session"].pk))
    assert (row[0], row[1], row[8], row[9], row[11], row[15]) == (
        "2026-11-25", "Wed", "08:00", "12:30", "4.50", "true",
    )  # fmt: skip


def test_an_overnight_session_is_dated_by_its_clock_in(site, manager):
    _name, rows = timelog(manager)
    row = next(r for r in rows[1:] if r[7] == "Cy Night")
    assert (row[0], row[1], row[8], row[9], row[11]) == (
        "2026-11-24", "Tue", "22:00", "06:00", "8.00",
    )  # fmt: skip


def test_rows_are_sorted_by_client_job_employee_date_and_start(site, manager):
    _name, rows = timelog(manager)
    keys = [(r[4].casefold(), r[6], r[7].casefold(), r[0], r[8]) for r in rows[1:]]
    assert keys == sorted(keys)
    assert (rows[1][4], rows[1][6]) == ("", "J-N")  # no client first
    assert len(rows) - 1 == 7  # one row per session


def test_two_sessions_of_one_day_are_ordered_by_start(site, manager):
    _name, rows = timelog(manager)
    ana_tue = [r for r in rows[1:] if r[7] == "Ana Crew" and r[0] == "2026-11-24"]
    assert [(r[6], r[8]) for r in ana_tue] == [("J-A", "07:00"), ("J-B", "11:00")]


def test_the_totals_by_job_equal_the_job_view(site, manager):
    run = runs.create_draft(PERIOD, manager)
    _name, rows = timelog(manager, run)
    summary = run_summary(run)

    for group in summary["jobs"]:
        mine = [r for r in rows[1:] if r[6] == group["job_number"]]
        work_hours = sum(Decimal(r[11]) for r in mine)
        total_hours = sum(Decimal(r[12]) for r in mine)
        lunch = sum(Decimal(r[14]) for r in mine)
        travel = sum(Decimal(r[10]) for r in mine)
        # Rows are rounded to 2 decimals: a job's rows add up to its seconds within rounding.
        slack = Decimal("0.005") * len(mine)
        assert (
            abs(
                work_hours
                - Decimal(group["elapsed_seconds"] - group["lunch_deduction_seconds"]) / 3600
            )
            <= slack
        )
        assert abs(total_hours - Decimal(group["payable_seconds"]) / 3600) <= slack
        assert abs(lunch - Decimal(group["lunch_deduction_seconds"]) / 3600) <= slack
        assert abs(travel - Decimal(group["travel_seconds"]) / 3600) <= slack
        assert total_hours == work_hours + travel


def test_the_totals_reconcile_exactly_when_the_times_are_quarter_hours(
    make_employee, make_assignment, make_job, manager
):
    job = make_job(job_number="J-Q", client=Client.objects.create(name="Quarter"))
    employee = make_employee(role=Role.WORKER, name="Quin Quarter", hourly_rate=Decimal("20"))
    make_assignment(employee=employee, job=job)
    work(employee, job, TUE, "07:15", "11:45", travel_minutes=30)
    work(employee, job, WED, "08:00", "12:30", finish_workday=True, lunch="unpaid")
    run = runs.create_draft(PERIOD, manager)

    _name, rows = timelog(manager, run)
    (group,) = run_summary(run)["jobs"]

    assert sum(Decimal(r[12]) for r in rows[1:]) == Decimal(group["payable_seconds"]) / 3600
    assert sum(Decimal(r[12]) for r in rows[1:]) == Decimal("9.00")


def test_text_cells_are_protected_like_the_other_kinds(
    make_employee, make_assignment, make_job, manager
):
    job = make_job(job_number="=1+1", client=Client.objects.create(name="@evil"))
    employee = make_employee(role=Role.WORKER, name="-Sneaky", hourly_rate=Decimal("20"))
    make_assignment(employee=employee, job=job)
    work(employee, job, TUE, "08:00", "16:00")

    _name, rows = timelog(manager)

    assert (rows[1][4], rows[1][6], rows[1][7]) == ("'@evil", "'=1+1", "'-Sneaky")


def test_a_stored_run_and_its_preview_give_the_same_rows(site, manager):
    previewed = rows_of(preview_csv(PERIOD, "timelog"))
    run = runs.create_draft(PERIOD, manager)
    stored = rows_of(run_csv(run, "timelog")[1])
    assert previewed == stored  # same rows, and no PREVIEW/DRAFT row in front of either


# --- The API and the command ----------------------------------------------------------------------


def test_the_export_endpoint_serves_the_time_log(site, manager):
    api = APIClient()
    api.force_authenticate(manager)
    run = runs.create_draft(PERIOD, manager)

    response = api.get(reverse("v1:payroll:run-export", args=[run.pk]), {"kind": "timelog"})

    assert response.status_code == 200
    assert response["Content-Disposition"] == (
        'attachment; filename="payroll_2026-11-22_2026-12-05_timelog_DRAFT.csv"'
    )
    assert response.content.startswith(b"\xef\xbb\xbf")
    assert (
        api.get(reverse("v1:payroll:run-export", args=[run.pk]), {"kind": "x"}).status_code == 400
    )


def test_payroll_preview_writes_the_time_log(site):
    out = StringIO()
    call_command("payroll_preview", "--period-start", "2026-11-22", "--kind", "timelog", stdout=out)
    assert out.getvalue() == preview_csv(PERIOD, "timelog")
    assert rows_of(out.getvalue())[0][0] == "Date"


def test_an_approved_run_exports_without_a_marker(site, manager):
    run = runs.create_draft(PERIOD, manager)
    run = runs.approve(run, manager)
    name, rows = timelog(manager, run)
    assert name.endswith("_timelog_approved.csv")
    assert rows[0][0] == "Date"  # no not-final row


# --- The lunch warning (go-live G3) in the job view and the TIME LOG ---------------------------


def test_the_lunch_warning_appears_in_the_job_view_days_and_the_time_log_shows_what_was_taken(
    make_employee, make_assignment, make_job, manager
):
    job = make_job(job_number="J-L", client=Client.objects.create(name="Lunch Co"))
    ana = make_employee(role=Role.WORKER, name="Ana Lunch", hourly_rate=Decimal("20"))
    make_assignment(employee=ana, job=job)
    work(ana, job, TUE, "08:00", "13:00")  # paid in the first run, without lunch
    runs.approve(runs.create_draft(PERIOD, manager), manager)
    # A late-synced session finishes the same day with an unpaid lunch: 30 min is due,
    # only the 20 minutes of this session can carry it.
    work(ana, job, TUE, "14:00", "14:20", finish_workday=True, lunch="unpaid")

    preview = preview_period(PERIOD.next())
    draft = runs.create_draft(PERIOD.next(), manager)

    for summary in (preview, run_summary(draft)):
        (employee_day,) = summary["employees"][0]["days"]
        (job_day,) = summary["jobs"][0]["employees"][0]["days"]
        assert employee_day["warnings"] == ["lunch_not_fully_deducted"]
        assert job_day["warnings"] == ["lunch_not_fully_deducted"]
        assert job_day["sessions"][0]["lunch_deduction_seconds"] == 1200

    _name, rows = timelog(manager, draft)
    (row,) = rows[1:]
    # The TIME LOG has no warnings column (Notes stays empty); it shows the lunch taken.
    assert (row[11], row[12], row[13], row[14]) == ("0.00", "0.00", "", "0.33")


# --- T1: the TIME LOG header is always row 1; the other kinds keep their marker ------------


def test_the_time_log_header_is_row_1_for_every_status(site, manager):
    preview = rows_of(preview_csv(PERIOD, "timelog"))
    draft = runs.create_draft(PERIOD, manager)
    drafted = rows_of(run_csv(draft, "timelog")[1])
    cancelled = runs.cancel(draft, manager)
    cancelled_rows = rows_of(run_csv(cancelled, "timelog")[1])
    approved = runs.approve(runs.create_draft(PERIOD, manager), manager)
    approved_rows = rows_of(run_csv(approved, "timelog")[1])

    for rows in (preview, drafted, cancelled_rows, approved_rows):
        assert tuple(rows[0]) == TIMELOG_COLUMNS
    # The status is in the file name instead.
    assert run_csv(cancelled, "timelog")[0].endswith("_timelog_cancelled.csv")


def test_an_empty_time_log_is_just_the_header(manager):
    run = runs.create_draft(PERIOD, manager)
    _name, text = run_csv(run, "timelog")
    assert [tuple(r) for r in rows_of(text)] == [TIMELOG_COLUMNS]


@pytest.mark.parametrize("kind", ["summary", "detail"])
def test_summary_and_detail_keep_their_marker_row(site, manager, kind):
    assert rows_of(preview_csv(PERIOD, kind))[0][0].startswith("PREVIEW")
    draft = runs.create_draft(PERIOD, manager)
    assert rows_of(run_csv(draft, kind)[1])[0][0].startswith("DRAFT")
    cancelled = runs.cancel(draft, manager)
    assert rows_of(run_csv(cancelled, kind)[1])[0][0].startswith("CANCELLED")
