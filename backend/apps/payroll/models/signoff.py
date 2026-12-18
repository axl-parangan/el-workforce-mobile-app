from django.conf import settings
from django.db import models
from django.db.models import F, Q


class SignOffStatus(models.TextChoices):
    ACTIVE = "active", "Active"
    REVOKED = "revoked", "Revoked"


class JobPeriodSignOffQuerySet(models.QuerySet):
    """A sign-off changes once, active -> revoked, through ``save()``; never in bulk."""

    def update(self, **kwargs):
        raise ValueError("Job sign-offs cannot be changed in bulk.")

    def delete(self):
        raise ValueError("Job sign-offs cannot be deleted.")


class JobPeriodSignOff(models.Model):
    """An Admin's sign-off of one job group's hours for one pay period (ADR 014).

    A job group is (job, effective Client Manager); a null Client Manager is its own group.
    ``snapshot`` holds, per session of the group, its work date and its elapsed, lunch,
    travel and payable seconds (hours only: no rate, no money); ``totals`` adds them up. The
    sign-off is *current* while the group's payroll lines still equal the snapshot and
    *stale* otherwise. Nothing is ever refused because of a sign-off.

    Immutable except for one change, active -> revoked (with who, when and why).
    """

    job = models.ForeignKey("jobs.Job", on_delete=models.PROTECT, related_name="signoffs")
    client_manager = models.ForeignKey(
        "clients.ClientManager",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="signoffs",
    )
    period_start = models.DateField()
    period_end = models.DateField()
    status = models.CharField(
        max_length=8, choices=SignOffStatus.choices, default=SignOffStatus.ACTIVE
    )
    signed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="job_signoffs"
    )
    signed_at = models.DateTimeField()
    snapshot = models.JSONField()
    totals = models.JSONField()
    includes_own_sessions = models.BooleanField(default=False)
    revoked_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="job_signoffs_revoked",
    )
    revoked_at = models.DateTimeField(null=True, blank=True)
    revoke_reason = models.TextField(blank=True, default="")

    objects = JobPeriodSignOffQuerySet.as_manager()

    class Meta:
        ordering = ("-signed_at", "-id")
        constraints = [
            models.UniqueConstraint(
                fields=("job", "client_manager", "period_start"),
                condition=Q(status="active"),
                nulls_distinct=False,
                name="job_signoff_one_active_per_group_and_period",
            ),
            models.CheckConstraint(
                condition=Q(period_end__gte=F("period_start")),
                name="job_signoff_period_ordered",
            ),
            models.CheckConstraint(
                condition=Q(status__in=SignOffStatus.values),
                name="job_signoff_status_valid",
            ),
            models.CheckConstraint(
                condition=Q(status="active")
                | (
                    Q(revoked_by__isnull=False, revoked_at__isnull=False)
                    & ~Q(revoke_reason__regex=r"^\s*$")
                ),
                name="job_signoff_revoked_needs_who_when_and_reason",
            ),
            models.CheckConstraint(
                condition=Q(status="revoked")
                | Q(revoked_by__isnull=True, revoked_at__isnull=True, revoke_reason=""),
                name="job_signoff_active_has_no_revocation",
            ),
        ]
        indexes = [models.Index(fields=("period_start", "status"))]

    _FROZEN_FIELDS = (
        "job_id",
        "client_manager_id",
        "period_start",
        "period_end",
        "signed_by_id",
        "signed_at",
        "snapshot",
        "totals",
        "includes_own_sessions",
    )

    def __str__(self) -> str:
        return (
            f"Sign-off {self.job_id}/{self.client_manager_id} {self.period_start} ({self.status})"
        )

    def save(self, *args, **kwargs) -> None:
        if self.pk is not None:
            stored = (
                type(self).objects.filter(pk=self.pk).values("status", *self._FROZEN_FIELDS).first()
            )
            if stored is not None:
                revoking = (
                    stored["status"] == SignOffStatus.ACTIVE
                    and self.status == SignOffStatus.REVOKED
                    and all(getattr(self, f) == stored[f] for f in self._FROZEN_FIELDS)
                )
                if not revoking:
                    raise ValueError(
                        "A job sign-off cannot be changed, except to revoke an active one."
                    )
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValueError("Job sign-offs cannot be deleted.")
