"""Read the inputs of ``calculate_workday_hours`` from stored attendance.

Payroll-run generation and per-day payroll storage are deliberately not
implemented yet (decision 2026-11-21); this only gathers one employee's
closed sessions for a work date (all jobs) and its WorkdayClosure, if any.
"""

from __future__ import annotations

from datetime import date

from apps.payroll.services.calculations import WorkdayHours, calculate_workday_hours
from apps.timekeeping.models import SessionStatus, WorkdayClosure, WorkSession
from apps.timekeeping.selectors.attendance import with_punch_times
from apps.workforce.models import Employee


def workday_hours(employee: Employee, work_date: date) -> WorkdayHours:
    """Hours for ``employee`` on ``work_date``. Open sessions are not counted."""
    sessions = with_punch_times(
        WorkSession.objects.filter(
            assignment__employee=employee,
            work_date=work_date,
            session_status=SessionStatus.CLOSED,
        )
    )
    durations = [
        session.clock_out_at - session.clock_in_at
        for session in sessions
        if session.clock_in_at is not None and session.clock_out_at is not None
    ]
    closure = WorkdayClosure.objects.filter(employee=employee, work_date=work_date).first()
    return calculate_workday_hours(
        session_durations=durations, lunch=closure.lunch if closure else None
    )
