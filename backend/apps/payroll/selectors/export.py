"""Payroll CSV export (CP-4b): a stored run, or a preview of a period. Read-only.

Three kinds:

- ``summary``: one row per employee per job, then one total row per employee
  (``job_number`` = ``ALL JOBS``) and a grand total row (``employee_name`` =
  ``ALL EMPLOYEES``).
- ``detail``: one row per payroll line (session). ``clock_in`` and ``clock_out``
  are the **effective** times (ADR 013); ``corrected`` says whether an approved
  correction changed either of them.

- ``timelog``: one row per line (session), laid out like the company's TIME LOG
  spreadsheet (Client, Manager, Job#, Employee, Start, Finish, Travel, hours),
  sorted by client, Manager, job, employee, date and start (sessions with no
  Manager after the named ones within a client); see ``TIMELOG_COLUMNS``. Its
  hours have 2 decimals; Manager is the session's effective Client Manager (blank when none).
  The date is the work date (the clock-in's date, also for overnight sessions).

Hours have 4 decimals and money 2, as in the API (``timelog`` hours: 2).
``payable_hours`` is the sum of the lines' ``hours_paid``, and money the sum of
the lines' amounts, so the totals equal ``run_summary`` exactly.
``elapsed_hours``, ``lunch_deducted_hours`` and ``travel_hours`` are each row's
seconds / 3600 rounded half-up to 4 decimals (informational). Drafts, previews
and cancelled runs start with a row saying the figures are not final, except
``timelog``, whose header is always the first row.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from datetime import date, datetime
from decimal import ROUND_HALF_UP, Decimal

from apps.payroll.models import PayrollLine, PayrollRun, PayrollRunStatus
from apps.payroll.redaction import strip_money_columns
from apps.payroll.selectors.runs import calculate_period, lunch_shortfall_days
from apps.payroll.services.calculations import workday_warnings
from apps.payroll.start_date import require_payable_period
from apps.timekeeping.models import WorkSession
from apps.timekeeping.selectors.attendance import with_client_manager_name, with_session_times
from common.csv_safety import csv_text
from common.pay_periods import PayPeriod
from common.timezones import to_company_time

KINDS = ("summary", "detail", "timelog")

SUMMARY_COLUMNS = (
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
)
DETAIL_COLUMNS = (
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
)

#: The spreadsheet's columns, in its order, then the extras.
TIMELOG_COLUMNS = (
    "Date",
    "Day",
    "Month",
    "Year",
    "Client",
    "Manager",
    "Job#",
    "Employee",
    "Start",
    "Finish",
    "Travel",
    "Work Hours",
    "Total Hours",
    "Notes",
    "Lunch Deducted",
    "Corrected",
    "Session ID",
)

_DAYS = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")
_MONTHS = (
    "January",
    "February",
    "March",
    "April",
    "May",
    "June",
    "July",
    "August",
    "September",
    "October",
    "November",
    "December",
)

NOT_FINAL = {
    PayrollRunStatus.DRAFT: "DRAFT: these figures are not final until the run is approved.",
    PayrollRunStatus.CANCELLED: "CANCELLED: this run was cancelled and pays nothing.",
    "preview": "PREVIEW: nothing is stored; these figures are not final.",
}

_HOURS = Decimal("0.0001")
_HOURS_2DP = Decimal("0.01")
_MONEY = Decimal("0.01")


@dataclass(frozen=True)
class ExportLine:
    session_id: int
    employee_id: int
    employee_number: str
    employee_name: str
    job_number: str
    client_name: str
    work_date: date
    is_prior_period: bool
    #: Effective times (ADR 013): an approved correction overrides the punch.
    clock_in: datetime | None
    clock_out: datetime | None
    corrected: bool
    elapsed_seconds: int
    lunch_deduction_seconds: int
    travel_seconds: int
    hours_paid: Decimal
    hourly_rate: Decimal
    gross_pay: Decimal
    adjustment_amount: Decimal
    final_amount: Decimal
    review_status: str
    #: The day's unpaid lunch was not fully deducted (display only; see runs.lunch_shortfall_days).
    lunch_short: bool = False
    #: The session's effective Client Manager (a name), or "" (ADR 012, Phase 4 revised).
    client_manager_name: str = ""


def _hours(seconds: int) -> Decimal:
    return (Decimal(seconds) / Decimal(3600)).quantize(_HOURS, ROUND_HALF_UP)


def _money(value: Decimal) -> Decimal:
    return value.quantize(_MONEY)


def _session_facts(session_ids) -> dict[int, dict]:
    """Effective clock times, correction flag, review status, employee number and Client Manager
    name (one query)."""
    return {
        row["pk"]: row
        for row in with_client_manager_name(
            with_session_times(WorkSession.objects.filter(pk__in=list(session_ids)))
        ).values(
            "pk",
            "clock_in_at",
            "clock_out_at",
            "is_corrected",
            "review_status",
            "assignment__employee__employee_number",
            "effective_client_manager_name",
        )
    }


def run_lines(run: PayrollRun) -> list[ExportLine]:
    """A stored run's lines (two queries)."""
    lines = list(
        PayrollLine.objects.filter(payroll_run=run).select_related(
            "session__assignment__employee", "session__assignment__job__client"
        )
    )
    facts = _session_facts(line.session_id for line in lines)
    short_days = lunch_shortfall_days(
        {(line.session.assignment.employee_id, line.work_date) for line in lines}
    )
    return [
        ExportLine(
            session_id=line.session_id,
            employee_id=line.session.assignment.employee_id,
            employee_number=line.session.assignment.employee.employee_number or "",
            employee_name=line.session.assignment.employee.name,
            job_number=line.session.assignment.job.job_number,
            client_name=(
                line.session.assignment.job.client.name
                if line.session.assignment.job.client_id
                else ""
            ),
            work_date=line.work_date,
            is_prior_period=line.is_prior_period,
            clock_in=facts[line.session_id]["clock_in_at"],
            clock_out=facts[line.session_id]["clock_out_at"],
            corrected=facts[line.session_id]["is_corrected"],
            elapsed_seconds=line.elapsed_seconds,
            lunch_deduction_seconds=line.lunch_deduction_seconds,
            travel_seconds=line.travel_seconds,
            hours_paid=line.hours_paid,
            hourly_rate=line.hourly_rate_applied,
            gross_pay=line.gross_pay,
            adjustment_amount=line.adjustment_amount,
            final_amount=line.final_amount,
            review_status=facts[line.session_id]["review_status"],
            lunch_short=(line.session.assignment.employee_id, line.work_date) in short_days,
            client_manager_name=facts[line.session_id]["effective_client_manager_name"] or "",
        )
        for line in lines
    ]


def preview_lines(period: PayPeriod) -> list[ExportLine]:
    """What a new run for ``period`` would hold now (reads only)."""
    require_payable_period(period)
    plan = calculate_period(period)
    facts = _session_facts(line.session_id for line in plan.lines)
    return [
        ExportLine(
            session_id=line.session_id,
            employee_id=line.employee_id,
            employee_number=facts[line.session_id]["assignment__employee__employee_number"] or "",
            employee_name=line.employee_name,
            job_number=line.job_number,
            client_name=line.client_name,
            work_date=line.work_date,
            is_prior_period=line.is_prior_period,
            clock_in=facts[line.session_id]["clock_in_at"],
            clock_out=facts[line.session_id]["clock_out_at"],
            corrected=facts[line.session_id]["is_corrected"],
            elapsed_seconds=line.hours.elapsed_seconds,
            lunch_deduction_seconds=line.hours.lunch_deduction_seconds,
            travel_seconds=line.hours.travel_seconds,
            hours_paid=line.hours.hours_paid,
            hourly_rate=line.hourly_rate,
            gross_pay=line.gross_pay,
            adjustment_amount=Decimal("0.00"),
            final_amount=line.gross_pay,
            review_status=facts[line.session_id]["review_status"],
            lunch_short=line.lunch_shortfall_seconds > 0,
            client_manager_name=facts[line.session_id]["effective_client_manager_name"] or "",
        )
        for line in plan.lines
    ]


def _ordered(lines: list[ExportLine]) -> list[ExportLine]:
    return sorted(
        lines,
        key=lambda x: (
            x.employee_name,
            x.employee_id,
            x.work_date,
            x.clock_in.timestamp() if x.clock_in else 0.0,
            x.job_number,
        ),
    )


def _amounts(lines: list[ExportLine]) -> list[object]:
    """elapsed, lunch, travel, payable hours, rate, gross, adjustment, final."""
    rates = {x.hourly_rate for x in lines}
    return [
        _hours(sum(x.elapsed_seconds for x in lines)),
        _hours(sum(x.lunch_deduction_seconds for x in lines)),
        _hours(sum(x.travel_seconds for x in lines)),
        sum((x.hours_paid for x in lines), Decimal(0)).quantize(_HOURS),
        rates.pop().quantize(_HOURS) if len(rates) == 1 else "",
        _money(sum((x.gross_pay for x in lines), Decimal(0))),
        _money(sum((x.adjustment_amount for x in lines), Decimal(0))),
        _money(sum((x.final_amount for x in lines), Decimal(0))),
    ]


def summary_rows(lines: list[ExportLine], *, period: PayPeriod, status: str) -> list[list]:
    head = [period.start.isoformat(), period.end.isoformat(), status]
    by_employee: dict[int, list[ExportLine]] = defaultdict(list)
    for line in _ordered(lines):
        by_employee[line.employee_id].append(line)
    rows = []
    for employee_lines in by_employee.values():
        first = employee_lines[0]
        by_job: dict[str, list[ExportLine]] = defaultdict(list)
        for line in employee_lines:
            by_job[line.job_number].append(line)
        for job_number in sorted(by_job):
            job_lines = by_job[job_number]
            rows.append(
                [
                    *head,
                    first.employee_number,
                    first.employee_name,
                    job_number,
                    job_lines[0].client_name,
                    len({x.work_date for x in job_lines}),
                    *_amounts(job_lines),
                ]
            )
        rows.append(
            [
                *head,
                first.employee_number,
                first.employee_name,
                "ALL JOBS",
                "",
                len({x.work_date for x in employee_lines}),
                *_amounts(employee_lines),
            ]
        )
    rows.append(
        [
            *head,
            "",
            "ALL EMPLOYEES",
            "ALL JOBS",
            "",
            len({(x.employee_id, x.work_date) for x in lines}),
            *_amounts(lines),
        ]
    )
    return rows


def hours_2dp(seconds: int) -> Decimal:
    return (Decimal(seconds) / Decimal(3600)).quantize(_HOURS_2DP, ROUND_HALF_UP)


def _hhmm(instant: datetime | None) -> str:
    return to_company_time(instant).strftime("%H:%M") if instant else ""


def corrected_text(corrected: bool) -> str:
    """The TIME LOG's "Corrected" cell, shared with the invoice CSV."""
    return "true" if corrected else "false"


def timelog_row(
    *,
    work_date: date,
    client_name: str,
    manager_name: str,
    job_number: str,
    employee_name: str,
    start: datetime | None,
    finish: datetime | None,
    elapsed_seconds: int,
    lunch_deduction_seconds: int,
    travel_seconds: int,
    notes: str,
    corrected: str,
    session_id: int,
) -> list:
    """One TIME LOG row (see ``TIMELOG_COLUMNS``), from seconds. The single place the layout and
    the 2-decimal hours are built, shared with the invoice CSV (ADR 015) so they never drift.

    Work Hours = elapsed - lunch; Total Hours = Work Hours + Travel; each rounded once."""
    work = elapsed_seconds - lunch_deduction_seconds
    return [
        work_date.isoformat(),
        _DAYS[work_date.weekday()],
        _MONTHS[work_date.month - 1],
        work_date.year,
        client_name,
        manager_name,
        job_number,
        employee_name,
        _hhmm(start),
        _hhmm(finish),
        hours_2dp(travel_seconds),
        hours_2dp(work),
        hours_2dp(work + travel_seconds),
        notes,
        hours_2dp(lunch_deduction_seconds),
        corrected,
        session_id,
    ]


def timelog_rows(lines: list[ExportLine]) -> list[list]:
    """One row per line, in the TIME LOG spreadsheet's layout (see ``TIMELOG_COLUMNS``).

    Work Hours = elapsed - lunch; Total Hours = Work Hours + Travel, all from the
    line's own seconds, so the rows add up to the job view (to the rounding of each
    row). Manager is the session's effective Client Manager (blank when none); Notes is empty.
    """
    ordered = sorted(
        lines,
        key=lambda x: (
            x.client_name.casefold(),
            # The spreadsheet's order: Client, Manager, Job#. Named managers first, then none.
            x.client_manager_name == "",
            x.client_manager_name.casefold(),
            x.job_number,
            x.employee_name.casefold(),
            x.employee_id,
            x.work_date,
            x.clock_in.timestamp() if x.clock_in else 0.0,
            x.session_id,
        ),
    )
    return [
        timelog_row(
            work_date=line.work_date,
            client_name=line.client_name,
            manager_name=line.client_manager_name,
            job_number=line.job_number,
            employee_name=line.employee_name,
            start=line.clock_in,
            finish=line.clock_out,
            elapsed_seconds=line.elapsed_seconds,
            lunch_deduction_seconds=line.lunch_deduction_seconds,
            travel_seconds=line.travel_seconds,
            notes="",
            corrected=corrected_text(line.corrected),
            session_id=line.session_id,
        )
        for line in ordered
    ]


def _iso(instant: datetime | None) -> str:
    return to_company_time(instant).isoformat() if instant else ""


def detail_rows(lines: list[ExportLine]) -> list[list]:
    days: dict[tuple[int, date], list[ExportLine]] = defaultdict(list)
    for line in lines:
        days[(line.employee_id, line.work_date)].append(line)
    warnings = {
        key: workday_warnings(
            travel_seconds=sum(x.travel_seconds for x in day),
            payable_seconds=sum(
                x.elapsed_seconds - x.lunch_deduction_seconds + x.travel_seconds for x in day
            ),
            session_elapsed_seconds=[x.elapsed_seconds for x in day],
            lunch_not_fully_deducted=any(x.lunch_short for x in day),
        )
        for key, day in days.items()
    }
    return [
        [
            line.work_date.isoformat(),
            "true" if line.is_prior_period else "false",
            line.employee_number,
            line.employee_name,
            line.job_number,
            line.client_name,
            _iso(line.clock_in),
            _iso(line.clock_out),
            "true" if line.corrected else "false",
            *_amounts([line]),
            line.review_status,
            ";".join(warnings[(line.employee_id, line.work_date)]),
        ]
        for line in _ordered(lines)
    ]


def render(
    lines: list[ExportLine], *, kind: str, period: PayPeriod, status: str, show_pay: bool = True
) -> str:
    """The CSV text (without the BOM): optional not-final row, header, rows. Without ``show_pay``
    the Summary and Detail layouts lose their money columns (removed, not blanked); the TIME LOG
    is hours only and the same for everyone."""
    if kind not in KINDS:
        raise ValueError(f"Unknown export kind: {kind!r}")
    rows: list[list] = []
    # The TIME LOG is imported into a spreadsheet: its header is always row 1 (the file
    # name already carries the status). The other kinds start with a not-final row.
    if status in NOT_FINAL and kind != "timelog":
        rows.append([NOT_FINAL[status]])
    if kind == "timelog":
        rows.append(list(TIMELOG_COLUMNS))
        rows.extend(timelog_rows(lines))
    else:
        header = list(SUMMARY_COLUMNS if kind == "summary" else DETAIL_COLUMNS)
        body = (
            summary_rows(lines, period=period, status=status)
            if kind == "summary"
            else detail_rows(lines)
        )
        rows.extend(strip_money_columns([header, *body], header, show_pay=show_pay))
    return csv_text(rows)


def export_filename(run: PayrollRun, kind: str) -> str:
    status = "DRAFT" if run.status == PayrollRunStatus.DRAFT else run.status
    return f"payroll_{run.period_start}_{run.period_end}_{kind}_{status}.csv"


def run_csv(run: PayrollRun, kind: str, *, show_pay: bool = True) -> tuple[str, str]:
    """(file name, CSV text without the BOM) for a stored run."""
    period = PayPeriod(run.period_start, run.period_end)
    return export_filename(run, kind), render(
        run_lines(run), kind=kind, period=period, status=run.status, show_pay=show_pay
    )


def preview_csv(period: PayPeriod, kind: str) -> str:
    """CSV text (without the BOM) for a preview of ``period``. Stores nothing."""
    return render(preview_lines(period), kind=kind, period=period, status="preview")
