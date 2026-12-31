"""Read-side queries for the jobs API. Visibility always starts from scope.py."""

from __future__ import annotations

from collections.abc import Iterable

from django.db.models import Prefetch, Q, QuerySet

from apps.accounts.models import User
from apps.clients.models import ClientManager
from apps.jobs.models import AssignmentStatus, Job, JobAssignment, JobClientChange, JobKind

from .notes import note_access_for_jobs, note_counts
from .scope import assignments_visible_to, jobs_visible_to, managed_jobs, may_change_client


def job_list(
    user: User,
    *,
    status: str | None = None,
    search: str | None = None,
    managed_by_me: bool = False,
    assigned_to_me: bool = False,
    client_id: int | None = None,
    kind: str | None = None,
    client_pending: bool | None = None,
) -> QuerySet[Job]:
    """Visible jobs, filtered. Filters only narrow what ``jobs_visible_to`` allows."""
    queryset = jobs_visible_to(user)
    if status:
        queryset = queryset.filter(status=status)
    if search:
        queryset = queryset.filter(Q(job_number__icontains=search) | Q(name__icontains=search))
    if managed_by_me:
        queryset = queryset.filter(pk__in=managed_jobs(user).values("pk"))
    if assigned_to_me:
        queryset = queryset.filter(
            assignments__employee__user=user, assignments__status=AssignmentStatus.ACTIVE
        )
    if client_id is not None:
        queryset = queryset.filter(client_id=client_id)
    if kind:
        queryset = queryset.filter(kind=kind)
    if client_pending is not None:
        pending = Q(kind=JobKind.CLIENT, client__isnull=True)
        queryset = queryset.filter(pending if client_pending else ~pending)
    return for_display(queryset.distinct()).order_by("job_number")


def with_client_managers(queryset: QuerySet, path: str = "client") -> QuerySet:
    """Prefetch the client's active Client Managers at ``path`` as ``active_client_managers``."""
    return queryset.prefetch_related(
        Prefetch(
            f"{path}__client_managers",
            queryset=ClientManager.objects.filter(is_active=True).order_by("name"),
            to_attr="active_client_managers",
        )
    )


def for_display(queryset: QuerySet[Job]) -> QuerySet[Job]:
    return with_client_managers(
        queryset.select_related(
            "lead_hand", "client", "created_by__employee", "updated_by__employee"
        )
    )


def visible_job(user: User, job_id: int) -> Job | None:
    return for_display(jobs_visible_to(user)).filter(pk=job_id).first()


def viewer_context(user: User, jobs: Iterable[Job]) -> dict:
    """Per-viewer flags for a page of jobs, computed in at most three queries.

    ``client_changeable_job_ids`` are the jobs whose client ``user`` may change
    (``scope.may_change_client``); ``jobs_with_sessions`` are those of them with
    at least one work session, in any state. Together they give the
    ``client_change_requires_reason`` flag (ADR 012, D7 and R2). The server
    re-checks the reason rule on every change; this flag only guides the app.
    """
    jobs = list(jobs)
    job_ids = [job.pk for job in jobs]
    managed_job_ids = set(managed_jobs(user).filter(pk__in=job_ids).values_list("pk", flat=True))
    changeable = {
        job.pk for job in jobs if may_change_client(user, job, manages=job.pk in managed_job_ids)
    }
    return {
        "managed_job_ids": managed_job_ids,
        "my_assignment_ids": dict(
            JobAssignment.objects.filter(
                job_id__in=job_ids, employee__user=user, status=AssignmentStatus.ACTIVE
            ).values_list("job_id", "pk")
        ),
        "my_employee_id": getattr(getattr(user, "employee", None), "pk", None),
        "client_changeable_job_ids": changeable,
        "jobs_with_sessions": jobs_with_sessions(changeable),
        **_notes_context(user, job_ids),
    }


def _notes_context(user: User, job_ids: list[int]) -> dict:
    """The jobs whose notes ``user`` may open, and their note counts (two queries)."""
    access = note_access_for_jobs(user, job_ids)
    viewable = {job_id for job_id, a in access.items() if a.can_view}
    return {"notes_job_ids": viewable, "notes_counts": note_counts(viewable)}


def client_change_list(job_id: int) -> QuerySet[JobClientChange]:
    """A job's client changes, newest first. ``id`` breaks ties, so pages are stable.

    Values come from the audit rows themselves (kind and the old and new client
    foreign keys), never from the job's current client or kind. Loaded with
    ``select_related`` so a page costs one query however many rows it holds.
    """
    return (
        JobClientChange.objects.filter(job_id=job_id)
        .select_related("old_client", "new_client", "changed_by__employee")
        .order_by("-changed_at", "-id")
    )


def jobs_with_sessions(job_ids: Iterable[int]) -> set[int]:
    """The jobs among ``job_ids`` with at least one work session, in any state.

    One query through the assignments' reverse relation (no timekeeping import).
    """
    job_ids = set(job_ids)
    if not job_ids:
        return set()
    return set(
        JobAssignment.objects.filter(job_id__in=job_ids, work_sessions__isnull=False)
        .values_list("job_id", flat=True)
        .distinct()
    )


def assignment_list(
    user: User,
    *,
    job_id: int | None = None,
    employee_id: int | None = None,
    status: str | None = AssignmentStatus.ACTIVE,
    own_only: bool = False,
) -> QuerySet[JobAssignment]:
    """Assignments visible to ``user``. ``status=None`` includes the full history."""
    queryset = assignments_visible_to(user)
    if own_only:
        queryset = queryset.filter(employee__user=user)
    if job_id is not None:
        queryset = queryset.filter(job_id=job_id)
    if employee_id is not None:
        queryset = queryset.filter(employee_id=employee_id)
    if status:
        queryset = queryset.filter(status=status)
    return with_client_managers(
        queryset.select_related("job", "job__client", "employee", "assigned_by__employee"),
        "job__client",
    ).order_by("-assigned_at", "-pk")
