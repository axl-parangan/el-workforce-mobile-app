from django.db import models


class LunchType(models.TextChoices):
    PAID = "paid", "Paid lunch"
    UNPAID = "unpaid", "Unpaid lunch"


class WorkdayClosure(models.Model):
    """An employee's explicitly finished workday and its lunch arrangement.

    Created by the accepted clock-out that finished the day (``final_item``),
    which carries the event id, performer, source and finish time
    (``final_item.batch.captured_at``). At most one per employee and work date,
    so the lunch deduction and any paid-lunch credit apply at most once per
    workday, however many sessions or jobs it had. Days without a closure keep
    the previous behaviour (no lunch deduction).

    Never edited or reopened here; corrections are a separate, future workflow.
    """

    employee = models.ForeignKey(
        "workforce.Employee", on_delete=models.PROTECT, related_name="workday_closures"
    )
    # The work date (company timezone, ADR 008) of the session the final clock-out closed.
    work_date = models.DateField()
    lunch = models.CharField(max_length=8, choices=LunchType.choices)
    final_item = models.OneToOneField(
        "timekeeping.AttendanceBatchItem",
        on_delete=models.PROTECT,
        related_name="workday_closure",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("-work_date",)
        constraints = [
            models.UniqueConstraint(
                fields=("employee", "work_date"), name="timekeeping_workday_one_closure_per_day"
            ),
        ]

    def __str__(self) -> str:
        return f"{self.employee} finished {self.work_date} ({self.get_lunch_display()})"
