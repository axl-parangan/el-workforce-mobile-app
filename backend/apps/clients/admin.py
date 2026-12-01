"""Superuser-only Django admin for clients (ADR 011, ADR 012).

Clients are deactivated, never deleted. Client Managers are shown read-only
inside their client: every write goes through the clients service (API and
mobile), which owns name normalisation, reactivation, locking and duplicate
handling. ``ClientManager`` therefore has no admin page of its own.
"""

from django.contrib import admin
from django.http import HttpRequest

from .models import Client, ClientManager


class ClientManagerInline(admin.TabularInline):
    model = ClientManager
    fields = ("name", "email", "phone", "is_active", "created_at", "updated_at")
    readonly_fields = fields
    extra = 0
    can_delete = False
    show_change_link = False

    def has_add_permission(self, request: HttpRequest, obj=None) -> bool:
        return False

    def has_change_permission(self, request: HttpRequest, obj=None) -> bool:
        return False

    def has_delete_permission(self, request: HttpRequest, obj=None) -> bool:
        return False


@admin.register(Client)
class ClientAdmin(admin.ModelAdmin):
    list_display = ("name", "is_active", "uses_client_managers", "updated_at")
    list_filter = ("is_active", "uses_client_managers")
    search_fields = ("name",)
    fields = ("name", "is_active", "uses_client_managers")
    inlines = (ClientManagerInline,)

    def has_delete_permission(self, request: HttpRequest, obj=None) -> bool:
        return False
