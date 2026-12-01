"""``PUT jobs/{id}/client/``: change a job's client or kind (ADR 012).

Thin HTTP layer for ``change_job_client``. Check order:

1. ``jobs.set_client`` (permission class): Employees get 403 for every job,
   visible or not.
2. The job must be visible to the caller, else 404.
3. May the caller change this job's client? Else 403 ``job_not_editable``.
4. A ``kind`` other than the job's current one needs ``jobs.edit_any``, else 403
   ``field_not_editable`` **before** the body is validated (A1), whatever the value.
5. Strict body validation (400).
6. The workflow, which repeats every authorisation check on the locked row.

Responses use the shared jobs presentation module, never ``apps.jobs.api``.
"""

from __future__ import annotations

from django.http import Http404
from rest_framework import serializers, status
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.accounts.authorization import Capability, has_capability
from apps.jobs.models import Job, JobKind
from apps.jobs.selectors import jobs as job_selectors
from apps.jobs.selectors import presentation
from apps.jobs.selectors.scope import may_change_client
from apps.jobs.services.jobs import JobPermissionError
from common.permissions import requires

from .job_client import change_job_client


class _StrictSerializer(serializers.Serializer):
    """Rejects unknown fields instead of silently ignoring them."""

    def to_internal_value(self, data):
        if isinstance(data, dict):
            unknown = sorted(set(data) - set(self.fields))
            if unknown:
                raise serializers.ValidationError({field: ["Unknown field."] for field in unknown})
        return super().to_internal_value(data)


class JobClientSerializer(_StrictSerializer):
    """The full target state: all three keys are required."""

    kind = serializers.ChoiceField(choices=JobKind.choices)
    client_id = serializers.IntegerField(min_value=1, allow_null=True)
    reason = serializers.CharField(allow_blank=True, trim_whitespace=True)


def _job_response(request: Request, job: Job) -> Response:
    job = job_selectors.for_display(Job.objects.filter(pk=job.pk)).get()
    viewer = job_selectors.viewer_context(request.user, [job])
    return Response(presentation.job_data(job, viewer), status=status.HTTP_200_OK)


class JobClientView(APIView):
    permission_classes = (requires(Capability.JOBS_SET_CLIENT),)

    def put(self, request: Request, pk: int) -> Response:
        job = job_selectors.visible_job(request.user, pk)
        if job is None:
            raise Http404
        if not may_change_client(request.user, job):
            raise JobPermissionError(
                "You are not allowed to change this job's client.", code="job_not_editable"
            )
        if (
            isinstance(request.data, dict)
            and "kind" in request.data
            and request.data["kind"] != job.kind
            and not has_capability(request.user, Capability.JOBS_EDIT_ANY)
        ):
            raise JobPermissionError(
                "You are not allowed to change a job's kind.",
                code="field_not_editable",
                details={"fields": ["kind"]},
            )

        serializer = JobClientSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        result = change_job_client(actor=request.user, job_id=pk, **serializer.validated_data)
        return _job_response(request, result.job)
