"""Read-side queries for attendance.

Session start and end instants are not stored on WorkSession. **This module is
the only place that turns punches into session times** (a test enforces it):
``with_session_times`` annotates the **effective** times (ADR 013):

- ``clock_in_at``: the latest approved ``clock_in`` correction, else the
  clock-in punch's ``captured_at``;
- ``clock_out_at``: the latest approved ``clock_out`` or ``close_open_session``
  correction, else the clock-out punch's ``captured_at``, else null;
- ``punch_clock_in_at`` / ``punch_clock_out_at``: the punch times as recorded;
- ``is_corrected``, ``has_pending_correction`` and
  ``has_clock_out_correction`` (an approved clock_out or close_open_session);
- ``effective_travel_minutes``: the travel answered at the clock-out punch, else
  the travel of the latest approved ``close_open_session`` correction (a session
  closed that way has no clock-out punch).

"Latest" is by ``decided_at``, then ``id``. Punches and batches are never
modified (ADR 003).
"""

from __future__ import annotations

from django.db.models import (
    DateTimeField,
    Exists,
    F,
    IntegerField,
    OuterRef,
    Prefetch,
    Q,
    QuerySet,
    Subquery,
)
from django.db.models.functions import Coalesce

from apps.accounts.models import User
from apps.jobs.models import AssignmentStatus, Job, JobAssignment
from apps.jobs.selectors.scope import attendance_jobs_for
from apps.timekeeping.models import (
    CLOCK_OUT_KINDS,
    AttendanceBatch,
    AttendanceBatchItem,
    AttendanceCorrection,
    BatchItemResult,
    CorrectionKind,
    CorrectionStatus,
    PunchType,
    ReviewStatus,
    SessionExceptionFlag,
    SessionStatus,
    TimePunch,
    WorkdayClosure,
    WorkSession,
    WorkSessionReview,
)
from apps.workforce.models import Employee


def _punch_time(punch_type: str, session_ref: str) -> Subquery:
    return Subquery(
        TimePunch.objects.filter(session=OuterRef(session_ref), punch_type=punch_type).values(
            "batch_item__batch__captured_at"
        )[:1],
        output_field=DateTimeField(),
    )


def _approved(session_ref: str, kinds) -> QuerySet[AttendanceCorrection]:
    return AttendanceCorrection.objects.filter(
        session=OuterRef(session_ref), status=CorrectionStatus.APPROVED, kind__in=kinds
    )


def _corrected_time(session_ref: str, kinds) -> Subquery:
    return Subquery(
        _approved(session_ref, kinds).order_by("-decided_at", "-id").values("requested_time")[:1],
        output_field=DateTimeField(),
    )


def exclude_rejected(queryset: QuerySet[WorkSession]) -> QuerySet[WorkSession]:
    """Drop sessions whose review is ``rejected``.

    A rejected session is never paid, so it never clashes with another session's times:
    a rejected mistaken punch must not block a late punch or a correction. This is the one
    rule behind every overlap check (punches and corrections); reversing a rejection is
    guarded in ``review_session`` instead (``session_overlaps_session``).
    """
    return queryset.exclude(review_status=ReviewStatus.REJECTED)


def effective_travel_minutes(session_ref: str = "pk"):
    """The session's travel: the latest approved ``clock_out`` or ``close_open_session``
    correction that set ``travel_minutes``, else the clock-out punch's answer
    (``None`` = not answered, paid as 0). A correction without travel never overrides it."""
    punch = TimePunch.objects.filter(
        session=OuterRef(session_ref), punch_type=PunchType.CLOCK_OUT
    ).values("batch_item__travel_minutes")[:1]
    corrected = (
        _approved(session_ref, CLOCK_OUT_KINDS)
        .filter(travel_minutes__isnull=False)
        .order_by("-decided_at", "-id")
        .values("travel_minutes")[:1]
    )
    return Coalesce(Subquery(corrected), Subquery(punch), output_field=IntegerField())


def effective_clock_in(session_ref: str = "pk"):
    """The effective clock-in of the session at ``session_ref`` (an expression)."""
    return Coalesce(
        _corrected_time(session_ref, (CorrectionKind.CLOCK_IN,)),
        _punch_time(PunchType.CLOCK_IN, session_ref),
        output_field=DateTimeField(),
    )


def effective_clock_out(session_ref: str = "pk"):
    """The effective clock-out of the session at ``session_ref`` (an expression)."""
    return Coalesce(
        _corrected_time(session_ref, CLOCK_OUT_KINDS),
        _punch_time(PunchType.CLOCK_OUT, session_ref),
        output_field=DateTimeField(),
    )


def with_session_times(queryset: QuerySet[WorkSession]) -> QuerySet[WorkSession]:
    """Effective session times and correction state (see the module docstring)."""
    return queryset.annotate(
        punch_clock_in_at=_punch_time(PunchType.CLOCK_IN, "pk"),
        punch_clock_out_at=_punch_time(PunchType.CLOCK_OUT, "pk"),
        clock_in_at=effective_clock_in(),
        clock_out_at=effective_clock_out(),
        is_corrected=Exists(_approved("pk", CorrectionKind.values)),
        has_clock_out_correction=Exists(_approved("pk", CLOCK_OUT_KINDS)),
        effective_travel_minutes=effective_travel_minutes(),
        has_pending_correction=Exists(
            AttendanceCorrection.objects.filter(
                session=OuterRef("pk"), status=CorrectionStatus.PENDING
            )
        ),
    )


def session_clock_out(session_id: int):
    """The effective clock-out of one session (one query)."""
    return (
        with_session_times(WorkSession.objects.filter(pk=session_id))
        .values_list("clock_out_at", flat=True)
        .first()
    )


def with_workday(queryset: QuerySet[WorkSession]) -> QuerySet[WorkSession]:
    """Annotate the closure of each session's work date (lunch, finish time, final session).

    The finish time is the **effective** clock-out of the session that finished
    the day, so a corrected final clock-out moves it (ADR 013).
    """
    closure = WorkdayClosure.objects.filter(
        employee=OuterRef("assignment__employee"), work_date=OuterRef("work_date")
    )
    return queryset.annotate(
        workday_lunch=Subquery(closure.values("lunch")[:1]),
        workday_final_session_id=Subquery(closure.values("final_item__time_punch__session_id")[:1]),
    ).annotate(
        workday_finished_at=Subquery(
            WorkSession.objects.filter(pk=OuterRef("workday_final_session_id"))
            .annotate(effective_out=effective_clock_out())
            .values("effective_out")[:1],
            output_field=DateTimeField(),
        )
    )


def sessions_for_display(queryset: QuerySet[WorkSession] | None = None) -> QuerySet[WorkSession]:
    """Sessions with everything the API serializers read, in a fixed number of queries."""
    queryset = WorkSession.objects.all() if queryset is None else queryset
    punches = TimePunch.objects.select_related(
        "batch_item__batch__performed_by", "batch_item__batch__job"
    )
    return (
        with_workday(
            with_session_times(
                queryset.select_related("assignment__employee", "assignment__job", "reviewed_by")
            )
        )
        # The status of the payroll run holding the session, if any (no amounts).
        .annotate(payroll_run_status=F("payroll_line__payroll_run__status"))
        .prefetch_related(
            Prefetch("punches", queryset=punches),
            Prefetch(
                "corrections",
                queryset=AttendanceCorrection.objects.select_related(
                    "requested_by__employee", "decided_by__employee"
                ),
            ),
            Prefetch("reviews", queryset=WorkSessionReview.objects.select_related("reviewed_by")),
        )
    )


# --- Employee-facing ------------------------------------------------------------


def employee_for_user(user: User) -> Employee | None:
    return Employee.objects.filter(user=user).first()


def open_session_for_employee(employee: Employee) -> WorkSession | None:
    return (
        sessions_for_display(
            WorkSession.objects.filter(
                assignment__employee=employee, session_status=SessionStatus.OPEN
            )
        )
        .order_by("-created_at")
        .first()
    )


def sessions_for_employee(
    employee: Employee,
    *,
    work_date_from=None,
    work_date_to=None,
    job_id: int | None = None,
) -> QuerySet[WorkSession]:
    queryset = WorkSession.objects.filter(assignment__employee=employee)
    return _filter_sessions(
        sessions_for_display(queryset),
        work_date_from=work_date_from,
        work_date_to=work_date_to,
        job_id=job_id,
    ).order_by("-work_date", "-clock_in_at", "-id")


# --- Staff-facing -------------------------------------------------------------------


def staff_sessions_for_user(user: User) -> QuerySet[WorkSession]:
    """Sessions a staff user may see: company-wide, or the jobs they manage as LeadHand."""
    jobs = attendance_jobs_for(user)
    if jobs is None:
        return WorkSession.objects.all()
    return WorkSession.objects.filter(assignment__job__in=jobs)


def staff_session_list(
    user: User,
    *,
    work_date_from=None,
    work_date_to=None,
    job_id: int | None = None,
    employee_id: int | None = None,
    review_status: str | None = None,
    session_status: str | None = None,
    exceptions_only: bool = False,
    flagged: bool = False,
    needs_review: bool = False,
) -> QuerySet[WorkSession]:
    queryset = staff_sessions_for_user(user)
    if exceptions_only:
        # Sessions still waiting for a reviewer. Flags no longer queue sessions
        # (ADR 012), so this lists sessions left pending from before (K4).
        queryset = queryset.filter(review_status=ReviewStatus.PENDING)
    if flagged:
        # Sessions with any exception flag, whatever their review status (K4).
        queryset = queryset.exclude(exception_flags=[])
    if needs_review:
        queryset = queryset.filter(_needs_review())
    if employee_id is not None:
        queryset = queryset.filter(assignment__employee_id=employee_id)
    if review_status:
        queryset = queryset.filter(review_status=review_status)
    if session_status:
        queryset = queryset.filter(session_status=session_status)
    return _filter_sessions(
        sessions_for_display(queryset),
        work_date_from=work_date_from,
        work_date_to=work_date_to,
        job_id=job_id,
    ).order_by("-work_date", "-clock_in_at", "-id")


def _needs_review() -> Q:
    """Sessions a reviewer should decide: older ``pending`` sessions, closed
    sessions with a rejected clock-out that nobody has resolved yet, and
    sessions with a pending correction (both hold their day back, ADR 005/013)."""
    pending_correction = Exists(
        AttendanceCorrection.objects.filter(session=OuterRef("pk"), status=CorrectionStatus.PENDING)
    )
    clock_out_corrected = Exists(_approved("pk", CLOCK_OUT_KINDS))
    return (
        Q(review_status=ReviewStatus.PENDING)
        | (
            Q(
                session_status=SessionStatus.CLOSED,
                exception_flags__contains=[SessionExceptionFlag.CLOCK_OUT_REJECTED],
                review_status=ReviewStatus.NOT_REQUIRED,
            )
            & ~Q(clock_out_corrected)
        )
        | Q(pending_correction)
    )


def staff_rejected_items(
    user: User, *, job_id: int | None = None, employee_id: int | None = None
) -> QuerySet[AttendanceBatchItem]:
    """Rejected attendance events (synchronisation exceptions) visible to a staff user."""
    queryset = AttendanceBatchItem.objects.filter(result_status=BatchItemResult.REJECTED)
    jobs = attendance_jobs_for(user)
    if jobs is not None:
        queryset = queryset.filter(batch__job__in=jobs)
    if job_id is not None:
        queryset = queryset.filter(batch__job_id=job_id)
    if employee_id is not None:
        queryset = queryset.filter(employee_id=employee_id)
    return queryset.select_related("employee", "batch__job", "batch__performed_by").order_by(
        "-batch__captured_at", "-id"
    )


def crew_job_for(user: User, job_id: int) -> Job | None:
    """The job whose crew ``user`` may view, or None (company-wide or a job they manage)."""
    jobs = attendance_jobs_for(user)
    queryset = Job.objects.all() if jobs is None else jobs
    return queryset.filter(pk=job_id).first()


def crew_status(job: Job) -> list[dict]:
    """Employees actively assigned to ``job`` and whether each is clocked in, and where."""
    assignments = (
        JobAssignment.objects.filter(job=job, status=AssignmentStatus.ACTIVE)
        .select_related("employee")
        .order_by("employee__name")
    )
    employee_ids = [assignment.employee_id for assignment in assignments]
    open_sessions = {
        session.assignment.employee_id: session
        for session in with_session_times(
            WorkSession.objects.filter(
                assignment__employee_id__in=employee_ids, session_status=SessionStatus.OPEN
            ).select_related("assignment__job")
        )
    }
    crew = []
    for assignment in assignments:
        session = open_sessions.get(assignment.employee_id)
        crew.append(
            {
                "employee": assignment.employee,
                "assignment": assignment,
                "open_session": session,
            }
        )
    return crew


def _filter_sessions(queryset, *, work_date_from, work_date_to, job_id):
    if work_date_from is not None:
        queryset = queryset.filter(work_date__gte=work_date_from)
    if work_date_to is not None:
        queryset = queryset.filter(work_date__lte=work_date_to)
    if job_id is not None:
        queryset = queryset.filter(assignment__job_id=job_id)
    return queryset


def batch_with_items(batch_id: int) -> AttendanceBatch:
    return (
        AttendanceBatch.objects.select_related("job", "performed_by")
        .prefetch_related(
            Prefetch(
                "items",
                queryset=AttendanceBatchItem.objects.select_related(
                    "employee", "time_punch", "workday_closure"
                ).order_by("employee_id"),
            )
        )
        .get(pk=batch_id)
    )
