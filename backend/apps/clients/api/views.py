"""Thin HTTP layer for clients and Client Managers (ADR 012).

- Read: ``clients.view`` (Crew Leaders, Managers, Admins). Employees get 403.
- Write: ``clients.manage`` (Managers, Admins).
- Client Manager email and phone only for ``clients.manage``.
- There are no delete endpoints: clients and Client Managers are deactivated.
"""

from __future__ import annotations

from django.http import Http404
from rest_framework import generics, status
from rest_framework.permissions import SAFE_METHODS
from rest_framework.request import Request
from rest_framework.response import Response
from rest_framework.views import APIView

from apps.accounts.authorization import Capability, has_capability
from apps.clients.models import ClientManager
from apps.clients.selectors import clients as selectors
from apps.clients.services import client_managers as manager_services
from apps.clients.services import clients as client_services
from common.permissions import requires

from . import serializers as s

CanViewClients = requires(Capability.CLIENTS_VIEW, Capability.CLIENTS_MANAGE)
CanManageClients = requires(Capability.CLIENTS_MANAGE)


def _validated(serializer_class, data, **kwargs) -> dict:
    serializer = serializer_class(data=data, **kwargs)
    serializer.is_valid(raise_exception=True)
    return serializer.validated_data


def _include_contact(request: Request) -> bool:
    return has_capability(request.user, Capability.CLIENTS_MANAGE)


def _client_or_404(pk: int):
    client = selectors.client_detail(pk)
    if client is None:
        raise Http404
    return client


def _client_detail_response(request: Request, pk: int, status_code=status.HTTP_200_OK):
    client = _client_or_404(pk)
    include_contact = _include_contact(request)
    data = s.client_data(client)
    data["client_managers"] = [
        s.client_manager_data(manager, include_contact=include_contact)
        for manager in selectors.client_manager_list(client)
    ]
    return Response(data, status=status_code)


class _ReadOrManage:
    """Safe methods (GET, HEAD, OPTIONS) need ``clients.view``; writes need ``clients.manage``."""

    def get_permissions(self):
        safe = self.request.method in SAFE_METHODS
        classes = (CanViewClients,) if safe else (CanManageClients,)
        return [permission() for permission in classes]


class ClientListCreateView(_ReadOrManage, generics.ListAPIView):
    # Describes the POST body in OPTIONS for writers; responses are built by client_data().
    serializer_class = s.ClientCreateSerializer

    def get_queryset(self):
        filters = _validated(s.ClientFilterSerializer, self.request.query_params)
        return selectors.client_list(**filters)

    def list(self, request: Request, *args, **kwargs) -> Response:
        page = self.paginate_queryset(self.get_queryset())
        return self.get_paginated_response([s.client_data(client) for client in page])

    def post(self, request: Request) -> Response:
        data = _validated(s.ClientCreateSerializer, request.data)
        client = client_services.create_client(actor=request.user, **data)
        return _client_detail_response(request, client.pk, status.HTTP_201_CREATED)


class ClientDetailView(_ReadOrManage, APIView):
    def get(self, request: Request, pk: int) -> Response:
        return _client_detail_response(request, pk)

    def patch(self, request: Request, pk: int) -> Response:
        client = _client_or_404(pk)
        data = _validated(s.ClientUpdateSerializer, request.data)
        client_services.update_client(actor=request.user, client=client, data=dict(data))
        return _client_detail_response(request, pk)


class ClientManagerListCreateView(_ReadOrManage, generics.ListAPIView):
    # Describes the POST body in OPTIONS for writers; responses are built by
    # client_manager_data().
    serializer_class = s.ClientManagerCreateSerializer

    def get_queryset(self):
        client = _client_or_404(self.kwargs["pk"])
        filters = _validated(s.ClientManagerFilterSerializer, self.request.query_params)
        return selectors.client_manager_list(client, **filters)

    def list(self, request: Request, *args, **kwargs) -> Response:
        page = self.paginate_queryset(self.get_queryset())
        include_contact = _include_contact(request)
        return self.get_paginated_response(
            [s.client_manager_data(manager, include_contact=include_contact) for manager in page]
        )

    def post(self, request: Request, pk: int) -> Response:
        client = _client_or_404(pk)
        data = _validated(s.ClientManagerCreateSerializer, request.data)
        result = manager_services.create_client_manager(actor=request.user, client=client, **data)
        body = s.client_manager_data(result.client_manager, include_contact=True)
        body["reactivated"] = result.reactivated
        code = status.HTTP_201_CREATED if result.created else status.HTTP_200_OK
        return Response(body, status=code)


class ClientManagerDetailView(APIView):
    permission_classes = (CanManageClients,)

    def patch(self, request: Request, pk: int) -> Response:
        manager = ClientManager.objects.filter(pk=pk).first()
        if manager is None:
            raise Http404
        data = _validated(s.ClientManagerUpdateSerializer, request.data)
        manager = manager_services.update_client_manager(
            actor=request.user, manager=manager, data=dict(data)
        )
        return Response(s.client_manager_data(manager, include_contact=True))
