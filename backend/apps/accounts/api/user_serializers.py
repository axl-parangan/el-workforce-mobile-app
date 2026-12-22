"""Admin user-management input and output (ADR 016)."""

from __future__ import annotations

from rest_framework import serializers

from apps.accounts.models import User
from apps.accounts.selectors.users import status_of
from apps.workforce.models import Employee


class InviteSerializer(serializers.Serializer):
    """Either a new person (``first_name``, ``last_name``, ``hourly_rate``) or an existing
    employee without a login (``employee_id``). The role is checked by the service, so a role
    that can't be assigned answers ``role_not_assignable``."""

    email = serializers.EmailField(max_length=254)
    role = serializers.CharField(max_length=16)
    first_name = serializers.CharField(max_length=150, required=False, allow_blank=False)
    last_name = serializers.CharField(max_length=150, required=False, allow_blank=False)
    hourly_rate = serializers.DecimalField(
        max_digits=10, decimal_places=4, required=False, min_value=0
    )
    employee_number = serializers.CharField(
        max_length=32, required=False, allow_blank=True, allow_null=True
    )
    employee_id = serializers.IntegerField(required=False, min_value=1)

    def validate(self, attrs):
        existing = "employee_id" in attrs
        new_fields = {"first_name", "last_name", "hourly_rate"} & attrs.keys()
        if existing and (new_fields or attrs.get("employee_number")):
            raise serializers.ValidationError(
                "Give either employee_id, or a name and hourly rate for a new employee, not both."
            )
        if not existing:
            missing = {
                name: ["This field is required."]
                for name in ("first_name", "last_name", "hourly_rate")
                if name not in attrs
            }
            if missing:
                raise serializers.ValidationError(missing)
        if attrs.get("employee_number") == "":
            attrs["employee_number"] = None
        return attrs


def user_data(user: User) -> dict:
    """One row of the Admin list. ``user`` must come from ``users_with_status``."""
    employee = getattr(user, "employee", None)
    return {
        "id": user.pk,
        "name": user.get_full_name() or (employee.name if employee else ""),
        "email": user.email,
        "role": user.role,
        "employee_id": employee.pk if employee else None,
        "employee_number": employee.employee_number if employee else None,
        "status": status_of(user),
        "last_invite_sent": user.last_invite_sent.isoformat() if user.last_invite_sent else None,
        "last_login": user.last_login.isoformat() if user.last_login else None,
    }


def employee_data(employee: Employee) -> dict:
    return {"id": employee.pk, "name": employee.name, "employee_number": employee.employee_number}
