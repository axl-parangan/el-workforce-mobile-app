"""Django admin: clients are never deleted, Client Managers are read-only (D4, correction 2)."""

import pytest
from django.contrib import admin
from django.urls import NoReverseMatch, reverse

from apps.accounts.models import User
from apps.clients.models import Client, ClientManager

pytestmark = pytest.mark.django_db


@pytest.fixture
def root():
    return User.objects.create_superuser(email="root@example.com", password="x")


@pytest.fixture
def admin_client(client, root):
    client.force_login(root)
    return client


def inline_management(prefix: str, total: int, initial: int) -> dict:
    return {
        f"{prefix}-TOTAL_FORMS": str(total),
        f"{prefix}-INITIAL_FORMS": str(initial),
        f"{prefix}-MIN_NUM_FORMS": "0",
        f"{prefix}-MAX_NUM_FORMS": "1000",
    }


def test_client_managers_have_no_admin_page_of_their_own():
    assert ClientManager not in admin.site._registry
    with pytest.raises(NoReverseMatch):
        reverse("admin:clients_clientmanager_changelist")


def test_clients_cannot_be_deleted_in_the_admin(admin_client, acme):
    response = admin_client.get(reverse("admin:clients_client_delete", args=[acme.pk]))
    assert response.status_code == 403

    response = admin_client.post(
        reverse("admin:clients_client_changelist"),
        {"action": "delete_selected", "_selected_action": [acme.pk], "post": "yes"},
    )
    assert Client.objects.filter(pk=acme.pk).exists()
    changelist = admin_client.get(reverse("admin:clients_client_changelist"))
    assert b"delete_selected" not in changelist.content
    assert response.status_code in (200, 302)


def test_client_change_page_shows_client_managers_read_only(admin_client, acme, jane):
    response = admin_client.get(reverse("admin:clients_client_change", args=[acme.pk]))

    assert response.status_code == 200
    content = response.content.decode()
    assert "Jane Smith" in content
    assert "jane@acme.example" in content
    # No editable inputs for Client Managers, and no add, change or delete permission.
    assert 'name="client_managers-0-name"' not in content
    assert "client_managers-0-DELETE" not in content
    (inline,) = response.context["inline_admin_formsets"]
    assert inline.has_add_permission is False
    assert inline.has_change_permission is False
    assert inline.has_delete_permission is False
    assert inline.has_view_permission is True


def test_client_fields_can_be_edited_and_inline_posts_change_nothing(admin_client, acme, jane):
    data = {
        "name": "Acme Renamed",
        "is_active": "on",
        "uses_client_managers": "on",
        **inline_management("client_managers", total=2, initial=1),
        # Attempted inline writes: rename the existing one, add a second, delete.
        "client_managers-0-id": str(jane.pk),
        "client_managers-0-client": str(acme.pk),
        "client_managers-0-name": "Hacked",
        "client_managers-0-DELETE": "on",
        "client_managers-1-client": str(acme.pk),
        "client_managers-1-name": " bypass ",
    }

    response = admin_client.post(reverse("admin:clients_client_change", args=[acme.pk]), data)

    assert response.status_code == 302
    acme.refresh_from_db()
    assert acme.name == "Acme Renamed"
    jane.refresh_from_db()
    assert jane.name == "Jane Smith"
    assert list(ClientManager.objects.values_list("name", flat=True)) == ["Jane Smith"]


def test_admin_can_add_a_client(admin_client):
    response = admin_client.post(
        reverse("admin:clients_client_add"),
        {"name": "New Co", "is_active": "on", **inline_management("client_managers", 0, 0)},
    )

    assert response.status_code == 302
    client = Client.objects.get(name="New Co")
    assert client.uses_client_managers is False
