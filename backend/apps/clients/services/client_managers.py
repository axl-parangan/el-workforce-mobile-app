"""Create, reactivate and edit Client Managers (ADR 012, decisions D1-D7).

- Names are stored stripped (``str.strip()``); internal spaces are kept (D3).
- One name per client, ignoring case and outer whitespace, **including
  inactive records**. Duplicates are found in the database with
  ``Lower(Trim(name))``, exactly like the unique index.
- Creating a name that matches an **inactive** record reactivates it, keeping
  its stored name and capitalisation. Email and phone are overwritten only by
  non-blank values; blank values never clear them (D2). Clearing contact
  details needs an explicit update (``PATCH``).
- Creating a name that matches an **active** record, or renaming onto any
  other record's name, is refused with 409 ``client_manager_name_taken`` and
  that record's id (D1).
- Every write locks the client row first, so writes for one client run one
  at a time. If the unique index still reports a duplicate (a write that did
  not take the lock), the insert's savepoint is rolled back and the request
  takes the same reactivate-or-409 path. It never surfaces as a 500.
- Nothing here deletes: Client Managers are deactivated (``is_active``).
"""

from __future__ import annotations

from dataclasses import dataclass

from django.db import IntegrityError, transaction
from django.db.models import Value
from django.db.models.functions import Lower, Trim
from rest_framework import status

from apps.accounts.models import User
from apps.clients.models import Client, ClientManager
from common.exceptions import ApplicationError

from .clients import ClientValidationError, clean_required_text, require_client_management

CLIENT_MANAGER_EDIT_FIELDS = frozenset({"name", "email", "phone", "is_active"})


class ClientManagerNameTakenError(ApplicationError):
    status_code = status.HTTP_409_CONFLICT
    default_code = "client_manager_name_taken"


@dataclass(frozen=True)
class ClientManagerResult:
    client_manager: ClientManager
    created: bool
    reactivated: bool


def find_same_name(
    client_id: int, name: str, *, exclude_pk: int | None = None
) -> ClientManager | None:
    """The client's Client Manager with this name (any case, any status), if any."""
    queryset = ClientManager.objects.alias(key=Lower(Trim("name"))).filter(
        client_id=client_id, key=Lower(Trim(Value(name)))
    )
    if exclude_pk is not None:
        queryset = queryset.exclude(pk=exclude_pk)
    return queryset.first()


def _name_taken(existing: ClientManager) -> ClientManagerNameTakenError:
    if existing.is_active:
        message = "A Client Manager with this name already exists for this client."
    else:
        message = (
            "An inactive Client Manager with this name already exists for this client. "
            "Reactivate it instead."
        )
    return ClientManagerNameTakenError(
        message, details={"client_manager_id": existing.pk, "is_active": existing.is_active}
    )


def _lock_client(client_id: int) -> Client:
    return Client.objects.select_for_update().get(pk=client_id)


def _reuse(existing: ClientManager, *, email: str, phone: str) -> ClientManagerResult:
    if existing.is_active:
        raise _name_taken(existing)
    existing.is_active = True
    fields = ["is_active", "updated_at"]
    # D2: blank values never clear stored contact details on reactivation.
    if email:
        existing.email = email
        fields.append("email")
    if phone:
        existing.phone = phone
        fields.append("phone")
    existing.save(update_fields=fields)
    return ClientManagerResult(existing, created=False, reactivated=True)


def create_client_manager(
    *,
    actor: User,
    client: Client,
    name: str,
    email: str = "",
    phone: str = "",
) -> ClientManagerResult:
    """Create a Client Manager, or reactivate the client's inactive one with this name."""
    require_client_management(actor)
    name = clean_required_text(name, "name")
    email = (email or "").strip()
    phone = (phone or "").strip()

    with transaction.atomic():
        _lock_client(client.pk)
        existing = find_same_name(client.pk, name)
        if existing is None:
            try:
                with transaction.atomic():
                    manager = ClientManager.objects.create(
                        client=client, name=name, email=email, phone=phone
                    )
                return ClientManagerResult(manager, created=True, reactivated=False)
            except IntegrityError:
                existing = find_same_name(client.pk, name)
                if existing is None:
                    raise
        existing = ClientManager.objects.select_for_update().get(pk=existing.pk)
        return _reuse(existing, email=email, phone=phone)


def update_client_manager(*, actor: User, manager: ClientManager, data: dict) -> ClientManager:
    """Change ``name``, ``email``, ``phone`` or ``is_active``.

    A blank ``email`` or ``phone`` clears it: this is the only way to clear
    contact details (D2).
    """
    require_client_management(actor)
    unknown = sorted(set(data) - CLIENT_MANAGER_EDIT_FIELDS)
    if unknown:
        raise ClientValidationError(
            "Invalid input.", details={field: ["Unknown field."] for field in unknown}
        )
    if not data:
        return manager

    with transaction.atomic():
        _lock_client(manager.client_id)
        manager = ClientManager.objects.select_for_update().get(pk=manager.pk)
        if "name" in data:
            name = clean_required_text(data["name"], "name")
            clash = find_same_name(manager.client_id, name, exclude_pk=manager.pk)
            if clash is not None:
                raise _name_taken(clash)
            manager.name = name
        for field in ("email", "phone"):
            if field in data:
                setattr(manager, field, (data[field] or "").strip())
        if "is_active" in data:
            manager.is_active = data["is_active"]
        try:
            with transaction.atomic():
                manager.save(update_fields=[*sorted(data), "updated_at"])
        except IntegrityError:
            clash = find_same_name(manager.client_id, manager.name, exclude_pk=manager.pk)
            if clash is None:
                raise
            raise _name_taken(clash) from None
    return manager
