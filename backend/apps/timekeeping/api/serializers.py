"""Request validation and response shapes for timekeeping. No business rules here."""

from __future__ import annotations

from django.conf import settings
from django.utils import timezone
from django.utils.dateparse import parse_datetime
from rest_framework import serializers

from apps.jobs.models import Job
from apps.timekeeping.models import (
    MAX_TRAVEL_MINUTES,
    TRAVEL_STEP_MINUTES,
    AttendanceBatch,
    AttendanceBatchItem,
    BatchSource,
    CorrectionKind,
    CorrectionStatus,
    LunchType,
    PunchType,
    ReviewDecision,
    ReviewStatus,
    SessionStatus,
    WorkSession,
    WorkSessionReview,
)
from apps.timekeeping.services.attendance import AttendanceEvent
from apps.timekeeping.services.location_validation import flags_require_review
from apps.timekeeping.services.workdays import finished_at
from apps.workforce.models import Employee

# --- Input fields ------------------------------------------------------------------


class AwareDateTimeField(serializers.DateTimeField):
    """An ISO 8601 datetime that must carry a UTC offset.

    A naive device time cannot be placed on the timeline reliably, so it is a
    structural error rather than something to guess.
    """

    default_error_messages = {
        "naive": "Include a UTC offset, for example 2026-11-06T08:00:00-05:00.",
    }

    def to_internal_value(self, value):
        if isinstance(value, str):
            try:
                parsed = parse_datetime(value.strip())
            except ValueError:
                parsed = None
            if parsed is not None and timezone.is_naive(parsed):
                self.fail("naive")
        return super().to_internal_value(value)


class RawValueField(serializers.Field):
    """Passes the value through untouched.

    Used for location data: malformed GPS values must reach the location
    assessor (which discards and flags them) instead of failing validation.
    """

    def to_internal_value(self, data):
        return data

    def to_representation(self, value):
        return value


# --- Event payloads ------------------------------------------------------------------


class _EmployeeLunchSerializer(serializers.Serializer):
    employee_id = serializers.IntegerField(min_value=1)
    lunch = serializers.ChoiceField(choices=LunchType.choices)


class FinishWorkdaySerializer(serializers.Serializer):
    """``{"lunch": "paid"|"unpaid"}`` for a self punch; ``{"employees": [{"employee_id",
    "lunch"}, ...]}`` for a group punch, one explicit choice per selected employee."""

    lunch = serializers.ChoiceField(choices=LunchType.choices, required=False)
    employees = serializers.ListField(
        child=_EmployeeLunchSerializer(),
        required=False,
        allow_empty=False,
        max_length=settings.ATTENDANCE_MAX_GROUP_SIZE,
    )


class _EventSerializer(serializers.Serializer):
    event_id = serializers.UUIDField()
    job_id = serializers.PrimaryKeyRelatedField(queryset=Job.objects.all(), source="job")
    captured_at = AwareDateTimeField()
    location = RawValueField(required=False, allow_null=True, default=None)
    # Optional (older app versions never send it). Clock-outs only.
    finish_workday = FinishWorkdaySerializer(required=False, allow_null=True, default=None)
    # Optional (older app versions never send it). Clock-outs only: minutes of travel
    # to the site, 0-480 in steps of 5; 0 means none, null means not answered.
    travel_minutes = serializers.IntegerField(
        required=False, allow_null=True, default=None, min_value=0, max_value=MAX_TRAVEL_MINUTES
    )
    # Clock-ins only (ADR 012, Phase 4 revised): the Client Manager the time is for. Never a
    # reason to reject a punch: whatever arrives is kept raw, and only a positive integer can
    # become a choice. An explicit null ("Not sure") and an absent field both mean none.
    client_manager_id = RawValueField(required=False, allow_null=True, default=None)

    def validate_travel_minutes(self, value):
        if value is not None and value % TRAVEL_STEP_MINUTES:
            raise serializers.ValidationError(
                f"Use steps of {TRAVEL_STEP_MINUTES} minutes (0 for no travel)."
            )
        return value

    def validate(self, attrs):
        attrs = super().validate(attrs)
        action = attrs.get("action_type") or self.context.get("action_type")
        if attrs.get("travel_minutes") is not None and action != PunchType.CLOCK_OUT:
            raise serializers.ValidationError(
                {"travel_minutes": ["Travel time is only given at clock-out."]}
            )
        if attrs.get("client_manager_id") is not None and action != PunchType.CLOCK_IN:
            raise serializers.ValidationError(
                {"client_manager_id": ["A Client Manager is only chosen at clock-in."]}
            )
        finish = attrs.get("finish_workday")
        if finish is None:
            return attrs
        if action != PunchType.CLOCK_OUT:
            raise serializers.ValidationError(
                {"finish_workday": ["Only a clock-out can finish the workday."]}
            )
        employees = attrs.get("employee_ids")
        if employees is None:
            if "lunch" not in finish or "employees" in finish:
                raise serializers.ValidationError(
                    {"finish_workday": ['Choose paid or unpaid lunch: {"lunch": ...}.']}
                )
            return attrs
        if "lunch" in finish or "employees" not in finish:
            raise serializers.ValidationError(
                {"finish_workday": ['Give one lunch choice per employee in "employees".']}
            )
        chosen = [entry["employee_id"] for entry in finish["employees"]]
        if len(set(chosen)) != len(chosen) or set(chosen) != {e.pk for e in employees}:
            raise serializers.ValidationError(
                {"finish_workday": ["Give exactly one lunch choice for each employee_id."]}
            )
        return attrs

    def to_event(self, *, action_type: str, employees=None) -> AttendanceEvent:
        data = self.validated_data
        latitude, longitude, accuracy = _location_parts(data.get("location"))
        finish = data.get("finish_workday")
        return AttendanceEvent(
            event_id=data["event_id"],
            action_type=action_type,
            job=data["job"],
            captured_at=data["captured_at"],
            employees=tuple(employees) if employees is not None else None,
            latitude=latitude,
            longitude=longitude,
            accuracy_meters=accuracy,
            reason=data.get("reason", ""),
            finish_workday=finish is not None,
            lunch=finish.get("lunch") if finish else None,
            lunches=tuple(
                (entry["employee_id"], entry["lunch"])
                for entry in (finish or {}).get("employees", [])
            ),
            travel_minutes=data.get("travel_minutes"),
            client_manager_id=_raw_client_manager_id(data.get("client_manager_id")),
        )


def _raw_client_manager_id(value) -> int | None:
    """The id the device sent, if it is a positive integer; anything else is no choice."""
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        return None
    return value


class _EmployeeIdsMixin(serializers.Serializer):
    # Optional note for entries made on behalf of others (e.g. administrative entries).
    reason = serializers.CharField(
        required=False, allow_blank=True, max_length=500, trim_whitespace=True
    )
    employee_ids = serializers.ListField(
        child=serializers.IntegerField(min_value=1),
        allow_empty=False,
        max_length=settings.ATTENDANCE_MAX_GROUP_SIZE,
    )

    def validate_employee_ids(self, ids: list[int]) -> list[Employee]:
        if len(set(ids)) != len(ids):
            raise serializers.ValidationError("Employee ids must be unique.")
        employees = {employee.pk: employee for employee in Employee.objects.filter(pk__in=ids)}
        missing = [pk for pk in ids if pk not in employees]
        if missing:
            raise serializers.ValidationError(f"Unknown employee ids: {missing}.")
        return [employees[pk] for pk in ids]


class SelfPunchSerializer(_EventSerializer):
    """Individual clock-in/out. The employee comes from the authenticated user."""


class GroupPunchSerializer(_EmployeeIdsMixin, _EventSerializer):
    def to_event(self, *, action_type: str, employees=None) -> AttendanceEvent:
        return super().to_event(
            action_type=action_type, employees=self.validated_data["employee_ids"]
        )


class SyncEventSerializer(_EmployeeIdsMixin, _EventSerializer):
    """One queued offline event. Omit ``employee_ids`` for a self punch."""

    action_type = serializers.ChoiceField(choices=PunchType.choices)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["employee_ids"].required = False

    def to_event(self, *, action_type: str | None = None, employees=None) -> AttendanceEvent:
        return super().to_event(
            action_type=self.validated_data["action_type"],
            employees=self.validated_data.get("employee_ids"),
        )


class SyncRequestSerializer(serializers.Serializer):
    # Each element is validated separately so one malformed event cannot
    # reject the whole submission.
    events = serializers.ListField(
        child=RawValueField(),
        allow_empty=False,
        max_length=settings.ATTENDANCE_MAX_SYNC_EVENTS,
    )


def _location_parts(location) -> tuple[object, object, object]:
    if location is None:
        return None, None, None
    if isinstance(location, dict):
        return location.get("latitude"), location.get("longitude"), location.get("accuracy_meters")
    # Not an object: unusable coordinates, flagged invalid_coordinates.
    return location, location, None


# --- Shared output pieces ------------------------------------------------------------


def _job(job: Job) -> dict:
    return {"id": job.pk, "job_number": job.job_number, "name": job.name}


def _employee(employee: Employee) -> dict:
    return {"id": employee.pk, "name": employee.name}


def _manager(manager) -> dict | None:
    """A Client Manager as ``{id, name}``: email and phone never leave the client endpoints."""
    return None if manager is None else {"id": manager.pk, "name": manager.name}


def _user(user) -> dict | None:
    return {"id": user.pk, "email": user.email} if user else None


def _location(batch: AttendanceBatch) -> dict:
    return {
        "status": batch.location_status,
        "flags": list(batch.location_flags),
        # Administrative entries keep their location for reference only (ADR 011).
        # Informational since ADR 012 (K5): kept for compatibility; it no longer
        # queues the session for review.
        "requires_review": batch.source != BatchSource.ADMIN_ENTRY
        and flags_require_review(batch.location_flags),
        "latitude": _decimal(batch.latitude),
        "longitude": _decimal(batch.longitude),
        "accuracy_meters": _decimal(batch.accuracy_meters),
        "distance_meters": _decimal(batch.distance_meters),
    }


def _decimal(value) -> str | None:
    return None if value is None else str(value)


def _datetime(value) -> str | None:
    return None if value is None else serializers.DateTimeField().to_representation(value)


# --- Attendance batch result ---------------------------------------------------------


def _closure_data(closure) -> dict | None:
    if closure is None:
        return None
    return {"work_date": closure.work_date.isoformat(), "lunch": closure.lunch}


def item_result_data(item: AttendanceBatchItem) -> dict:
    punch = getattr(item, "time_punch", None)
    return {
        "employee": _employee(item.employee),
        "status": item.result_status,
        "code": item.result_code,
        "message": item.result_message,
        "session_id": punch.session_id if punch else None,
        "punch_id": punch.pk if punch else None,
        "processed_at": _datetime(item.processed_at),
        # The workday this clock-out finished, if it finished one.
        "workday": _closure_data(getattr(item, "workday_closure", None)),
        # Clock-outs: the travel answered for this employee (null if not answered).
        "travel_minutes": item.travel_minutes,
    }


def batch_result_data(batch: AttendanceBatch, *, replayed: bool) -> dict:
    """The full outcome of an attendance event, built only from stored data,
    so the first response and every retry are identical (apart from ``replayed``)."""
    return {
        "event_id": str(batch.idempotency_key),
        "batch_id": batch.pk,
        "action_type": batch.action_type,
        "source": batch.source,
        "job": _job(batch.job),
        "performed_by": _user(batch.performed_by),
        "captured_at": _datetime(batch.captured_at),
        "received_at": _datetime(batch.received_at),
        "entry_reason": batch.entry_reason,
        "location": _location(batch),
        "results": [item_result_data(item) for item in batch.items.all()],
        "replayed": replayed,
    }


# --- Sessions ------------------------------------------------------------------------


def _punch_data(punch) -> dict | None:
    if punch is None:
        return None
    batch = punch.batch_item.batch
    return {
        "punch_id": punch.pk,
        "at": _datetime(batch.captured_at),
        "received_at": _datetime(batch.received_at),
        "event_id": str(batch.idempotency_key),
        "source": batch.source,
        "performed_by": _user(batch.performed_by),
        "location": _location(batch),
    }


class WorkSessionSerializer(serializers.ModelSerializer):
    employee = serializers.SerializerMethodField()
    job = serializers.SerializerMethodField()
    clock_in = serializers.SerializerMethodField()
    clock_out = serializers.SerializerMethodField()
    duration_seconds = serializers.SerializerMethodField()
    reviewed_by = serializers.SerializerMethodField()
    workday = serializers.SerializerMethodField()
    travel_minutes = serializers.SerializerMethodField()
    effective_clock_in_at = serializers.SerializerMethodField()
    effective_clock_out_at = serializers.SerializerMethodField()
    corrected = serializers.SerializerMethodField()
    times_corrected = serializers.SerializerMethodField()
    lunch_corrected = serializers.SerializerMethodField()
    lunch_correction_pending = serializers.SerializerMethodField()
    client_manager = serializers.SerializerMethodField()
    clock_in_batch_sessions = serializers.SerializerMethodField()
    client_manager_corrected = serializers.SerializerMethodField()
    client_manager_correction_pending = serializers.SerializerMethodField()
    has_pending_correction = serializers.SerializerMethodField()
    corrections = serializers.SerializerMethodField()

    class Meta:
        model = WorkSession
        fields = (
            "id",
            "employee",
            "job",
            "work_date",
            "session_status",
            "review_status",
            "exception_flags",
            "clock_in",
            "clock_out",
            "effective_clock_in_at",
            "effective_clock_out_at",
            "corrected",
            "times_corrected",
            "lunch_corrected",
            "lunch_correction_pending",
            "client_manager",
            "clock_in_batch_sessions",
            "client_manager_corrected",
            "client_manager_correction_pending",
            "has_pending_correction",
            "corrections",
            "duration_seconds",
            "travel_minutes",
            "reviewed_by",
            "reviewed_at",
            "workday",
        )
        read_only_fields = fields

    def _punch(self, session: WorkSession, punch_type: str):
        return next((p for p in session.punches.all() if p.punch_type == punch_type), None)

    def get_employee(self, session):
        return _employee(session.assignment.employee)

    # ``clock_in`` / ``clock_out`` are the punches as recorded (the original times);
    # these are the effective times every calculation uses (ADR 013).
    def get_effective_clock_in_at(self, session):
        return _datetime(session.clock_in_at)

    def get_effective_clock_out_at(self, session):
        return _datetime(session.clock_out_at)

    def get_corrected(self, session) -> bool:
        """Any approved correction (times or lunch): ``times_corrected or lunch_corrected``."""
        return bool(session.is_corrected)

    def get_times_corrected(self, session) -> bool:
        """An approved clock_in, clock_out or close_open_session correction changed the times."""
        return bool(session.times_corrected)

    def get_lunch_corrected(self, session) -> bool:
        """An approved lunch correction is attached to this session."""
        return bool(session.lunch_corrected)

    def get_client_manager(self, session) -> dict | None:
        """The Client Manager the time is for, ``{id, name}`` only (never contact details)."""
        manager_id = getattr(session, "effective_client_manager_id", None)
        if manager_id is None:
            return None
        return {"id": manager_id, "name": getattr(session, "effective_client_manager_name", "")}

    def get_clock_in_batch_sessions(self, session) -> int | None:
        """How many sessions this session's clock-in created (1 = individual, more = a group
        clock-in). Null where the selector did not annotate it."""
        return getattr(session, "clock_in_batch_sessions", None)

    def get_client_manager_corrected(self, session) -> bool:
        """An approved Client Manager correction is attached to this session."""
        return bool(getattr(session, "client_manager_corrected", False))

    def get_client_manager_correction_pending(self, session) -> bool:
        return bool(getattr(session, "client_manager_correction_pending", False))

    def get_lunch_correction_pending(self, session) -> bool:
        """A lunch correction of this session's day is waiting for a decision."""
        return bool(getattr(session, "lunch_correction_pending", False))

    def get_has_pending_correction(self, session) -> bool:
        return bool(session.has_pending_correction)

    def get_corrections(self, session) -> list[dict]:
        """Every correction of the session, newest first (prefetched)."""
        return [
            correction_data(c, session_clock_in=session.clock_in_at)
            for c in session.corrections.all()
        ]

    def get_job(self, session):
        return _job(session.assignment.job)

    def get_clock_in(self, session):
        return _punch_data(self._punch(session, PunchType.CLOCK_IN))

    def get_clock_out(self, session):
        return _punch_data(self._punch(session, PunchType.CLOCK_OUT))

    def get_duration_seconds(self, session) -> int | None:
        start, end = getattr(session, "clock_in_at", None), getattr(session, "clock_out_at", None)
        if start is None or end is None:
            return None
        return int((end - start).total_seconds())

    def get_travel_minutes(self, session) -> int | None:
        """Travel answered at the clock-out that closed the session, or by an approved
        ``close_open_session`` correction (null if none)."""
        annotated = getattr(session, "effective_travel_minutes", None)
        if annotated is not None:
            return annotated
        punch = self._punch(session, PunchType.CLOCK_OUT)
        return punch.batch_item.travel_minutes if punch else None

    def get_reviewed_by(self, session):
        return _user(session.reviewed_by)

    def get_workday(self, session) -> dict | None:
        """The day's lunch and finish (annotated by sessions_for_display).

        ``lunch`` is the **effective** lunch (an approved correction, else the recorded
        choice). ``finished``, ``finished_at`` and ``is_final_session`` are about the
        finishing clock-out only: a lunch correction does not finish a day. ``carries_lunch``
        says this session takes the day's deduction first (R7). Null when the day has no
        lunch at all."""
        lunch = getattr(session, "workday_lunch", None)
        if lunch is None:
            return None
        recorded = getattr(session, "workday_recorded_lunch", None)
        return {
            "finished": recorded is not None,
            "lunch": lunch,
            "recorded_lunch": recorded,
            "lunch_was_corrected": getattr(session, "workday_correction_lunch", None) is not None,
            "finished_at": _datetime(session.workday_finished_at),
            "is_final_session": session.workday_closure_session_id == session.pk,
            "carries_lunch": session.workday_final_session_id == session.pk,
        }


class WorkSessionReviewSerializer(serializers.ModelSerializer):
    reviewed_by = serializers.SerializerMethodField()

    class Meta:
        model = WorkSessionReview
        fields = ("id", "decision", "reason", "reviewed_by", "reviewed_at")
        read_only_fields = fields

    def get_reviewed_by(self, review):
        return _user(review.reviewed_by)


class StaffWorkSessionSerializer(WorkSessionSerializer):
    reviews = WorkSessionReviewSerializer(many=True, read_only=True)
    payroll_status = serializers.SerializerMethodField()

    class Meta(WorkSessionSerializer.Meta):
        fields = (*WorkSessionSerializer.Meta.fields, "reviews", "payroll_status")
        read_only_fields = fields

    def get_payroll_status(self, session) -> str:
        """``unpaid``, or the status of the payroll run holding the session (``draft``,
        ``approved`` or ``paid``). Never any amount. Cancelled runs hold no lines."""
        return getattr(session, "payroll_run_status", None) or "unpaid"


class RejectedEventSerializer(serializers.ModelSerializer):
    """A rejected attendance item: a synchronisation exception for reviewers."""

    event_id = serializers.UUIDField(source="batch.idempotency_key")
    action_type = serializers.CharField(source="batch.action_type")
    source = serializers.CharField(source="batch.source")
    job = serializers.SerializerMethodField()
    employee = serializers.SerializerMethodField()
    performed_by = serializers.SerializerMethodField()
    captured_at = serializers.DateTimeField(source="batch.captured_at")
    received_at = serializers.DateTimeField(source="batch.received_at")
    code = serializers.CharField(source="result_code")
    message = serializers.CharField(source="result_message")

    class Meta:
        model = AttendanceBatchItem
        fields = (
            "id",
            "event_id",
            "action_type",
            "source",
            "job",
            "employee",
            "performed_by",
            "captured_at",
            "received_at",
            "code",
            "message",
        )
        read_only_fields = fields

    def get_job(self, item):
        return _job(item.batch.job)

    def get_employee(self, item):
        return _employee(item.employee)

    def get_performed_by(self, item):
        return _user(item.batch.performed_by)


# --- Query parameters and review input ---------------------------------------------


class SessionFilterSerializer(serializers.Serializer):
    work_date_from = serializers.DateField(required=False)
    work_date_to = serializers.DateField(required=False)
    job_id = serializers.IntegerField(required=False, min_value=1)

    def validate(self, attrs):
        start, end = attrs.get("work_date_from"), attrs.get("work_date_to")
        if start and end and end < start:
            raise serializers.ValidationError(
                {"work_date_to": "Must not be before work_date_from."}
            )
        return attrs


class StaffSessionFilterSerializer(SessionFilterSerializer):
    employee_id = serializers.IntegerField(required=False, min_value=1)
    review_status = serializers.ChoiceField(choices=ReviewStatus.choices, required=False)
    session_status = serializers.ChoiceField(choices=SessionStatus.choices, required=False)
    # Only ``true`` filters: sessions with any exception flag (ADR 012, K4).
    flagged = serializers.BooleanField(required=False)
    # Only ``true`` filters: pending sessions, and closed sessions with an
    # unreviewed rejected clock-out (they hold their day back from payroll).
    needs_review = serializers.BooleanField(required=False)


class RejectedEventFilterSerializer(serializers.Serializer):
    job_id = serializers.IntegerField(required=False, min_value=1)
    employee_id = serializers.IntegerField(required=False, min_value=1)


class ReviewInputSerializer(serializers.Serializer):
    decision = serializers.ChoiceField(choices=ReviewDecision.choices)
    reason = serializers.CharField(max_length=2000, trim_whitespace=True)


# --- Status and crew ------------------------------------------------------------------


def finished_workday_data(closure, lunch: str | None = None) -> dict | None:
    """Today's finished workday. ``lunch`` is the effective lunch (display); finishing
    itself is about the closure."""
    if closure is None:
        return None
    return {
        "work_date": closure.work_date.isoformat(),
        "lunch": lunch or closure.lunch,
        "finished_at": _datetime(finished_at(closure)),
    }


def crew_member_data(member: dict) -> dict:
    employee, session = member["employee"], member["open_session"]
    return {
        "employee": {**_employee(employee), "has_account": employee.user_id is not None},
        "assignment_id": member["assignment"].pk,
        "clocked_in": session is not None,
        "open_session": None
        if session is None
        else {
            "id": session.pk,
            "job": _job(session.assignment.job),
            "clock_in_at": _datetime(session.clock_in_at),
        },
    }


# --- Attendance corrections (ADR 013) ----------------------------------------------


def _person(user) -> dict | None:
    """``{id, name}`` only: never an email or a phone number (A1)."""
    if user is None:
        return None
    employee = getattr(user, "employee", None)
    return {"id": user.pk, "name": user.get_full_name() or (employee.name if employee else "")}


def requested_after_seconds(correction, session_clock_in) -> int | None:
    """How long after the time being corrected the request was made (A2).

    clock_in / clock_out: after the original time; close_open_session: after the
    session's effective clock-in.
    """
    reference = (
        session_clock_in
        if correction.kind == CorrectionKind.CLOSE_OPEN_SESSION
        else correction.original_time
    )
    if reference is None:
        return None
    return int((correction.created_at - reference).total_seconds())


def correction_data(correction, *, session_clock_in=None) -> dict:
    return {
        "id": correction.pk,
        "session_id": correction.session_id,
        "kind": correction.kind,
        "original_time": _datetime(correction.original_time),
        "requested_time": _datetime(correction.requested_time),
        # ``lunch`` corrections only (null otherwise): the lunch asked for and the effective
        # one when it was asked (null = the day had no choice). ``requested_time`` is null.
        "requested_lunch": correction.requested_lunch,
        "original_lunch": correction.original_lunch,
        # ``client_manager`` corrections only (null otherwise), as ``{id, name}``.
        "requested_client_manager": _manager(correction.requested_client_manager),
        "original_client_manager": _manager(correction.original_client_manager),
        "reason": correction.reason,
        "travel_minutes": correction.travel_minutes,
        "status": correction.status,
        "requested_by": _person(correction.requested_by),
        "decided_by": _person(correction.decided_by),
        "decided_at": _datetime(correction.decided_at),
        "decision_note": correction.decision_note,
        "created_at": _datetime(correction.created_at),
        "requested_after_seconds": requested_after_seconds(correction, session_clock_in),
    }


class CorrectionInputSerializer(serializers.Serializer):
    kind = serializers.ChoiceField(choices=CorrectionKind.choices)
    # Required for every kind except ``lunch``, which has requested_lunch instead (the
    # service refuses the wrong combination).
    requested_time = AwareDateTimeField(required=False, allow_null=True, default=None)
    requested_lunch = serializers.ChoiceField(
        choices=LunchType.choices, required=False, allow_null=True, default=None
    )
    # ``client_manager`` only: the manager asked for (the service validates it).
    requested_client_manager_id = serializers.IntegerField(
        required=False, allow_null=True, default=None, min_value=1
    )
    # Direct corrections of kind client_manager only: correct every session the same
    # clock-in batch created, all or nothing.
    apply_to_batch = serializers.BooleanField(required=False, default=False)
    # The length rule (at least 10 characters, trimmed) is checked by the service.
    reason = serializers.CharField(allow_blank=True, trim_whitespace=True, max_length=2000)
    # close_open_session only (the service refuses it for the other kinds); 0-480, steps of 5.
    travel_minutes = serializers.IntegerField(
        required=False, allow_null=True, default=None, min_value=0, max_value=MAX_TRAVEL_MINUTES
    )

    def validate_travel_minutes(self, value):
        if value is not None and value % TRAVEL_STEP_MINUTES:
            raise serializers.ValidationError(
                f"Use steps of {TRAVEL_STEP_MINUTES} minutes (0 for no travel)."
            )
        return value


class LunchCorrectionInputSerializer(serializers.Serializer):
    """The day endpoint: ``requested_lunch`` and a ``reason`` (the day is in the URL)."""

    requested_lunch = serializers.ChoiceField(choices=LunchType.choices)
    reason = serializers.CharField(allow_blank=True, trim_whitespace=True, max_length=2000)


class CorrectionDecisionSerializer(serializers.Serializer):
    decision_note = serializers.CharField(
        required=False, allow_blank=True, default="", trim_whitespace=True, max_length=2000
    )


class CorrectionFilterSerializer(serializers.Serializer):
    status = serializers.ChoiceField(choices=CorrectionStatus.choices, required=False)
    employee_id = serializers.IntegerField(required=False, min_value=1)


def correction_list_data(correction) -> dict:
    """A correction from ``corrections_for_display`` (with the session's effective clock-in)."""
    return correction_data(correction, session_clock_in=correction.session_clock_in_at)


def _correction_session(correction) -> dict:
    session = correction.session
    return {
        "id": session.pk,
        "employee": _employee(session.assignment.employee),
        "job": _job(session.assignment.job),
        "work_date": session.work_date.isoformat(),
        "session_status": session.session_status,
    }


def correction_staff_list_data(correction) -> dict:
    """A staff list row: the correction and its session's employee and job."""
    return {**correction_list_data(correction), "session": _correction_session(correction)}


def correction_detail_data(correction, late_refused: list[dict]) -> dict:
    """The staff detail: the correction, its session and late refused clock-outs (A3)."""
    return {
        **correction_staff_list_data(correction),
        "late_refused_clock_outs": [
            {
                "captured_at": _datetime(item["captured_at"]),
                "received_at": _datetime(item["received_at"]),
                "code": item["code"],
            }
            for item in late_refused
        ],
    }
