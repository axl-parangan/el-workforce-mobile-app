from django.contrib import admin

from common.admin import ReadOnlyModelAdmin

from .models import DocumentSequence, Invoice, InvoiceLine, InvoiceSource

# Invoices are built, issued and credited through billing services (ADR 015).
# The admin is for inspection only.


class InvoiceLineInline(admin.TabularInline):
    model = InvoiceLine
    extra = 0
    can_delete = False
    fields = (
        "job_number",
        "work_date",
        "employee_name",
        "elapsed_seconds",
        "lunch_deduction_seconds",
        "travel_seconds",
        "payable_seconds",
    )
    readonly_fields = fields

    def has_add_permission(self, request, obj=None) -> bool:
        return False


class InvoiceSourceInline(admin.TabularInline):
    model = InvoiceSource
    extra = 0
    can_delete = False
    fields = ("signoff", "job")
    readonly_fields = fields

    def has_add_permission(self, request, obj=None) -> bool:
        return False


@admin.register(Invoice)
class InvoiceAdmin(ReadOnlyModelAdmin):
    list_display = ("number", "kind", "status", "client", "client_manager", "period_start")
    list_filter = ("kind", "status")
    inlines = (InvoiceSourceInline, InvoiceLineInline)


@admin.register(DocumentSequence)
class DocumentSequenceAdmin(ReadOnlyModelAdmin):
    list_display = ("series", "year", "last_number")
