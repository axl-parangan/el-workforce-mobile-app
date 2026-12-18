"""Job client, kind and site through the jobs API (ADR 012, Phase 2b-1).

Covers creation by role, field authorisation before validation (Correction A,
A1), PATCH ``site``, the client in job and assignment payloads, inactive clients
(Correction B), list filters, and that no Client Manager data leaks.
"""

import json
from unittest import mock

import pytest

from apps.clients.models import Client, ClientManager
from apps.jobs.models import Job, JobClientChange, JobKind

from .conftest import url

pytestmark = pytest.mark.django_db

NEW_JOB = {"job_number": "J-NEW", "name": "New site"}
LOCK = "apps.jobs.services.jobs.lock_client_for_reference"


def create(api, body):
    return api.post(url("jobs:list"), body, format="json")


def created_job():
    return Job.objects.get(job_number="J-NEW")


def assert_field_not_editable(response, *fields):
    assert response.status_code == 403, response.json()
    error = response.json()["error"]
    assert error["code"] == "field_not_editable"
    assert error["details"]["fields"] == sorted(fields)
    assert not Job.objects.filter(job_number="J-NEW").exists()


# --- Creation by role --------------------------------------------------------------------


@pytest.mark.parametrize("role", ["manager", "admin"])
def test_managers_and_admins_create_client_jobs_with_site(request, client_for, acme, role):
    actor = request.getfixturevalue(role)
    response = create(
        client_for(actor.user), {**NEW_JOB, "client_id": acme.pk, "site": " Tower B "}
    )

    assert response.status_code == 201, response.json()
    body = response.json()
    assert body["kind"] == "client"
    assert body["client"] == {
        "id": acme.pk,
        "name": "Acme Construction",
        "uses_client_managers": True,
    }
    assert body["client_pending"] is False
    assert body["site"] == "Tower B"
    assert JobClientChange.objects.count() == 0  # D8: no audit row on creation


@pytest.mark.parametrize("role", ["manager", "admin"])
def test_managers_and_admins_create_internal_jobs(request, client_for, role):
    actor = request.getfixturevalue(role)
    body = create(client_for(actor.user), {**NEW_JOB, "kind": "internal"}).json()

    assert (body["kind"], body["client"], body["client_pending"]) == ("internal", None, False)


def test_an_internal_job_cannot_have_a_client(client_for, manager, acme):
    response = create(
        client_for(manager.user), {**NEW_JOB, "kind": "internal", "client_id": acme.pk}
    )

    assert response.status_code == 400
    assert response.json()["error"]["code"] == "internal_job_has_client"
    assert not Job.objects.filter(job_number="J-NEW").exists()


def test_crew_leaders_choose_a_client_and_still_lead_the_job(client_for, leadhand, acme):
    body = create(client_for(leadhand.user), {**NEW_JOB, "client_id": acme.pk, "site": "A"}).json()

    assert body["client"]["id"] == acme.pk
    assert body["lead_hand"]["employee_id"] == leadhand.pk  # Q1 unchanged
    assert body["viewer"]["manages_job"] is True
    assert JobClientChange.objects.count() == 0


def test_employees_create_client_pending_jobs_with_a_site(client_for, worker):
    body = create(client_for(worker.user), {**NEW_JOB, "site": "Level 2"}).json()

    assert (body["kind"], body["client"], body["client_pending"]) == ("client", None, True)
    assert body["site"] == "Level 2"
    assert body["lead_hand"] is None


def test_without_client_fields_every_new_job_is_client_pending(client_for, manager):
    body = create(client_for(manager.user), NEW_JOB).json()

    assert (body["kind"], body["client_pending"], body["site"]) == ("client", True, "")


def test_choosing_an_explicit_null_client_is_client_pending(client_for, manager):
    body = create(client_for(manager.user), {**NEW_JOB, "client_id": None}).json()

    assert body["client_pending"] is True


# --- Correction A / A1: authorisation before validation ------------------------------------


@pytest.mark.parametrize("value", [None, 1, 999_999, "not-a-number"])
def test_employees_cannot_send_client_id_whatever_the_value(client_for, worker, acme, value):
    with mock.patch(LOCK) as lock:
        response = create(client_for(worker.user), {**NEW_JOB, "client_id": value})

    assert_field_not_editable(response, "client_id")
    lock.assert_not_called()  # no client lookup before authorisation


@pytest.mark.parametrize("value", ["client", "internal", "bogus", None])
def test_employees_cannot_send_kind_whatever_the_value(client_for, worker, value):
    assert_field_not_editable(create(client_for(worker.user), {**NEW_JOB, "kind": value}), "kind")


@pytest.mark.parametrize("value", ["client", "internal", "bogus"])
def test_crew_leaders_cannot_send_kind_whatever_the_value(client_for, leadhand, value):
    response = create(client_for(leadhand.user), {**NEW_JOB, "kind": value})

    assert_field_not_editable(response, "kind")


@pytest.mark.parametrize(
    ("extra", "fields"),
    [
        ({"status": "bogus"}, ["status"]),
        ({"geofence_radius_meters": -5}, ["geofence_radius_meters"]),
        ({"latitude": "not-a-number"}, ["latitude"]),
        ({"lead_hand_id": 999_999}, ["lead_hand_id"]),
        ({"lead_hand_id": None}, ["lead_hand_id"]),
        (
            {"status": "bogus", "kind": "bogus", "client_id": 999_999},
            ["client_id", "kind", "status"],
        ),
    ],
)
def test_unauthorised_fields_are_403_even_with_invalid_values(client_for, worker, extra, fields):
    """A1: the early check covers every restricted field, not only client_id and kind."""
    assert_field_not_editable(create(client_for(worker.user), {**NEW_JOB, **extra}), *fields)


def test_an_unauthorised_field_is_reported_before_an_unknown_field(client_for, worker):
    response = create(client_for(worker.user), {**NEW_JOB, "kind": "client", "colour": "red"})

    assert_field_not_editable(response, "kind")


def test_authorised_callers_keep_normal_validation(client_for, manager, leadhand):
    response = create(client_for(manager.user), {**NEW_JOB, "kind": "bogus"})
    assert response.status_code == 400
    assert "kind" in response.json()["error"]["details"]

    response = create(client_for(manager.user), {**NEW_JOB, "status": "bogus"})
    assert response.status_code == 400
    assert "status" in response.json()["error"]["details"]

    response = create(client_for(leadhand.user), {**NEW_JOB, "client_id": 0})
    assert response.status_code == 400
    assert "client_id" in response.json()["error"]["details"]

    response = create(client_for(leadhand.user), {**NEW_JOB, "colour": "red"})
    assert response.status_code == 400
    assert response.json()["error"]["details"] == {"colour": ["Unknown field."]}


def test_an_unknown_client_is_a_validation_error_for_authorised_callers(client_for, leadhand):
    response = create(client_for(leadhand.user), {**NEW_JOB, "client_id": 999_999})

    assert response.status_code == 400
    assert response.json()["error"]["details"] == {"client_id": ["Unknown client."]}
    assert not Job.objects.filter(job_number="J-NEW").exists()


@pytest.mark.parametrize("role", ["leadhand", "manager", "admin"])
def test_an_inactive_client_cannot_be_chosen(request, client_for, inactive_client, role):
    actor = request.getfixturevalue(role)
    response = create(client_for(actor.user), {**NEW_JOB, "client_id": inactive_client.pk})

    assert response.status_code == 400
    assert response.json()["error"]["code"] == "client_inactive"
    assert not Job.objects.filter(job_number="J-NEW").exists()


def test_the_service_repeats_field_authorisation(worker, acme):
    """Defence in depth: the service refuses even if a caller skips the view check."""
    from apps.jobs.services.jobs import JobPermissionError, create_job

    with pytest.raises(JobPermissionError) as excinfo:
        create_job(actor=worker.user, data={**NEW_JOB, "client_id": acme.pk})
    assert excinfo.value.code == "field_not_editable"
    with pytest.raises(JobPermissionError):
        create_job(actor=worker.user, data={**NEW_JOB, "kind": JobKind.CLIENT})


# --- PATCH site --------------------------------------------------------------------------


def patch(api, job, body):
    return api.patch(url("jobs:detail", pk=job.pk), body, format="json")


def test_site_is_editable_by_managers_and_crew_leaders_of_managed_jobs(
    client_for, manager, leadhand, managed_job
):
    assert patch(client_for(leadhand.user), managed_job, {"site": "Tower A"}).json()["site"] == (
        "Tower A"
    )
    assert patch(client_for(manager.user), managed_job, {"site": ""}).json()["site"] == ""


def test_crew_leaders_cannot_edit_the_site_of_other_jobs(client_for, leadhand, other_job):
    response = patch(client_for(leadhand.user), other_job, {"site": "Mine"})

    assert response.status_code == 403
    assert response.json()["error"]["code"] == "job_not_editable"


def test_employees_cannot_patch_jobs(client_for, worker, managed_job):
    assert patch(client_for(worker.user), managed_job, {"site": "x"}).status_code == 403


@pytest.mark.parametrize("body", [{"client_id": 1}, {"kind": "internal"}, {"client_id": None}])
def test_patch_never_accepts_client_or_kind(client_for, manager, managed_job, body):
    response = patch(client_for(manager.user), managed_job, body)

    assert response.status_code == 400
    assert response.json()["error"]["details"] == {next(iter(body)): ["Unknown field."]}


def test_patch_restricted_fields_are_403_before_validation(client_for, leadhand, managed_job):
    response = patch(client_for(leadhand.user), managed_job, {"status": "bogus"})

    assert response.status_code == 403
    assert response.json()["error"]["code"] == "field_not_editable"


def test_patch_keeps_normal_validation_for_authorised_fields(client_for, leadhand, managed_job):
    response = patch(client_for(leadhand.user), managed_job, {"site": "x" * 201})

    assert response.status_code == 400
    assert "site" in response.json()["error"]["details"]


# --- Payloads, inactive clients and leaks -----------------------------------------------


@pytest.fixture
def client_job(managed_job, acme):
    Job.objects.filter(pk=managed_job.pk).update(client=acme, site="Tower B")
    managed_job.refresh_from_db()
    return managed_job


def test_a_deactivated_client_stays_on_its_jobs(client_for, manager, client_job, acme):
    """Correction B: an existing job keeps a client that is later deactivated."""
    Client.objects.filter(pk=acme.pk).update(is_active=False)

    body = client_for(manager.user).get(url("jobs:detail", pk=client_job.pk)).json()

    assert body["client"] == {
        "id": acme.pk,
        "name": "Acme Construction",
        "uses_client_managers": True,
    }
    assert body["client_pending"] is False


def test_every_role_sees_the_client_of_jobs_it_can_see(
    client_for, admin, manager, leadhand, worker, client_job, make_assignment
):
    make_assignment(employee=worker, job=client_job)
    for actor in (admin, manager, leadhand, worker):
        body = client_for(actor.user).get(url("jobs:detail", pk=client_job.pk)).json()
        assert body["client"]["name"] == "Acme Construction"
        assert body["site"] == "Tower B"


def test_assignment_items_carry_the_client_only(
    client_for, admin, manager, leadhand, worker, client_job, make_assignment
):
    mine = make_assignment(employee=worker, job=client_job)
    expected = {
        "id": client_job.client_id,
        "name": "Acme Construction",
        "uses_client_managers": True,
    }

    for actor in (worker, leadhand):
        items = client_for(actor.user).get(url("assignments:mine")).json()["results"]
        assert {item["job"]["id"]: item["job"]["client"] for item in items}[
            client_job.pk
        ] == expected
    for actor in (admin, manager, leadhand):
        items = client_for(actor.user).get(url("jobs:assignments", pk=client_job.pk)).json()
        assert {item["job"]["client"]["id"] for item in items["results"]} == {client_job.client_id}
    detail = client_for(worker.user).get(url("assignments:detail", pk=mine.pk)).json()
    assert detail["job"] == {
        "id": client_job.pk,
        "job_number": client_job.job_number,
        "name": client_job.name,
        "client": expected,
        "client_managers": [],  # none created for this client
    }


def test_only_active_client_manager_names_reach_job_and_assignment_payloads(
    client_for, admin, worker, leadhand, client_job, acme, make_assignment
):
    """K7: names as ``{id, name}`` for the active managers of a client that uses them; email and
    phone never; inactive managers never."""
    jane = ClientManager.objects.create(
        client=acme, name="Jane Contact", email="jane@acme.example", phone="555-0100"
    )
    ClientManager.objects.create(
        client=acme, name="Old Contact", email="old@acme.example", is_active=False
    )
    make_assignment(employee=worker, job=client_job)
    responses = [
        client_for(admin.user).get(url("jobs:list")),
        client_for(admin.user).get(url("jobs:detail", pk=client_job.pk)),
        client_for(admin.user).get(url("jobs:assignments", pk=client_job.pk)),
        client_for(worker.user).get(url("jobs:detail", pk=client_job.pk)),
        client_for(worker.user).get(url("assignments:mine")),
        client_for(leadhand.user).get(url("jobs:list")),
    ]
    for response in responses:
        assert response.status_code == 200
        text = json.dumps(response.json())
        for leaked in ("jane@acme.example", "old@acme.example", "555-0100", '"email"', '"phone"'):
            assert leaked not in text
        assert "Old Contact" not in text
        assert f'[{{"id": {jane.pk}, "name": "Jane Contact"}}]' in text

    mine = client_for(worker.user).get(url("assignments:mine")).json()["results"]
    assert mine[0]["job"]["client_managers"] == [{"id": jane.pk, "name": "Jane Contact"}]


def test_a_client_that_does_not_use_client_managers_shows_none(
    client_for, worker, client_job, acme, make_assignment
):
    ClientManager.objects.create(client=acme, name="Jane Contact")
    acme.uses_client_managers = False
    acme.save()
    make_assignment(employee=worker, job=client_job)
    body = client_for(worker.user).get(url("jobs:detail", pk=client_job.pk)).json()
    assert body["client_managers"] == []


# --- Filters -------------------------------------------------------------------------------


def test_filters_by_client_kind_and_pending(client_for, manager, make_job, acme):
    with_client = make_job(job_number="J-A", client=acme)
    pending = make_job(job_number="J-P")
    internal = make_job(job_number="J-I", kind=JobKind.INTERNAL)
    api = client_for(manager.user)

    def numbers(**params):
        return {job["job_number"] for job in api.get(url("jobs:list"), params).json()["results"]}

    assert numbers(client_id=acme.pk) == {with_client.job_number}
    assert numbers(kind="internal") == {internal.job_number}
    assert numbers(client_pending="true") == {pending.job_number}
    assert numbers(client_pending="false") == {with_client.job_number, internal.job_number}
    assert api.get(url("jobs:list"), {"kind": "bogus"}).status_code == 400


def test_filters_never_widen_visibility(client_for, worker, make_job, acme):
    make_job(job_number="J-HIDDEN", client=acme)

    body = client_for(worker.user).get(url("jobs:list"), {"client_id": acme.pk}).json()

    assert body["results"] == []
