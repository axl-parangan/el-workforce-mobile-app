"""Request validation for jobs and assignments. No business rules.

Response shapes live in ``apps/jobs/selectors/presentation.py`` (ADR 012, C2),
shared with the workflows API. Which fields a caller may send is decided by
``apps/jobs/services/jobs.authorize_job_fields``, checked by the views
**before** these serializers run (Correction A, A1).
"""

from __future__ import annotations

from django.conf import settings
from rest_framework import serializers

from apps.jobs.models import AssignmentStatus, JobKind, JobStatus
from apps.workforce.models import Employee


class _StrictSerializer(serializers.Serializer):
    """Rejects unknown fields instead of silently ignoring them."""

    def to_internal_value(self, data):
        if isinstance(data, dict):
            unknown = sorted(set(data) - set(self.fields))
            if unknown:
                raise serializers.ValidationError({field: ["Unknown field."] for field in unknown})
        return super().to_internal_value(data)


class EmptyBodySerializer(_StrictSerializer):
    """For action endpoints that take no fields."""


# --- Jobs: input ------------------------------------------------------------------------


class _JobFieldsSerializer(_StrictSerializer):
    job_number = serializers.CharField(max_length=50)
    name = serializers.CharField(max_length=200)
    address = serializers.CharField(max_length=300, allow_blank=True, required=False)
    latitude = serializers.DecimalField(
        max_digits=9, decimal_places=6, min_value=-90, max_value=90, allow_null=True, required=False
    )
    longitude = serializers.DecimalField(
        max_digits=9,
        decimal_places=6,
        min_value=-180,
        max_value=180,
        allow_null=True,
        required=False,
    )
    geofence_radius_meters = serializers.IntegerField(min_value=1, allow_null=True, required=False)
    start_date = serializers.DateField(allow_null=True, required=False)
    end_date = serializers.DateField(allow_null=True, required=False)
    status = serializers.ChoiceField(choices=JobStatus.choices, required=False)
    site = serializers.CharField(max_length=200, allow_blank=True, required=False)

    def validate(self, attrs):
        job = self.instance
        merged = {
            field: attrs[field] if field in attrs else getattr(job, field, None)
            for field in ("latitude", "longitude", "start_date", "end_date")
        }
        if (merged["latitude"] is None) != (merged["longitude"] is None):
            raise serializers.ValidationError(
                {"latitude": ["Latitude and longitude must be set together, or both left empty."]}
            )
        if (
            merged["start_date"]
            and merged["end_date"]
            and merged["end_date"] < merged["start_date"]
        ):
            raise serializers.ValidationError({"end_date": ["Must not be before start_date."]})
        return attrs


class JobCreateSerializer(_JobFieldsSerializer):
    lead_hand_id = serializers.PrimaryKeyRelatedField(
        queryset=Employee.objects.all(), allow_null=True, required=False
    )
    # Creation only: changing them later goes through the audited workflow (ADR 012).
    # A plain integer: the client is looked up (and locked) by the service, after
    # the caller has been authorised to send this field at all.
    client_id = serializers.IntegerField(min_value=1, allow_null=True, required=False)
    kind = serializers.ChoiceField(choices=JobKind.choices, required=False)


class JobUpdateSerializer(_JobFieldsSerializer):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for field in self.fields.values():
            field.required = False


class LeadHandSerializer(_StrictSerializer):
    employee_id = serializers.PrimaryKeyRelatedField(
        queryset=Employee.objects.all(), allow_null=True
    )


class JobFilterSerializer(serializers.Serializer):
    status = serializers.ChoiceField(choices=JobStatus.choices, required=False)
    search = serializers.CharField(required=False, max_length=100)
    managed_by_me = serializers.BooleanField(required=False, default=False)
    assigned_to_me = serializers.BooleanField(required=False, default=False)
    client_id = serializers.IntegerField(required=False, min_value=1)
    kind = serializers.ChoiceField(choices=JobKind.choices, required=False)
    # true: client jobs with no client yet; false: every other job.
    client_pending = serializers.BooleanField(required=False, allow_null=True, default=None)


# --- Assignments: input ---------------------------------------------------------------


class _DatesMixin(serializers.Serializer):
    def validate(self, attrs):
        assignment = self.instance
        start = attrs.get("start_date", getattr(assignment, "start_date", None))
        end = attrs.get("end_date", getattr(assignment, "end_date", None))
        if start and end and end < start:
            raise serializers.ValidationError({"end_date": ["Must not be before start_date."]})
        return attrs


class AssignEmployeesSerializer(_DatesMixin, _StrictSerializer):
    employee_ids = serializers.ListField(
        child=serializers.IntegerField(min_value=1),
        allow_empty=False,
        max_length=settings.ATTENDANCE_MAX_GROUP_SIZE,
    )
    start_date = serializers.DateField(allow_null=True, required=False)
    end_date = serializers.DateField(allow_null=True, required=False)

    def validate_employee_ids(self, ids: list[int]) -> list[Employee]:
        if len(set(ids)) != len(ids):
            raise serializers.ValidationError("Employee ids must be unique.")
        employees = {employee.pk: employee for employee in Employee.objects.filter(pk__in=ids)}
        missing = [pk for pk in ids if pk not in employees]
        if missing:
            raise serializers.ValidationError(f"Unknown employee ids: {missing}.")
        return [employees[pk] for pk in ids]


class AssignmentDatesSerializer(_DatesMixin, _StrictSerializer):
    start_date = serializers.DateField(allow_null=True, required=False)
    end_date = serializers.DateField(allow_null=True, required=False)


class EndAssignmentSerializer(_StrictSerializer):
    end_date = serializers.DateField(required=False)


class AssignmentFilterSerializer(serializers.Serializer):
    job_id = serializers.IntegerField(required=False, min_value=1)
    employee_id = serializers.IntegerField(required=False, min_value=1)
    # "all" includes the history (ended and cancelled).
    status = serializers.ChoiceField(
        choices=[*AssignmentStatus.values, "all"], required=False, default=AssignmentStatus.ACTIVE
    )

    def validate_status(self, value):
        return None if value == "all" else value


# --- Notes: input ---------------------------------------------------------------------------


class NoteTextSerializer(_StrictSerializer):
    """The text is checked (stripped, 1 to 2,000 characters) by the service, which answers
    ``validation_error`` with the details on ``text``."""

    text = serializers.CharField(trim_whitespace=False, allow_blank=True, max_length=None)


class NoteEditSerializer(NoteTextSerializer):
    version = serializers.IntegerField(min_value=1)
