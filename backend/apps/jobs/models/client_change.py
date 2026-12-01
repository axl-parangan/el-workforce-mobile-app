"""Append-only audit of job client and kind changes (ADR 012).

One row per **actual** change made through the job-client workflow
(``apps/workflows``); requests that change nothing write no row (D4), and job
creation writes none (D8). The previous client stays recorded here when a job
is switched to internal or cleared to client-pending, and is never restored
automatically.

Rows are never modified or deleted: ``save()`` on an existing row,
``delete()``, and the QuerySet's ``update()`` and ``delete()`` all refuse, the
Django admin is read-only, and every foreign key is ``PROTECT``. Not covered
(and never used by application code): raw SQL, ``_base_manager``, historical
models in data migrations, ``TRUNCATE``, and reversing ``jobs.0002``.
"""

from django.conf import settings
from django.db import models
from django.db.models import F, Q
from django.utils import timezone

from .job import Job, JobKind


class JobClientChangeImmutableError(Exception):
    """Job client changes are append-only."""


_IMMUTABLE = "Job client changes are append-only and cannot be modified or deleted."


class JobClientChangeQuerySet(models.QuerySet):
    def update(self, **kwargs):
        raise JobClientChangeImmutableError(_IMMUTABLE)

    def delete(self):
        raise JobClientChangeImmutableError(_IMMUTABLE)


class JobClientChange(models.Model):
    job = models.ForeignKey(Job, on_delete=models.PROTECT, related_name="client_changes")
    old_kind = models.CharField(max_length=16, choices=JobKind.choices)
    new_kind = models.CharField(max_length=16, choices=JobKind.choices)
    old_client = models.ForeignKey(
        "clients.Client", on_delete=models.PROTECT, null=True, blank=True, related_name="+"
    )
    new_client = models.ForeignKey(
        "clients.Client", on_delete=models.PROTECT, null=True, blank=True, related_name="+"
    )
    changed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="job_client_changes"
    )
    changed_at = models.DateTimeField(default=timezone.now)
    # Required by the workflow only when the job has work sessions (R3).
    reason = models.TextField(blank=True, default="", db_default="")

    objects = JobClientChangeQuerySet.as_manager()

    class Meta:
        ordering = ("-changed_at", "-id")
        constraints = [
            models.CheckConstraint(
                condition=Q(old_kind__in=JobKind.values, new_kind__in=JobKind.values),
                name="jobs_clientchange_kinds_valid",
            ),
            models.CheckConstraint(
                condition=Q(old_kind=JobKind.CLIENT) | Q(old_client__isnull=True),
                name="jobs_clientchange_old_internal_no_client",
            ),
            models.CheckConstraint(
                condition=Q(new_kind=JobKind.CLIENT) | Q(new_client__isnull=True),
                name="jobs_clientchange_new_internal_no_client",
            ),
            # P2 (Option B): a row must record a change. NULL-safe: a CHECK passes
            # when its condition is NULL, so every client comparison is guarded.
            # NULL -> NULL and A -> A with the same kind are rejected.
            models.CheckConstraint(
                condition=~Q(old_kind=F("new_kind"))
                | Q(old_client__isnull=True, new_client__isnull=False)
                | Q(old_client__isnull=False, new_client__isnull=True)
                | (
                    Q(old_client__isnull=False, new_client__isnull=False)
                    & ~Q(old_client=F("new_client"))
                ),
                name="jobs_clientchange_is_a_change",
                violation_error_code="no_change",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.job} client change at {self.changed_at:%Y-%m-%d %H:%M}"

    def save(self, *args, **kwargs) -> None:
        if self.pk is not None:
            raise JobClientChangeImmutableError(_IMMUTABLE)
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise JobClientChangeImmutableError(_IMMUTABLE)
