"""Payroll runs: create, regenerate, approve, reopen, mark paid, cancel (ADR 005).

Lifecycle: draft -> approved -> paid. Only a draft can be regenerated or
cancelled. An approved (not yet paid) run can be reopened to draft with a
reason. Approved and paid runs and their lines are read-only (also guarded by
the models). Every action appends one ``PayrollRunEvent`` in the same
transaction (CP-4a).

Concurrency: every operation runs in one transaction that first takes the
exclusive payroll lock (``apps.payroll.locks``), so runs are created, rebuilt
and moved one at a time. That is how "at most one non-cancelled run per
period" holds (there is no row to lock before a run exists), and how two runs
never try to take the same session. Review decisions take the shared lock.

Approval (F1, F2, approved 2026-12-09) is refused:
- until the period is over in the company timezone (from 00:00 on the Sunday
  after its last day): ``payroll_period_not_ended``;
- when the draft no longer matches what regenerating it would produce (a line
  added or removed, or any seconds, hours, rate or gross changed):
  ``payroll_run_stale``. Regenerate, review, then approve;
- when a job group of the run is not signed off (or its sign-off is stale), for periods from
  ``JOB_SIGNOFF_REQUIRED_FROM`` on (ADR 014): ``job_signoff_required``. Checked last.

The acting ``user`` is recorded where the model has a field for it
(``created_by``, ``approved_by``). Permission checks belong to the API layer
(CP-3b); these services trust their caller.
"""

from __future__ import annotations

from datetime import datetime, time, timedelta
from decimal import Decimal

from django.db import transaction
from django.db.models import Count, Sum
from django.utils import timezone
from rest_framework import status

from apps.accounts.models import User
from apps.payroll.locks import lock_payroll
from apps.payroll.models import (
    PayrollLine,
    PayrollRun,
    PayrollRunAction,
    PayrollRunEvent,
    PayrollRunStatus,
)
from apps.payroll.redaction import can_view_pay
from apps.payroll.selectors.runs import MONEY_FIELDS, calculate_period, stored_comparable
from apps.payroll.services.signoffs import require_signed_off
from apps.payroll.start_date import require_payable_period
from common.exceptions import ApplicationError
from common.pay_periods import PayPeriod
from common.timezones import company_timezone, work_date_for


class PayrollRunExistsError(ApplicationError):
    status_code = status.HTTP_409_CONFLICT
    default_code = "payroll_run_exists"


class PayrollRunStateError(ApplicationError):
    """The run is not in the status this operation needs."""

    status_code = status.HTTP_409_CONFLICT
    default_code = "payroll_run_wrong_status"


class PayrollPeriodNotEndedError(ApplicationError):
    status_code = status.HTTP_409_CONFLICT
    default_code = "payroll_period_not_ended"


class PayrollRunStaleError(ApplicationError):
    status_code = status.HTTP_409_CONFLICT
    default_code = "payroll_run_stale"


def now() -> datetime:
    """The current instant (a seam for tests)."""
    return timezone.now()


def approvable_from(period_end) -> datetime:
    """00:00 company time on the day after the period's last day."""
    return datetime.combine(period_end + timedelta(days=1), time(0), tzinfo=company_timezone())


def _lock_payroll() -> None:
    lock_payroll()


def _record(run: PayrollRun, action: str, user: User, reason: str = "") -> PayrollRunEvent:
    """Append the run's history row, with its totals right after the action."""
    totals = PayrollLine.objects.filter(payroll_run=run).aggregate(
        line_count=Count("pk"), hours=Sum("hours_paid"), final=Sum("final_amount")
    )
    return PayrollRunEvent.objects.create(
        run=run,
        action=action,
        user=user,
        reason=reason,
        summary_totals={
            "line_count": totals["line_count"],
            "payable_hours": str((totals["hours"] or Decimal(0)).quantize(Decimal("0.0001"))),
            "final_amount": str((totals["final"] or Decimal(0)).quantize(Decimal("0.01"))),
        },
    )


def _locked_run(run: PayrollRun, *, expected: str, code: str) -> PayrollRun:
    locked = PayrollRun.objects.select_for_update().get(pk=run.pk)
    if locked.status != expected:
        raise PayrollRunStateError(
            f"The payroll run is {locked.status}; this needs a {expected} run.",
            code=code,
            details={"status": locked.status},
        )
    return locked


def _build_lines(run: PayrollRun) -> int:
    plan = calculate_period(PayPeriod(run.period_start, run.period_end))
    PayrollLine.objects.bulk_create(
        PayrollLine(
            payroll_run=run,
            session_id=line.session_id,
            work_date=line.work_date,
            is_prior_period=line.is_prior_period,
            elapsed_seconds=line.hours.elapsed_seconds,
            lunch_deduction_seconds=line.hours.lunch_deduction_seconds,
            travel_seconds=line.hours.travel_seconds,
            payable_seconds=line.hours.payable_seconds,
            hours_paid=line.hours.hours_paid,
            hourly_rate_applied=line.hourly_rate,
            gross_pay=line.gross_pay,
            final_amount=line.gross_pay,
        )
        for line in plan.lines
    )
    return len(plan.lines)


def create_draft(period: PayPeriod, user: User) -> PayrollRun:
    """A new draft run for ``period``, with its lines. One non-cancelled run per period."""
    if not isinstance(period, PayPeriod):
        raise TypeError("period must be a PayPeriod")
    require_payable_period(period)
    with transaction.atomic():
        _lock_payroll()
        existing = (
            PayrollRun.objects.filter(period_start=period.start)
            .exclude(status=PayrollRunStatus.CANCELLED)
            .first()
        )
        if existing is not None:
            raise PayrollRunExistsError(
                f"A {existing.status} payroll run already exists for {period.start} "
                f"to {period.end}.",
                details={"run_id": existing.pk, "status": existing.status},
            )
        run = PayrollRun.objects.create(
            period_start=period.start, period_end=period.end, created_by=user
        )
        _build_lines(run)
        _record(run, PayrollRunAction.CREATED, user)
    return run


def regenerate(run: PayrollRun, user: User) -> PayrollRun:
    """Delete a draft's lines and rebuild them from current attendance and rates."""
    with transaction.atomic():
        _lock_payroll()
        run = _locked_run(run, expected=PayrollRunStatus.DRAFT, code="payroll_run_not_draft")
        PayrollLine.objects.filter(payroll_run=run).delete()
        _build_lines(run)
        _record(run, PayrollRunAction.REGENERATED, user)
    return run


def _stale_details(run: PayrollRun, *, show_pay: bool = True) -> dict | None:
    """How the stored draft differs from regenerating it now, or None when it matches.

    The comparison always includes the rate and gross (F1). Without ``show_pay`` the lists name
    only sessions whose hours or dates differ, so they never reveal a rate-only change."""
    plan = calculate_period(PayPeriod(run.period_start, run.period_end), replacing=run)
    planned = {line.session_id: line.comparable() for line in plan.lines}
    stored = {line.session_id: stored_comparable(line) for line in run.lines.all()}
    if planned == stored:
        return None
    if not show_pay:
        planned = {pk: value[:-MONEY_FIELDS] for pk, value in planned.items()}
        stored = {pk: value[:-MONEY_FIELDS] for pk, value in stored.items()}
    return {
        "added_session_ids": sorted(planned.keys() - stored.keys()),
        "removed_session_ids": sorted(stored.keys() - planned.keys()),
        "changed_session_ids": sorted(
            pk for pk in planned.keys() & stored.keys() if planned[pk] != stored[pk]
        ),
    }


def approve(run: PayrollRun, user: User) -> PayrollRun:
    """Draft -> approved, once the period is over and the draft is current.

    From now on the run and its lines are read-only.
    """
    with transaction.atomic():
        _lock_payroll()
        run = _locked_run(run, expected=PayrollRunStatus.DRAFT, code="payroll_run_not_draft")
        if work_date_for(now()) <= run.period_end:
            raise PayrollPeriodNotEndedError(
                f"The pay period ends on {run.period_end}; it can be approved from "
                f"{approvable_from(run.period_end).isoformat()}.",
                details={
                    "period_end": run.period_end.isoformat(),
                    "approvable_from": approvable_from(run.period_end).isoformat(),
                },
            )
        stale = _stale_details(run, show_pay=can_view_pay(user))
        if stale is not None:
            raise PayrollRunStaleError(
                "Attendance or rates changed since this draft was generated. "
                "Regenerate it, review it, then approve.",
                details=stale,
            )
        require_signed_off(run)
        run.status = PayrollRunStatus.APPROVED
        run.approved_by = user
        run.approved_at = timezone.now()
        run.save(update_fields=["status", "approved_by", "approved_at"])
        _record(run, PayrollRunAction.APPROVED, user)
    return run


def reopen(run: PayrollRun, user: User, reason: str) -> PayrollRun:
    """Approved (not yet paid) -> draft, with a required reason (CP-4a).

    Clears the approval. The run can then be regenerated and approved again,
    and its sessions can be reviewed again; approval re-applies the period-end
    and stale-draft checks.
    """
    reason = (reason or "").strip()
    if not reason:
        raise ApplicationError(
            "A reason is required to reopen a payroll run.",
            code="validation_error",
            details={"reason": ["A reason is required."]},
        )
    with transaction.atomic():
        _lock_payroll()
        run = _locked_run(run, expected=PayrollRunStatus.APPROVED, code="payroll_run_not_approved")
        run.status = PayrollRunStatus.DRAFT
        run.approved_by = None
        run.approved_at = None
        run.save(update_fields=["status", "approved_by", "approved_at"])
        _record(run, PayrollRunAction.REOPENED, user, reason)
    return run


def mark_paid(run: PayrollRun, user: User) -> PayrollRun:
    """Approved -> paid."""
    with transaction.atomic():
        _lock_payroll()
        run = _locked_run(run, expected=PayrollRunStatus.APPROVED, code="payroll_run_not_approved")
        run.status = PayrollRunStatus.PAID
        run.paid_at = timezone.now()
        run.save(update_fields=["status", "paid_at"])
        _record(run, PayrollRunAction.PAID, user)
    return run


def cancel(run: PayrollRun, user: User) -> PayrollRun:
    """Draft -> cancelled. Its lines are deleted, so their sessions can be paid again."""
    with transaction.atomic():
        _lock_payroll()
        run = _locked_run(run, expected=PayrollRunStatus.DRAFT, code="payroll_run_not_draft")
        PayrollLine.objects.filter(payroll_run=run).delete()
        run.status = PayrollRunStatus.CANCELLED
        run.save(update_fields=["status"])
        _record(run, PayrollRunAction.CANCELLED, user)
    return run
