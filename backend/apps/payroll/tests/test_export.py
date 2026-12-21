"""CSV export of payroll runs and the read-only payroll_preview command (CP-4b)."""

import csv
import io
import uuid
from datetime import date, datetime
from decimal import Decimal
from io import StringIO
from zoneinfo import ZoneInfo

import pytest
from django.apps import apps
from django.core.management import call_command
from django.core.management.base import CommandError
from django.urls import reverse
from rest_framework.test import APIClient

from apps.accounts.models import Role
from apps.clients.models import Client
from apps.payroll.models import PayrollLine, PayrollRun
from apps.payroll.selectors.export import DETAIL_COLUMNS, SUMMARY_COLUMNS, preview_csv
from apps.payroll.selectors.runs import run_summary
from apps.payroll.services import runs
from apps.timekeeping.services.attendance import AttendanceEvent, record_attendance
from common.pay_periods import period_for

pytestmark = pytest.mark.django_db

TORONTO = ZoneInfo("America/Toronto")
PERIOD = period_for(date(2026, 11, 24))
TUE, WED = date(2026, 11, 24), date(2026, 11, 25)
BOM = b"\xef\xbb\xbf"


@pytest.fixture(autouse=True)
def clock(monkeypatch):
    monkeypatch.setattr(runs, "now", lambda: datetime(2026, 12, 9, 12, tzinfo=TORONTO))


@pytest.fixture
def manager(make_user):
    return make_user(role=Role.MANAGER)


@pytest.fixture
def admin(make_user):
    return make_user(role=Role.ADMIN)


@pytest.fixture
def api(admin):
    """An Admin: sees money. Managers get the hours-only layouts (test_payroll_money_hidden)."""
    client = APIClient()
    client.force_authenticate(admin)
    return client


def work(employee, job, day, start, end, **finish):
    for action, hhmm, extra in (("clock_in", start, {}), ("clock_out", end, finish)):
        hours, minutes = map(int, hhmm.split(":"))
        record_attendance(
            actor=employee.user,
            event=AttendanceEvent(
                event_id=uuid.uuid4(),
                action_type=action,
                job=job,
                captured_at=datetime(day.year, day.month, day.day, hours, minutes, tzinfo=TORONTO),
                **extra,
            ),
        )


@pytest.fixture
def crew(make_employee, make_assignment, make_job):
    acme = Client.objects.create(name="Acme Construction")
    jobs = {"A": make_job(job_number="J-A", client=acme), "B": make_job(job_number="J-B")}
    ana = make_employee(
        role=Role.WORKER, name="Ana Crew", employee_number="E-1", hourly_rate=Decimal("25.00")
    )
    bo = make_employee(
        role=Role.WORKER, name="Bo Field", employee_number="E-2", hourly_rate=Decimal("17.3333")
    )
    for employee in (ana, bo):
        for job in jobs.values():
            make_assignment(employee=employee, job=job)
    # Ana: Tue J-A 07:00-11:00 (+15 travel), J-B 11:00-15:30 finish unpaid; Wed J-A 4 h.
    work(ana, jobs["A"], TUE, "07:00", "11:00", travel_minutes=15)
    work(ana, jobs["B"], TUE, "11:00", "15:30", finish_workday=True, lunch="unpaid")
    work(ana, jobs["A"], WED, "08:00", "12:00")
    # Bo: two 6 h 05 min days at 17.3333 (the cent-rounding case).
    work(bo, jobs["B"], TUE, "08:00", "14:05")
    work(bo, jobs["B"], WED, "08:00", "14:05", travel_minutes=200)  # travel over 3 h
    return {"ana": ana, "bo": bo, "jobs": jobs}


def url(name, **kwargs):
    return reverse(f"v1:payroll:{name}", kwargs=kwargs)


def download(api, run, kind):
    response = api.get(url("run-export", pk=run.pk), {"kind": kind})
    assert response.status_code == 200
    return response


def parse(content: bytes):
    assert content.startswith(BOM)
    return list(csv.reader(io.StringIO(content[len(BOM) :].decode("utf-8"))))


# --- Columns, marker and file name ------------------------------------------------------------


def test_summary_columns_rows_and_draft_marker(api, crew, manager):
    run = runs.create_draft(PERIOD, manager)

    response = download(api, run, "summary")

    assert response["Content-Type"] == "text/csv; charset=utf-8"
    assert response["Content-Disposition"] == (
        'attachment; filename="payroll_2026-11-22_2026-12-05_summary_DRAFT.csv"'
    )
    rows = parse(response.content)
    assert rows[0] == ["DRAFT: these figures are not final until the run is approved."]
    assert (
        rows[1]
        == list(SUMMARY_COLUMNS)
        == [
            "period_start",
            "period_end",
            "run_status",
            "employee_number",
            "employee_name",
            "job_number",
            "client",
            "days_worked",
            "elapsed_hours",
            "lunch_deducted_hours",
            "travel_hours",
            "payable_hours",
            "hourly_rate",
            "gross",
            "adjustment",
            "final",
        ]
    )
    body = [r[3:] for r in rows[2:]]
    assert body == [
        # Ana J-A: 4 h + 0.25 travel (Tue) and 4 h (Wed)
        ["E-1", "Ana Crew", "J-A", "Acme Construction", "2", "8.0000", "0.0000", "0.2500",
         "8.2500", "25.0000", "206.25", "0.00", "206.25"],
        # Ana J-B: 4.5 h - 0.5 lunch
        ["E-1", "Ana Crew", "J-B", "", "1", "4.5000", "0.5000", "0.0000", "4.0000", "25.0000",
         "100.00", "0.00", "100.00"],
        ["E-1", "Ana Crew", "ALL JOBS", "", "2", "12.5000", "0.5000", "0.2500", "12.2500",
         "25.0000", "306.25", "0.00", "306.25"],
        # Bo: Tue 6.0833 h x 17.3333 = 105.44; Wed + 200 min travel = 9.4167 h -> 163.22
        ["E-2", "Bo Field", "J-B", "", "2", "12.1667", "0.0000", "3.3333", "15.5000",
         "17.3333", "268.66", "0.00", "268.66"],
        ["E-2", "Bo Field", "ALL JOBS", "", "2", "12.1667", "0.0000", "3.3333", "15.5000",
         "17.3333", "268.66", "0.00", "268.66"],
        ["", "ALL EMPLOYEES", "ALL JOBS", "", "4", "24.6667", "0.5000", "3.5833", "27.7500", "",
         "574.91", "0.00", "574.91"],
    ]  # fmt: skip
    assert {tuple(r[:3]) for r in rows[2:]} == {("2026-11-22", "2026-12-05", "draft")}


def test_detail_columns_and_rows(api, crew, manager):
    run = runs.create_draft(PERIOD, manager)

    rows = parse(download(api, run, "detail").content)

    assert (
        rows[1]
        == list(DETAIL_COLUMNS)
        == [
            "work_date",
            "is_prior_period",
            "employee_number",
            "employee_name",
            "job_number",
            "client",
            "clock_in",
            "clock_out",
            "corrected",
            "elapsed_hours",
            "lunch_deducted_hours",
            "travel_hours",
            "payable_hours",
            "hourly_rate",
            "gross",
            "adjustment",
            "final",
            "review_status",
            "warnings",
        ]
    )
    body = rows[2:]
    assert len(body) == PayrollLine.objects.count() == 5
    first = dict(zip(DETAIL_COLUMNS, body[0], strict=True))
    assert first == {
        "work_date": "2026-11-24",
        "is_prior_period": "false",
        "employee_number": "E-1",
        "employee_name": "Ana Crew",
        "job_number": "J-A",
        "client": "Acme Construction",
        "clock_in": "2026-11-24T07:00:00-05:00",
        "clock_out": "2026-11-24T11:00:00-05:00",
        "corrected": "false",
        "elapsed_hours": "4.0000",
        "lunch_deducted_hours": "0.0000",
        "travel_hours": "0.2500",
        "payable_hours": "4.2500",
        "hourly_rate": "25.0000",
        "gross": "106.25",
        "adjustment": "0.00",
        "final": "106.25",
        "review_status": "not_required",
        "warnings": "",
    }
    bo_wednesday = dict(zip(DETAIL_COLUMNS, body[-1], strict=True))
    assert (bo_wednesday["employee_name"], bo_wednesday["work_date"]) == ("Bo Field", "2026-11-25")
    assert bo_wednesday["warnings"] == "travel_over_3h"


def test_approved_exports_have_no_marker_and_their_status_in_the_name(api, crew, manager):
    run = runs.approve(runs.create_draft(PERIOD, manager), manager)

    response = download(api, run, "detail")

    assert response["Content-Disposition"] == (
        'attachment; filename="payroll_2026-11-22_2026-12-05_detail_approved.csv"'
    )
    assert parse(response.content)[0] == list(DETAIL_COLUMNS)
    runs.mark_paid(run, manager)
    assert "_summary_paid.csv" in download(api, run, "summary")["Content-Disposition"]


def test_a_cancelled_run_exports_its_empty_totals_with_a_marker(api, crew, manager):
    run = runs.cancel(runs.create_draft(PERIOD, manager), manager)
    rows = parse(download(api, run, "summary").content)
    assert rows[0] == ["CANCELLED: this run was cancelled and pays nothing."]
    assert rows[2][4:] == ["ALL EMPLOYEES", "ALL JOBS", "", "0", "0.0000", "0.0000", "0.0000",
                           "0.0000", "", "0.00", "0.00", "0.00"]  # fmt: skip


# --- Totals equal run_summary ---------------------------------------------------------------


def test_csv_totals_equal_run_summary(api, crew, manager):
    run = runs.create_draft(PERIOD, manager)
    line = run.lines.order_by("pk").first()  # a negative adjustment on a draft line
    line.adjustment_amount = Decimal("-2.50")
    line.final_amount = line.gross_pay - Decimal("2.50")
    line.save()
    totals = run_summary(run)["totals"]

    summary = parse(download(api, run, "summary").content)
    detail = parse(download(api, run, "detail").content)

    grand = dict(zip(SUMMARY_COLUMNS, summary[-1], strict=True))
    assert Decimal(grand["payable_hours"]) == totals["hours_paid"]
    assert Decimal(grand["gross"]) == totals["gross_pay"]
    assert Decimal(grand["adjustment"]) == totals["adjustment_amount"] == Decimal("-2.50")
    assert Decimal(grand["final"]) == totals["final_amount"]
    for column, key in (("payable_hours", "hours_paid"), ("final", "final_amount")):
        index = DETAIL_COLUMNS.index(column)
        assert sum(Decimal(r[index]) for r in detail[2:]) == totals[key]
    for employee in run_summary(run)["employees"]:
        (row,) = [
            dict(zip(SUMMARY_COLUMNS, r, strict=True))
            for r in summary[2:]
            if r[4] == employee["employee_name"] and r[5] == "ALL JOBS"
        ]
        assert Decimal(row["final"]) == employee["final_amount"]
    # A negative amount is a number, not a formula: no apostrophe.
    assert "-2.50" in [r[DETAIL_COLUMNS.index("adjustment")] for r in detail[2:]]


# --- Formula injection ---------------------------------------------------------------------------


@pytest.mark.parametrize("prefix", ["=", "+", "-", "@"])
def test_text_cells_that_look_like_formulas_are_escaped(
    api, manager, make_employee, make_assignment, make_job, prefix
):
    client = Client.objects.create(name=f"{prefix}Client")
    job = make_job(job_number=f"{prefix}J1", client=client)
    employee = make_employee(
        role=Role.WORKER,
        name=f'{prefix}HYPERLINK("http://x")',
        employee_number=f"{prefix}E9",
        hourly_rate=Decimal("20"),
    )
    make_assignment(employee=employee, job=job)
    work(employee, job, TUE, "08:00", "09:00")
    run = runs.create_draft(PERIOD, manager)

    for kind, columns in (("summary", SUMMARY_COLUMNS), ("detail", DETAIL_COLUMNS)):
        row = dict(zip(columns, parse(download(api, run, kind).content)[2], strict=True))
        assert row["employee_name"] == f'\'{prefix}HYPERLINK("http://x")'
        assert row["employee_number"] == f"'{prefix}E9"
        assert row["job_number"] == f"'{prefix}J1"
        assert row["client"] == f"'{prefix}Client"


# --- Permissions and input --------------------------------------------------------------------


@pytest.mark.parametrize("role", [Role.WORKER, Role.LEADHAND])
def test_export_needs_payroll_manage(crew, manager, make_employee, role):
    run = runs.create_draft(PERIOD, manager)
    client = APIClient()
    client.force_authenticate(make_employee(role=role).user)
    response = client.get(url("run-export", pk=run.pk), {"kind": "summary"})
    assert (response.status_code, response.json()["error"]["code"]) == (403, "permission_denied")
    assert APIClient().get(url("run-export", pk=run.pk)).status_code == 401


def test_export_input(api, crew, manager):
    run = runs.create_draft(PERIOD, manager)
    assert api.get(url("run-export", pk=999_999)).status_code == 404
    assert api.get(url("run-export", pk=run.pk), {"kind": "pdf"}).status_code == 400
    default = api.get(url("run-export", pk=run.pk))
    assert "_summary_DRAFT.csv" in default["Content-Disposition"]


# --- payroll_preview command ----------------------------------------------------------------


def row_counts() -> dict[str, int]:
    return {m._meta.label: m._base_manager.count() for m in apps.get_models()}


def test_the_preview_command_writes_the_csv_and_stores_nothing(crew, tmp_path):
    before = row_counts()
    path = tmp_path / "preview.csv"

    call_command(
        "payroll_preview",
        "--period-start",
        "2026-11-22",
        "--kind",
        "summary",
        "--output",
        str(path),
        stderr=StringIO(),
    )

    assert row_counts() == before
    assert not PayrollRun.objects.exists()
    rows = parse(path.read_bytes())
    assert rows[0] == ["PREVIEW: nothing is stored; these figures are not final."]
    assert rows[1] == list(SUMMARY_COLUMNS)
    assert rows[-1][4:] == ["ALL EMPLOYEES", "ALL JOBS", "", "4", "24.6667", "0.5000", "3.5833",
                            "27.7500", "", "574.91", "0.00", "574.91"]  # fmt: skip
    assert {r[2] for r in rows[2:]} == {"preview"}


def test_the_preview_command_matches_a_run_export(api, crew, manager, tmp_path):
    out = StringIO()
    call_command("payroll_preview", "--period-start", "2026-11-22", "--kind", "detail", stdout=out)
    assert out.getvalue() == preview_csv(PERIOD, "detail")

    run = runs.create_draft(PERIOD, manager)
    exported = parse(download(api, run, "detail").content)
    previewed = list(csv.reader(io.StringIO(out.getvalue())))
    assert previewed[1:] == exported[1:]  # same header and rows; only the first marker differs


def test_the_preview_command_validates_its_input(crew, tmp_path):
    with pytest.raises(CommandError, match="does not start a pay period"):
        call_command("payroll_preview", "--period-start", "2026-11-23", stdout=StringIO())
    with pytest.raises(CommandError, match="YYYY-MM-DD"):
        call_command("payroll_preview", "--period-start", "soon", stdout=StringIO())
    existing = tmp_path / "keep.csv"
    existing.write_text("keep")
    with pytest.raises(CommandError, match="already exists"):
        call_command("payroll_preview", "--period-start", "2026-11-22", "--output", str(existing))
    assert existing.read_text() == "keep"
