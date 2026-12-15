"""Review decisions on work sessions.

Each decision appends a WorkSessionReview (the audit trail) and updates the
session's latest-review summary. Punches, batches, GPS data and exception
flags are never modified.

A rejected session can be approved again only while its effective times do not
overlap another non-rejected session of the same employee
(``session_overlaps_session``): a correction may have taken its slot, and
reversing the rejection would pay the same time twice.

A session on a line of an approved or paid payroll run can no longer be
reviewed (``session_in_locked_payroll``, R8): its pay is final. A session on a
draft run can be; approving that draft then refuses until it is regenerated
(``payroll_run_stale``). Reviews take the shared payroll lock, so a review and
a run approval never interleave (``apps.payroll.locks``).
"""

from __future__ import annotations

from datetime import datetime

from django.db import transaction
from django.db.models import Q
from django.utils import timezone
from rest_framework import status

from apps.accounts.models import User
from apps.payroll.locks import lock_payroll_shared
from apps.payroll.models import LOCKED_STATUSES, PayrollLine
from apps.timekeeping.models import ReviewStatus, SessionStatus, WorkSession, WorkSessionReview
from apps.timekeeping.selectors.attendance import exclude_rejected, with_session_times
from apps.workforce.models import Employee
from common.exceptions import ApplicationError


class OwnTimesheetReviewError(ApplicationError):
    status_code = status.HTTP_403_FORBIDDEN
    default_code = "cannot_review_own_timesheet"


class SessionNotReviewableError(ApplicationError):
    status_code = status.HTTP_409_CONFLICT
    default_code = "session_not_reviewable"


class SessionInLockedPayrollError(ApplicationError):
    status_code = status.HTTP_409_CONFLICT
    default_code = "session_in_locked_payroll"


class SessionOverlapsSessionError(ApplicationError):
    status_code = status.HTTP_409_CONFLICT
    default_code = "session_overlaps_session"


def find_overlapping_session(
    employee_id: int, *, exclude_pk: int, start: datetime, end: datetime
) -> WorkSession | None:
    """Another **non-rejected** session of the employee that overlaps [start, end).

    Rejected sessions are never paid, so they cannot clash. Another session [in, out)
    overlaps when in < end and out > start; an open one runs until now, so it counts
    when it began before ``end``. Touching boundaries are fine. Uses effective times.
    """
    return (
        with_session_times(
            exclude_rejected(
                WorkSession.objects.filter(assignment__employee_id=employee_id).exclude(
                    pk=exclude_pk
                )
            )
        )
        .filter(clock_in_at__lt=end)
        .filter(Q(clock_out_at__gt=start) | Q(clock_out_at__isnull=True))
        .order_by("clock_in_at", "pk")
        .first()
    )


def refuse_if_in_locked_payroll(session: WorkSession, *, action: str) -> None:
    """Refuse when the session has a line in an approved or paid payroll run (R8).

    Callers hold the shared payroll lock, so the run cannot change meanwhile.
    """
    locked_run = (
        PayrollLine.objects.filter(session=session, payroll_run__status__in=LOCKED_STATUSES)
        .values_list("payroll_run_id", "payroll_run__status")
        .first()
    )
    if locked_run is not None:
        run_id, run_status = locked_run
        raise SessionInLockedPayrollError(
            f"This session is paid in a {run_status} payroll run and can no longer be {action}.",
            details={"payroll_run_id": run_id, "payroll_run_status": run_status},
        )


def review_session(
    *, session_id: int, reviewer: User, decision: str, reason: str
) -> WorkSessionReview:
    reason = reason.strip()
    if not reason:
        raise ApplicationError(
            "A reason is required.",
            code="validation_error",
            details={"reason": ["A reason is required."]},
        )

    employee_id = (
        WorkSession.objects.filter(pk=session_id)
        .values_list("assignment__employee_id", flat=True)
        .first()
    )
    with transaction.atomic():
        lock_payroll_shared()
        if employee_id is not None:
            # Lock order (ADR 013): payroll, employee, session. Punches and corrections
            # take the employee row first, so an overlap check cannot race them.
            Employee.objects.select_for_update().filter(pk=employee_id).first()
        session = (
            WorkSession.objects.select_for_update(of=("self",))
            .select_related("assignment__employee")
            .get(pk=session_id)
        )
        if session.assignment.employee.user_id == reviewer.pk:
            raise OwnTimesheetReviewError(
                "You cannot review your own timesheet. Another Manager or Admin must review it.",
            )
        refuse_if_in_locked_payroll(session, action="reviewed")
        if session.session_status != SessionStatus.CLOSED:
            raise SessionNotReviewableError(
                "Only closed sessions can be reviewed. This session has no accepted clock-out.",
                code="session_open",
            )
        if session.review_status == ReviewStatus.REJECTED and decision != ReviewStatus.REJECTED:
            _refuse_if_overlapping(session)
        now = timezone.now()
        review = WorkSessionReview.objects.create(
            session=session, decision=decision, reason=reason, reviewed_by=reviewer, reviewed_at=now
        )
        session.review_status = decision
        session.reviewed_by = reviewer
        session.reviewed_at = now
        session.save(update_fields=["review_status", "reviewed_by", "reviewed_at", "updated_at"])
    return review


def _refuse_if_overlapping(session: WorkSession) -> None:
    times = (
        with_session_times(WorkSession.objects.filter(pk=session.pk))
        .values("clock_in_at", "clock_out_at")
        .get()
    )
    if times["clock_in_at"] is None or times["clock_out_at"] is None:
        return
    clash = find_overlapping_session(
        session.assignment.employee_id,
        exclude_pk=session.pk,
        start=times["clock_in_at"],
        end=times["clock_out_at"],
    )
    if clash is not None:
        raise SessionOverlapsSessionError(
            "This session overlaps another session of the same employee, so its rejection "
            "cannot be reversed: the same time would be paid twice.",
            details={"overlapping_session_id": clash.pk},
        )
