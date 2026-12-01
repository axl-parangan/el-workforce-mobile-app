"""Clients API: permissions, contact visibility, reactivation and conflicts (ADR 012)."""

import threading

import pytest
from django.db import connection

from apps.accounts.models import Role
from apps.clients.models import Client, ClientManager

from .conftest import url

pytestmark = pytest.mark.django_db


def manager_url(client):
    return url("clients:client-managers", pk=client.pk)


# --- Permission matrix ---------------------------------------------------------------------


def test_employees_get_403_on_every_clients_endpoint(client_for, worker, acme, jane):
    api = client_for(worker)
    calls = [
        api.get(url("clients:list")),
        api.post(url("clients:list"), {"name": "X"}, format="json"),
        api.get(url("clients:detail", pk=acme.pk)),
        api.patch(url("clients:detail", pk=acme.pk), {"name": "X"}, format="json"),
        api.get(manager_url(acme)),
        api.post(manager_url(acme), {"name": "X"}, format="json"),
        api.patch(url("client_managers:detail", pk=jane.pk), {"name": "X"}, format="json"),
    ]
    assert [response.status_code for response in calls] == [403] * len(calls)


def test_unauthenticated_requests_are_refused(api_client, acme):
    assert api_client.get(url("clients:list")).status_code == 401


def test_crew_leaders_browse_names_without_contact_details_and_cannot_write(
    client_for, leadhand, acme, jane
):
    api = client_for(leadhand)

    listing = api.get(url("clients:list")).json()
    assert [c["name"] for c in listing["results"]] == ["Acme Construction"]
    detail = api.get(url("clients:detail", pk=acme.pk)).json()
    assert [m["name"] for m in detail["client_managers"]] == ["Jane Smith"]
    assert "email" not in detail["client_managers"][0]
    assert "phone" not in detail["client_managers"][0]
    managers = api.get(manager_url(acme)).json()["results"]
    assert set(managers[0]) == {"id", "client_id", "name", "is_active", "created_at", "updated_at"}

    assert api.post(url("clients:list"), {"name": "X"}, format="json").status_code == 403
    assert api.patch(url("clients:detail", pk=acme.pk), {}, format="json").status_code == 403
    assert api.post(manager_url(acme), {"name": "X"}, format="json").status_code == 403
    assert (
        api.patch(url("client_managers:detail", pk=jane.pk), {}, format="json").status_code == 403
    )


def test_crew_leaders_may_use_every_safe_method_but_still_not_write(client_for, leadhand, acme):
    """GET, HEAD and OPTIONS are reads (DRF SAFE_METHODS); writes need clients.manage."""
    api = client_for(leadhand)
    read_urls = [url("clients:list"), url("clients:detail", pk=acme.pk), manager_url(acme)]

    for endpoint in read_urls:
        assert api.get(endpoint).status_code == 200
        head = api.head(endpoint)
        assert head.status_code == 200
        assert head.content == b""
        options = api.options(endpoint)
        assert options.status_code == 200
        # The write schema is only described to callers who may write.
        assert "actions" not in options.json()

    assert api.post(url("clients:list"), {"name": "X"}, format="json").status_code == 403
    assert api.put(url("clients:detail", pk=acme.pk), {}, format="json").status_code == 403
    assert api.patch(url("clients:detail", pk=acme.pk), {}, format="json").status_code == 403
    assert api.post(manager_url(acme), {"name": "X"}, format="json").status_code == 403


def test_employees_get_403_for_safe_methods_too(client_for, worker, acme):
    api = client_for(worker)
    for endpoint in [url("clients:list"), url("clients:detail", pk=acme.pk), manager_url(acme)]:
        assert api.head(endpoint).status_code == 403
        assert api.options(endpoint).status_code == 403


def test_managers_get_options_with_the_write_schema(client_for, manager, acme):
    api = client_for(manager)
    for endpoint in [url("clients:list"), manager_url(acme)]:
        options = api.options(endpoint)
        assert options.status_code == 200
        assert "name" in options.json()["actions"]["POST"]


@pytest.mark.parametrize("role", [Role.MANAGER, Role.ADMIN])
def test_managers_and_admins_see_contact_details(client_for, make_user, acme, jane, role):
    api = client_for(make_user(role=role))

    detail = api.get(url("clients:detail", pk=acme.pk)).json()
    assert detail["client_managers"][0]["email"] == "jane@acme.example"
    assert detail["client_managers"][0]["phone"] == "555-0100"
    listed = api.get(manager_url(acme)).json()["results"][0]
    assert (listed["email"], listed["phone"]) == ("jane@acme.example", "555-0100")


def test_auth_me_lists_the_new_capabilities(client_for, make_user):
    for role, expected in [
        (Role.WORKER, set()),
        (Role.LEADHAND, {"clients.view"}),
        (Role.MANAGER, {"clients.view", "clients.manage"}),
        (Role.ADMIN, {"clients.view", "clients.manage"}),
    ]:
        capabilities = (
            client_for(make_user(role=role)).get(url("accounts:me")).json()["capabilities"]
        )
        assert {c for c in capabilities if c.startswith("clients.")} == expected


# --- Clients -------------------------------------------------------------------------------


def test_client_list_filters_and_counts(client_for, manager, acme, jane, other_client):
    ClientManager.objects.create(client=acme, name="Old One", is_active=False)
    Client.objects.create(name="Closed Co", is_active=False)
    api = client_for(manager)

    body = api.get(url("clients:list")).json()
    assert [c["name"] for c in body["results"]] == [
        "Acme Construction",
        "Closed Co",
        "Other Holdings",
    ]
    assert body["results"][0]["active_client_manager_count"] == 1
    assert body["results"][0]["uses_client_managers"] is True

    active = api.get(url("clients:list"), {"is_active": "true"}).json()["results"]
    assert [c["name"] for c in active] == ["Acme Construction", "Other Holdings"]
    found = api.get(url("clients:list"), {"search": "hold"}).json()["results"]
    assert [c["name"] for c in found] == ["Other Holdings"]


def test_create_and_update_a_client(client_for, manager):
    api = client_for(manager)

    created = api.post(
        url("clients:list"), {"name": "  New Co ", "uses_client_managers": True}, format="json"
    )
    assert created.status_code == 201
    body = created.json()
    assert (body["name"], body["is_active"], body["uses_client_managers"]) == ("New Co", True, True)
    assert body["client_managers"] == []

    updated = api.patch(
        url("clients:detail", pk=body["id"]), {"is_active": False}, format="json"
    ).json()
    assert updated["is_active"] is False
    assert updated["name"] == "New Co"


def test_client_input_is_validated_strictly(client_for, manager, acme):
    api = client_for(manager)
    assert api.post(url("clients:list"), {"name": "   "}, format="json").status_code == 400
    response = api.patch(url("clients:detail", pk=acme.pk), {"colour": "red"}, format="json")
    assert response.status_code == 400
    assert response.json()["error"]["details"] == {"colour": ["Unknown field."]}


def test_unknown_ids_are_404(client_for, manager):
    api = client_for(manager)
    assert api.get(url("clients:detail", pk=999)).status_code == 404
    assert api.get(url("clients:client-managers", pk=999)).status_code == 404
    assert api.patch(url("client_managers:detail", pk=999), {}, format="json").status_code == 404


def test_there_are_no_delete_endpoints(client_for, admin, acme, jane):
    api = client_for(admin)
    assert api.delete(url("clients:detail", pk=acme.pk)).status_code == 405
    assert api.delete(manager_url(acme)).status_code == 405
    assert api.delete(url("client_managers:detail", pk=jane.pk)).status_code == 405
    assert Client.objects.filter(pk=acme.pk).exists()
    assert ClientManager.objects.filter(pk=jane.pk).exists()


# --- Client Managers -----------------------------------------------------------------------


def test_create_a_client_manager(client_for, manager, acme):
    response = client_for(manager).post(
        manager_url(acme), {"name": " Bob Brown ", "email": "bob@acme.example"}, format="json"
    )

    assert response.status_code == 201
    body = response.json()
    assert body["name"] == "Bob Brown"
    assert (body["email"], body["phone"]) == ("bob@acme.example", "")
    assert body["reactivated"] is False


def test_an_active_duplicate_returns_409_with_the_existing_id(client_for, manager, jane):
    response = client_for(manager).post(
        manager_url(jane.client), {"name": "JANE SMITH"}, format="json"
    )

    assert response.status_code == 409
    error = response.json()["error"]
    assert error["code"] == "client_manager_name_taken"
    assert error["details"]["client_manager_id"] == jane.pk


def test_an_inactive_duplicate_is_reactivated_with_200(client_for, manager, jane):
    ClientManager.objects.filter(pk=jane.pk).update(is_active=False)

    response = client_for(manager).post(
        manager_url(jane.client), {"name": "jane smith", "email": "", "phone": ""}, format="json"
    )

    assert response.status_code == 200
    body = response.json()
    assert body["reactivated"] is True
    assert body["id"] == jane.pk
    assert body["name"] == "Jane Smith"
    assert (body["email"], body["phone"]) == ("jane@acme.example", "555-0100")


def test_client_manager_list_filters_by_status(client_for, manager, acme, jane):
    ClientManager.objects.create(client=acme, name="Old One", is_active=False)
    api = client_for(manager)

    assert [m["name"] for m in api.get(manager_url(acme)).json()["results"]] == [
        "Jane Smith",
        "Old One",
    ]
    active = api.get(manager_url(acme), {"is_active": "true"}).json()["results"]
    assert [m["name"] for m in active] == ["Jane Smith"]


def test_patch_updates_and_clears_contact_details(client_for, manager, jane):
    api = client_for(manager)
    endpoint = url("client_managers:detail", pk=jane.pk)

    body = api.patch(endpoint, {"email": "", "phone": "", "is_active": False}, format="json").json()

    assert (body["email"], body["phone"], body["is_active"]) == ("", "", False)
    jane.refresh_from_db()
    assert (jane.email, jane.phone, jane.is_active) == ("", "", False)


def test_patch_rename_collision_is_409(client_for, manager, jane):
    other = ClientManager.objects.create(client=jane.client, name="Bob Brown", is_active=False)

    response = client_for(manager).patch(
        url("client_managers:detail", pk=jane.pk), {"name": "BOB BROWN"}, format="json"
    )

    assert response.status_code == 409
    assert response.json()["error"]["details"]["client_manager_id"] == other.pk


def test_client_manager_input_is_validated(client_for, manager, acme, jane):
    api = client_for(manager)
    assert (
        api.post(manager_url(acme), {"name": "X", "email": "nope"}, format="json").status_code
        == 400
    )
    assert api.post(manager_url(acme), {"name": "\t"}, format="json").status_code == 400
    assert (
        api.post(manager_url(acme), {"name": "X", "client_id": 1}, format="json").status_code == 400
    )
    assert (
        api.patch(
            url("client_managers:detail", pk=jane.pk), {"phone": "1" * 41}, format="json"
        ).status_code
        == 400
    )


# --- Concurrency ---------------------------------------------------------------------------


def _race(requests):
    barrier = threading.Barrier(len(requests))
    responses = []

    def run(send):
        try:
            barrier.wait()
            responses.append(send())
        finally:
            connection.close()

    threads = [threading.Thread(target=run, args=(send,)) for send in requests]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    return sorted(response.status_code for response in responses)


@pytest.mark.django_db(transaction=True)
def test_concurrent_creates_of_one_name_make_one_row(client_for, make_user):
    manager = make_user(role=Role.MANAGER)
    acme = Client.objects.create(name="Acme")

    def sender(name):
        def send():
            return client_for(manager).post(
                url("clients:client-managers", pk=acme.pk), {"name": name}, format="json"
            )

        return send

    assert _race([sender("Jane Smith"), sender("JANE SMITH")]) == [201, 409]
    assert ClientManager.objects.filter(client=acme).count() == 1


@pytest.mark.django_db(transaction=True)
def test_concurrent_reactivations_leave_one_active_row(client_for, make_user):
    """The client lock serialises them: one reactivates (200), the other then finds
    the record active and gets the D1 response (409 with its id)."""
    manager = make_user(role=Role.MANAGER)
    acme = Client.objects.create(name="Acme")
    jane = ClientManager.objects.create(client=acme, name="Jane Smith", is_active=False)

    def send():
        return client_for(manager).post(
            url("clients:client-managers", pk=acme.pk), {"name": "jane smith"}, format="json"
        )

    assert _race([send, send]) == [200, 409]
    assert list(ClientManager.objects.values_list("pk", "is_active")) == [(jane.pk, True)]
