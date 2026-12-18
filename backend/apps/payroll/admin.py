from django.contrib import admin

from common.admin import ReadOnlyModelAdmin

from .models import JobPeriodSignOff, PayrollLine, PayrollRun, PayrollRunEvent

# Payroll is created, approved and paid through payroll services (ADR 005).
# The admin is for inspection only.


class PayrollLineInline(admin.TabularInline):
    model = PayrollLine
    extra = 0
    can_delete = False
    fields = (
        "session",
        "hours_paid",
        "hourly_rate_applied",
        "gross_pay",
        "adjustment_amount",
        "final_amount",
    )
    readonly_fields = fields

    def has_add_permission(self, request, obj=None) -> bool:
        return False


class PayrollRunEventInline(admin.TabularInline):
    model = PayrollRunEvent
    extra = 0
    can_delete = False
    fields = ("action", "user", "at", "reason", "summary_totals")
    readonly_fields = fields

    def has_add_permission(self, request, obj=None) -> bool:
        return False


@admin.register(PayrollRun)
class PayrollRunAdmin(ReadOnlyModelAdmin):
    list_display = ("period_start", "period_end", "status", "created_by", "approved_by", "paid_at")
    list_filter = ("status",)
    inlines = (PayrollLineInline, PayrollRunEventInline)


@admin.register(PayrollLine)
class PayrollLineAdmin(ReadOnlyModelAdmin):
    list_display = ("payroll_run", "session", "hours_paid", "hourly_rate_applied", "final_amount")


@admin.register(PayrollRunEvent)
class PayrollRunEventAdmin(ReadOnlyModelAdmin):
    list_display = ("run", "action", "user", "at")
    list_filter = ("action",)


@admin.register(JobPeriodSignOff)
class JobPeriodSignOffAdmin(ReadOnlyModelAdmin):
    list_display = ("job", "client_manager", "period_start", "status", "signed_by", "signed_at")
    list_filter = ("status",)
