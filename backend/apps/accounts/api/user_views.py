"""Admin user management: invitations, resends, resets, deactivation (ADR 016).

Everything needs ``accounts.manage_staff`` (Admins only). The invite link is in the response of
the call that issued it and nowhere else: it is never stored, listed or logged.
"""

from __future__ import annotations

from django.shortcuts import get_object_or_404
from rest_framework import status
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.accounts.authorization import Capability
from apps.accounts.models import User
from apps.accounts.selectors.users import users_with_status
from apps.accounts.services import accounts as account_services
from apps.accounts.services import invitations
from apps.workforce.models import Employee
from common.pagination import StandardPagination
from common.permissions import requires

from . import user_serializers as s

CanManageUsers = requires(Capability.ACCOUNTS_MANAGE_STAFF)


def _one(user_id: int) -> dict:
    return s.user_data(users_with_status().get(pk=user_id))


def _issued_response(issued: invitations.Issued, status_code=status.HTTP_200_OK) -> Response:
    """The user, the link and its expiry, for the Admin who made the call. A failed email is
    ``invite_email_failed`` (with the link in its details); the account stays either way."""
    invitations.raise_if_email_failed(issued)
    return Response(
        {
            **_one(issued.user.pk),
            "invite_url": issued.url,
            "expires_at": issued.expires_at.isoformat(),
            "email_sent": issued.email_error is None,
        },
        status=status_code,
    )


class UserListCreateView(APIView):
    permission_classes = (CanManageUsers,)

    def get(self, request: Request) -> Response:
        queryset = users_with_status(request.query_params.get("search", ""))
        paginator = StandardPagination()
        page = paginator.paginate_queryset(queryset, request, view=self)
        return paginator.get_paginated_response([s.user_data(user) for user in page])

    def post(self, request: Request) -> Response:
        serializer = s.InviteSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        employee = None
        if "employee_id" in data:
            employee = Employee.objects.filter(pk=data["employee_id"]).first()
            if employee is None:
                raise account_services.AccountValidationError(
                    "No such employee.", details={"employee_id": ["No such employee."]}
                )
        issued = invitations.invite_user(
            actor=request.user,
            email=data["email"],
            role=data["role"],
            first_name=data.get("first_name", ""),
            last_name=data.get("last_name", ""),
            employee=employee,
            hourly_rate=data.get("hourly_rate"),
            employee_number=data.get("employee_number"),
        )
        return _issued_response(issued, status.HTTP_201_CREATED)


class _UserActionView(APIView):
    permission_classes = (CanManageUsers,)

    def target(self, pk: int) -> User:
        return get_object_or_404(User, pk=pk)


class ResendInviteView(_UserActionView):
    def post(self, request: Request, pk: int) -> Response:
        return _issued_response(invitations.resend_invite(actor=request.user, user=self.target(pk)))


class PasswordResetView(_UserActionView):
    def post(self, request: Request, pk: int) -> Response:
        issued = invitations.send_password_reset(actor=request.user, user=self.target(pk))
        return _issued_response(issued)


class DeactivateView(_UserActionView):
    def post(self, request: Request, pk: int) -> Response:
        user = account_services.deactivate_account(actor=request.user, user=self.target(pk))
        return Response(_one(user.pk))


class ReactivateView(_UserActionView):
    def post(self, request: Request, pk: int) -> Response:
        user = account_services.reactivate_account(actor=request.user, user=self.target(pk))
        return Response(_one(user.pk))


class EmployeesWithoutLoginView(APIView):
    """Employees with no account yet, for the "existing employee" picker (``?search=``)."""

    permission_classes = (CanManageUsers,)

    def get(self, request: Request) -> Response:
        queryset = Employee.objects.filter(user__isnull=True).order_by("name", "pk")
        search = request.query_params.get("search", "").strip()
        if search:
            queryset = queryset.filter(name__icontains=search)
        paginator = StandardPagination()
        page = paginator.paginate_queryset(queryset, request, view=self)
        return paginator.get_paginated_response([s.employee_data(e) for e in page])
