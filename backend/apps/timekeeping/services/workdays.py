"""Explicitly finished workdays (WorkdayClosure), approved 2026-11-21.

A clock-out may also *finish the workday* and record the employee's lunch
arrangement (paid or unpaid). This is separate from a job-switch clock-out,
which never finishes the day.

Rules:
- The closure belongs to the work date of the session the final clock-out
  closed, and is created only when that clock-out is accepted.
- At most one closure per employee and work date (database-enforced); a
  second finish for the same day is rejected ``workday_already_finished``.
- A clock-in at or after the finish time on that work date is rejected
  ``workday_finished``. Earlier punches that arrive late (offline sync) are
  still processed by the normal rules.
- Nothing here reopens or edits a closure; that is a future, separate
  Manager/Admin correction workflow.

Called by services.sessions while the employee row is locked, so closures
for one employee are serialised.
"""

from __future__ import annotations

from datetime import date, datetime

from apps.timekeeping.models import AttendanceBatchItem, WorkdayClosure, WorkSession
from apps.timekeeping.selectors.attendance import session_clock_out
from apps.workforce.models import Employee


def closure_for(employee: Employee, work_date: date) -> WorkdayClosure | None:
    return (
        WorkdayClosure.objects.select_related("final_item__time_punch")
        .filter(employee=employee, work_date=work_date)
        .first()
    )


def finished_at(closure: WorkdayClosure) -> datetime:
    """The finish instant: the **effective** clock-out of the session that finished
    the day (the final clock-out's device time, unless an approved correction
    moved it; ADR 013)."""
    return session_clock_out(closure.final_item.time_punch.session_id)


def blocks_clock_in(closure: WorkdayClosure | None, at: datetime) -> bool:
    return closure is not None and at >= finished_at(closure)


def finish_workday(
    *, item: AttendanceBatchItem, session: WorkSession, lunch: str
) -> WorkdayClosure:
    """Record the closure for the accepted clock-out ``item`` that closed ``session``."""
    return WorkdayClosure.objects.create(
        employee=item.employee, work_date=session.work_date, lunch=lunch, final_item=item
    )
