"""Client read queries (ADR 012). Visibility is a capability; there is no per-record scope."""

from __future__ import annotations

from django.db.models import Count, Q, QuerySet

from apps.clients.models import Client, ClientManager


def _with_counts(queryset: QuerySet[Client]) -> QuerySet[Client]:
    return queryset.annotate(
        active_client_manager_count=Count(
            "client_managers", filter=Q(client_managers__is_active=True)
        )
    )


def client_list(*, search: str | None = None, is_active: bool | None = None) -> QuerySet[Client]:
    """Clients ordered by name, each with ``active_client_manager_count``."""
    queryset = Client.objects.all()
    if search:
        queryset = queryset.filter(name__icontains=search)
    if is_active is not None:
        queryset = queryset.filter(is_active=is_active)
    return _with_counts(queryset).order_by("name", "pk")


def client_detail(client_id: int) -> Client | None:
    return _with_counts(Client.objects.filter(pk=client_id)).first()


def client_manager_list(
    client: Client, *, is_active: bool | None = None
) -> QuerySet[ClientManager]:
    """A client's Client Managers ordered by name, active and inactive unless filtered."""
    queryset = ClientManager.objects.filter(client=client)
    if is_active is not None:
        queryset = queryset.filter(is_active=is_active)
    return queryset.order_by("name", "pk")
