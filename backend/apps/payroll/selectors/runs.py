"""Read side of payroll runs: plan a period's lines, preview them, summarise a run.

Planning (``calculate_period``) reads stored attendance and applies the pure
rules in ``apps.payroll.services.calculations``. It writes nothing; the run
service stores what it returns.

What a run for period P picks up (R9): every eligible session that is not on
any payroll line yet and whose work date is from the payroll start date
(``PAYROLL_START_DATE``) to P's end, including dates before P's start (marked
prior-period). Work dates before the payroll start date were paid outside this
system: they are ignored completely, never judged, listed or picked up. Each
employee-day is judged as a whole, already-paid sessions included. A day is
**excluded** (listed, never paid) when it is incomplete, or the employee has no
hourly rate (0). Inactive employees are paid like anyone else: their sessions
were worked.

Summaries also list **review warnings** per employee-day (display only; the
thresholds are in ``apps.payroll.services.calculations``).
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal

from django.db.models import Exists, OuterRef, Q, Sum

from apps.clients.models import ClientManager
from apps.payroll.models import PayrollLine, PayrollRun, PayrollRunStatus
from apps.payroll.selectors.workdays import facts_of, with_payroll_facts
from apps.payroll.services.calculations import (
    INCOMPLETE_CLOCK_OUT_REJECTED,
    INCOMPLETE_CORRECTION_PENDING,
    INCOMPLETE_OPEN_SESSION,
    UNPAID_LUNCH_DEDUCTION_SECONDS,
    LineHours,
    PaidShare,
    calculate_hourly_pay,
    calculate_workday_lines,
    workday_warnings,
)
from apps.payroll.start_date import payroll_start_date, require_payable_period
from apps.timekeeping.models import ReviewStatus, WorkSession
from apps.timekeeping.selectors.attendance import with_effective_lunch, with_session_times
from common.pay_periods import PayPeriod

EXCLUDED_INCOMPLETE = "incomplete"
EXCLUDED_NO_HOURLY_RATE = "no_hourly_rate"

#: Human-readable labels for exclusion reasons and incomplete-day reasons.
REASON_LABELS = {
    EXCLUDED_INCOMPLETE: "Incomplete day",
    EXCLUDED_NO_HOURLY_RATE: "No hourly rate set",
    INCOMPLETE_OPEN_SESSION: "A session is still open",
    INCOMPLETE_CLOCK_OUT_REJECTED: "A refused clock-out has not been reviewed",
    INCOMPLETE_CORRECTION_PENDING: "A correction is waiting for a decision",
}


@dataclass(frozen=True)
class PlannedLine:
    """A payroll line to store: the session's time, hours and money (rate snapshot)."""

    session_id: int
    employee_id: int
    employee_name: str
    job_id: int
    job_number: str
    client_name: str
    work_date: date
    is_prior_period: bool
    hours: LineHours
    hourly_rate: Decimal
    gross_pay: Decimal
    client_id: int | None = None
    #: The job's client uses Client Managers (display: a null manager is "No Client Manager").
    client_uses_managers: bool = False
    #: The session's effective Client Manager. Job groups are (job, client manager); pay never
    #: depends on it and ``comparable()`` leaves it out.
    client_manager_id: int | None = None
    #: The day's unpaid lunch that could not be deducted (0 normally); the same on every
    #: line of the day. Drives the ``lunch_not_fully_deducted`` warning only.
    lunch_shortfall_seconds: int = 0

    @property
    def job_group(self) -> tuple[int, int | None]:
        return (self.job_id, self.client_manager_id)

    def comparable(self) -> tuple:
        """Everything that must match the stored line for a draft to be current (F1)."""
        h = self.hours
        return (
            self.session_id,
            self.work_date,
            self.is_prior_period,
            h.elapsed_seconds,
            h.lunch_deduction_seconds,
            h.travel_seconds,
            h.payable_seconds,
            h.hours_paid,
            self.hourly_rate,
            self.gross_pay,
        )


#: ``comparable()`` ends with the rate and the gross (money); see the stale-draft details.
MONEY_FIELDS = 2


def stored_comparable(line: PayrollLine) -> tuple:
    """The stored counterpart of ``PlannedLine.comparable``."""
    return (
        line.session_id,
        line.work_date,
        line.is_prior_period,
        line.elapsed_seconds,
        line.lunch_deduction_seconds,
        line.travel_seconds,
        line.payable_seconds,
        line.hours_paid,
        line.hourly_rate_applied,
        line.gross_pay,
    )


@dataclass(frozen=True)
class Exclusion:
    """An employee-day held back from the run, with why."""

    employee_id: int
    employee_name: str
    work_date: date
    reasons: tuple[str, ...]
    #: For ``incomplete``: ``open_session`` and/or ``clock_out_rejected``.
    incomplete_reasons: tuple[str, ...] = ()


@dataclass
class PeriodCalculation:
    period: PayPeriod
    lines: list[PlannedLine] = field(default_factory=list)
    exclusions: list[Exclusion] = field(default_factory=list)


def _unpaid(replacing: PayrollRun | None) -> Q:
    """No payroll line, or (when recalculating a draft) a line of that draft."""
    condition = Q(payroll_line__isnull=True)
    if replacing is not None:
        condition |= Q(payroll_line__payroll_run=replacing)
    return condition


def _days_to_consider(period: PayPeriod, replacing: PayrollRun | None):
    """Sessions of every employee-day from the payroll start date to the period's end
    with an unpaid, non-rejected session; all sessions of those days are returned, paid
    ones included (one query)."""
    unpaid_same_day = (
        WorkSession.objects.filter(
            assignment__employee=OuterRef("assignment__employee"), work_date=OuterRef("work_date")
        )
        .filter(_unpaid(replacing))
        .exclude(review_status=ReviewStatus.REJECTED)
    )
    return (
        with_payroll_facts(
            WorkSession.objects.filter(
                work_date__gte=payroll_start_date(), work_date__lte=period.end
            ).filter(Exists(unpaid_same_day))
        )
        .select_related("assignment__employee", "assignment__job__client", "payroll_line")
        .order_by("assignment__employee__name", "assignment__employee_id", "work_date", "pk")
    )


def _line_of(session: WorkSession) -> PayrollLine | None:
    """The session's payroll line (loaded by select_related), or None."""
    try:
        return session.payroll_line
    except PayrollLine.DoesNotExist:
        return None


def calculate_period(
    period: PayPeriod, *, replacing: PayrollRun | None = None
) -> PeriodCalculation:
    """Plan the lines a run for ``period`` would hold now. Reads only (two queries).

    ``replacing``: a draft whose own lines count as not yet paid, so the result is
    what regenerating that draft would produce (used to detect a stale draft).
    """
    replacing_id = replacing.pk if replacing is not None else None
    days: dict[tuple[int, date], list[WorkSession]] = defaultdict(list)
    for session in _days_to_consider(period, replacing):
        days[(session.assignment.employee_id, session.work_date)].append(session)

    result = PeriodCalculation(period=period)
    for (employee_id, work_date), sessions in days.items():
        employee = sessions[0].assignment.employee
        paid = []
        for s in sessions:
            line = _line_of(s)
            if line is not None and line.payroll_run_id != replacing_id:
                paid.append(PaidShare(s.pk, line.lunch_deduction_seconds))
        computed = calculate_workday_lines(
            employee_id=employee_id,
            work_date=work_date,
            sessions=[facts_of(s) for s in sessions],
            # The effective lunch of the day (a correction, else the recorded choice) and
            # the session that carries it first; the same on every session of the day.
            lunch=sessions[0].workday_lunch,
            final_session_id=sessions[0].workday_final_session_id,
            paid=paid,
        )
        reasons = []
        if employee.hourly_rate <= 0:
            reasons.append(EXCLUDED_NO_HOURLY_RATE)
        if not computed.workday.is_complete:
            reasons.append(EXCLUDED_INCOMPLETE)
        if reasons:
            result.exclusions.append(
                Exclusion(
                    employee_id=employee_id,
                    employee_name=employee.name,
                    work_date=work_date,
                    reasons=tuple(reasons),
                    incomplete_reasons=computed.workday.incomplete_reasons,
                )
            )
            continue
        by_id = {s.pk: s for s in sessions}
        for hours in computed.lines:
            job = by_id[hours.session_id].assignment.job
            result.lines.append(
                PlannedLine(
                    session_id=hours.session_id,
                    employee_id=employee_id,
                    employee_name=employee.name,
                    job_id=job.pk,
                    job_number=job.job_number,
                    client_name=job.client.name if job.client_id else "",
                    client_id=job.client_id,
                    client_uses_managers=bool(job.client_id and job.client.uses_client_managers),
                    # Display only: pay never depends on it, and ``comparable()`` leaves it out,
                    # so changing it never makes a draft stale.
                    client_manager_id=by_id[hours.session_id].effective_client_manager_id,
                    work_date=work_date,
                    is_prior_period=work_date < period.start,
                    hours=hours,
                    hourly_rate=employee.hourly_rate,
                    gross_pay=calculate_hourly_pay(
                        approved_hours=hours.hours_paid, hourly_rate=employee.hourly_rate
                    ),
                    lunch_shortfall_seconds=computed.lunch_shortfall_seconds,
                )
            )
    return result


# --- Summaries ---------------------------------------------------------------------------


@dataclass(frozen=True)
class _Row:
    """One line, from a plan or from storage, as the summary reads it."""

    employee_id: int
    employee_name: str
    job_id: int
    job_number: str
    client_name: str
    work_date: date
    is_prior_period: bool
    elapsed_seconds: int
    lunch_deduction_seconds: int
    travel_seconds: int
    payable_seconds: int
    hours_paid: Decimal
    hourly_rate: Decimal
    gross_pay: Decimal
    adjustment_amount: Decimal
    final_amount: Decimal
    session_id: int
    clock_in: datetime | None
    clock_out: datetime | None
    corrected: bool
    client_id: int | None = None
    client_manager_id: int | None = None
    client_manager_name: str = ""
    client_uses_managers: bool = False
    #: The day's unpaid lunch was not fully deducted (see ``lunch_shortfall_days``).
    lunch_short: bool = False


_TIME = ("elapsed_seconds", "lunch_deduction_seconds", "travel_seconds", "payable_seconds")
_MONEY = ("hours_paid", "gross_pay", "adjustment_amount", "final_amount")


def _totals(rows) -> dict:
    totals = {name: sum(getattr(r, name) for r in rows) for name in _TIME}
    totals.update({name: sum((getattr(r, name) for r in rows), Decimal(0)) for name in _MONEY})
    return totals


def _session(row: _Row) -> dict:
    """One line (session) of a day: effective times, its job and its own time and money."""
    return {
        "session_id": row.session_id,
        "job_id": row.job_id,
        "job_number": row.job_number,
        "client_name": row.client_name,
        "clock_in": row.clock_in,
        "clock_out": row.clock_out,
        "corrected": row.corrected,
        **_totals([row]),
    }


def _sessions(day_rows: list[_Row]) -> list[dict]:
    ordered = sorted(
        day_rows,
        key=lambda r: (r.clock_in is None, r.clock_in or datetime.min, r.session_id),
    )
    return [_session(r) for r in ordered]


def _day_warnings(day_rows: list[_Row]) -> list[str]:
    """Review warnings of one employee-day (all its jobs), display only."""
    totals = _totals(day_rows)
    return workday_warnings(
        travel_seconds=totals["travel_seconds"],
        payable_seconds=totals["payable_seconds"],
        session_elapsed_seconds=[r.elapsed_seconds for r in day_rows],
        lunch_not_fully_deducted=any(r.lunch_short for r in day_rows),
    )


def _day(day: date, day_rows: list[_Row]) -> dict:
    return {
        "work_date": day,
        "is_prior_period": day_rows[0].is_prior_period,
        **_totals(day_rows),
        "warnings": _day_warnings(day_rows),
        "sessions": _sessions(day_rows),
    }


def _job_groups(rows: list[_Row]) -> list[dict]:
    """The job view: one entry per (job, client manager), built from the same rows as the
    employee view, so every total agrees. ``client_manager`` is ``{id, name}`` (the session's
    effective Client Manager), or null for sessions with none: the "No Client Manager" group."""
    groups: dict[tuple[int, int | None], list[_Row]] = defaultdict(list)
    employee_days: dict[tuple[int, date], list[_Row]] = defaultdict(list)
    for row in rows:
        groups[(row.job_id, row.client_manager_id)].append(row)
        employee_days[(row.employee_id, row.work_date)].append(row)
    # A warning belongs to the employee-day (all its jobs), so a job's day repeats it.
    day_warnings = {key: _day_warnings(day_rows) for key, day_rows in employee_days.items()}

    def order(item):
        (job_id, manager_id), group = item
        # Within a client and job, named managers first (by name), then "no Client Manager".
        return (
            group[0].client_name.casefold(),
            group[0].job_number,
            job_id,
            manager_id is None,
            group[0].client_manager_name.casefold(),
            manager_id or 0,
        )

    result = []
    for (job_id, manager_id), group in sorted(groups.items(), key=order):
        by_employee: dict[int, list[_Row]] = defaultdict(list)
        for row in group:
            by_employee[row.employee_id].append(row)
        employees = []
        for employee_rows in sorted(
            by_employee.values(), key=lambda r: (r[0].employee_name, r[0].employee_id)
        ):
            days: dict[date, list[_Row]] = defaultdict(list)
            for row in employee_rows:
                days[row.work_date].append(row)
            employees.append(
                {
                    "employee_id": employee_rows[0].employee_id,
                    "employee_name": employee_rows[0].employee_name,
                    **_totals(employee_rows),
                    "days": [
                        {
                            "work_date": day,
                            "is_prior_period": day_rows[0].is_prior_period,
                            **_totals(day_rows),
                            "warnings": day_warnings[(day_rows[0].employee_id, day)],
                            "sessions": _sessions(day_rows),
                        }
                        for day, day_rows in sorted(days.items())
                    ],
                }
            )
        first = group[0]
        result.append(
            {
                "job_id": job_id,
                "job_number": first.job_number,
                "client_id": first.client_id,
                "client_name": first.client_name,
                # Whether the client uses Client Managers: a null manager then reads
                # "No Client Manager" and can be fixed by a correction before invoicing.
                "client_uses_client_managers": first.client_uses_managers,
                "client_manager": (
                    None
                    if manager_id is None
                    else {"id": manager_id, "name": first.client_manager_name}
                ),
                **_totals(group),
                "employees": employees,
            }
        )
    return result


def _summarise(rows: list[_Row]) -> dict:
    """Per employee: totals, per-job subtotals (R10), per-day detail and review warnings.

    An employee's total is the sum of their lines' final amounts; it may differ
    by a cent from total hours x rate, because money is rounded per line (ADR 005).
    """
    by_employee: dict[int, list[_Row]] = defaultdict(list)
    for row in rows:
        by_employee[row.employee_id].append(row)
    employees = []
    ordered = sorted(by_employee.values(), key=lambda r: (r[0].employee_name, r[0].employee_id))
    for employee_rows in ordered:
        jobs: dict[int, list[_Row]] = defaultdict(list)
        days: dict[date, list[_Row]] = defaultdict(list)
        for row in employee_rows:
            jobs[row.job_id].append(row)
            days[row.work_date].append(row)
        first = employee_rows[0]
        employees.append(
            {
                "employee_id": first.employee_id,
                "employee_name": first.employee_name,
                "hourly_rates": sorted({r.hourly_rate for r in employee_rows}),
                **_totals(employee_rows),
                "jobs": [
                    {
                        "job_id": job_rows[0].job_id,
                        "job_number": job_rows[0].job_number,
                        "client_name": job_rows[0].client_name,
                        **_totals(job_rows),
                    }
                    for job_rows in sorted(jobs.values(), key=lambda r: r[0].job_number)
                ],
                "days": [_day(day, day_rows) for day, day_rows in sorted(days.items())],
            }
        )
    warnings = [
        {
            "employee_id": employee["employee_id"],
            "employee_name": employee["employee_name"],
            "work_date": day["work_date"],
            "warnings": day["warnings"],
        }
        for employee in employees
        for day in employee["days"]
        if day["warnings"]
    ]
    return {
        "employees": employees,
        "jobs": _job_groups(rows),
        "totals": _totals(rows),
        "warnings": warnings,
    }


def exclusion_rows(exclusions: list[Exclusion]) -> list[dict]:
    return [
        {
            "employee_id": e.employee_id,
            "employee_name": e.employee_name,
            "work_date": e.work_date,
            "reasons": list(e.reasons),
            "reason_labels": [REASON_LABELS[r] for r in e.reasons],
            "incomplete_reasons": list(e.incomplete_reasons),
            "incomplete_labels": [REASON_LABELS[r] for r in e.incomplete_reasons],
        }
        for e in sorted(exclusions, key=lambda e: (e.employee_name, e.employee_id, e.work_date))
    ]


def _session_times(session_ids) -> dict[int, tuple]:
    """Per session: effective clock-in and clock-out, whether a correction changed pay-relevant
    things, and the effective Client Manager id (one query)."""
    return {
        row["pk"]: (
            row["clock_in_at"],
            row["clock_out_at"],
            row["is_corrected"],
            row["effective_client_manager_id"],
        )
        for row in with_session_times(WorkSession.objects.filter(pk__in=list(session_ids))).values(
            "pk", "clock_in_at", "clock_out_at", "is_corrected", "effective_client_manager_id"
        )
    }


def _manager_names(manager_ids) -> dict[int, str]:
    """Client Manager names (``{id: name}``, one query): names only, never contact details."""
    ids = {pk for pk in manager_ids if pk is not None}
    if not ids:
        return {}
    return dict(ClientManager.objects.filter(pk__in=ids).values_list("pk", "name"))


def lunch_shortfall_days(days) -> set[tuple[int, date]]:
    """Which stored employee-days did not lose their whole unpaid lunch (two queries).

    A day finished with an **unpaid** lunch should lose ``min(30 min, elapsed)`` across
    all its lines, whichever runs they are in. When part of the day was paid earlier
    (without enough lunch) and the rest was too short to carry it, the lines add up to
    less. Display only: payroll pays the lines as stored.
    """
    days = set(days)
    if not days:
        return set()
    unpaid = {
        (row["assignment__employee_id"], row["work_date"])
        for row in with_effective_lunch(
            WorkSession.objects.filter(
                assignment__employee_id__in={e for e, _ in days},
                work_date__in={d for _, d in days},
            )
        )
        .filter(workday_lunch="unpaid")
        .values("assignment__employee_id", "work_date")
        .distinct()
    } & days
    if not unpaid:
        return set()
    totals = (
        PayrollLine.objects.filter(
            session__assignment__employee_id__in={e for e, _ in unpaid},
            work_date__in={d for _, d in unpaid},
        )
        .values("session__assignment__employee_id", "work_date")
        .annotate(elapsed=Sum("elapsed_seconds"), lunch=Sum("lunch_deduction_seconds"))
    )
    short = set()
    for row in totals:
        key = (row["session__assignment__employee_id"], row["work_date"])
        if key in unpaid and row["lunch"] < min(UNPAID_LUNCH_DEDUCTION_SECONDS, row["elapsed"]):
            short.add(key)
    return short


def preview_period(period: PayPeriod) -> dict:
    """What a new run for ``period`` would hold now, without storing anything.

    Refuses a period that ends before the payroll start date."""
    require_payable_period(period)
    plan = calculate_period(period)
    times = _session_times(line.session_id for line in plan.lines)
    names = _manager_names(line.client_manager_id for line in plan.lines)
    rows = [
        _Row(
            employee_id=line.employee_id,
            employee_name=line.employee_name,
            job_id=line.job_id,
            job_number=line.job_number,
            client_name=line.client_name,
            work_date=line.work_date,
            is_prior_period=line.is_prior_period,
            elapsed_seconds=line.hours.elapsed_seconds,
            lunch_deduction_seconds=line.hours.lunch_deduction_seconds,
            travel_seconds=line.hours.travel_seconds,
            payable_seconds=line.hours.payable_seconds,
            hours_paid=line.hours.hours_paid,
            hourly_rate=line.hourly_rate,
            gross_pay=line.gross_pay,
            adjustment_amount=Decimal("0.00"),
            final_amount=line.gross_pay,
            session_id=line.session_id,
            clock_in=times[line.session_id][0],
            clock_out=times[line.session_id][1],
            corrected=times[line.session_id][2],
            client_id=line.client_id,
            client_manager_id=line.client_manager_id,
            client_manager_name=names.get(line.client_manager_id, ""),
            client_uses_managers=line.client_uses_managers,
            lunch_short=line.lunch_shortfall_seconds > 0,
        )
        for line in plan.lines
    ]
    return {
        "period_start": period.start,
        "period_end": period.end,
        **_summarise(rows),
        "excluded": exclusion_rows(plan.exclusions),
    }


def run_summary(run: PayrollRun) -> dict:
    """A stored run's lines, grouped (one query), with review warnings.

    **Draft runs only** also get ``excluded``: the employee-days up to the
    period's end that are not on any line and cannot be paid yet, recalculated
    now. Approved and paid runs leave the key out: exclusions are not stored,
    and a list recalculated later would not describe what was held back when
    the run was approved.
    """
    lines = PayrollLine.objects.filter(payroll_run=run).select_related(
        "session__assignment__employee", "session__assignment__job__client"
    )
    lines = list(lines)
    times = _session_times(line.session_id for line in lines)
    names = _manager_names(times[line.session_id][3] for line in lines)
    short_days = lunch_shortfall_days(
        {(line.session.assignment.employee_id, line.work_date) for line in lines}
    )
    rows = [
        _Row(
            employee_id=line.session.assignment.employee_id,
            employee_name=line.session.assignment.employee.name,
            job_id=line.session.assignment.job_id,
            job_number=line.session.assignment.job.job_number,
            client_name=(
                line.session.assignment.job.client.name
                if line.session.assignment.job.client_id
                else ""
            ),
            work_date=line.work_date,
            is_prior_period=line.is_prior_period,
            elapsed_seconds=line.elapsed_seconds,
            lunch_deduction_seconds=line.lunch_deduction_seconds,
            travel_seconds=line.travel_seconds,
            payable_seconds=line.payable_seconds,
            hours_paid=line.hours_paid,
            hourly_rate=line.hourly_rate_applied,
            gross_pay=line.gross_pay,
            adjustment_amount=line.adjustment_amount,
            final_amount=line.final_amount,
            session_id=line.session_id,
            clock_in=times[line.session_id][0],
            clock_out=times[line.session_id][1],
            corrected=times[line.session_id][2],
            client_id=line.session.assignment.job.client_id,
            client_manager_id=times[line.session_id][3],
            client_manager_name=names.get(times[line.session_id][3], ""),
            client_uses_managers=bool(
                line.session.assignment.job.client_id
                and line.session.assignment.job.client.uses_client_managers
            ),
            lunch_short=(line.session.assignment.employee_id, line.work_date) in short_days,
        )
        for line in lines
    ]
    summary = {
        "run_id": run.pk,
        "status": run.status,
        "period_start": run.period_start,
        "period_end": run.period_end,
        **_summarise(rows),
    }
    if run.status == PayrollRunStatus.DRAFT:
        period = PayPeriod(run.period_start, run.period_end)
        # The draft's own lines count as unpaid, so days that became incomplete since it was
        # generated (a correction requested later, a session reopened) are listed.
        summary["excluded"] = exclusion_rows(calculate_period(period, replacing=run).exclusions)
    return summary
