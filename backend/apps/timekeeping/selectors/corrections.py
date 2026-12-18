"""Read-side queries for attendance corrections (ADR 013)."""

from __future__ import annotations

from django.db.models import Q, QuerySet

from apps.timekeeping.models import (
    AttendanceBatchItem,
    AttendanceCorrection,
    BatchItemResult,
    PunchType,
)
from apps.timekeeping.selectors.attendance import effective_clock_in


def corrections_for_display(
    queryset: QuerySet[AttendanceCorrection] | None = None,
) -> QuerySet[AttendanceCorrection]:
    """Corrections with what the serializers read, and the session's effective clock-in."""
    queryset = AttendanceCorrection.objects.all() if queryset is None else queryset
    return queryset.select_related(
        "requested_by__employee",
        "decided_by__employee",
        "requested_client_manager",
        "original_client_manager",
        "session__assignment__employee",
        "session__assignment__job",
    ).annotate(session_clock_in_at=effective_clock_in("session"))


def own_corrections(user) -> QuerySet[AttendanceCorrection]:
    """Corrections of the user's own sessions (requested by them or applied by staff)."""
    return corrections_for_display(
        AttendanceCorrection.objects.filter(session__assignment__employee__user=user)
    )


def staff_corrections(*, status: str | None = None, employee_id: int | None = None):
    queryset = AttendanceCorrection.objects.all()
    if status:
        queryset = queryset.filter(status=status)
    if employee_id is not None:
        queryset = queryset.filter(session__assignment__employee_id=employee_id)
    return corrections_for_display(queryset)


def late_refused_clock_outs(correction: AttendanceCorrection) -> list[dict]:
    """Refused clock-outs for the session's employee and job, received after the request (A3).

    A clock-out refused for having no open session is stored without an
    assignment, so the session's job is matched as well. Read-only information.
    """
    session = correction.session
    items = (
        AttendanceBatchItem.objects.filter(
            employee_id=session.assignment.employee_id,
            result_status=BatchItemResult.REJECTED,
            batch__action_type=PunchType.CLOCK_OUT,
            batch__received_at__gt=correction.created_at,
        )
        .filter(
            Q(assignment_id=session.assignment_id)
            | Q(assignment__isnull=True, batch__job_id=session.assignment.job_id)
        )
        .order_by("batch__received_at", "id")
        .values("batch__captured_at", "batch__received_at", "result_code")
    )
    return [
        {
            "captured_at": item["batch__captured_at"],
            "received_at": item["batch__received_at"],
            "code": item["result_code"],
        }
        for item in items
    ]
