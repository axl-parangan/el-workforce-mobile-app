"""``GET jobs/{id}/client-changes/`` (ADR 012, Phase 2b-4).

Read-only history of a job's client and kind changes. Gated by ``jobs.set_client``
(Employees: 403 before any lookup); company-wide for ``jobs.edit_any``; Crew
Leaders only on jobs they manage *now*. Values come from the audit rows.
"""

import json
from datetime import UTC, datetime, timedelta

import pytest
from django.db import connection
from django.test.utils import CaptureQueriesContext
from rest_framework import serializers

from apps.clients.models import Client, ClientManager
from apps.jobs.models import Job, JobAssignment, JobClientChange, JobKind

from .conftest import url

pytestmark = pytest.mark.django_db

T0 = datetime(2026, 11, 1, 12, 0, tzinfo=UTC)
ITEM_KEYS = {
    "id",
    "old_kind",
    "new_kind",
    "old_client",
    "new_client",
    "changed_by",
    "changed_at",
    "reason",
}


def history_url(job_or_id) -> str:
    return url("jobs:client-changes", pk=getattr(job_or_id, "pk", job_or_id))


def add_change(job, old, new, *, by, kinds=("client", "client"), reason="", at=None):
    return JobClientChange.objects.create(
        job=job,
        old_kind=kinds[0],
        new_kind=kinds[1],
        old_client=old,
        new_client=new,
        changed_by=by,
        reason=reason,
        changed_at=at or T0,
    )


@pytest.fixture
def beta():
    return Client.objects.create(name="Beta Builders")


@pytest.fixture
def history_job(managed_job, acme, beta, leadhand, manager, admin):
    """A job ``leadhand`` manages, with three changes recorded (oldest first)."""
    add_change(managed_job, None, acme, by=leadhand.user, at=T0)
    add_change(
        managed_job, acme, beta, by=manager.user, reason="Transferred", at=T0 + timedelta(days=1)
    )
    add_change(
        managed_job,
        beta,
        None,
        by=admin.user,
        kinds=("client", "internal"),
        reason="Office overhead",
        at=T0 + timedelta(days=2),
    )
    Job.objects.filter(pk=managed_job.pk).update(kind=JobKind.INTERNAL, client=None)
    return Job.objects.get(pk=managed_job.pk)


def get(api, job_or_id, **params):
    return api.get(history_url(job_or_id), params)


def ids(response):
    return [row["id"] for row in response.json()["results"]]


# --- Access ------------------------------------------------------------------------------


@pytest.mark.parametrize("role", ["admin", "manager"])
def test_managers_and_admins_read_any_jobs_history(
    request, client_for, role, history_job, other_job, make_job, acme, leadhand
):
    actor = request.getfixturevalue(role)
    add_change(other_job, None, acme, by=leadhand.user)
    api = client_for(actor.user)

    assert get(api, history_job).json()["count"] == 3
    assert get(api, other_job).json()["count"] == 1  # a job nobody here manages
    empty = get(api, make_job(job_number="J-EMPTY")).json()
    assert (empty["count"], empty["results"]) == (0, [])


def test_crew_leaders_read_the_history_of_jobs_they_manage_now(client_for, leadhand, history_job):
    response = get(client_for(leadhand.user), history_job)

    assert response.status_code == 200
    assert response.json()["count"] == 3


def test_crew_leaders_read_managed_internal_jobs_too(
    client_for, leadhand, make_job, make_assignment, acme, manager
):
    """D3: they manage it, so they may read it, even though they cannot change it."""
    job = make_job(job_number="J-INT", lead_hand=leadhand, kind=JobKind.INTERNAL)
    make_assignment(employee=leadhand, job=job)
    add_change(job, acme, None, by=manager.user, kinds=("client", "internal"))

    assert get(client_for(leadhand.user), job).json()["count"] == 1


def test_crew_leaders_get_404_for_jobs_they_do_not_manage(
    client_for, leadhand, other_job, make_assignment, acme, manager
):
    add_change(other_job, None, acme, by=manager.user)
    make_assignment(employee=leadhand, job=other_job)  # crew only
    api = client_for(leadhand.user)

    assert get(api, other_job).status_code == 404


def test_crew_leaders_lose_access_the_moment_they_stop_managing(client_for, leadhand, history_job):
    api = client_for(leadhand.user)
    assert get(api, history_job).status_code == 200

    JobAssignment.objects.filter(job=history_job, employee=leadhand).update(status="ended")

    assert get(api, history_job).status_code == 404  # enforced at read time


def test_crew_leaders_replaced_as_the_jobs_leader_lose_access(client_for, leadhand, history_job):
    Job.objects.filter(pk=history_job.pk).update(lead_hand=None)

    assert get(client_for(leadhand.user), history_job).status_code == 404


def test_a_designated_but_unassigned_crew_leader_has_no_access(
    client_for, leadhand, make_job, acme, manager
):
    job = make_job(job_number="J-DES", lead_hand=leadhand)
    add_change(job, None, acme, by=manager.user)

    assert get(client_for(leadhand.user), job).status_code == 404


def test_employees_get_403_before_any_job_lookup(
    client_for, worker, history_job, make_assignment, make_job
):
    make_assignment(employee=worker, job=history_job)
    created = make_job(job_number="J-MINE", created_by=worker.user)
    api = client_for(worker.user)

    for target in (history_job, created, 999_999):  # assigned, created by them, nonexistent
        response = get(api, target)
        assert response.status_code == 403
        assert response.json()["error"]["code"] == "permission_denied"
    assert api.post(history_url(history_job), {}, format="json").status_code == 403


def test_unauthenticated_requests_are_refused(api_client, history_job):
    assert get(api_client, history_job).status_code == 401


@pytest.mark.parametrize("role", ["admin", "manager", "leadhand"])
def test_unknown_jobs_are_404_for_authorised_roles(request, client_for, role):
    actor = request.getfixturevalue(role)

    assert get(client_for(actor.user), 999_999).status_code == 404


def test_missing_and_out_of_scope_jobs_look_identical(
    client_for, leadhand, other_job, acme, manager
):
    add_change(other_job, None, acme, by=manager.user)
    api = client_for(leadhand.user)

    missing = get(api, 999_999)
    hidden = get(api, other_job)

    assert (missing.status_code, hidden.status_code) == (404, 404)
    assert missing.json() == hidden.json()


@pytest.mark.parametrize("role", ["manager", "leadhand"])
def test_the_endpoint_is_read_only(request, client_for, role, history_job):
    api = client_for(request.getfixturevalue(role).user)
    endpoint = history_url(history_job)

    for write in (api.post, api.put, api.patch):
        assert write(endpoint, {}, format="json").status_code == 405
    assert api.delete(endpoint).status_code == 405
    assert api.head(endpoint).status_code == 200
    assert api.options(endpoint).status_code == 200
    assert JobClientChange.objects.filter(job=history_job).count() == 3


# --- Ordering and pagination ---------------------------------------------------------------


def test_newest_first_whatever_the_insertion_order(client_for, manager, make_job, acme, beta):
    job = make_job(job_number="J-ORDER")
    newest = add_change(job, acme, beta, by=manager.user, at=T0 + timedelta(days=9))
    oldest = add_change(job, None, acme, by=manager.user, at=T0)
    middle = add_change(job, beta, None, by=manager.user, at=T0 + timedelta(days=4))

    assert ids(get(client_for(manager.user), job)) == [newest.pk, middle.pk, oldest.pk]


def test_tied_timestamps_are_ordered_by_id_descending(client_for, manager, make_job, acme, beta):
    job = make_job(job_number="J-TIE")
    rows = [
        add_change(job, None, acme, by=manager.user, at=T0),
        add_change(job, acme, beta, by=manager.user, at=T0),
        add_change(job, beta, acme, by=manager.user, at=T0),
    ]

    assert ids(get(client_for(manager.user), job)) == [r.pk for r in reversed(rows)]


@pytest.fixture
def long_history(make_job, manager, acme):
    job = make_job(job_number="J-LONG")
    JobClientChange.objects.bulk_create(
        JobClientChange(
            job=job,
            old_kind="client",
            new_kind="client",
            old_client=None if index % 2 == 0 else acme,
            new_client=acme if index % 2 == 0 else None,
            changed_by=manager.user,
            changed_at=T0 + timedelta(seconds=index // 3),  # groups of 3 share a timestamp
        )
        for index in range(105)
    )
    return job


def test_pages_are_disjoint_complete_and_stably_ordered(client_for, manager, long_history):
    api = client_for(manager.user)

    first = get(api, long_history).json()
    assert (first["count"], len(first["results"]), first["previous"]) == (105, 25, None)
    assert first["next"] is not None

    collected = []
    for page in range(1, 6):
        body = get(api, long_history, page=page).json()
        collected.extend(row["id"] for row in body["results"])
    assert len(collected) == 105
    assert len(set(collected)) == 105  # no duplicates, nothing skipped
    expected = list(
        JobClientChange.objects.filter(job=long_history)
        .order_by("-changed_at", "-id")
        .values_list("id", flat=True)
    )
    assert collected == expected
    assert get(api, long_history, page=2).json() == get(api, long_history, page=2).json()


def test_page_size_follows_the_standard_limits(client_for, manager, long_history):
    api = client_for(manager.user)

    assert len(get(api, long_history, page_size=10).json()["results"]) == 10
    capped = get(api, long_history, page_size=500).json()
    assert len(capped["results"]) == 100
    assert capped["next"] is not None


def test_a_page_past_the_end_is_the_standard_404(client_for, manager, history_job):
    response = get(client_for(manager.user), history_job, page=9)

    assert response.status_code == 404
    assert response.json()["error"]["code"] == "not_found"


# --- Historical values ---------------------------------------------------------------------


def test_history_built_through_the_real_endpoint_records_every_transition(
    client_for, manager, make_job, acme, beta
):
    job = make_job(job_number="J-REAL")
    api = client_for(manager.user)

    def put(kind, client):
        response = api.put(
            url("workflows:job-client", pk=job.pk),
            {"kind": kind, "client_id": client and client.pk, "reason": "step"},
            format="json",
        )
        assert response.status_code == 200, response.json()

    put("client", acme)  # pending -> acme
    put("client", beta)  # acme -> beta
    put("client", None)  # beta -> pending
    put("internal", None)  # pending -> internal
    put("client", acme)  # internal -> acme

    shown = [
        (r["old_kind"], r["new_kind"], r["old_client"], r["new_client"])
        for r in reversed(get(api, job).json()["results"])
    ]
    a, b = {"id": acme.pk, "name": acme.name}, {"id": beta.pk, "name": beta.name}
    assert shown == [
        ("client", "client", None, a),
        ("client", "client", a, b),
        ("client", "client", b, None),
        ("client", "internal", None, None),
        ("internal", "client", None, a),
    ]


def test_history_is_read_from_the_rows_not_the_jobs_current_state(
    client_for, manager, history_job, acme, beta
):
    """The job is internal now; the rows still say what each change was."""
    Client.objects.filter(pk=acme.pk).update(is_active=False)
    Job.objects.filter(pk=history_job.pk).update(kind=JobKind.CLIENT, client=beta)

    rows = get(client_for(manager.user), history_job).json()["results"]

    assert [(r["old_kind"], r["new_kind"]) for r in rows] == [
        ("client", "internal"),
        ("client", "client"),
        ("client", "client"),
    ]
    assert [
        (r["old_client"] and r["old_client"]["id"], r["new_client"] and r["new_client"]["id"])
        for r in rows
    ] == [
        (beta.pk, None),
        (acme.pk, beta.pk),
        (None, acme.pk),
    ]


def test_client_names_are_the_records_current_names(client_for, manager, history_job, acme):
    Client.objects.filter(pk=acme.pk).update(name="Acme Renamed")

    rows = get(client_for(manager.user), history_job).json()["results"]

    assert rows[-1]["new_client"] == {"id": acme.pk, "name": "Acme Renamed"}


def test_reason_changed_by_and_changed_at(client_for, manager, history_job, leadhand, admin):
    rows = get(client_for(manager.user), history_job).json()["results"]
    newest, middle, oldest = rows
    stored = {r.pk: r for r in JobClientChange.objects.filter(job=history_job)}

    assert (oldest["reason"], middle["reason"], newest["reason"]) == (
        "",
        "Transferred",
        "Office overhead",
    )
    assert oldest["changed_by"] == {"id": leadhand.user.pk, "name": "Lee Lead"}
    assert newest["changed_by"] == {"id": admin.user.pk, "name": "Ada Admin"}
    for row in rows:
        assert row["changed_at"] == serializers.DateTimeField().to_representation(
            stored[row["id"]].changed_at
        )
    assert newest["changed_at"].endswith(("-05:00", "-04:00"))  # company timezone


# --- Privacy -------------------------------------------------------------------------------


def test_items_carry_only_the_approved_fields_and_no_private_data(
    client_for, manager, leadhand, history_job, acme, beta
):
    for client in (acme, beta):
        ClientManager.objects.create(
            client=client, name="Jane Contact", email="jane@example.com", phone="555-0100"
        )
    manager.user.email = "max.private@example.com"
    manager.user.save()

    for actor in (manager, leadhand):
        response = get(client_for(actor.user), history_job)
        rows = response.json()["results"]
        assert {frozenset(row) for row in rows} == {frozenset(ITEM_KEYS)}
        for row in rows:
            for key in ("old_client", "new_client"):
                assert row[key] is None or set(row[key]) == {"id", "name"}
            assert set(row["changed_by"]) == {"id", "name"}
        text = json.dumps(response.json())
        for leaked in (
            "Jane Contact",
            "jane@example.com",
            "max.private@example.com",
            "555-0100",
            '"client_managers"',
            '"uses_client_managers"',
            '"email"',
            '"phone"',
            "hourly_rate",
            "pay",
        ):
            assert leaked not in text


# --- Query efficiency ----------------------------------------------------------------------


@pytest.fixture
def varied_history(make_job, make_employee, manager):
    """25 changes, each with a different user and client, so any N+1 would show."""
    job = make_job(job_number="J-VARIED")
    users = [make_employee(name=f"Person {i}").user for i in range(5)]
    clients = [Client.objects.create(name=f"Client {i}") for i in range(5)]
    JobClientChange.objects.bulk_create(
        JobClientChange(
            job=job,
            old_kind="client",
            new_kind="client",
            old_client=clients[index % 5],
            new_client=clients[(index + 1) % 5],
            changed_by=users[index % 5],
            changed_at=T0 + timedelta(minutes=index),
        )
        for index in range(25)
    )
    return job


@pytest.mark.parametrize("role", ["manager", "leadhand"])
def test_query_count_does_not_grow_with_the_number_of_rows(
    request, client_for, role, varied_history, history_job
):
    actor = request.getfixturevalue(role)
    api = client_for(actor.user)
    # leadhand manages ``history_job`` (3 rows); managers read the 25-row job too.
    target = history_job if role == "leadhand" else varied_history
    JobClientChange.objects.bulk_create(
        JobClientChange(
            job=history_job,
            old_kind="client",
            new_kind="client",
            old_client=None,
            new_client=varied_history.client_changes.first().new_client,
            changed_by=history_job.created_by,
            changed_at=T0 + timedelta(days=30, minutes=i),
        )
        for i in range(22)
    )

    def queries(page_size):
        with CaptureQueriesContext(connection) as captured:
            response = get(api, target, page_size=page_size)
        assert response.status_code == 200
        return len(captured), len(response.json()["results"])

    few, few_rows = queries(3)
    many, many_rows = queries(25)

    assert (few_rows, many_rows) == (3, 25)
    assert many == few
    assert many <= 4  # scope lookup, count, one page query
