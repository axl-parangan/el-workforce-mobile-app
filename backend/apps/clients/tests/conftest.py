"""Fixtures for the clients tests."""

import pytest
from django.urls import reverse
from rest_framework.test import APIClient

from apps.accounts.models import Role
from apps.clients.models import Client, ClientManager


def url(name: str, **kwargs) -> str:
    """``url("clients:list")`` or ``url("client_managers:detail", pk=1)``."""
    return reverse(f"v1:{name}", kwargs=kwargs or None)


@pytest.fixture
def client_for():
    def _client_for(user) -> APIClient:
        api = APIClient()
        api.force_authenticate(user)
        return api

    return _client_for


@pytest.fixture
def admin(make_user):
    return make_user(role=Role.ADMIN)


@pytest.fixture
def manager(make_user):
    return make_user(role=Role.MANAGER)


@pytest.fixture
def leadhand(make_user):
    return make_user(role=Role.LEADHAND)


@pytest.fixture
def worker(make_user):
    return make_user(role=Role.WORKER)


@pytest.fixture
def acme(db):
    return Client.objects.create(name="Acme Construction", uses_client_managers=True)


@pytest.fixture
def other_client(db):
    return Client.objects.create(name="Other Holdings")


@pytest.fixture
def jane(acme):
    return ClientManager.objects.create(
        client=acme, name="Jane Smith", email="jane@acme.example", phone="555-0100"
    )
