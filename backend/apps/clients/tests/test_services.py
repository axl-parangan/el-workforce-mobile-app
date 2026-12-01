"""Client and Client Manager services (ADR 012, D1-D3)."""

from unittest import mock

import pytest

from apps.clients.models import Client, ClientManager
from apps.clients.services import client_managers as services
from apps.clients.services.client_managers import (
    ClientManagerNameTakenError,
    create_client_manager,
    update_client_manager,
)
from apps.clients.services.clients import (
    ClientPermissionError,
    ClientValidationError,
    create_client,
    update_client,
)

pytestmark = pytest.mark.django_db


# --- Clients -------------------------------------------------------------------------------


def test_create_client_strips_the_name_and_defaults_flags(manager):
    client = create_client(actor=manager, name="  Acme  ")
    assert (client.name, client.is_active, client.uses_client_managers) == ("Acme", True, False)


def test_client_names_may_repeat(manager):
    create_client(actor=manager, name="Acme")
    create_client(actor=manager, name="Acme")
    assert Client.objects.filter(name="Acme").count() == 2


def test_update_client(manager, acme):
    update_client(
        actor=manager,
        client=acme,
        data={"name": " Acme Ltd ", "is_active": False, "uses_client_managers": False},
    )
    acme.refresh_from_db()
    assert (acme.name, acme.is_active, acme.uses_client_managers) == ("Acme Ltd", False, False)


@pytest.mark.parametrize("name", ["", "   ", "\t\n"])
def test_blank_client_names_are_refused(manager, name):
    with pytest.raises(ClientValidationError):
        create_client(actor=manager, name=name)


def test_only_client_managers_capability_may_write(leadhand, worker, acme):
    for actor in (leadhand, worker):
        with pytest.raises(ClientPermissionError):
            create_client(actor=actor, name="Nope")
        with pytest.raises(ClientPermissionError):
            update_client(actor=actor, client=acme, data={"name": "Nope"})
        with pytest.raises(ClientPermissionError):
            create_client_manager(actor=actor, client=acme, name="Nope")


# --- Creating Client Managers --------------------------------------------------------------


def test_create_strips_name_and_contacts_and_keeps_inner_spaces(manager, acme):
    result = create_client_manager(
        actor=manager, client=acme, name="\u00a0Jane  Smith\t", email=" j@x.example ", phone=" 1 "
    )
    manager_row = result.client_manager
    assert (result.created, result.reactivated) == (True, False)
    assert (manager_row.name, manager_row.email, manager_row.phone) == (
        "Jane  Smith",
        "j@x.example",
        "1",
    )


@pytest.mark.parametrize("name", ["", "   ", "\u3000", "\n"])
def test_blank_names_are_refused(manager, acme, name):
    with pytest.raises(ClientValidationError) as excinfo:
        create_client_manager(actor=manager, client=acme, name=name)
    assert excinfo.value.details == {"name": ["This field may not be blank."]}


@pytest.mark.parametrize("name", ["Jane Smith", "JANE SMITH", "  jane smith  "])
def test_an_active_duplicate_is_refused_with_its_id(manager, jane, name):
    """D1: 409 client_manager_name_taken, including the existing record's id."""
    with pytest.raises(ClientManagerNameTakenError) as excinfo:
        create_client_manager(actor=manager, client=jane.client, name=name)
    assert excinfo.value.status_code == 409
    assert excinfo.value.code == "client_manager_name_taken"
    assert excinfo.value.details == {"client_manager_id": jane.pk, "is_active": True}
    assert ClientManager.objects.count() == 1


def test_the_same_name_under_another_client_is_a_new_record(manager, jane, other_client):
    result = create_client_manager(actor=manager, client=other_client, name="Jane Smith")
    assert result.created
    assert ClientManager.objects.count() == 2


def test_inner_spaces_make_a_different_name(manager, jane):
    """D3: internal spaces are not collapsed."""
    assert create_client_manager(actor=manager, client=jane.client, name="Jane  Smith").created


# --- Reactivation (D2) ---------------------------------------------------------------------


def test_reusing_an_inactive_name_reactivates_it_keeping_its_name(manager, jane):
    ClientManager.objects.filter(pk=jane.pk).update(is_active=False)

    result = create_client_manager(actor=manager, client=jane.client, name="  JANE smith ")

    assert (result.created, result.reactivated) == (False, True)
    assert result.client_manager.pk == jane.pk
    jane.refresh_from_db()
    assert jane.is_active is True
    assert jane.name == "Jane Smith"  # stored name and capitalisation kept
    assert ClientManager.objects.count() == 1


def test_reactivation_keeps_contacts_when_blank_values_are_sent(manager, jane):
    ClientManager.objects.filter(pk=jane.pk).update(is_active=False)

    create_client_manager(
        actor=manager, client=jane.client, name="Jane Smith", email="", phone="  "
    )

    jane.refresh_from_db()
    assert (jane.email, jane.phone) == ("jane@acme.example", "555-0100")


def test_reactivation_overwrites_contacts_only_with_non_blank_values(manager, jane):
    ClientManager.objects.filter(pk=jane.pk).update(is_active=False)

    create_client_manager(
        actor=manager, client=jane.client, name="Jane Smith", email="new@x.example"
    )

    jane.refresh_from_db()
    assert (jane.email, jane.phone) == ("new@x.example", "555-0100")


def test_a_race_past_the_lookup_falls_back_to_reactivation(manager, jane):
    """The unique index still catches a duplicate the lookup missed: no 500."""
    ClientManager.objects.filter(pk=jane.pk).update(is_active=False)
    real = services.find_same_name
    calls = []

    def miss_first(*args, **kwargs):
        calls.append(1)
        return None if len(calls) == 1 else real(*args, **kwargs)

    with mock.patch.object(services, "find_same_name", side_effect=miss_first):
        result = create_client_manager(actor=manager, client=jane.client, name="jane smith")

    assert result.reactivated
    assert result.client_manager.pk == jane.pk
    assert len(calls) == 2


def test_a_race_past_the_lookup_on_an_active_name_is_a_409(manager, jane):
    real = services.find_same_name
    calls = []

    def miss_first(*args, **kwargs):
        calls.append(1)
        return None if len(calls) == 1 else real(*args, **kwargs)

    with (
        mock.patch.object(services, "find_same_name", side_effect=miss_first),
        pytest.raises(ClientManagerNameTakenError),
    ):
        create_client_manager(actor=manager, client=jane.client, name="JANE SMITH")
    assert ClientManager.objects.count() == 1


# --- Updating ------------------------------------------------------------------------------


def test_patch_with_blank_values_clears_contact_details(manager, jane):
    """D2: clearing contact details needs an explicit update."""
    update_client_manager(actor=manager, manager=jane, data={"email": "", "phone": ""})
    jane.refresh_from_db()
    assert (jane.email, jane.phone) == ("", "")


def test_deactivate_and_reactivate_by_update(manager, jane):
    update_client_manager(actor=manager, manager=jane, data={"is_active": False})
    jane.refresh_from_db()
    assert jane.is_active is False
    update_client_manager(actor=manager, manager=jane, data={"is_active": True})
    jane.refresh_from_db()
    assert jane.is_active is True


def test_rename_strips_and_may_change_only_capitalisation(manager, jane):
    update_client_manager(actor=manager, manager=jane, data={"name": " JANE SMITH "})
    jane.refresh_from_db()
    assert jane.name == "JANE SMITH"


@pytest.mark.parametrize("other_active", [True, False])
def test_renaming_onto_another_record_is_refused(manager, jane, other_active):
    other = ClientManager.objects.create(
        client=jane.client, name="Bob Brown", is_active=other_active
    )

    with pytest.raises(ClientManagerNameTakenError) as excinfo:
        update_client_manager(actor=manager, manager=jane, data={"name": "bob brown"})

    assert excinfo.value.details == {"client_manager_id": other.pk, "is_active": other_active}
    jane.refresh_from_db()
    assert jane.name == "Jane Smith"


def test_blank_rename_is_refused(manager, jane):
    with pytest.raises(ClientValidationError):
        update_client_manager(actor=manager, manager=jane, data={"name": " \t "})


def test_update_refuses_non_managers(leadhand, jane):
    with pytest.raises(ClientPermissionError):
        update_client_manager(actor=leadhand, manager=jane, data={"is_active": False})


# --- Locking a client for another domain (ADR 012, D2 and R1) -------------------------------


def test_lock_client_for_reference_returns_an_active_client(acme):
    from apps.clients.services.clients import lock_client_for_reference

    assert lock_client_for_reference(acme.pk) == acme


def test_lock_client_for_reference_refuses_unknown_and_inactive_clients(acme):
    from apps.clients.services.clients import ClientInactiveError, lock_client_for_reference

    with pytest.raises(ClientValidationError) as unknown:
        lock_client_for_reference(999_999)
    assert unknown.value.details == {"client_id": ["Unknown client."]}

    Client.objects.filter(pk=acme.pk).update(is_active=False)
    with pytest.raises(ClientInactiveError) as inactive:
        lock_client_for_reference(acme.pk, field="new_client_id")
    assert inactive.value.code == "client_inactive"
    assert inactive.value.details == {"new_client_id": ["This client is inactive."]}
