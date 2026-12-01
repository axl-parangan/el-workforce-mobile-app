"""Create and edit clients (ADR 012). Clients are deactivated, never deleted."""

from __future__ import annotations

from django.db import transaction
from rest_framework import status

from apps.accounts.authorization import Capability, has_capability
from apps.accounts.models import User
from apps.clients.models import Client
from common.exceptions import ApplicationError

CLIENT_EDIT_FIELDS = frozenset({"name", "is_active", "uses_client_managers"})


class ClientPermissionError(ApplicationError):
    status_code = status.HTTP_403_FORBIDDEN
    default_code = "client_forbidden"


class ClientValidationError(ApplicationError):
    default_code = "validation_error"


def require_client_management(actor: User) -> None:
    if not has_capability(actor, Capability.CLIENTS_MANAGE):
        raise ClientPermissionError("You are not allowed to manage clients.")


def clean_required_text(value: str, field: str) -> str:
    """Strip surrounding whitespace (``str.strip()``) and refuse an empty result."""
    cleaned = (value or "").strip()
    if not cleaned:
        raise ClientValidationError(
            "Invalid input.", details={field: ["This field may not be blank."]}
        )
    return cleaned


def create_client(
    *,
    actor: User,
    name: str,
    is_active: bool = True,
    uses_client_managers: bool = False,
) -> Client:
    require_client_management(actor)
    return Client.objects.create(
        name=clean_required_text(name, "name"),
        is_active=is_active,
        uses_client_managers=uses_client_managers,
    )


def update_client(*, actor: User, client: Client, data: dict) -> Client:
    """Change ``name``, ``is_active`` or ``uses_client_managers``."""
    require_client_management(actor)
    unknown = sorted(set(data) - CLIENT_EDIT_FIELDS)
    if unknown:
        raise ClientValidationError(
            "Invalid input.", details={field: ["Unknown field."] for field in unknown}
        )
    if not data:
        return client
    with transaction.atomic():
        client = Client.objects.select_for_update().get(pk=client.pk)
        if "name" in data:
            client.name = clean_required_text(data["name"], "name")
        for field in ("is_active", "uses_client_managers"):
            if field in data:
                setattr(client, field, data[field])
        client.save(update_fields=[*sorted(data), "updated_at"])
    return client
