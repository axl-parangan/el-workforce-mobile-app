"""Attendance corrections (ADR 013): request, withdraw, approve, reject, direct.

Punches and batches are never modified (ADR 003). An approved correction
overrides the punch time wherever effective session times are read
(``selectors.attendance.with_session_times``). ``close_open_session`` also marks
the session closed, so the employee can clock in again.

Who:
- Requests: ``attendance.request_correction``, for one's **own** sessions only
  (Crew Leaders cannot request for their crew).
- Approve, reject and direct corrections: ``attendance.review`` (Managers and
  Admins), never on one's own session (``cannot_correct_own_session``).
- Withdraw: the requester, while pending.

Lock order (ADR 013): the shared payroll lock, then the employee row, then the
session row, then the correction row. Punches take the employee row then the
session; reviews take the shared payroll lock then the session; payroll writes
take the exclusive payroll lock. So corrections serialise with punches,
reviews and payroll approval, and approve/reject/withdraw of one request
cannot both succeed.

Every time rule is checked when a request is made and again when it is
approved, against the effective times at that moment.

``lunch`` corrections (ADR 013, lunch addendum) are about the employee-day, not a time: the
server attaches them to the day's carrying session, refuses them when any session of the day
is in an approved or paid run, and re-checks all of that when approving.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta

from django.db import IntegrityError, transaction
from django.utils import timezone
from rest_framework import status

from apps.accounts.authorization import Capability, has_capability
from apps.accounts.models import User
from apps.clients.models import ClientManager
from apps.payroll.locks import lock_payroll_shared
from apps.payroll.models import LOCKED_STATUSES, PayrollLine
from apps.timekeeping.models import (
    MAX_TRAVEL_MINUTES,
    MIN_CORRECTION_REASON_LENGTH,
    PAY_KINDS,
    TRAVEL_STEP_MINUTES,
    AttendanceCorrection,
    CorrectionKind,
    CorrectionStatus,
    LunchType,
    PunchType,
    ReviewStatus,
    SessionStatus,
    TimePunch,
    WorkSession,
)
from apps.timekeeping.selectors.attendance import with_effective_lunch, with_session_times
from apps.timekeeping.services.review import (
    SessionInLockedPayrollError,
    find_overlapping_session,
    refuse_if_in_locked_payroll,
)
from apps.workforce.models import Employee
from common.exceptions import ApplicationError
from common.timezones import work_date_for

#: The kinds that may carry a travel answer, as a clock-out does (ADR 013).
TRAVEL_KINDS = (CorrectionKind.CLOCK_OUT, CorrectionKind.CLOSE_OPEN_SESSION)

#: A session may not be longer than this once corrected (ADR 013).
MAX_SESSION_LENGTH = timedelta(hours=16)


class CorrectionError(ApplicationError):
    """A correction rule was broken (400 unless the code says otherwise)."""


class CorrectionForbiddenError(ApplicationError):
    status_code = status.HTTP_403_FORBIDDEN
    default_code = "permission_denied"


class CorrectionConflictError(ApplicationError):
    status_code = status.HTTP_409_CONFLICT
    default_code = "correction_conflict"


class CorrectionNotFoundError(ApplicationError):
    status_code = status.HTTP_404_NOT_FOUND
    default_code = "not_found"


def _clean_reason(reason: str | None, *, field: str = "reason") -> str:
    reason = (reason or "").strip()
    if len(reason) < MIN_CORRECTION_REASON_LENGTH:
        raise CorrectionError(
            f"Give a reason of at least {MIN_CORRECTION_REASON_LENGTH} characters.",
            code="validation_error",
            details={field: [f"At least {MIN_CORRECTION_REASON_LENGTH} characters."]},
        )
    return reason


def _clean_travel(kind: str, travel_minutes: int | None) -> int | None:
    """Travel is for ``clock_out`` and ``close_open_session`` (not ``clock_in``);
    0-480 minutes in steps of 5."""
    if travel_minutes is None:
        return None
    if kind not in TRAVEL_KINDS:
        raise CorrectionError(
            "Travel time is only given for a clock-out time or when closing an open session.",
            code="correction_travel_not_allowed",
            details={"travel_minutes": ["Only for clock_out or close_open_session."]},
        )
    if not 0 <= travel_minutes <= MAX_TRAVEL_MINUTES or travel_minutes % TRAVEL_STEP_MINUTES:
        raise CorrectionError(
            f"Travel is 0 to {MAX_TRAVEL_MINUTES} minutes, in steps of {TRAVEL_STEP_MINUTES}.",
            code="validation_error",
            details={"travel_minutes": [f"Use steps of {TRAVEL_STEP_MINUTES} minutes (0-480)."]},
        )
    return travel_minutes


def _owner_user_id(session: WorkSession) -> int | None:
    return session.assignment.employee.user_id


def _lock(session_id: int) -> WorkSession:
    """Take the locks in the documented order and return the session with effective times."""
    lock_payroll_shared()
    employee_id = (
        WorkSession.objects.filter(pk=session_id)
        .values_list("assignment__employee_id", flat=True)
        .first()
    )
    if employee_id is None:
        raise CorrectionNotFoundError("No such work session.")
    Employee.objects.select_for_update().filter(pk=employee_id).first()
    WorkSession.objects.select_for_update(of=("self",)).filter(pk=session_id).first()
    return _annotated(session_id)


def _annotated(session_id: int) -> WorkSession:
    """The session with effective times and the day's effective lunch."""
    return (
        with_effective_lunch(with_session_times(WorkSession.objects.filter(pk=session_id)))
        .select_related("assignment__employee", "assignment__job")
        .get()
    )


def _lock_correction(correction_id: int) -> tuple[AttendanceCorrection, WorkSession]:
    session_id = (
        AttendanceCorrection.objects.filter(pk=correction_id)
        .values_list("session_id", flat=True)
        .first()
    )
    if session_id is None:
        raise CorrectionNotFoundError("No such correction.")
    session = _lock(session_id)
    correction = (
        AttendanceCorrection.objects.select_for_update()
        .select_related("requested_by")
        .get(pk=correction_id)
    )
    return correction, session


def _require_pending(correction: AttendanceCorrection) -> None:
    if correction.status != CorrectionStatus.PENDING:
        raise CorrectionConflictError(
            f"This correction is already {correction.status}.",
            code="correction_not_pending",
            details={"status": correction.status},
        )


def _refuse_own(actor: User, session: WorkSession) -> None:
    if _owner_user_id(session) == actor.pk:
        raise CorrectionForbiddenError(
            "You cannot decide or apply a correction to your own attendance. "
            "Another Manager or Admin must do it.",
            code="cannot_correct_own_session",
        )


def _refuse_if_pending(session: WorkSession) -> None:
    if session.has_pending_correction:
        raise CorrectionConflictError(
            "This session already has a correction waiting for a decision.",
            code="correction_already_pending",
        )


def validate_times(
    session: WorkSession,
    kind: str,
    requested: datetime,
    *,
    now: datetime,
    travel_minutes: int | None = None,
) -> datetime | None:
    """Check a correction against the session's current effective times.

    Returns the ``original_time`` to snapshot (None for close_open_session). A
    ``clock_out`` correction may keep the same time when it changes the travel;
    ``correction_no_change`` is for when neither would change.
    """
    is_open = session.session_status == SessionStatus.OPEN
    if (kind == CorrectionKind.CLOSE_OPEN_SESSION and not is_open) or (
        kind == CorrectionKind.CLOCK_OUT and is_open
    ):
        raise CorrectionError(
            "close_open_session is for an open session; clock_out is for a closed one.",
            code="correction_kind_invalid",
        )
    if requested > now:
        raise CorrectionError(
            "The corrected time cannot be in the future.", code="correction_time_in_future"
        )
    clock_in, clock_out = session.clock_in_at, session.clock_out_at
    if kind == CorrectionKind.CLOCK_IN:
        original, new_in, new_out = clock_in, requested, clock_out
    else:
        original = clock_out if kind == CorrectionKind.CLOCK_OUT else None
        new_in, new_out = clock_in, requested
    travel_changes = (
        kind == CorrectionKind.CLOCK_OUT
        and travel_minutes is not None
        and travel_minutes != session.effective_travel_minutes
    )
    if original is not None and requested == original and not travel_changes:
        raise CorrectionError(
            "Neither the time nor the travel would change.", code="correction_no_change"
        )
    if kind == CorrectionKind.CLOCK_IN and work_date_for(requested) != session.work_date:
        raise CorrectionError(
            f"A corrected clock-in must stay on the session's work date ({session.work_date}).",
            code="correction_changes_work_date",
        )
    if new_out is not None and new_out <= new_in:
        raise CorrectionError(
            "The clock-out must be after the clock-in.", code="correction_out_of_order"
        )
    if new_out is not None and new_out - new_in > MAX_SESSION_LENGTH:
        raise CorrectionError(
            "A session cannot be longer than 16 hours.", code="correction_too_long"
        )
    # Another session [in, out) overlaps [new_in, end) when in < end and out > new_in.
    # An open session runs until now, which is never before new_in. Touching is fine.
    # Rejected sessions are never paid, so a mistaken rejected punch cannot block the fix.
    clash = find_overlapping_session(
        session.assignment.employee_id, exclude_pk=session.pk, start=new_in, end=new_out or now
    )
    if clash is not None:
        raise CorrectionConflictError(
            "The corrected times would overlap another session of this employee.",
            code="correction_overlaps_session",
            details={"session_id": clash.pk},
        )
    return original


def _apply(correction: AttendanceCorrection, session: WorkSession) -> None:
    if correction.kind == CorrectionKind.CLOSE_OPEN_SESSION:
        WorkSession.objects.filter(pk=session.pk).update(
            session_status=SessionStatus.CLOSED, updated_at=timezone.now()
        )


# --- Lunch corrections (ADR 013, lunch addendum) ----------------------------------------


def carrying_session(employee_id: int, work_date) -> WorkSession | None:
    """The session a lunch correction of this employee-day is attached to (L2).

    The closure's final session when it is closed and not rejected, else the day's closed,
    non-rejected session with the latest effective clock-out (then the highest id). The
    server chooses; callers never pass it in.
    """
    candidates = list(
        with_effective_lunch(
            with_session_times(
                WorkSession.objects.filter(
                    assignment__employee_id=employee_id,
                    work_date=work_date,
                    session_status=SessionStatus.CLOSED,
                ).exclude(review_status=ReviewStatus.REJECTED)
            )
        ).select_related("assignment__employee", "assignment__job")
    )
    if not candidates:
        return None
    closure_session_id = candidates[0].workday_closure_session_id
    for session in candidates:
        if session.pk == closure_session_id:
            return session
    return max(candidates, key=lambda s: (s.clock_out_at, s.pk))


def _refuse_if_day_locked(employee_id: int, work_date) -> None:
    """Lunch is day-level: any session of the day in an approved or paid run locks it (L4)."""
    locked = (
        PayrollLine.objects.filter(
            session__assignment__employee_id=employee_id,
            session__work_date=work_date,
            payroll_run__status__in=LOCKED_STATUSES,
        )
        .values_list("payroll_run_id", "payroll_run__status")
        .first()
    )
    if locked is not None:
        run_id, run_status = locked
        raise SessionInLockedPayrollError(
            f"A session of this day is paid in a {run_status} payroll run, so its lunch can "
            "no longer be changed.",
            details={"payroll_run_id": run_id, "payroll_run_status": run_status},
        )


def _pending_blocker(employee_id: int, work_date, carrying: WorkSession) -> None:
    """One pending lunch correction per employee-day, and none while the carrying session
    has a pending time correction (C3: the response says which)."""
    pending_lunch = (
        AttendanceCorrection.objects.filter(
            kind=CorrectionKind.LUNCH,
            status=CorrectionStatus.PENDING,
            session__assignment__employee_id=employee_id,
            session__work_date=work_date,
        )
        .values_list("pk", flat=True)
        .first()
    )
    if pending_lunch is not None:
        raise CorrectionConflictError(
            "This day already has a lunch correction waiting for a decision.",
            code="correction_already_pending",
            details={"blocked_by": "lunch_correction", "correction_id": pending_lunch},
        )
    pending_time = (
        AttendanceCorrection.objects.filter(
            session=carrying, status=CorrectionStatus.PENDING, kind__in=PAY_KINDS
        )
        .values_list("pk", flat=True)
        .first()
    )
    if pending_time is not None:
        raise CorrectionConflictError(
            "A time correction for this day is waiting for a decision.",
            code="correction_already_pending",
            details={"blocked_by": "time_correction", "correction_id": pending_time},
        )


def _clean_lunch(requested_lunch: str | None) -> str:
    if requested_lunch not in LunchType.values:
        raise CorrectionError(
            "Choose paid or unpaid lunch.",
            code="validation_error",
            details={"requested_lunch": ["Choose paid or unpaid."]},
        )
    return requested_lunch


def _refuse_lunch_field(requested_lunch) -> None:
    if requested_lunch is not None:
        raise CorrectionError(
            "A lunch choice is only for a lunch correction.",
            code="validation_error",
            details={"requested_lunch": ["Only for kind lunch."]},
        )


def _require_time(requested_time) -> None:
    if requested_time is None:
        raise CorrectionError(
            "Give the corrected time.",
            code="validation_error",
            details={"requested_time": ["This field is required."]},
        )


def _refuse_lunch_without_session_fields(requested_time) -> None:
    if requested_time is not None:
        raise CorrectionError(
            "A lunch correction has no time.",
            code="validation_error",
            details={"requested_time": ["Not used for a lunch correction."]},
        )


def _prepare_lunch(
    employee_id: int, work_date, requested_lunch: str, *, check_pending: bool
) -> WorkSession:
    """Every rule a lunch correction must pass at the moment it is made (L4, C2): the day is
    not in a locked run, a carrying session exists (and is locked), the lunch would change.
    Returns the carrying session with the day's effective lunch."""
    _refuse_if_day_locked(employee_id, work_date)
    carrying = carrying_session(employee_id, work_date)
    if carrying is None:
        raise CorrectionError(
            "This day has no finished, non-rejected session to attach a lunch to.",
            code="correction_kind_invalid",
        )
    # Same lock order as everything else: the employee row is held; now the session row.
    WorkSession.objects.select_for_update(of=("self",)).filter(pk=carrying.pk).first()
    if check_pending:
        _pending_blocker(employee_id, work_date, carrying)
    if requested_lunch == carrying.workday_lunch:
        raise CorrectionError(
            "That is already the lunch for this day.", code="correction_no_change"
        )
    return carrying


def _create_lunch(
    carrying: WorkSession, *, actor: User, requested_lunch: str, reason: str, direct: bool
) -> AttendanceCorrection:
    now = timezone.now()
    extra = (
        {"status": CorrectionStatus.APPROVED, "decided_by": actor, "decided_at": now}
        if direct
        else {}
    )
    return AttendanceCorrection.objects.create(
        session=carrying,
        kind=CorrectionKind.LUNCH,
        original_time=carrying.clock_out_at,
        requested_time=None,
        requested_lunch=requested_lunch,
        original_lunch=carrying.workday_lunch,
        reason=reason,
        requested_by=actor,
        **extra,
    )


def request_day_lunch_correction(
    *, actor: User, work_date, requested_lunch: str, reason: str
) -> AttendanceCorrection:
    """An employee asks to change the lunch of one of their own workdays (the day, not a
    session: the server picks the carrying session)."""
    if not has_capability(actor, Capability.ATTENDANCE_REQUEST_CORRECTION):
        raise CorrectionForbiddenError("Your role cannot request attendance corrections.")
    reason = _clean_reason(reason)
    requested_lunch = _clean_lunch(requested_lunch)
    employee = getattr(actor, "employee", None)
    if employee is None:
        raise CorrectionNotFoundError("No such workday.")
    with transaction.atomic():
        lock_payroll_shared()
        Employee.objects.select_for_update().filter(pk=employee.pk).first()
        return _request_lunch(actor, employee.pk, work_date, requested_lunch, reason)


def _request_lunch(
    actor: User, employee_id: int, work_date, requested_lunch: str, reason: str
) -> AttendanceCorrection:
    carrying = _prepare_lunch(employee_id, work_date, requested_lunch, check_pending=True)
    try:
        with transaction.atomic():
            return _create_lunch(
                carrying,
                actor=actor,
                requested_lunch=requested_lunch,
                reason=reason,
                direct=False,
            )
    except IntegrityError:
        raise CorrectionConflictError(
            "This session already has a correction waiting for a decision.",
            code="correction_already_pending",
        ) from None


# --- Client Manager corrections (ADR 012, Phase 4 revised) --------------------------------


def refuse_if_signed_off(session: WorkSession) -> None:
    """Refuse a Client Manager change while an active job sign-off covers the session.

    CP-8 (Admin job sign-off) will raise ``job_signoff_active`` (409) here. Until it exists
    there is nothing to check, so this does nothing. Payroll locks are deliberately **not**
    checked: a Client Manager change never changes pay, so it is allowed on paid sessions."""


def _clean_kind_fields(
    kind: str,
    *,
    requested_time,
    requested_lunch,
    requested_client_manager_id,
    travel_minutes,
):
    """Each kind takes exactly its own fields. Returns the cleaned lunch and travel."""
    if kind == CorrectionKind.LUNCH:
        _refuse_lunch_without_session_fields(requested_time)
        _refuse_manager_field(requested_client_manager_id)
        requested_lunch = _clean_lunch(requested_lunch)
        if travel_minutes is not None:
            raise CorrectionError(
                "Travel time is not given for a lunch correction.",
                code="correction_travel_not_allowed",
            )
    elif kind == CorrectionKind.CLIENT_MANAGER:
        _refuse_lunch_without_session_fields(requested_time)
        _refuse_lunch_field(requested_lunch)
        if requested_client_manager_id is None:
            raise CorrectionError(
                "Choose a Client Manager.",
                code="validation_error",
                details={"requested_client_manager_id": ["This field is required."]},
            )
        if travel_minutes is not None:
            raise CorrectionError(
                "Travel time is not given for a Client Manager correction.",
                code="correction_travel_not_allowed",
            )
    else:
        _refuse_lunch_field(requested_lunch)
        _refuse_manager_field(requested_client_manager_id)
        _require_time(requested_time)
    return requested_lunch, _clean_travel(kind, travel_minutes)


def _refuse_manager_field(requested_client_manager_id) -> None:
    if requested_client_manager_id is not None:
        raise CorrectionError(
            "A Client Manager is only for a Client Manager correction.",
            code="validation_error",
            details={"requested_client_manager_id": ["Only for kind client_manager."]},
        )


def _prepare_client_manager(
    session: WorkSession, manager_id: int, *, check_pending: bool
) -> ClientManager:
    """The rules a Client Manager correction must pass when it is made and when it is approved:
    the job's client uses Client Managers, the manager is an **active** one of that client, it
    differs from the effective one, and (when asked) none is pending on the session."""
    client = session.assignment.job.client
    if client is None or not client.uses_client_managers:
        raise CorrectionError(
            "This job's client does not use Client Managers.", code="correction_kind_invalid"
        )
    manager = ClientManager.objects.filter(pk=manager_id, client_id=client.pk).first()
    if manager is None or not manager.is_active:
        raise CorrectionError(
            "Choose an active Client Manager of this job's client.",
            code="correction_client_manager_invalid",
            details={"requested_client_manager_id": [manager_id]},
        )
    if check_pending:
        pending = (
            AttendanceCorrection.objects.filter(
                session=session,
                status=CorrectionStatus.PENDING,
                kind=CorrectionKind.CLIENT_MANAGER,
            )
            .values_list("pk", flat=True)
            .first()
        )
        if pending is not None:
            raise CorrectionConflictError(
                "This session already has a Client Manager correction waiting for a decision.",
                code="correction_already_pending",
                details={"blocked_by": "client_manager_correction", "correction_id": pending},
            )
    if manager_id == session.effective_client_manager_id:
        raise CorrectionError(
            "That is already the Client Manager for this session.", code="correction_no_change"
        )
    return manager


def _create_client_manager(
    session: WorkSession, *, actor: User, manager_id: int, reason: str, direct: bool
) -> AttendanceCorrection:
    now = timezone.now()
    extra = (
        {"status": CorrectionStatus.APPROVED, "decided_by": actor, "decided_at": now}
        if direct
        else {}
    )
    try:
        with transaction.atomic():
            return AttendanceCorrection.objects.create(
                session=session,
                kind=CorrectionKind.CLIENT_MANAGER,
                original_time=session.clock_in_at,
                requested_time=None,
                requested_client_manager_id=manager_id,
                original_client_manager_id=session.effective_client_manager_id,
                reason=reason,
                requested_by=actor,
                **extra,
            )
    except IntegrityError:
        raise CorrectionConflictError(
            "This session already has a Client Manager correction waiting for a decision.",
            code="correction_already_pending",
        ) from None


@dataclass(frozen=True)
class BatchCorrection:
    """The result of a crew-wide Client Manager correction."""

    corrections: list[AttendanceCorrection]
    #: Sessions already on the requested Client Manager: left alone, not an error.
    skipped: list[dict]


SKIPPED_ALREADY = "already_on_requested_manager"


def _direct_client_manager_for_batch(
    actor: User, session_id: int, manager_id: int, reason: str
) -> BatchCorrection:
    """Correct every session the same clock-in batch created, in one transaction.

    One approved correction (and audit row) per changed session. Lock order as everywhere: the
    shared payroll lock, then the employee rows **in id order**, then the session rows in id
    order. A session already on the requested manager is **skipped** (listed, not an error); if
    every session would be skipped the call is refused (``correction_no_change``). Any other
    refusal (the actor's own session, a pending Client Manager correction, a client that does not
    use Client Managers, a manager not active for it) is all or nothing: nothing is written and
    ``details.blocked`` lists each blocked session with its reason."""
    batch_id = (
        TimePunch.objects.filter(session_id=session_id, punch_type=PunchType.CLOCK_IN)
        .values_list("batch_item__batch_id", flat=True)
        .first()
    )
    if batch_id is None:
        raise CorrectionNotFoundError("No such work session.")
    session_ids = sorted(
        TimePunch.objects.filter(batch_item__batch_id=batch_id, punch_type=PunchType.CLOCK_IN)
        .values_list("session_id", flat=True)
        .distinct()
    )
    with transaction.atomic():
        lock_payroll_shared()
        employee_ids = sorted(
            set(
                WorkSession.objects.filter(pk__in=session_ids).values_list(
                    "assignment__employee_id", flat=True
                )
            )
        )
        list(Employee.objects.select_for_update().filter(pk__in=employee_ids).order_by("pk"))
        list(
            WorkSession.objects.select_for_update(of=("self",))
            .filter(pk__in=session_ids)
            .order_by("pk")
        )
        sessions = list(
            with_session_times(WorkSession.objects.filter(pk__in=session_ids))
            .select_related("assignment__employee", "assignment__job__client")
            .order_by("pk")
        )

        def entry(session, code):
            return {
                "session_id": session.pk,
                "employee": {
                    "id": session.assignment.employee_id,
                    "name": session.assignment.employee.name,
                },
                "code": code,
            }

        blocked, skipped, changing = [], [], []
        for session in sessions:
            try:
                if _owner_user_id(session) == actor.pk:
                    raise CorrectionForbiddenError(
                        "You cannot correct your own attendance.",
                        code="cannot_correct_own_session",
                    )
                refuse_if_signed_off(session)
                _prepare_client_manager(session, manager_id, check_pending=True)
                changing.append(session)
            except ApplicationError as error:
                if error.code == "correction_no_change":
                    skipped.append(entry(session, SKIPPED_ALREADY))
                else:
                    blocked.append(entry(session, error.code))
        if blocked:
            raise CorrectionConflictError(
                "The correction was not applied: some sessions of this clock-in cannot be "
                "corrected. Nothing was changed.",
                code="correction_batch_blocked",
                details={"blocked": blocked, "skipped": skipped, "session_count": len(sessions)},
            )
        if not changing:
            raise CorrectionError(
                "Every session of this clock-in is already on that Client Manager.",
                code="correction_no_change",
                details={"skipped": skipped, "session_count": len(sessions)},
            )
        return BatchCorrection(
            corrections=[
                _create_client_manager(
                    session, actor=actor, manager_id=manager_id, reason=reason, direct=True
                )
                for session in changing
            ],
            skipped=skipped,
        )


# --- Operations ------------------------------------------------------------------------


def request_correction(
    *,
    actor: User,
    session_id: int,
    kind: str,
    requested_time: datetime | None = None,
    reason: str,
    travel_minutes: int | None = None,
    requested_lunch: str | None = None,
    requested_client_manager_id: int | None = None,
) -> AttendanceCorrection:
    """An employee asks to correct their own session. Pending until decided.

    ``kind=lunch`` corrects the lunch of the session's **day**: the session only identifies
    it, and the server attaches the correction to the day's carrying session.
    ``kind=client_manager`` changes which Client Manager the session's time is for: pay-neutral."""
    if not has_capability(actor, Capability.ATTENDANCE_REQUEST_CORRECTION):
        raise CorrectionForbiddenError("Your role cannot request attendance corrections.")
    reason = _clean_reason(reason)
    requested_lunch, travel_minutes = _clean_kind_fields(
        kind,
        requested_time=requested_time,
        requested_lunch=requested_lunch,
        requested_client_manager_id=requested_client_manager_id,
        travel_minutes=travel_minutes,
    )
    with transaction.atomic():
        session = _lock(session_id)
        if _owner_user_id(session) != actor.pk:
            # Someone else's session: indistinguishable from one that does not exist.
            raise CorrectionNotFoundError("No such work session.")
        if kind == CorrectionKind.CLIENT_MANAGER:
            refuse_if_signed_off(session)
            _prepare_client_manager(session, requested_client_manager_id, check_pending=True)
            return _create_client_manager(
                session,
                actor=actor,
                manager_id=requested_client_manager_id,
                reason=reason,
                direct=False,
            )
        if kind == CorrectionKind.LUNCH:
            return _request_lunch(
                actor, session.assignment.employee_id, session.work_date, requested_lunch, reason
            )
        refuse_if_in_locked_payroll(session, action="corrected")
        _refuse_if_pending(session)
        original = validate_times(
            session, kind, requested_time, now=timezone.now(), travel_minutes=travel_minutes
        )
        try:
            with transaction.atomic():
                return AttendanceCorrection.objects.create(
                    session=session,
                    kind=kind,
                    original_time=original,
                    requested_time=requested_time,
                    reason=reason,
                    travel_minutes=travel_minutes,
                    requested_by=actor,
                )
        except IntegrityError:
            raise CorrectionConflictError(
                "This session already has a correction waiting for a decision.",
                code="correction_already_pending",
            ) from None


def withdraw_correction(*, actor: User, correction_id: int) -> AttendanceCorrection:
    with transaction.atomic():
        correction, _session = _lock_correction(correction_id)
        if correction.requested_by_id != actor.pk:
            raise CorrectionForbiddenError(
                "Only the person who asked for this correction can withdraw it.",
                code="correction_not_requester",
            )
        _require_pending(correction)
        correction.status = CorrectionStatus.WITHDRAWN
        correction.decided_at = timezone.now()
        correction.save(update_fields=["status", "decided_at"])
    return correction


def approve_correction(
    *, actor: User, correction_id: int, decision_note: str = ""
) -> AttendanceCorrection:
    """Manager/Admin: apply a pending correction, after re-checking every rule."""
    _require_reviewer(actor)
    with transaction.atomic():
        correction, session = _lock_correction(correction_id)
        _refuse_own(actor, session)
        _require_pending(correction)
        if correction.kind == CorrectionKind.CLIENT_MANAGER:
            # Pay-neutral: no payroll-lock check. Re-checked now: still allowed (no active
            # sign-off), the manager still valid, and not already the effective one.
            refuse_if_signed_off(session)
            _prepare_client_manager(
                session, correction.requested_client_manager_id, check_pending=False
            )
        elif correction.kind == CorrectionKind.LUNCH:
            # Re-checked now (C2): a run may have been approved, another lunch correction
            # decided, or the day may have no eligible session left. The request stays pending.
            _prepare_lunch(
                session.assignment.employee_id,
                session.work_date,
                correction.requested_lunch,
                check_pending=False,
            )
        else:
            refuse_if_in_locked_payroll(session, action="corrected")
            validate_times(
                session,
                correction.kind,
                correction.requested_time,
                now=timezone.now(),
                travel_minutes=correction.travel_minutes,
            )
        correction.status = CorrectionStatus.APPROVED
        correction.decided_by = actor
        correction.decided_at = timezone.now()
        correction.decision_note = (decision_note or "").strip()
        correction.save(update_fields=["status", "decided_by", "decided_at", "decision_note"])
        _apply(correction, session)
    return correction


def reject_correction(
    *, actor: User, correction_id: int, decision_note: str
) -> AttendanceCorrection:
    """Manager/Admin: refuse a pending correction, with a note. Nothing changes."""
    _require_reviewer(actor)
    note = (decision_note or "").strip()
    if not note:
        raise CorrectionError(
            "Say why the correction is rejected.",
            code="validation_error",
            details={"decision_note": ["A note is required to reject a correction."]},
        )
    with transaction.atomic():
        correction, session = _lock_correction(correction_id)
        _refuse_own(actor, session)
        _require_pending(correction)
        correction.status = CorrectionStatus.REJECTED
        correction.decided_by = actor
        correction.decided_at = timezone.now()
        correction.decision_note = note
        correction.save(update_fields=["status", "decided_by", "decided_at", "decision_note"])
    return correction


def direct_correction(
    *,
    actor: User,
    session_id: int,
    kind: str,
    requested_time: datetime | None = None,
    reason: str,
    travel_minutes: int | None = None,
    requested_lunch: str | None = None,
    requested_client_manager_id: int | None = None,
    apply_to_batch: bool = False,
) -> AttendanceCorrection | BatchCorrection:
    """Manager/Admin: correct someone else's session now, recorded as approved by them.

    ``kind=lunch`` corrects the lunch of the session's day (the session only identifies it).
    ``kind=client_manager`` with ``apply_to_batch`` corrects every session the same clock-in
    batch created, all or nothing (returns the list of corrections)."""
    _require_reviewer(actor)
    reason = _clean_reason(reason)
    requested_lunch, travel_minutes = _clean_kind_fields(
        kind,
        requested_time=requested_time,
        requested_lunch=requested_lunch,
        requested_client_manager_id=requested_client_manager_id,
        travel_minutes=travel_minutes,
    )
    if apply_to_batch:
        if kind != CorrectionKind.CLIENT_MANAGER:
            raise CorrectionError(
                "apply_to_batch is only for a Client Manager correction.",
                code="validation_error",
                details={"apply_to_batch": ["Only for kind client_manager."]},
            )
        return _direct_client_manager_for_batch(
            actor, session_id, requested_client_manager_id, reason
        )
    with transaction.atomic():
        session = _lock(session_id)
        _refuse_own(actor, session)
        if kind == CorrectionKind.CLIENT_MANAGER:
            refuse_if_signed_off(session)
            _prepare_client_manager(session, requested_client_manager_id, check_pending=True)
            return _create_client_manager(
                session,
                actor=actor,
                manager_id=requested_client_manager_id,
                reason=reason,
                direct=True,
            )
        if kind == CorrectionKind.LUNCH:
            carrying = _prepare_lunch(
                session.assignment.employee_id,
                session.work_date,
                requested_lunch,
                check_pending=True,
            )
            return _create_lunch(
                carrying, actor=actor, requested_lunch=requested_lunch, reason=reason, direct=True
            )
        refuse_if_in_locked_payroll(session, action="corrected")
        _refuse_if_pending(session)
        now = timezone.now()
        original = validate_times(
            session, kind, requested_time, now=now, travel_minutes=travel_minutes
        )
        correction = AttendanceCorrection.objects.create(
            session=session,
            kind=kind,
            original_time=original,
            requested_time=requested_time,
            reason=reason,
            travel_minutes=travel_minutes,
            requested_by=actor,
            status=CorrectionStatus.APPROVED,
            decided_by=actor,
            decided_at=now,
        )
        _apply(correction, session)
    return correction


def _require_reviewer(actor: User) -> None:
    if not has_capability(actor, Capability.ATTENDANCE_REVIEW):
        raise CorrectionForbiddenError("Only Managers and Admins decide attendance corrections.")
