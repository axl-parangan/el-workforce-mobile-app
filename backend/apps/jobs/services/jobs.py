"""Create and edit jobs, and designate their LeadHand.

Rules (approved 2026-11-10):
- Q1  A LeadHand who creates a job becomes its designated LeadHand and gets an
      active assignment to it, so they manage the job from the start.
- Q2  Job numbers are entered by hand (generation is deferred).
- Q3  LeadHands may set/edit only name, address, start and end dates (plus the
      job number when creating). Managers and Admins may set every field.
- Q4  Designating a LeadHand creates their assignment if needed; replacing a
      LeadHand leaves the previous one's assignment untouched.
- An Employee who creates a job (2026-11-21) sets the same fields as a LeadHand
  creator, but is neither designated nor assigned: the job starts with no
  LeadHand and no crew, and Managers/Admins staff it through the usual flows.

Client, kind and site (ADR 012, Phase 2):
- ``site`` (free text) may be set by every creator and edited with the other
  managed-job fields.
- ``client_id`` may be sent at creation only with ``jobs.set_client`` (Crew
  Leaders, Managers, Admins), naming an **active** client, which is locked
  first (lock order R1). Employees create client-pending jobs.
- ``kind`` (internal jobs) may be sent only with ``jobs.edit_any``. An internal
  job never has a client.
- Changing a job's client or kind later goes through the audited workflow, never
  through ``update_job``. Creating a job writes no ``JobClientChange`` (D8).

Field authorisation (Correction A, A1): ``authorize_job_fields`` decides which
fields a caller may **send**. Views call it before validating the request, so an
unauthorised field is 403 ``field_not_editable`` whatever its value; the
services call it again as defence in depth.

Who may act at all is a capability; which jobs is decided by scope selectors.
"""

from __future__ import annotations

from django.db import transaction
from rest_framework import status

from apps.accounts.authorization import Capability, has_capability
from apps.accounts.models import User
from apps.clients.services.clients import lock_client_for_reference
from apps.jobs.models import Job, JobKind
from apps.jobs.selectors.scope import jobs_editable_by
from apps.workforce.models import Employee
from common.exceptions import ApplicationError

from .assignments import ensure_active_assignment, require_assignable_job

# Fields a LeadHand may edit on jobs they manage (Q3; ``site`` from ADR 012).
MANAGED_EDIT_FIELDS = frozenset({"name", "address", "start_date", "end_date", "site"})
# Fields any job creator may set (LeadHands and Employees; Q3).
CREATE_FIELDS = MANAGED_EDIT_FIELDS | {"job_number"}
# Fields Managers and Admins may edit.
ALL_EDIT_FIELDS = MANAGED_EDIT_FIELDS | {
    "job_number",
    "status",
    "latitude",
    "longitude",
    "geofence_radius_meters",
}
# Creation-only fields with their own capability (request field names).
LEAD_HAND_FIELD = "lead_hand_id"
CLIENT_FIELD = "client_id"
KIND_FIELD = "kind"


class JobPermissionError(ApplicationError):
    status_code = status.HTTP_403_FORBIDDEN
    default_code = "job_forbidden"


class JobValidationError(ApplicationError):
    default_code = "validation_error"


class LeadHandNotEligibleError(ApplicationError):
    default_code = "not_eligible_lead_hand"


class JobNotFoundError(ApplicationError):
    status_code = status.HTTP_404_NOT_FOUND
    default_code = "not_found"


def lock_job(job_id: int) -> Job:
    """Lock a job row (``FOR UPDATE``) and return it freshly read.

    First step of every write that must serialise on a job (lock order R1: Job,
    then Client, Client Manager, billing allocations, invoice drafts,
    DocumentSequence). Must run inside the caller's transaction. Callers must
    evaluate authorisation against the **returned** row, never against a copy
    read before the lock.
    """
    try:
        return Job.objects.select_for_update().get(pk=job_id)
    except Job.DoesNotExist:
        raise JobNotFoundError("Not found.") from None


def editable_fields(user: User) -> frozenset[str]:
    if has_capability(user, Capability.JOBS_EDIT_ANY):
        return ALL_EDIT_FIELDS
    if has_capability(user, Capability.JOBS_EDIT_MANAGED):
        return MANAGED_EDIT_FIELDS
    return frozenset()


def sendable_fields(user: User, *, creating: bool) -> frozenset[str]:
    """Request fields ``user`` may send when creating (or editing) a job."""
    allowed = set(editable_fields(user))
    if creating:
        allowed |= CREATE_FIELDS
        if has_capability(user, Capability.ASSIGNMENTS_MANAGE):
            allowed.add(LEAD_HAND_FIELD)
        if has_capability(user, Capability.JOBS_SET_CLIENT):
            allowed.add(CLIENT_FIELD)
        if has_capability(user, Capability.JOBS_EDIT_ANY):
            allowed.add(KIND_FIELD)
    return frozenset(allowed)


def authorize_job_fields(
    user: User, fields: set[str], *, creating: bool, job: Job | None = None
) -> None:
    """Refuse fields ``user`` may not send, before any of their values is validated.

    The presence of a field is what is authorised (A1): an unauthorised field is
    refused even when its value is null, the default, an unknown id or invalid.
    For edits, ``job`` is checked first (``job_not_editable``).
    """
    if job is not None and not jobs_editable_by(user).filter(pk=job.pk).exists():
        raise JobPermissionError("You are not allowed to edit this job.", code="job_not_editable")
    forbidden = sorted(set(fields) - sendable_fields(user, creating=creating))
    if forbidden:
        raise JobPermissionError(
            "You are not allowed to set some of these fields.",
            code="field_not_editable",
            details={"fields": forbidden},
        )


def create_job(*, actor: User, data: dict, lead_hand: Employee | None = None) -> Job:
    """Create a job. ``data`` holds the validated request fields, except ``lead_hand_id``.

    ``data`` may include ``client_id`` (an id, or None) and ``kind``; their
    senders are authorised again here, as defence in depth.
    """
    if not has_capability(actor, Capability.JOBS_CREATE):
        raise JobPermissionError("You are not allowed to create jobs.")
    data = dict(data)
    sent = set(data) | ({LEAD_HAND_FIELD} if lead_hand is not None else set())
    authorize_job_fields(actor, sent, creating=True)

    client_id = data.pop(CLIENT_FIELD, None)
    if data.get(KIND_FIELD) == JobKind.INTERNAL and client_id is not None:
        raise JobValidationError(
            "An internal job cannot have a client.",
            code="internal_job_has_client",
            details={CLIENT_FIELD: ["An internal job cannot have a client."]},
        )

    # Q1: a LeadHand creator leads (and is assigned to) the job they create.
    # Creators without ``jobs.lead`` (Employees, Managers, Admins) are not.
    creator_leads = has_capability(actor, Capability.JOBS_LEAD)
    creator_employee = None
    if creator_leads:
        creator_employee = Employee.objects.filter(user=actor).first()
        if creator_employee is None:
            raise JobPermissionError(
                "Your account is not linked to an employee record.", code="no_employee_profile"
            )

    with transaction.atomic():
        if client_id is not None:
            # D2: only an active client can be chosen; locked against a concurrent
            # deactivation. The new job row is not yet visible to anyone else.
            data["client"] = lock_client_for_reference(client_id, field=CLIENT_FIELD)
        job = Job(**data, created_by=actor, updated_by=actor)
        job.full_clean()
        job.save()
        if creator_employee is not None:
            _designate(job=job, employee=creator_employee, actor=actor)
        elif lead_hand is not None:
            _designate(job=job, employee=lead_hand, actor=actor)
    return job


def update_job(*, actor: User, job: Job, data: dict) -> Job:
    """Edit a job's fields. LeadHands only on jobs they manage, and only Q3 fields.

    Never changes ``client`` or ``kind``: those go through the audited workflow.
    """
    authorize_job_fields(actor, set(data), creating=False, job=job)

    with transaction.atomic():
        job = Job.objects.select_for_update().get(pk=job.pk)
        for field, value in data.items():
            setattr(job, field, value)
        job.updated_by = actor
        job.full_clean()
        job.save()
    return job


def designate_lead_hand(*, actor: User, job: Job, employee: Employee | None) -> Job:
    """Set, replace or clear (``employee=None``) a job's LeadHand (Managers and Admins)."""
    if not has_capability(actor, Capability.ASSIGNMENTS_MANAGE):
        raise JobPermissionError("You are not allowed to designate LeadHands.")
    with transaction.atomic():
        job = Job.objects.select_for_update().get(pk=job.pk)
        if employee is None:
            job.lead_hand = None
            job.updated_by = actor
            job.save(update_fields=["lead_hand", "updated_by", "updated_at"])
        else:
            _designate(job=job, employee=employee, actor=actor)
    return job


def _designate(*, job: Job, employee: Employee, actor: User) -> None:
    """Make ``employee`` the job's LeadHand, assigning them first if needed (Q4).

    The previous LeadHand's assignment is left as it is: they stay on the crew.
    Caller holds the job row lock or has just created the job.
    """
    employee = Employee.objects.select_related("user").get(pk=employee.pk)
    if not employee.is_active or not has_capability(employee.user, Capability.JOBS_LEAD):
        raise LeadHandNotEligibleError(
            "Only an active employee with an active LeadHand account can lead a job.",
            details={"employee_id": [str(employee.pk)]},
        )
    require_assignable_job(job)
    ensure_active_assignment(job=job, employee=employee, actor=actor)
    job.lead_hand = employee
    job.updated_by = actor
    job.save(update_fields=["lead_hand", "updated_by", "updated_at"])
