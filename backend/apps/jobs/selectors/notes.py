"""Who may see and write a job's notes, and the notes themselves (ADR 017).

- "Assigned" is exactly ``scope.assigned_jobs``: an ACTIVE assignment of the user's own employee
  record. A Crew Leader who leads a job has one (``scope.managed_jobs``), so they are assigned.
- Managers and Admins (``jobs.edit_any``, the company-wide marker) see and delete every job's
  notes. They add and edit only when they are assigned to the job themselves.
- Everyone else has no access at all, including people whose assignment ended and Crew Leaders
  who can see the job (``jobs.view_any``) without being assigned. Their requests are 404.

Access is computed on every request, so it ends with the assignment.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass

from django.db.models import Count, QuerySet

from apps.accounts.authorization import Capability, has_capability
from apps.accounts.models import User
from apps.jobs.models import Job, JobNote
from apps.jobs.selectors.scope import assigned_jobs


@dataclass(frozen=True)
class NoteAccess:
    """What a user may do with one job's notes. ``can_view`` is false only as no access at all."""

    can_view: bool
    can_write: bool  # add and edit: assigned only
    can_delete: bool  # assigned, or company-wide (moderation)

    @property
    def any(self) -> bool:
        return self.can_view


NO_ACCESS = NoteAccess(False, False, False)


def _company_wide(user: User) -> bool:
    return has_capability(user, Capability.JOBS_EDIT_ANY)


def note_access(user: User, job_id: int) -> NoteAccess:
    """The user's rights on ``job_id``'s notes (two queries at most). No access for a job that
    does not exist."""
    assigned = assigned_jobs(user).filter(pk=job_id).exists()
    if assigned:
        return NoteAccess(True, True, True)
    if _company_wide(user) and Job.objects.filter(pk=job_id).exists():
        return NoteAccess(True, False, True)
    return NO_ACCESS


def note_access_for_jobs(user: User, job_ids: Iterable[int]) -> dict[int, NoteAccess]:
    """``note_access`` for a page of jobs, in one query (plus none when company-wide)."""
    job_ids = list(job_ids)
    if not job_ids:
        return {}
    assigned = set(assigned_jobs(user).filter(pk__in=job_ids).values_list("pk", flat=True))
    company_wide = _company_wide(user)
    result: dict[int, NoteAccess] = {}
    for job_id in job_ids:
        if job_id in assigned:
            result[job_id] = NoteAccess(True, True, True)
        elif company_wide:
            result[job_id] = NoteAccess(True, False, True)
        else:
            result[job_id] = NO_ACCESS
    return result


def note_counts(job_ids: Iterable[int]) -> dict[int, int]:
    """Visible (not deleted) notes per job, in one query."""
    job_ids = list(job_ids)
    if not job_ids:
        return {}
    return dict(
        JobNote.objects.filter(job_id__in=job_ids, deleted_at__isnull=True)
        .values("job_id")
        .annotate(total=Count("pk"))
        .values_list("job_id", "total")
    )


def notes_for_job(job_id: int) -> QuerySet[JobNote]:
    """A job's notes, newest first (``id`` breaks ties), with the people's names loaded in the
    same query, so a page costs the same however many notes it holds."""
    return (
        JobNote.objects.filter(job_id=job_id, deleted_at__isnull=True)
        .select_related("author__employee", "last_edited_by__employee")
        .order_by("-created_at", "-id")
    )
