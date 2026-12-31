from django.contrib import admin

from common.admin import ReadOnlyModelAdmin

from .models import Job, JobAssignment, JobClientChange, JobNote, JobNoteRevision


class JobAssignmentInline(admin.TabularInline):
    model = JobAssignment
    extra = 0
    fields = ("employee", "status", "start_date", "end_date", "assigned_by", "assigned_at")
    readonly_fields = ("assigned_by", "assigned_at")
    autocomplete_fields = ("employee",)


@admin.register(Job)
class JobAdmin(admin.ModelAdmin):
    list_display = (
        "job_number",
        "name",
        "kind",
        "client",
        "lead_hand",
        "status",
        "start_date",
        "end_date",
    )
    list_filter = ("status", "kind")
    search_fields = ("job_number", "name", "address", "site")
    autocomplete_fields = ("lead_hand",)
    # D6: client and kind change only through the audited job-client workflow.
    readonly_fields = ("kind", "client", "created_by", "updated_by", "created_at", "updated_at")
    inlines = (JobAssignmentInline,)
    fieldsets = (
        (None, {"fields": ("job_number", "name", "status", "lead_hand", "address", "site")}),
        ("Client (change through the app; audited)", {"fields": ("kind", "client")}),
        ("Schedule", {"fields": ("start_date", "end_date")}),
        (
            "Geofence (optional)",
            {"fields": ("latitude", "longitude", "geofence_radius_meters")},
        ),
        ("Audit", {"fields": ("created_by", "updated_by", "created_at", "updated_at")}),
    )

    def save_model(self, request, obj, form, change) -> None:
        if not change:
            obj.created_by = request.user
        obj.updated_by = request.user
        super().save_model(request, obj, form, change)

    def save_formset(self, request, form, formset, change) -> None:
        for assignment in formset.save(commit=False):
            if assignment.assigned_by_id is None:
                assignment.assigned_by = request.user
            assignment.save()
        for deleted in formset.deleted_objects:
            deleted.delete()
        formset.save_m2m()


@admin.register(JobAssignment)
class JobAssignmentAdmin(admin.ModelAdmin):
    list_display = ("employee", "job", "status", "start_date", "end_date", "assigned_at")
    list_filter = ("status",)
    search_fields = ("employee__name", "job__job_number", "job__name")
    autocomplete_fields = ("employee", "job")
    readonly_fields = ("assigned_by", "assigned_at", "updated_at")

    def save_model(self, request, obj, form, change) -> None:
        if not change:
            obj.assigned_by = request.user
        super().save_model(request, obj, form, change)


@admin.register(JobClientChange)
class JobClientChangeAdmin(ReadOnlyModelAdmin):
    """Append-only audit of client and kind changes (ADR 012)."""

    list_display = ("changed_at", "job", "old_kind", "new_kind", "old_client", "new_client")
    list_filter = ("new_kind",)
    search_fields = ("job__job_number", "job__name", "reason")


class JobNoteRevisionInline(admin.TabularInline):
    model = JobNoteRevision
    extra = 0
    can_delete = False
    fields = ("version", "action", "text", "edited_by", "edited_at")
    readonly_fields = fields

    def has_add_permission(self, request, obj=None) -> bool:
        return False

    def has_change_permission(self, request, obj=None) -> bool:
        return False


@admin.register(JobNote)
class JobNoteAdmin(ReadOnlyModelAdmin):
    """Inspection only: notes change through apps/jobs/services/notes.py (ADR 017)."""

    list_display = ("job", "author", "created_at", "version", "last_edited_at", "deleted_at")
    list_filter = (("deleted_at", admin.EmptyFieldListFilter),)
    search_fields = ("text", "job__job_number", "author__email")
    inlines = (JobNoteRevisionInline,)


@admin.register(JobNoteRevision)
class JobNoteRevisionAdmin(ReadOnlyModelAdmin):
    """Append-only history of every note change (ADR 017)."""

    list_display = ("note", "version", "action", "edited_by", "edited_at")
    list_filter = ("action",)
    search_fields = ("text", "note__job__job_number")
