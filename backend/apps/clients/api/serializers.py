"""Request validation and response shapes for clients. No business rules.

Client Manager **email and phone** are included only for callers with
``clients.manage`` (Managers and Admins). Everyone else who may browse
clients sees names only (ADR 012, K7).
"""

from __future__ import annotations

from rest_framework import serializers

from apps.clients.models import Client, ClientManager


class _StrictSerializer(serializers.Serializer):
    """Rejects unknown fields instead of silently ignoring them."""

    def to_internal_value(self, data):
        if isinstance(data, dict):
            unknown = sorted(set(data) - set(self.fields))
            if unknown:
                raise serializers.ValidationError({field: ["Unknown field."] for field in unknown})
        return super().to_internal_value(data)


# --- Input ---------------------------------------------------------------------------------


class ClientFilterSerializer(serializers.Serializer):
    search = serializers.CharField(required=False, max_length=100)
    is_active = serializers.BooleanField(required=False, allow_null=True, default=None)


class ClientCreateSerializer(_StrictSerializer):
    name = serializers.CharField(max_length=200)
    is_active = serializers.BooleanField(required=False, default=True)
    uses_client_managers = serializers.BooleanField(required=False, default=False)


class ClientUpdateSerializer(_StrictSerializer):
    name = serializers.CharField(max_length=200, required=False)
    is_active = serializers.BooleanField(required=False)
    uses_client_managers = serializers.BooleanField(required=False)


class ClientManagerFilterSerializer(serializers.Serializer):
    is_active = serializers.BooleanField(required=False, allow_null=True, default=None)


class ClientManagerCreateSerializer(_StrictSerializer):
    name = serializers.CharField(max_length=200)
    # Blank values never clear stored details when a name is reactivated (D2).
    email = serializers.EmailField(max_length=254, required=False, allow_blank=True, default="")
    phone = serializers.CharField(max_length=40, required=False, allow_blank=True, default="")


class ClientManagerUpdateSerializer(_StrictSerializer):
    name = serializers.CharField(max_length=200, required=False)
    # An explicit blank value clears the stored detail (D2).
    email = serializers.EmailField(max_length=254, required=False, allow_blank=True)
    phone = serializers.CharField(max_length=40, required=False, allow_blank=True)
    is_active = serializers.BooleanField(required=False)


# --- Output --------------------------------------------------------------------------------


def client_manager_data(manager: ClientManager, *, include_contact: bool) -> dict:
    data = {
        "id": manager.pk,
        "client_id": manager.client_id,
        "name": manager.name,
        "is_active": manager.is_active,
        "created_at": serializers.DateTimeField().to_representation(manager.created_at),
        "updated_at": serializers.DateTimeField().to_representation(manager.updated_at),
    }
    if include_contact:
        data["email"] = manager.email
        data["phone"] = manager.phone
    return data


def client_data(client: Client) -> dict:
    return {
        "id": client.pk,
        "name": client.name,
        "is_active": client.is_active,
        "uses_client_managers": client.uses_client_managers,
        "active_client_manager_count": getattr(client, "active_client_manager_count", None),
        "created_at": serializers.DateTimeField().to_representation(client.created_at),
        "updated_at": serializers.DateTimeField().to_representation(client.updated_at),
    }
