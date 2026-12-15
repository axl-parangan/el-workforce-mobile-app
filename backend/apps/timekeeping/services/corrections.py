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
"""

from __future__ import annotations

from datetime import datetime, timedelta

from django.db import IntegrityError, transaction
from django.utils import timezone
from rest_framework import status

from apps.accounts.authorization import Capability, has_capability
from apps.accounts.models import User
from apps.payroll.locks import lock_payroll_shared
from apps.timekeeping.models import (
    MAX_TRAVEL_MINUTES,
    MIN_CORRECTION_REASON_LENGTH,
    TRAVEL_STEP_MINUTES,
    AttendanceCorrection,
    CorrectionKind,
    CorrectionStatus,
    SessionStatus,
    WorkSession,
)
from apps.timekeeping.selectors.attendance import with_session_times
from apps.timekeeping.services.review import find_overlapping_session, refuse_if_in_locked_payroll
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
    return (
        with_session_times(WorkSession.objects.filter(pk=session_id))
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


# --- Operations ------------------------------------------------------------------------


def request_correction(
    *,
    actor: User,
    session_id: int,
    kind: str,
    requested_time: datetime,
    reason: str,
    travel_minutes: int | None = None,
) -> AttendanceCorrection:
    """An employee asks to correct their own session. Pending until decided."""
    if not has_capability(actor, Capability.ATTENDANCE_REQUEST_CORRECTION):
        raise CorrectionForbiddenError("Your role cannot request attendance corrections.")
    reason = _clean_reason(reason)
    travel_minutes = _clean_travel(kind, travel_minutes)
    with transaction.atomic():
        session = _lock(session_id)
        if _owner_user_id(session) != actor.pk:
            # Someone else's session: indistinguishable from one that does not exist.
            raise CorrectionNotFoundError("No such work session.")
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
    requested_time: datetime,
    reason: str,
    travel_minutes: int | None = None,
) -> AttendanceCorrection:
    """Manager/Admin: correct someone else's session now, recorded as approved by them."""
    _require_reviewer(actor)
    reason = _clean_reason(reason)
    travel_minutes = _clean_travel(kind, travel_minutes)
    with transaction.atomic():
        session = _lock(session_id)
        _refuse_own(actor, session)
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
