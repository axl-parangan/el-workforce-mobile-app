"""Which jobs and crews a user may act on (object-level scope, ADR 011).

The single definition of "jobs a LeadHand manages" and "a LeadHand's crew",
shared by timekeeping today and the jobs API later.

A LeadHand manages a job only when BOTH hold (confirmed 2026-11-10):
- the job's ``lead_hand`` is the LeadHand's employee record, and
- the LeadHand has an ACTIVE JobAssignment on that job.
Their crew is everyone with an active assignment on a job they manage.

Managers and Admins act company-wide through capabilities (``*_ANY``); these
selectors only narrow access for crew-scoped users.
"""

from __future__ import annotations

from django.db.models import Q, QuerySet

from apps.accounts.authorization import Capability, has_capability
from apps.accounts.models import User
from apps.jobs.models import AssignmentStatus, Job, JobAssignment, JobKind


def managed_jobs(user: User) -> QuerySet[Job]:
    """Jobs ``user`` manages as LeadHand (both conditions above)."""
    if not has_capability(user, Capability.JOBS_LEAD):
        return Job.objects.none()
    return Job.objects.filter(
        lead_hand__user=user,
        assignments__employee__user=user,
        assignments__status=AssignmentStatus.ACTIVE,
    ).distinct()


def manages_job(user: User, job: Job) -> bool:
    return managed_jobs(user).filter(pk=job.pk).exists()


def crew_assignments(user: User) -> QuerySet[JobAssignment]:
    """Active assignments on the jobs ``user`` manages."""
    return JobAssignment.objects.filter(job__in=managed_jobs(user), status=AssignmentStatus.ACTIVE)


def assigned_jobs(user: User) -> QuerySet[Job]:
    """Jobs where the user's own employee record has an active assignment."""
    return Job.objects.filter(
        assignments__employee__user=user, assignments__status=AssignmentStatus.ACTIVE
    ).distinct()


def jobs_visible_to(user: User) -> QuerySet[Job]:
    """Jobs a user may see.

    - ``jobs.view_any`` (Managers, Admins, LeadHands): every job. Seeing a job
      grants nothing else; managing it still needs both conditions above.
    - ``jobs.view_assigned`` (Employees): their assigned jobs, plus the jobs they
      created (``Job.created_by``), which have no assignment of their own.
    """
    if has_capability(user, Capability.JOBS_VIEW_ANY):
        return Job.objects.all()
    if has_capability(user, Capability.JOBS_VIEW_ASSIGNED):
        return Job.objects.filter(Q(pk__in=assigned_jobs(user).values("pk")) | Q(created_by=user))
    return Job.objects.none()


def jobs_editable_by(user: User) -> QuerySet[Job]:
    """Jobs a user may edit: any job, or only the jobs they manage as LeadHand.

    Which *fields* may change is decided by apps/jobs/services/jobs.py.
    """
    if has_capability(user, Capability.JOBS_EDIT_ANY):
        return Job.objects.all()
    if has_capability(user, Capability.JOBS_EDIT_MANAGED):
        return managed_jobs(user)
    return Job.objects.none()


def may_change_client(user: User, job: Job, *, manages: bool | None = None) -> bool:
    """May ``user`` change ``job``'s client (ADR 012)?

    - Managers and Admins (``jobs.set_client`` and ``jobs.edit_any``): any job.
    - Crew Leaders (``jobs.set_client`` only): **client** jobs they manage. On an
      internal job they can change nothing, because leaving internal is a kind
      change, which needs ``jobs.edit_any``.
    - Everyone else: never.

    ``manages`` lets callers that already know whether ``user`` manages ``job``
    (e.g. for a whole page of jobs) skip the per-job query.
    """
    if not has_capability(user, Capability.JOBS_SET_CLIENT):
        return False
    if has_capability(user, Capability.JOBS_EDIT_ANY):
        return True
    if job.kind != JobKind.CLIENT:
        return False
    return manages_job(user, job) if manages is None else manages


def client_history_jobs(user: User) -> QuerySet[Job]:
    """Jobs whose client-change history ``user`` may read (ADR 012, Phase 2b-4).

    - Needs ``jobs.set_client``; Employees and everyone else get nothing.
    - ``jobs.edit_any`` (Managers and Admins): every job.
    - Crew Leaders: the jobs they manage **right now** (``managed_jobs``), client
      or internal. The scope is evaluated on every read, so history disappears
      for a Crew Leader the moment they stop managing the job.
    """
    if not has_capability(user, Capability.JOBS_SET_CLIENT):
        return Job.objects.none()
    if has_capability(user, Capability.JOBS_EDIT_ANY):
        return Job.objects.all()
    return managed_jobs(user)


def can_view_crew(user: User, job: Job) -> bool:
    """May ``user`` list the assignments (crew and history) of ``job``?"""
    if has_capability(user, Capability.ASSIGNMENTS_MANAGE):
        return True
    return has_capability(user, Capability.ASSIGNMENTS_VIEW_CREW) and manages_job(user, job)


def assignments_visible_to(user: User) -> QuerySet[JobAssignment]:
    """Assignments a user may see, in every status (history included).

    - Managers and Admins: all.
    - LeadHands: every assignment on the jobs they manage, plus their own.
    - Employees: only their own (they never see other crew members).
    """
    if has_capability(user, Capability.ASSIGNMENTS_MANAGE):
        return JobAssignment.objects.all()
    if not has_capability(user, Capability.JOBS_VIEW_ASSIGNED):
        return JobAssignment.objects.none()
    own = Q(employee__user=user)
    if has_capability(user, Capability.ASSIGNMENTS_VIEW_CREW):
        return JobAssignment.objects.filter(own | Q(job__in=managed_jobs(user)))
    return JobAssignment.objects.filter(own)


def attendance_jobs_for(user: User) -> QuerySet[Job] | None:
    """Jobs whose attendance ``user`` may view as staff.

    Returns None for company-wide access (no job filter needed), a queryset
    of managed jobs for LeadHands, and an empty queryset otherwise.
    """
    if has_capability(user, Capability.ATTENDANCE_VIEW_ANY):
        return None
    if has_capability(user, Capability.ATTENDANCE_VIEW_CREW):
        return managed_jobs(user)
    return Job.objects.none()


def can_record_attendance_for_others(user: User, job: Job) -> bool:
    """May ``user`` punch other employees on ``job``? Company-wide, or a job they manage."""
    if has_capability(user, Capability.ATTENDANCE_RECORD_ANY):
        return True
    return has_capability(user, Capability.ATTENDANCE_RECORD_CREW) and manages_job(user, job)
