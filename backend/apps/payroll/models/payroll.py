from django.conf import settings
from django.db import models
from django.db.models import F, Q


class PayrollRunStatus(models.TextChoices):
    DRAFT = "draft", "Draft"
    APPROVED = "approved", "Approved"
    PAID = "paid", "Paid"
    CANCELLED = "cancelled", "Cancelled"


#: Runs whose lines are final (R8): read-only, enforced by services and these models.
LOCKED_STATUSES = (PayrollRunStatus.APPROVED, PayrollRunStatus.PAID)


class PayrollLockedError(ValueError):
    """An approved or paid payroll run, or one of its lines, was about to change."""


class PayrollRun(models.Model):
    """Payroll for one pay period (ADR 005).

    Lifecycle: draft -> approved -> paid; only a draft can be cancelled.
    Approved and paid runs are never recalculated in place, and the model
    refuses to save or delete them except for the approved -> paid step.
    """

    period_start = models.DateField()
    period_end = models.DateField()
    status = models.CharField(
        max_length=16, choices=PayrollRunStatus.choices, default=PayrollRunStatus.DRAFT
    )
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name="payroll_runs_created"
    )
    approved_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="payroll_runs_approved",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    approved_at = models.DateTimeField(null=True, blank=True)
    paid_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ("-period_start",)
        constraints = [
            models.CheckConstraint(
                condition=Q(period_end__gte=F("period_start")),
                name="payroll_run_period_ordered",
            ),
            models.CheckConstraint(
                condition=Q(approved_by__isnull=True, approved_at__isnull=True)
                | Q(approved_by__isnull=False, approved_at__isnull=False),
                name="payroll_run_approver_and_time_together",
            ),
            models.CheckConstraint(
                condition=~Q(status__in=(PayrollRunStatus.APPROVED, PayrollRunStatus.PAID))
                | Q(approved_at__isnull=False),
                name="payroll_run_approved_status_requires_approval",
            ),
            models.CheckConstraint(
                condition=Q(paid_at__isnull=True) | Q(approved_at__isnull=False),
                name="payroll_run_paid_requires_approval",
            ),
        ]

    _FROZEN_FIELDS = (
        "period_start",
        "period_end",
        "created_by_id",
        "approved_by_id",
        "approved_at",
    )

    def __str__(self) -> str:
        return f"Payroll {self.period_start} to {self.period_end} ({self.get_status_display()})"

    def save(self, *args, **kwargs) -> None:
        if self.pk is not None:
            stored = (
                type(self).objects.filter(pk=self.pk).values("status", *self._FROZEN_FIELDS).first()
            )
            if stored is not None and stored["status"] in LOCKED_STATUSES:
                marking_paid = (
                    stored["status"] == PayrollRunStatus.APPROVED
                    and self.status == PayrollRunStatus.PAID
                    and all(getattr(self, f) == stored[f] for f in self._FROZEN_FIELDS)
                )
                if not marking_paid:
                    raise PayrollLockedError(
                        f"Payroll run {self.pk} is {stored['status']} and cannot be changed."
                    )
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        stored = type(self).objects.filter(pk=self.pk).values_list("status", flat=True).first()
        if stored in LOCKED_STATUSES:
            raise PayrollLockedError(f"Payroll run {self.pk} is {stored} and cannot be deleted.")
        return super().delete(*args, **kwargs)


class PayrollLineQuerySet(models.QuerySet):
    """Bulk updates and deletes refuse lines of approved or paid runs."""

    def _refuse_locked(self, action: str) -> None:
        if self.filter(payroll_run__status__in=LOCKED_STATUSES).exists():
            raise PayrollLockedError(f"Lines of approved or paid payroll runs cannot be {action}.")

    def update(self, **kwargs):
        self._refuse_locked("changed")
        return super().update(**kwargs)

    def delete(self):
        self._refuse_locked("deleted")
        return super().delete()


class PayrollLine(models.Model):
    """Pay for one work session (ADR 005). Snapshots the time, hours and rate used.

    Time is kept in whole seconds:
    ``payable_seconds = elapsed_seconds - lunch_deduction_seconds + travel_seconds``
    (enforced by the database). ``hours_paid`` is payable_seconds / 3600 rounded
    to 4 decimals, adjusted within the day so the day's lines add up exactly.

    gross_pay = round_money(hours_paid x hourly_rate_applied);
    final_amount = gross_pay + adjustment_amount (enforced by the database).
    """

    payroll_run = models.ForeignKey(PayrollRun, on_delete=models.CASCADE, related_name="lines")
    # A session is paid at most once.
    session = models.OneToOneField(
        "timekeeping.WorkSession", on_delete=models.PROTECT, related_name="payroll_line"
    )
    # The session's work date (company timezone); prior-period when before the run's start (R9).
    work_date = models.DateField()
    is_prior_period = models.BooleanField(default=False)
    elapsed_seconds = models.PositiveIntegerField()
    lunch_deduction_seconds = models.PositiveIntegerField()
    travel_seconds = models.PositiveIntegerField()
    payable_seconds = models.PositiveIntegerField()
    hours_paid = models.DecimalField(max_digits=9, decimal_places=4)
    hourly_rate_applied = models.DecimalField(max_digits=10, decimal_places=4)
    gross_pay = models.DecimalField(max_digits=12, decimal_places=2)
    adjustment_amount = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    final_amount = models.DecimalField(max_digits=12, decimal_places=2)

    objects = PayrollLineQuerySet.as_manager()

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=Q(hours_paid__gte=0), name="payroll_line_hours_non_negative"
            ),
            models.CheckConstraint(
                condition=Q(hourly_rate_applied__gte=0), name="payroll_line_rate_non_negative"
            ),
            models.CheckConstraint(
                condition=Q(final_amount=F("gross_pay") + F("adjustment_amount")),
                name="payroll_line_final_is_gross_plus_adjustment",
            ),
            models.CheckConstraint(
                condition=Q(
                    payable_seconds=F("elapsed_seconds")
                    - F("lunch_deduction_seconds")
                    + F("travel_seconds")
                ),
                name="payroll_line_payable_is_elapsed_minus_lunch_plus_travel",
            ),
            models.CheckConstraint(
                condition=Q(lunch_deduction_seconds__lte=F("elapsed_seconds")),
                name="payroll_line_lunch_within_elapsed",
            ),
        ]
        indexes = [models.Index(fields=("payroll_run", "work_date"))]

    def __str__(self) -> str:
        return f"{self.session}: {self.final_amount}"

    def save(self, *args, **kwargs) -> None:
        if self._run_status() in LOCKED_STATUSES:
            raise PayrollLockedError("Lines of approved or paid payroll runs cannot be changed.")
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        if self._run_status() in LOCKED_STATUSES:
            raise PayrollLockedError("Lines of approved or paid payroll runs cannot be deleted.")
        return super().delete(*args, **kwargs)

    def _run_status(self) -> str | None:
        return (
            PayrollRun.objects.filter(pk=self.payroll_run_id)
            .values_list("status", flat=True)
            .first()
        )
