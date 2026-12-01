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


class ClientInactiveError(ApplicationError):
    default_code = "client_inactive"


def lock_client_for_reference(client_id: int, *, field: str = "client_id") -> Client:
    """Lock an **active** client that another domain is about to reference (ADR 012, D2).

    Takes ``FOR NO KEY UPDATE`` on the client row, which conflicts with the
    ``FOR UPDATE`` that ``update_client`` takes to deactivate it. So a client
    being deactivated concurrently is either assigned first (and kept, D2) or
    seen as inactive here, never assigned after deactivation. Must run inside
    the caller's transaction, after any Job lock (lock order R1: Job, Client,
    Client Manager). Only for **newly** chosen clients; keeping a job's current
    client needs no lock and no active check.
    """
    try:
        client = Client.objects.select_for_update(no_key=True).get(pk=client_id)
    except Client.DoesNotExist:
        raise ClientValidationError(
            "Invalid input.", details={field: ["Unknown client."]}
        ) from None
    if not client.is_active:
        raise ClientInactiveError(
            "This client is inactive and cannot be selected.",
            details={field: ["This client is inactive."]},
        )
    return client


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
