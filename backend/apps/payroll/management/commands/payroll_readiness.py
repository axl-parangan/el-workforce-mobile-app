"""Go-live readiness report for one pay period, as plain text. Changes nothing.

Looks at attendance from ``PAYROLL_START_DATE`` to the period's end and lists what
would block or distort a first payroll run, then the figures ``preview_period``
computes. Everything runs in a PostgreSQL ``READ ONLY`` transaction that is always
rolled back, and it takes no locks.

    python manage.py payroll_readiness --period-start 2026-12-06

Ends with ``READY`` (nothing blocking) or ``NOT READY``: employees with sessions
but no hourly rate, open sessions, pending corrections, or days held back by a
refused clock-out, and (only for periods the job sign-off gate applies to,
``JOB_SIGNOFF_REQUIRED_FROM``) job groups that are not signed off or changed since sign-off.
Review warnings and the figures never block.

Exit status: 0 when READY, 1 when NOT READY (the report is still written to
stdout), so a release script can stop on it. A bad ``--period-start`` is a
``CommandError`` (also status 1, message on stderr).
"""

from __future__ import annotations

from datetime import date
from decimal import Decimal

from django.core.management.base import BaseCommand, CommandError
from django.db import connection, transaction
from django.utils import timezone

from apps.payroll.models import PayrollRun, PayrollRunStatus
from apps.payroll.selectors.runs import (
    calculate_period,
    exclusion_rows,
    preview_period,
    run_summary,
)
from apps.payroll.selectors.signoffs import blocking as unsigned_groups
from apps.payroll.selectors.signoffs import gate_applies, group_states
from apps.payroll.services.calculations import (
    INCOMPLETE_CLOCK_OUT_REJECTED,
    WARNING_LUNCH_NOT_FULLY_DEDUCTED,
    WARNING_PAYABLE_OVER_14H,
    WARNING_SESSION_OVER_16H,
    WARNING_TRAVEL_OVER_3H,
)
from apps.payroll.start_date import payroll_start_date, require_payable_period
from apps.timekeeping.models import (
    AttendanceCorrection,
    CorrectionStatus,
    ReviewStatus,
    SessionStatus,
    WorkSession,
)
from apps.timekeeping.selectors.attendance import with_session_times
from apps.workforce.models import Employee
from common.exceptions import ApplicationError
from common.pay_periods import period_for

WARNING_LABELS = {
    WARNING_TRAVEL_OVER_3H: "travel over 3 hours",
    WARNING_PAYABLE_OVER_14H: "payable time over 14 hours",
    WARNING_SESSION_OVER_16H: "a session over 16 hours",
    WARNING_LUNCH_NOT_FULLY_DEDUCTED: "unpaid lunch not fully deducted",
}


def _duration(seconds: float) -> str:
    minutes = max(0, int(seconds // 60))
    days, rest = divmod(minutes, 1440)
    hours, minutes = divmod(rest, 60)
    if days:
        return f"{days} d {hours} h"
    return f"{hours} h {minutes:02d} min"


def _hours(value: Decimal) -> str:
    return f"{value:.2f}"


class Command(BaseCommand):
    help = "Read-only go-live readiness report for one pay period. Changes nothing."

    def add_arguments(self, parser) -> None:
        parser.add_argument("--period-start", required=True, metavar="YYYY-MM-DD")

    def handle(self, *args, **options) -> None:
        try:
            start = date.fromisoformat(options["period_start"])
        except ValueError:
            raise CommandError("--period-start must be a date, YYYY-MM-DD.") from None
        period = period_for(start)
        if period.start != start:
            raise CommandError(
                f"{start} does not start a pay period; the period containing it starts "
                f"on {period.start}."
            )
        try:
            require_payable_period(period)
        except ApplicationError as error:
            raise CommandError(error.message) from None

        with transaction.atomic():
            with connection.cursor() as cursor:
                cursor.execute("SET TRANSACTION READ ONLY")
            report, blocking = self.build(period)
            transaction.set_rollback(True)
        self.stdout.write(report)
        if blocking:
            raise SystemExit(1)

    def build(self, period) -> tuple[str, bool]:
        """The report text and whether anything blocks (the exit status follows it)."""
        first = payroll_start_date()
        in_range = WorkSession.objects.filter(work_date__gte=first, work_date__lte=period.end)
        lines = [
            f"Payroll readiness: period {period.start} to {period.end}",
            f"Attendance from the payroll start date {first} to {period.end}. Nothing is changed.",
            "",
        ]

        no_rate = Employee.objects.filter(
            hourly_rate__lte=0,
            pk__in=in_range.exclude(review_status=ReviewStatus.REJECTED).values(
                "assignment__employee_id"
            ),
        ).order_by("name", "pk")
        no_rate = list(no_rate)
        lines += self._section("Employees with sessions but no hourly rate", no_rate)
        lines += [f"  {e.name}" for e in no_rate]

        now = timezone.now()
        open_sessions = list(
            with_session_times(in_range.filter(session_status=SessionStatus.OPEN))
            .select_related("assignment__employee", "assignment__job")
            .order_by("assignment__employee__name", "work_date", "pk")
        )
        lines += self._section("Open sessions", open_sessions)
        for session in open_sessions:
            since = session.clock_in_at
            age = f"open for {_duration((now - since).total_seconds())}" if since else "open"
            lines.append(
                f"  {session.assignment.employee.name} · {session.assignment.job.job_number} · "
                f"{session.work_date} · {age}"
            )

        # With a run already (draft, approved or paid), its own lines are what matters: a
        # preview counts them as already paid and would show nothing useful.
        run = (
            PayrollRun.objects.filter(period_start=period.start)
            .exclude(status=PayrollRunStatus.CANCELLED)
            .first()
        )
        if run is None:
            summary = preview_period(period)
            excluded = summary["excluded"]
        else:
            summary = run_summary(run)
            excluded = (
                summary["excluded"]
                if "excluded" in summary
                else exclusion_rows(calculate_period(period).exclusions)
            )
            lines[2:2] = [
                f"A payroll run already exists for this period: #{run.pk} ({run.status}). "
                "The figures below are that run's lines.",
                "",
            ]
        corrections = list(
            AttendanceCorrection.objects.filter(
                status=CorrectionStatus.PENDING,
                session__work_date__gte=first,
                session__work_date__lte=period.end,
            )
            .select_related("session__assignment__employee")
            .order_by("session__assignment__employee__name", "session__work_date", "pk")
        )
        refused = [e for e in excluded if INCOMPLETE_CLOCK_OUT_REJECTED in e["incomplete_reasons"]]
        lines += self._section(
            "Pending corrections and days held back by a refused clock-out",
            corrections + refused,
        )
        for correction in corrections:
            session = correction.session
            lines.append(
                f"  pending correction: {session.assignment.employee.name} · "
                f"{session.work_date} · {correction.kind}"
            )
        for entry in refused:
            lines.append(
                f"  refused clock-out not reviewed: {entry['employee_name']} · {entry['work_date']}"
            )

        blocking = bool(no_rate or open_sessions or corrections or refused)

        warnings = summary["warnings"]
        lines += self._section("Days with review warnings (information only)", warnings)
        for entry in warnings:
            labels = ", ".join(WARNING_LABELS.get(w, w) for w in entry["warnings"])
            lines.append(f"  {entry['employee_name']} · {entry['work_date']} · {labels}")

        # Information only, never blocking: pay does not depend on the Client Manager, but
        # invoicing groups by it (ADR 012, Phase 4 revised), and a null can be corrected.
        no_manager = list(
            with_session_times(
                in_range.exclude(review_status=ReviewStatus.REJECTED).filter(
                    assignment__job__client__uses_client_managers=True
                )
            )
            .filter(effective_client_manager_id__isnull=True)
            .select_related("assignment__employee", "assignment__job__client")
            .order_by(
                "assignment__job__client__name", "assignment__job__job_number", "work_date", "pk"
            )
        )
        lines += self._section(
            "Sessions on Client Manager clients with no Client Manager (information only)",
            no_manager,
        )
        for session in no_manager:
            job = session.assignment.job
            lines.append(
                f"  {job.client.name} · {job.job_number} · {session.assignment.employee.name} · "
                f"{session.work_date}"
            )

        # Job sign-off (ADR 014): blocking only when the approval gate applies to the period
        # (JOB_SIGNOFF_REQUIRED_FROM); otherwise information only.
        gate = gate_applies(period.start)
        unsigned = unsigned_groups(group_states(period, run=run))
        lines += self._section(
            "Job groups not signed off, or changed since sign-off"
            + (" (blocks approval)" if gate else " (information only: the sign-off gate is off)"),
            unsigned,
        )
        for state in unsigned:
            group = state.group
            manager = group.client_manager_name or "No Client Manager"
            hours = state.totals["payable_seconds"] / 3600
            lines.append(
                f"  {group.client_name or 'No client'} · {group.job_number} · {manager} · "
                f"{'changed since sign-off' if state.state == 'stale' else 'not signed off'} · "
                f"{state.session_count} sessions · {hours:.2f} h"
            )
        blocking = blocking or (gate and bool(unsigned))

        lines += self._section("Payable hours and gross pay, as a run would compute them")
        for employee in summary["employees"]:
            lines.append(
                f"  {employee['employee_name']}: {_hours(employee['hours_paid'])} h · "
                f"{employee['gross_pay']:.2f}"
            )
        if not summary["employees"]:
            lines.append("  none")
        totals = summary["totals"]
        lines += [
            "",
            f"Totals: {len(summary['employees'])} employees · "
            f"{_hours(totals['hours_paid'])} payable hours · gross {totals['gross_pay']:.2f}",
            "",
            "NOT READY" if blocking else "READY",
        ]
        return "\n".join(lines) + "\n", blocking

    @staticmethod
    def _section(title: str, items=None) -> list[str]:
        """A heading, with how many items follow (or "none"); no count when ``items`` is None."""
        if items is None:
            return [title]
        return [f"{title}: {len(items)}" if items else f"{title}: none"]
