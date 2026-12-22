"""Thin HTTP layer for jobs and assignments: validate, call a service or selector, serialise.

Records outside the caller's scope are 404 (indistinguishable from missing);
visible records the caller may not change are 403.
"""

from __future__ import annotations

from django.http import Http404
from rest_framework import generics, status
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.accounts.authorization import Capability
from apps.jobs.models import Job, JobNote
from apps.jobs.selectors import jobs as selectors
from apps.jobs.selectors import notes as note_selectors
from apps.jobs.selectors import presentation
from apps.jobs.selectors.scope import assignments_visible_to, can_view_crew, client_history_jobs
from apps.jobs.services import assignments as assignment_services
from apps.jobs.services import jobs as job_services
from apps.jobs.services import notes as note_services
from common.permissions import requires

from . import serializers as s

CanViewJobs = requires(Capability.JOBS_VIEW_ASSIGNED, Capability.JOBS_VIEW_ANY)
CanCreateJobs = requires(Capability.JOBS_CREATE)
CanEditJobs = requires(Capability.JOBS_EDIT_ANY, Capability.JOBS_EDIT_MANAGED)
CanManageAssignments = requires(Capability.ASSIGNMENTS_MANAGE)
CanViewCrew = requires(Capability.ASSIGNMENTS_MANAGE, Capability.ASSIGNMENTS_VIEW_CREW)
# Client change history (ADR 012); company-wide for jobs.edit_any, else managed jobs.
CanViewClientHistory = requires(Capability.JOBS_SET_CLIENT)


def _validated(serializer_class, data, **kwargs) -> dict:
    serializer = serializer_class(data=data, **kwargs)
    serializer.is_valid(raise_exception=True)
    return serializer.validated_data


def _authorize_sent_fields(request: Request, serializer_class, *, creating: bool, job=None):
    """Correction A / A1: authorise which known fields were sent, before validating them.

    Unknown fields are left to the strict serializer (400); fields the caller may
    not send are 403 ``field_not_editable`` whatever their values.
    """
    if isinstance(request.data, dict):
        sent = set(request.data) & set(serializer_class().fields)
        job_services.authorize_job_fields(request.user, sent, creating=creating, job=job)


def _visible_job_or_404(request: Request, job_id: int):
    job = selectors.visible_job(request.user, job_id)
    if job is None:
        raise Http404
    return job


def _job_response(request: Request, job: Job, status_code=status.HTTP_200_OK) -> Response:
    job = selectors.for_display(Job.objects.filter(pk=job.pk)).get()
    viewer = selectors.viewer_context(request.user, [job])
    return Response(presentation.job_data(job, viewer), status=status_code)


# --- Jobs ---------------------------------------------------------------------------


class JobListCreateView(generics.ListAPIView):
    def get_permissions(self):
        classes = (CanCreateJobs,) if self.request.method == "POST" else (CanViewJobs,)
        return [permission() for permission in classes]

    def get_queryset(self):
        filters = _validated(s.JobFilterSerializer, self.request.query_params)
        return selectors.job_list(self.request.user, **filters)

    def list(self, request: Request, *args, **kwargs) -> Response:
        page = self.paginate_queryset(self.get_queryset())
        viewer = selectors.viewer_context(request.user, page)
        return self.get_paginated_response([presentation.job_data(job, viewer) for job in page])

    def post(self, request: Request) -> Response:
        _authorize_sent_fields(request, s.JobCreateSerializer, creating=True)
        data = dict(_validated(s.JobCreateSerializer, request.data))
        lead_hand = data.pop("lead_hand_id", None)
        job = job_services.create_job(actor=request.user, data=data, lead_hand=lead_hand)
        return _job_response(request, job, status.HTTP_201_CREATED)


class JobDetailView(APIView):
    def get_permissions(self):
        classes = (CanEditJobs,) if self.request.method == "PATCH" else (CanViewJobs,)
        return [permission() for permission in classes]

    def get(self, request: Request, pk: int) -> Response:
        return _job_response(request, _visible_job_or_404(request, pk))

    def patch(self, request: Request, pk: int) -> Response:
        job = _visible_job_or_404(request, pk)
        _authorize_sent_fields(request, s.JobUpdateSerializer, creating=False, job=job)
        data = _validated(s.JobUpdateSerializer, request.data, instance=job, partial=True)
        job = job_services.update_job(actor=request.user, job=job, data=dict(data))
        return _job_response(request, job)


class JobLeadHandView(APIView):
    permission_classes = (CanManageAssignments,)

    def put(self, request: Request, pk: int) -> Response:
        job = _visible_job_or_404(request, pk)
        data = _validated(s.LeadHandSerializer, request.data)
        job = job_services.designate_lead_hand(
            actor=request.user, job=job, employee=data["employee_id"]
        )
        return _job_response(request, job)


class JobAssignmentsView(generics.ListAPIView):
    """The crew (and, with ``status=all``, the assignment history) of one job."""

    def get_permissions(self):
        classes = (CanManageAssignments,) if self.request.method == "POST" else (CanViewCrew,)
        return [permission() for permission in classes]

    def _job(self):
        job = _visible_job_or_404(self.request, self.kwargs["pk"])
        if not can_view_crew(self.request.user, job):
            raise Http404
        return job

    def get_queryset(self):
        job = self._job()
        filters = _validated(s.AssignmentFilterSerializer, self.request.query_params)
        return selectors.assignment_list(self.request.user, job_id=job.pk, status=filters["status"])

    def list(self, request: Request, *args, **kwargs) -> Response:
        page = self.paginate_queryset(self.get_queryset())
        return self.get_paginated_response([presentation.assignment_data(a) for a in page])

    def post(self, request: Request, pk: int) -> Response:
        job = _visible_job_or_404(request, pk)
        data = _validated(s.AssignEmployeesSerializer, request.data)
        outcomes = assignment_services.assign_employees(
            actor=request.user,
            job=job,
            employees=data["employee_ids"],
            start_date=data.get("start_date"),
            end_date=data.get("end_date"),
        )
        return _assignment_results(request, job, outcomes)


class JobClientChangesView(generics.ListAPIView):
    """A job's client and kind history (ADR 012). Read-only; rows are append-only.

    Order of checks: ``jobs.set_client`` first (Employees get 403 whether or not
    the job exists), then one scope lookup (``client_history_jobs``): a job that
    does not exist and one the caller may not read both give the same 404.
    """

    permission_classes = (CanViewClientHistory,)

    def get_queryset(self):
        if not client_history_jobs(self.request.user).filter(pk=self.kwargs["pk"]).exists():
            raise Http404
        return selectors.client_change_list(self.kwargs["pk"])

    def list(self, request: Request, *args, **kwargs) -> Response:
        page = self.paginate_queryset(self.get_queryset())
        return self.get_paginated_response([presentation.client_change_data(c) for c in page])


class JobSelfAssignView(APIView):
    """A LeadHand joins a job as an ordinary crew member (themselves only)."""

    permission_classes = (requires(Capability.ASSIGNMENTS_SELF_ASSIGN),)

    def post(self, request: Request, pk: int) -> Response:
        job = _visible_job_or_404(request, pk)
        _validated(s.EmptyBodySerializer, request.data)
        outcomes = assignment_services.self_assign(actor=request.user, job=job)
        return _assignment_results(request, job, outcomes)


def _assignment_results(request: Request, job, outcomes) -> Response:
    """One result per employee (Q10), shared by bulk assignment and self-assignment."""
    results = []
    for outcome in outcomes:
        assignment = outcome.assignment
        if assignment is not None:
            assignment = selectors.assignment_list(request.user, status=None).get(pk=assignment.pk)
        results.append(
            {
                "employee_id": outcome.employee.pk,
                "status": "assigned" if outcome.assigned else "rejected",
                "code": outcome.code,
                "message": outcome.message,
                "assignment": presentation.assignment_data(assignment) if assignment else None,
            }
        )
    return Response(
        {"job": {"id": job.pk, "job_number": job.job_number}, "results": results},
        status=status.HTTP_201_CREATED,
    )


# --- Assignments ------------------------------------------------------------------------


class AssignmentListView(generics.ListAPIView):
    permission_classes = (CanViewJobs,)
    own_only = False

    def get_queryset(self):
        filters = _validated(s.AssignmentFilterSerializer, self.request.query_params)
        return selectors.assignment_list(self.request.user, own_only=self.own_only, **filters)

    def list(self, request: Request, *args, **kwargs) -> Response:
        page = self.paginate_queryset(self.get_queryset())
        return self.get_paginated_response([presentation.assignment_data(a) for a in page])


class MyAssignmentListView(AssignmentListView):
    """The caller's own assignments: the source for offline job caching."""

    own_only = True


def _visible_assignment_or_404(request: Request, pk: int):
    assignment = (
        selectors.with_client_managers(
            assignments_visible_to(request.user).select_related(
                "job", "job__client", "employee", "assigned_by__employee"
            ),
            "job__client",
        )
        .filter(pk=pk)
        .first()
    )
    if assignment is None:
        raise Http404
    return assignment


def _assignment_response(request: Request, assignment) -> Response:
    return Response(
        presentation.assignment_data(_visible_assignment_or_404(request, assignment.pk))
    )


class AssignmentDetailView(APIView):
    def get_permissions(self):
        classes = (CanManageAssignments,) if self.request.method == "PATCH" else (CanViewJobs,)
        return [permission() for permission in classes]

    def get(self, request: Request, pk: int) -> Response:
        return Response(presentation.assignment_data(_visible_assignment_or_404(request, pk)))

    def patch(self, request: Request, pk: int) -> Response:
        assignment = _visible_assignment_or_404(request, pk)
        data = _validated(s.AssignmentDatesSerializer, request.data, instance=assignment)
        assignment = assignment_services.update_assignment_dates(
            actor=request.user, assignment=assignment, **data
        )
        return _assignment_response(request, assignment)


class AssignmentEndView(APIView):
    permission_classes = (CanManageAssignments,)

    def post(self, request: Request, pk: int) -> Response:
        assignment = _visible_assignment_or_404(request, pk)
        data = _validated(s.EndAssignmentSerializer, request.data)
        assignment = assignment_services.end_assignment(
            actor=request.user, assignment=assignment, end_date=data.get("end_date")
        )
        return _assignment_response(request, assignment)


class AssignmentCancelView(APIView):
    permission_classes = (CanManageAssignments,)

    def post(self, request: Request, pk: int) -> Response:
        assignment = _visible_assignment_or_404(request, pk)
        _validated(s.EmptyBodySerializer, request.data)
        assignment = assignment_services.cancel_assignment(
            actor=request.user, assignment=assignment
        )
        return _assignment_response(request, assignment)


# --- Notes (ADR 017) -----------------------------------------------------------------------


def _note_access_or_404(request: Request, job_id: int):
    """The caller's rights on this job's notes; no access at all is the same 404 as a job the
    caller cannot see. Computed on every request, so it ends with the assignment."""
    access = note_selectors.note_access(request.user, job_id)
    if not access.can_view:
        raise Http404
    return access


def _note_or_404(job_id: int, note_id: int) -> JobNote:
    note = (
        JobNote.objects.select_related("author__employee", "last_edited_by__employee")
        .filter(pk=note_id, job_id=job_id)
        .first()
    )
    if note is None:
        raise Http404
    return note


def _note_response(request: Request, note: JobNote, status_code=status.HTTP_200_OK) -> Response:
    note = _note_or_404(note.job_id, note.pk)
    access = note_selectors.note_access(request.user, note.job_id)
    return Response(presentation.note_data(note, access), status=status_code)


class JobNotesView(generics.ListAPIView):
    """``GET`` a job's notes (newest first, plus ``can_add``); ``POST {text}`` adds one."""

    permission_classes = (CanViewJobs,)

    def list(self, request: Request, pk: int, *args, **kwargs) -> Response:
        access = _note_access_or_404(request, pk)
        page = self.paginate_queryset(note_selectors.notes_for_job(pk))
        response = self.get_paginated_response(
            [presentation.note_data(note, access) for note in page]
        )
        response.data["can_add"] = access.can_write
        return response

    def post(self, request: Request, pk: int) -> Response:
        _note_access_or_404(request, pk)
        data = _validated(s.NoteTextSerializer, request.data)
        job = Job.objects.get(pk=pk)
        note = note_services.add_note(actor=request.user, job=job, text=data["text"])
        return _note_response(request, note, status.HTTP_201_CREATED)


class JobNoteDetailView(APIView):
    """``PATCH {text, version}`` edits a note; ``DELETE`` soft-deletes it."""

    permission_classes = (CanViewJobs,)

    def patch(self, request: Request, pk: int, note_id: int) -> Response:
        _note_access_or_404(request, pk)
        note = _note_or_404(pk, note_id)
        data = _validated(s.NoteEditSerializer, request.data)
        note = note_services.edit_note(
            actor=request.user, note=note, text=data["text"], base_version=data["version"]
        )
        return _note_response(request, note)

    def delete(self, request: Request, pk: int, note_id: int) -> Response:
        _note_access_or_404(request, pk)
        note = _note_or_404(pk, note_id)
        note_services.delete_note(actor=request.user, note=note)
        return Response(status=status.HTTP_204_NO_CONTENT)
