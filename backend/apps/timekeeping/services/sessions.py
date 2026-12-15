"""Per-employee attendance rules: open and close work sessions.

Called by services.attendance for each AttendanceBatchItem, inside the
batch's transaction and while holding a row lock on the employee, so all
attendance writes for one employee are serialised.

Every outcome is written to the item (status, code, message) so that a retry
of the same event returns exactly the same result.

Time is always the batch's ``captured_at`` (device time), never the server's
receipt time, so offline events reconstruct the real work period.
"""

from __future__ import annotations

from collections.abc import Iterable
from datetime import datetime

from django.db.models import Q
from django.utils import timezone

from apps.jobs.models import AssignmentStatus, JobAssignment, JobStatus
from apps.timekeeping.models import (
    AttendanceBatchItem,
    BatchItemResult,
    ItemResultCode,
    PunchType,
    SessionExceptionFlag,
    SessionStatus,
    TimePunch,
    WorkSession,
)
from apps.timekeeping.selectors.attendance import exclude_rejected, with_session_times
from apps.timekeeping.services import workdays
from common.timezones import to_company_time, work_date_for


def process_item(
    item: AttendanceBatchItem,
    *,
    exception_flags: Iterable[str] = (),
    finish_lunch: str | None = None,
) -> None:
    """Apply the batch's action to the item's employee and record the outcome on the item.

    ``exception_flags`` are batch-level review reasons (location, device time)
    added to whichever session the punch lands in. ``finish_lunch`` (clock-out
    only) also finishes the employee's workday with that lunch arrangement.
    """
    if item.batch.action_type == PunchType.CLOCK_IN:
        _clock_in(item, exception_flags=tuple(exception_flags))
    else:
        _clock_out(item, exception_flags=tuple(exception_flags), finish_lunch=finish_lunch)


def add_exception_flags(session: WorkSession, flags: Iterable[str]) -> None:
    """Merge flags into the session (sorted, no duplicates).

    Flags are informational (ADR 012, "Flags become informational"; ADR 004
    amendment): they are always recorded but never change ``review_status``.
    Sessions already ``pending`` from before keep that status.
    """
    merged = sorted(set(session.exception_flags) | set(flags))
    if merged == sorted(session.exception_flags):
        return
    session.exception_flags = merged
    session.save(update_fields=["exception_flags", "updated_at"])


# --- Clock-in ----------------------------------------------------------------------


def _clock_in(item: AttendanceBatchItem, *, exception_flags: tuple[str, ...]) -> None:
    batch, employee = item.batch, item.employee
    at = batch.captured_at

    if not employee.is_active:
        return _reject(item, ItemResultCode.EMPLOYEE_INACTIVE, "The employee is inactive.")
    if batch.job.status != JobStatus.ACTIVE:
        return _reject(
            item,
            ItemResultCode.JOB_NOT_ACTIVE,
            f"Job {batch.job.job_number} is {batch.job.get_status_display().lower()}.",
        )

    work_date = work_date_for(at)
    assignment, problem = _assignment_in_effect(employee, batch.job, at=at, work_date=work_date)
    item.assignment = assignment
    if problem == ItemResultCode.NO_ACTIVE_ASSIGNMENT:
        return _reject(
            item,
            ItemResultCode.NO_ACTIVE_ASSIGNMENT,
            f"The employee has no active assignment to job {batch.job.job_number}.",
        )
    if problem == ItemResultCode.ASSIGNMENT_NOT_IN_EFFECT:
        return _reject(
            item,
            ItemResultCode.ASSIGNMENT_NOT_IN_EFFECT,
            f"The assignment to job {batch.job.job_number} is not in effect on {work_date}.",
        )

    closure = workdays.closure_for(employee, work_date)
    if workdays.blocks_clock_in(closure, at):
        return _reject(
            item,
            ItemResultCode.WORKDAY_FINISHED,
            f"The workday of {work_date} was finished at {_fmt(workdays.finished_at(closure))}.",
        )

    open_session = _open_session(employee)
    if open_session is not None:
        return _reject(
            item,
            ItemResultCode.ALREADY_CLOCKED_IN,
            f"Already clocked in to job {open_session.assignment.job.job_number} "
            f"since {_fmt(open_session.clock_in_at)}.",
        )

    overlapping = _sessions_overlapping(employee, start=at, end=at).first()
    if overlapping is not None:
        return _reject(
            item,
            ItemResultCode.OVERLAPS_EXISTING_SESSION,
            f"{_fmt(at)} falls inside an existing session "
            f"({_fmt(overlapping.clock_in_at)} to {_fmt(overlapping.clock_out_at)}).",
        )

    session = WorkSession.objects.create(
        assignment=assignment, work_date=work_date, session_status=SessionStatus.OPEN
    )
    _accept(item, session, ItemResultCode.CLOCKED_IN, f"Clocked in at {_fmt(at)}.")
    add_exception_flags(session, exception_flags)


# --- Clock-out ---------------------------------------------------------------------


def _clock_out(
    item: AttendanceBatchItem, *, exception_flags: tuple[str, ...], finish_lunch: str | None
) -> None:
    batch, employee = item.batch, item.employee
    at = batch.captured_at

    session = _open_session(employee, lock=True)
    if session is None:
        return _reject(
            item, ItemResultCode.NO_OPEN_SESSION, "There is no open session to clock out of."
        )
    if session.assignment.job_id != batch.job_id:
        return _reject(
            item,
            ItemResultCode.OPEN_SESSION_ON_OTHER_JOB,
            f"The open session is on job {session.assignment.job.job_number}, "
            f"not {batch.job.job_number}.",
        )
    item.assignment = session.assignment

    # Irreconcilable clock-outs are rejected (never producing a wrong session)
    # and the open session is flagged so a reviewer can see it.
    if at < session.clock_in_at:
        _reject(
            item,
            ItemResultCode.CLOCK_OUT_BEFORE_CLOCK_IN,
            f"Clock-out at {_fmt(at)} is before the clock-in at {_fmt(session.clock_in_at)}.",
        )
        return add_exception_flags(session, [SessionExceptionFlag.CLOCK_OUT_REJECTED])

    overlapping = (
        _sessions_overlapping(employee, start=session.clock_in_at, end=at)
        .exclude(pk=session.pk)
        .first()
    )
    if overlapping is not None:
        _reject(
            item,
            ItemResultCode.OVERLAPS_EXISTING_SESSION,
            f"Closing the session at {_fmt(at)} would overlap another session "
            f"({_fmt(overlapping.clock_in_at)} to {_fmt(overlapping.clock_out_at)}).",
        )
        return add_exception_flags(session, [SessionExceptionFlag.CLOCK_OUT_REJECTED])

    if finish_lunch is not None:
        closure = workdays.closure_for(employee, session.work_date)
        if closure is not None:
            # Never finalised twice: the session stays open for a plain clock-out.
            return _reject(
                item,
                ItemResultCode.WORKDAY_ALREADY_FINISHED,
                f"The workday of {session.work_date} was already finished at "
                f"{_fmt(workdays.finished_at(closure))}.",
            )

    session.session_status = SessionStatus.CLOSED
    session.save(update_fields=["session_status", "updated_at"])
    if finish_lunch is None:
        _accept(item, session, ItemResultCode.CLOCKED_OUT, f"Clocked out at {_fmt(at)}.")
    else:
        _accept(
            item,
            session,
            ItemResultCode.CLOCKED_OUT,
            f"Clocked out at {_fmt(at)} and finished the workday ({finish_lunch} lunch).",
        )
        workdays.finish_workday(item=item, session=session, lunch=finish_lunch)
    add_exception_flags(session, exception_flags)


# --- Helpers ------------------------------------------------------------------------


def _assignment_in_effect(
    employee, job, *, at: datetime, work_date
) -> tuple[JobAssignment | None, str | None]:
    """The assignment that authorises a clock-in captured at ``at``, or why none does.

    - An ACTIVE assignment authorises punches whose work date is inside its dates.
    - An ENDED assignment still authorises a punch captured before it was ended
      and dated on or before its end date (Q6): an offline punch from while the
      employee was assigned is accepted even if it syncs after the assignment
      ended. ``updated_at`` marks the moment it ended, because services never
      modify an assignment once it has ended. A live punch after ending is refused.
    - CANCELLED assignments never authorise anything.
    """
    candidates = sorted(
        JobAssignment.objects.filter(
            employee=employee,
            job=job,
            status__in=(AssignmentStatus.ACTIVE, AssignmentStatus.ENDED),
        ),
        key=lambda a: (a.status != AssignmentStatus.ACTIVE, -a.assigned_at.timestamp()),
    )

    def in_dates(assignment: JobAssignment) -> bool:
        return (assignment.start_date is None or assignment.start_date <= work_date) and (
            assignment.end_date is None or work_date <= assignment.end_date
        )

    for assignment in candidates:
        if assignment.status == AssignmentStatus.ACTIVE and in_dates(assignment):
            return assignment, None
        if (
            assignment.status == AssignmentStatus.ENDED
            and assignment.end_date is not None
            and in_dates(assignment)
            and at <= assignment.updated_at
        ):
            return assignment, None

    active = next((a for a in candidates if a.status == AssignmentStatus.ACTIVE), None)
    if active is not None:
        return active, ItemResultCode.ASSIGNMENT_NOT_IN_EFFECT
    return None, ItemResultCode.NO_ACTIVE_ASSIGNMENT


def _open_session(employee, *, lock: bool = False) -> WorkSession | None:
    queryset = WorkSession.objects.filter(
        assignment__employee=employee, session_status=SessionStatus.OPEN
    ).select_related("assignment__job")
    if lock:
        queryset = queryset.select_for_update(of=("self",))
    return with_session_times(queryset).order_by("-created_at").first()


def _sessions_overlapping(employee, *, start: datetime, end: datetime):
    """Closed, non-rejected sessions of the employee that intersect [start, end].

    Touching boundaries (one session ending exactly when the next begins) do
    not count as overlap. Rejected sessions are never paid, so they do not count
    either (``exclude_rejected``); the review guard stops such a session from being
    approved again over the new time (``session_overlaps_session``).
    """
    return (
        with_session_times(
            exclude_rejected(
                WorkSession.objects.filter(
                    assignment__employee=employee, session_status=SessionStatus.CLOSED
                )
            )
        )
        .filter(Q(clock_in_at__lt=end) | Q(clock_in_at=start))
        .filter(clock_out_at__gt=start)
        .order_by("clock_in_at")
    )


def _accept(item: AttendanceBatchItem, session: WorkSession, code: str, message: str) -> None:
    TimePunch.objects.create(session=session, batch_item=item, punch_type=item.batch.action_type)
    item.result_status = BatchItemResult.ACCEPTED
    item.result_code = code
    item.result_message = message
    item.processed_at = timezone.now()
    item.save()


def _reject(item: AttendanceBatchItem, code: str, message: str) -> None:
    item.result_status = BatchItemResult.REJECTED
    item.result_code = code
    item.result_message = message
    item.processed_at = timezone.now()
    item.save()


def _fmt(instant: datetime | None) -> str:
    """Human-readable time in the company timezone for result messages."""
    if instant is None:
        return "unknown time"
    return to_company_time(instant).strftime("%Y-%m-%d %H:%M %Z")
