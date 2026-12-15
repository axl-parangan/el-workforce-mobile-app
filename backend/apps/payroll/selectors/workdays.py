"""One employee's workday as payroll sees it, read from stored attendance.

The rules themselves are pure and live in ``apps.payroll.services.calculations``
(``evaluate_workday``): a session counts when it is closed and not rejected;
a day with an open session, or an unreviewed ``clock_out_rejected`` session,
is incomplete and held back (ADR 005). This module only reads the inputs.

Sessions belong to the work date of their clock-in (ADR 008), so a session
that crosses midnight counts entirely on the day it started.
"""

from __future__ import annotations

from datetime import date

from django.db.models import F, QuerySet

from apps.payroll.services.calculations import (
    INCOMPLETE_CLOCK_OUT_REJECTED,
    INCOMPLETE_CORRECTION_PENDING,
    INCOMPLETE_OPEN_SESSION,
    SessionFacts,
    Workday,
    evaluate_workday,
)
from apps.timekeeping.models import WorkSession
from apps.timekeeping.selectors.attendance import with_effective_lunch, with_session_times
from apps.workforce.models import Employee

__all__ = [
    "INCOMPLETE_CLOCK_OUT_REJECTED",
    "INCOMPLETE_CORRECTION_PENDING",
    "INCOMPLETE_OPEN_SESSION",
    "SessionFacts",
    "Workday",
    "evaluate_workday",
    "facts_of",
    "with_payroll_facts",
    "workday",
]


def with_payroll_facts(queryset: QuerySet[WorkSession]) -> QuerySet[WorkSession]:
    """Annotate effective session times, correction state, travel and the day's effective
    lunch (one query).

    Travel is the latest approved correction's, else the clock-out punch's answer. The lunch
    (``workday_lunch``, ``workday_final_session_id``) is the employee-day's effective choice
    (``with_effective_lunch``): the one place payroll reads it from."""
    return with_effective_lunch(with_session_times(queryset)).annotate(
        travel_minutes=F("effective_travel_minutes")
    )


def facts_of(session: WorkSession) -> SessionFacts:
    """From a session annotated by ``with_payroll_facts``."""
    return SessionFacts(
        id=session.pk,
        session_status=session.session_status,
        review_status=session.review_status,
        exception_flags=tuple(session.exception_flags),
        clock_in_at=session.clock_in_at,
        clock_out_at=session.clock_out_at,
        travel_minutes=session.travel_minutes,
        has_pending_correction=session.has_pending_correction,
        has_clock_out_correction=session.has_clock_out_correction,
    )


def workday(employee: Employee, work_date: date) -> Workday:
    """The workday of ``employee`` on ``work_date`` (every job), from stored attendance."""
    sessions = list(
        with_payroll_facts(
            WorkSession.objects.filter(assignment__employee=employee, work_date=work_date)
        )
    )
    return evaluate_workday(
        employee_id=employee.pk,
        work_date=work_date,
        sessions=[facts_of(s) for s in sessions],
        lunch=sessions[0].workday_lunch if sessions else None,
    )
