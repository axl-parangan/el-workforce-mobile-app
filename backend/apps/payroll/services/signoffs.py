"""Job sign-off (ADR 014): an Admin signs off a job group's hours for a pay period, and payroll
approval requires every group of the run to be signed off (when the gate applies).

A job group is (job, effective Client Manager). Its hours are its payroll lines (S2); "the
period's lines" are defined once, in ``apps.payroll.selectors.signoffs.period_job_groups``.

Concurrency: sign-off and revoke take the **exclusive** payroll lock, like every payroll write,
so two Admins signing the same group give exactly one active sign-off (a partial unique index
backs it up) and a sign-off never interleaves with an approval.

Nothing is ever refused *because of* a sign-off: corrections and reviews go on, and the
affected sign-offs go stale. Re-signing a stale group revokes the old sign-off ("re-signed")
and creates a new one in one transaction.
"""

from __future__ import annotations

from django.db import transaction
from django.utils import timezone
from rest_framework import status

from apps.accounts.models import User
from apps.clients.models import ClientManager
from apps.jobs.models import Job
from apps.payroll.locks import lock_payroll
from apps.payroll.models import LOCKED_STATUSES, JobPeriodSignOff, PayrollRun, SignOffStatus
from apps.payroll.selectors.signoffs import (
    CURRENT,
    MISSING,
    STALE,
    GroupState,
    blocking,
    brief,
    gate_applies,
    group_states,
    period_job_groups,
    period_run,
)
from apps.payroll.start_date import require_payable_period
from common.exceptions import ApplicationError
from common.pay_periods import PayPeriod

__all__ = [
    "CURRENT",
    "MISSING",
    "RE_SIGNED",
    "STALE",
    "JobSignOffRequiredError",
    "SignOffGroupEmptyError",
    "SignOffLockedError",
    "group_states",
    "require_signed_off",
    "revoke",
    "sign_off",
]

RE_SIGNED = "re-signed"


class JobSignOffRequiredError(ApplicationError):
    status_code = status.HTTP_409_CONFLICT
    default_code = "job_signoff_required"


class SignOffLockedError(ApplicationError):
    status_code = status.HTTP_409_CONFLICT
    default_code = "signoff_locked"


class SignOffGroupEmptyError(ApplicationError):
    status_code = status.HTTP_400_BAD_REQUEST
    default_code = "signoff_group_empty"


class SignOffStateError(ApplicationError):
    status_code = status.HTTP_409_CONFLICT
    default_code = "signoff_not_active"


def _locked(run: PayrollRun | None) -> bool:
    return run is not None and run.status in LOCKED_STATUSES


def _locked_error(run: PayrollRun) -> SignOffLockedError:
    return SignOffLockedError(
        f"The payroll run for this period is {run.status}, so a sign-off cannot be revoked. "
        "Reopen the run first.",
        details={"run_id": run.pk, "run_status": run.status},
    )


def sign_off(
    job: Job, client_manager: ClientManager | None, period: PayPeriod, user: User
) -> JobPeriodSignOff:
    """Sign off the hours of (job, client manager) for ``period``.

    Refused when the group has no lines in the period's lines (``signoff_group_empty``). Signing
    a group whose sign-off is already current changes nothing and returns it. A stale one is
    revoked ("re-signed") and replaced, also while the period's run is approved or paid.
    """
    require_payable_period(period)
    key = (job.pk, client_manager.pk if client_manager else None)
    with transaction.atomic():
        lock_payroll()
        run = period_run(period)
        group = period_job_groups(period, run=run).get(key)
        if group is None or not group.sessions:
            raise SignOffGroupEmptyError(
                "There are no hours for this job and Client Manager in this pay period, so "
                "there is nothing to sign off.",
                details={"job_id": key[0], "client_manager_id": key[1]},
            )
        snapshot = group.snapshot()
        existing = (
            JobPeriodSignOff.objects.select_for_update()
            .filter(
                job=job,
                client_manager=client_manager,
                period_start=period.start,
                status=SignOffStatus.ACTIVE,
            )
            .first()
        )
        if existing is not None:
            if existing.snapshot == snapshot:
                return existing
            # Replacing a stale sign-off is allowed on an approved or paid run (ADR 014 S9,
            # amended): it is hours-only and changes nothing in the run. Only the manual
            # ``revoke`` is locked.
            _revoke(existing, user, RE_SIGNED)
        employee_id = getattr(getattr(user, "employee", None), "pk", None)
        return JobPeriodSignOff.objects.create(
            job=job,
            client_manager=client_manager,
            period_start=period.start,
            period_end=period.end,
            signed_by=user,
            signed_at=timezone.now(),
            snapshot=snapshot,
            totals=group.totals(),
            includes_own_sessions=employee_id is not None
            and any(s.employee_id == employee_id for s in group.sessions),
        )


def _revoke(signoff: JobPeriodSignOff, user: User, reason: str) -> JobPeriodSignOff:
    signoff.status = SignOffStatus.REVOKED
    signoff.revoked_by = user
    signoff.revoked_at = timezone.now()
    signoff.revoke_reason = reason
    signoff.save(update_fields=["status", "revoked_by", "revoked_at", "revoke_reason"])
    return signoff


def revoke(signoff: JobPeriodSignOff, user: User, reason: str) -> JobPeriodSignOff:
    """Revoke an active sign-off, with a required reason. Refused while the period's run is
    approved or paid (``signoff_locked``); allowed again after a reopen."""
    reason = (reason or "").strip()
    if not reason:
        raise ApplicationError(
            "A reason is required to revoke a sign-off.",
            code="validation_error",
            details={"reason": ["A reason is required."]},
        )
    with transaction.atomic():
        lock_payroll()
        locked = JobPeriodSignOff.objects.select_for_update().get(pk=signoff.pk)
        if locked.status != SignOffStatus.ACTIVE:
            raise SignOffStateError(
                "This sign-off was already revoked.", details={"status": locked.status}
            )
        run = period_run(PayPeriod(locked.period_start, locked.period_end))
        if _locked(run):
            raise _locked_error(run)
        return _revoke(locked, user, reason)


def blocking_groups(run: PayrollRun) -> list[GroupState]:
    """The groups holding the gate for ``run`` (empty when it does not apply)."""
    if not gate_applies(run.period_start):
        return []
    period = PayPeriod(run.period_start, run.period_end)
    return blocking(group_states(period, run=run))


def require_signed_off(run: PayrollRun) -> None:
    """Approval gate (S7): every job group of the run needs a current, active sign-off, for runs
    whose period starts on or after ``JOB_SIGNOFF_REQUIRED_FROM`` (off when unset)."""
    held = blocking_groups(run)
    if held:
        raise JobSignOffRequiredError(
            f"{len(held)} job group(s) are not signed off for this pay period. An Admin must "
            "sign them off before the run can be approved.",
            details={"groups": [brief(state) for state in held]},
        )
