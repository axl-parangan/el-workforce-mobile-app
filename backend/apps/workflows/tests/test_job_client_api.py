"""``PUT jobs/{id}/client/`` (ADR 012, Phase 2b-3): transitions, permissions, reasons, audit."""

import json
from unittest import mock

import pytest
from django.db import transaction
from django.utils import timezone

from apps.clients.models import Client, ClientManager
from apps.jobs.models import Job, JobAssignment, JobClientChange, JobKind
from apps.workflows.job_client import change_job_client

from .conftest import url

pytestmark = pytest.mark.django_db


def put(api, job, *, kind="client", client_id=None, reason="", **extra):
    body = {"kind": kind, "client_id": client_id, "reason": reason, **extra}
    return api.put(url("workflows:job-client", pk=job.pk), body, format="json")


def error(response):
    return response.json()["error"]


def state(job):
    job.refresh_from_db()
    return job.kind, job.client_id


def rows(job):
    return list(job.client_changes.order_by("id"))


@pytest.fixture
def pending_job(make_job):
    return make_job(job_number="J-PEND")


@pytest.fixture
def internal_job(make_job):
    return make_job(job_number="J-INT", kind=JobKind.INTERNAL)


# --- Transitions --------------------------------------------------------------------------


def test_client_to_another_active_client(client_for, manager, client_job, acme, beta):
    response = put(client_for(manager.user), client_job, client_id=beta.pk, reason="Transferred")

    assert response.status_code == 200, response.json()
    body = response.json()
    assert body["client"] == {"id": beta.pk, "name": beta.name, "uses_client_managers": False}
    assert (body["kind"], body["client_pending"]) == ("client", False)
    assert state(client_job) == ("client", beta.pk)
    (row,) = rows(client_job)
    assert (row.old_kind, row.new_kind) == ("client", "client")
    assert (row.old_client_id, row.new_client_id) == (acme.pk, beta.pk)
    assert row.reason == "Transferred"


def test_pending_job_gets_its_first_client(client_for, manager, pending_job, acme):
    response = put(client_for(manager.user), pending_job, client_id=acme.pk)

    assert response.status_code == 200
    (row,) = rows(pending_job)
    assert (row.old_client_id, row.new_client_id) == (None, acme.pk)


def test_client_to_client_pending_by_a_manager(client_for, manager, client_job, acme):
    response = put(client_for(manager.user), client_job, client_id=None)

    assert response.status_code == 200
    body = response.json()
    assert (body["kind"], body["client"], body["client_pending"]) == ("client", None, True)
    (row,) = rows(client_job)
    assert (row.old_client_id, row.new_client_id) == (acme.pk, None)


def test_client_to_internal_clears_the_client_and_keeps_it_in_the_audit_row(
    client_for, admin, client_job, acme
):
    response = put(client_for(admin.user), client_job, kind="internal", client_id=None)

    assert response.status_code == 200
    body = response.json()
    assert (body["kind"], body["client"], body["client_pending"]) == ("internal", None, False)
    (row,) = rows(client_job)
    assert (row.old_kind, row.new_kind) == ("client", "internal")
    assert (row.old_client_id, row.new_client_id) == (acme.pk, None)


def test_internal_to_client_with_an_active_client(client_for, manager, internal_job, acme):
    response = put(client_for(manager.user), internal_job, client_id=acme.pk)

    assert response.status_code == 200
    assert response.json()["client"]["id"] == acme.pk
    (row,) = rows(internal_job)
    assert (row.old_kind, row.new_kind) == ("internal", "client")
    assert (row.old_client_id, row.new_client_id) == (None, acme.pk)


def test_internal_to_client_without_a_client_is_refused(client_for, manager, internal_job):
    """Internal -> client-pending is prohibited (P4)."""
    response = put(client_for(manager.user), internal_job, client_id=None)

    assert response.status_code == 400
    assert error(response)["code"] == "client_required"
    assert error(response)["details"] == {"client_id": ["A client is required."]}
    assert state(internal_job) == ("internal", None)
    assert rows(internal_job) == []


@pytest.mark.parametrize("job_fixture", ["client_job", "internal_job", "pending_job"])
def test_an_internal_job_cannot_have_a_client(request, client_for, manager, acme, job_fixture):
    job = request.getfixturevalue(job_fixture)
    before = state(job)

    response = put(client_for(manager.user), job, kind="internal", client_id=acme.pk)

    assert response.status_code == 400
    assert error(response)["code"] == "internal_job_has_client"
    assert state(job) == before
    assert rows(job) == []


def test_the_previous_client_is_never_restored_automatically(
    client_for, manager, client_job, acme, beta
):
    api = client_for(manager.user)
    assert put(api, client_job, kind="internal").status_code == 200

    # Back to a client job: only an explicit client works; null is refused.
    assert put(api, client_job, client_id=None).status_code == 400
    assert state(client_job) == ("internal", None)
    assert put(api, client_job, client_id=beta.pk).status_code == 200

    assert state(client_job) == ("client", beta.pk)
    chain = [(r.old_kind, r.new_kind, r.old_client_id, r.new_client_id) for r in rows(client_job)]
    assert chain == [
        ("client", "internal", acme.pk, None),
        ("internal", "client", None, beta.pk),
    ]


def test_inactive_and_unknown_clients_cannot_be_selected(
    client_for, manager, client_job, inactive_client
):
    api = client_for(manager.user)
    before = state(client_job)

    inactive = put(api, client_job, client_id=inactive_client.pk)
    unknown = put(api, client_job, client_id=999_999)

    assert inactive.status_code == 400
    assert error(inactive)["code"] == "client_inactive"
    assert error(inactive)["details"] == {"client_id": ["This client is inactive."]}
    assert unknown.status_code == 400
    assert error(unknown)["details"] == {"client_id": ["Unknown client."]}
    assert state(client_job) == before
    assert rows(client_job) == []


# --- No-ops (D4) and inactive clients that jobs keep (Correction B) -----------------------


@pytest.mark.parametrize(
    ("job_fixture", "kind", "uses_client"),
    [
        ("client_job", "client", True),
        ("pending_job", "client", False),
        ("internal_job", "internal", False),
    ],
)
def test_a_no_op_succeeds_without_an_audit_row(
    request, client_for, manager, acme, job_fixture, kind, uses_client
):
    job = request.getfixturevalue(job_fixture)
    before = state(job)

    response = put(
        client_for(manager.user), job, kind=kind, client_id=acme.pk if uses_client else None
    )

    assert response.status_code == 200
    assert state(job) == before
    assert rows(job) == []
    assert JobClientChange.objects.count() == 0


def test_a_no_op_needs_no_reason_even_when_the_job_has_sessions(
    client_for, manager, client_job, acme, add_session
):
    add_session(client_job, "closed")

    response = put(client_for(manager.user), client_job, client_id=acme.pk, reason="")

    assert response.status_code == 200
    assert response.json()["client_change_requires_reason"] is True
    assert JobClientChange.objects.count() == 0


def test_a_job_keeps_a_client_that_is_deactivated_later(client_for, manager, client_job, acme):
    Client.objects.filter(pk=acme.pk).update(is_active=False)

    no_op = put(client_for(manager.user), client_job, client_id=acme.pk)

    assert no_op.status_code == 200
    assert no_op.json()["client"]["id"] == acme.pk
    assert rows(client_job) == []


def test_correction_b_around_an_inactive_current_client(
    client_for, manager, leadhand, client_job, acme, beta, inactive_client
):
    Client.objects.filter(pk=acme.pk).update(is_active=False)

    # A Crew Leader may move the job to another ACTIVE client...
    assert put(client_for(leadhand.user), client_job, client_id=beta.pk).status_code == 200
    # ...but not to an inactive one, and not clear it.
    assert (
        put(client_for(leadhand.user), client_job, client_id=inactive_client.pk).status_code == 400
    )
    assert put(client_for(leadhand.user), client_job, client_id=None).status_code == 403
    # A Manager may clear it, or take the job internal, while it sits on an inactive client.
    Job.objects.filter(pk=client_job.pk).update(client=inactive_client)
    assert put(client_for(manager.user), client_job, client_id=None).status_code == 200
    Job.objects.filter(pk=client_job.pk).update(client=inactive_client)
    assert put(client_for(manager.user), client_job, kind="internal").status_code == 200
    assert rows(client_job)[-1].old_client_id == inactive_client.pk


# --- Permissions --------------------------------------------------------------------------


@pytest.mark.parametrize("role", ["admin", "manager"])
def test_managers_and_admins_change_clients_company_wide(
    request, client_for, role, other_job, acme, beta
):
    actor = request.getfixturevalue(role)  # neither manages other_job

    assert put(client_for(actor.user), other_job, client_id=acme.pk).status_code == 200
    assert put(client_for(actor.user), other_job, client_id=beta.pk).status_code == 200
    assert put(client_for(actor.user), other_job, client_id=None).status_code == 200
    assert put(client_for(actor.user), other_job, kind="internal").status_code == 200
    assert [r.changed_by_id for r in rows(other_job)] == [actor.user.pk] * 4


def test_crew_leaders_change_the_client_of_jobs_they_manage(
    client_for, leadhand, client_job, acme, beta
):
    response = put(client_for(leadhand.user), client_job, client_id=beta.pk)

    assert response.status_code == 200
    (row,) = rows(client_job)
    assert (row.changed_by_id, row.old_client_id, row.new_client_id) == (
        leadhand.user.pk,
        acme.pk,
        beta.pk,
    )
    client_job.refresh_from_db()
    assert client_job.updated_by_id == leadhand.user.pk


def test_crew_leaders_cannot_change_jobs_they_do_not_manage(
    client_for, leadhand, other_job, make_assignment, beta
):
    make_assignment(employee=leadhand, job=other_job)  # crew only, not the job's Crew Leader

    response = put(client_for(leadhand.user), other_job, client_id=beta.pk)

    assert response.status_code == 403
    assert error(response)["code"] == "job_not_editable"
    assert rows(other_job) == []


def test_a_designated_but_unassigned_crew_leader_cannot_change_the_client(
    client_for, leadhand, make_job, beta
):
    job = make_job(job_number="J-DES", lead_hand=leadhand)  # no active assignment

    assert put(client_for(leadhand.user), job, client_id=beta.pk).status_code == 403


def test_crew_leaders_cannot_clear_a_client(client_for, leadhand, client_job, acme):
    response = put(client_for(leadhand.user), client_job, client_id=None)

    assert response.status_code == 403
    assert error(response)["code"] == "client_clear_forbidden"
    assert state(client_job) == ("client", acme.pk)
    assert rows(client_job) == []


def test_a_crew_leader_sending_null_for_an_already_pending_job_is_a_no_op(
    client_for, leadhand, managed_job
):
    """There is nothing to clear, so nothing is refused (and nothing is written)."""
    response = put(client_for(leadhand.user), managed_job, client_id=None)

    assert response.status_code == 200
    assert rows(managed_job) == []


@pytest.mark.parametrize("kind", ["internal", "bogus"])
def test_crew_leaders_cannot_change_the_kind_whatever_the_value(
    client_for, leadhand, client_job, kind
):
    response = put(client_for(leadhand.user), client_job, kind=kind)

    assert response.status_code == 403
    assert error(response)["code"] == "field_not_editable"
    assert error(response)["details"] == {"fields": ["kind"]}
    assert state(client_job)[0] == "client"


def test_crew_leaders_cannot_change_a_managed_internal_job(client_for, leadhand, managed_job, acme):
    Job.objects.filter(pk=managed_job.pk).update(kind=JobKind.INTERNAL)

    response = put(client_for(leadhand.user), managed_job, kind="internal", client_id=None)

    assert response.status_code == 403
    assert error(response)["code"] == "job_not_editable"
    assert put(client_for(leadhand.user), managed_job, client_id=acme.pk).status_code == 403


def test_employees_cannot_change_clients(client_for, worker, client_job, make_assignment, beta):
    make_assignment(employee=worker, job=client_job)
    api = client_for(worker.user)

    response = put(api, client_job, client_id=beta.pk)

    assert response.status_code == 403
    assert error(response)["code"] == "permission_denied"
    assert rows(client_job) == []
    # The capability check comes first: no 404 for jobs they cannot see, or that don't exist.
    assert put(api, Job(pk=999_999), client_id=beta.pk).status_code == 403


def test_unauthenticated_requests_are_refused(api_client, client_job):
    assert put(api_client, client_job).status_code == 401


def test_unknown_jobs_are_404_for_authorised_callers(client_for, manager, leadhand):
    assert put(client_for(manager.user), Job(pk=999_999)).status_code == 404
    assert put(client_for(leadhand.user), Job(pk=999_999)).status_code == 404


def test_check_order_job_scope_then_kind_then_validation(
    client_for, leadhand, other_job, client_job
):
    api = client_for(leadhand.user)

    # An unmanaged job: job_not_editable wins over a disallowed kind and an unknown client.
    response = put(api, other_job, kind="bogus", client_id=999_999)
    assert (response.status_code, error(response)["code"]) == (403, "job_not_editable")
    # A managed job: the disallowed kind is 403 before the unknown client or invalid body.
    response = put(api, client_job, kind="internal", client_id=999_999, reason=None)
    assert (response.status_code, error(response)["code"]) == (403, "field_not_editable")
    # Allowed fields are validated normally.
    response = put(api, client_job, client_id=999_999)
    assert (response.status_code, error(response)["details"]) == (
        400,
        {"client_id": ["Unknown client."]},
    )


# --- Strict request body ------------------------------------------------------------------


@pytest.mark.parametrize("missing", ["kind", "client_id", "reason"])
def test_all_three_fields_are_required(client_for, manager, client_job, missing):
    body = {"kind": "client", "client_id": None, "reason": ""}
    del body[missing]

    response = client_for(manager.user).put(
        url("workflows:job-client", pk=client_job.pk), body, format="json"
    )

    assert response.status_code == 400
    assert error(response)["details"] == {missing: ["This field is required."]}


@pytest.mark.parametrize(
    ("body", "field"),
    [
        ({"kind": "bogus", "client_id": None, "reason": ""}, "kind"),
        ({"kind": "client", "client_id": 0, "reason": ""}, "client_id"),
        ({"kind": "client", "client_id": "abc", "reason": ""}, "client_id"),
        ({"kind": "client", "client_id": None, "reason": None}, "reason"),
    ],
)
def test_invalid_values_are_400_for_authorised_callers(
    client_for, manager, client_job, body, field
):
    before = state(client_job)

    response = client_for(manager.user).put(
        url("workflows:job-client", pk=client_job.pk), body, format="json"
    )

    assert response.status_code == 400
    assert list(error(response)["details"]) == [field]
    assert state(client_job) == before


def test_unknown_fields_are_rejected(client_for, manager, client_job):
    response = put(client_for(manager.user), client_job, status="completed", lead_hand_id=1)

    assert response.status_code == 400
    assert error(response)["details"] == {
        "lead_hand_id": ["Unknown field."],
        "status": ["Unknown field."],
    }


def test_only_put_is_allowed(client_for, manager, client_job):
    api = client_for(manager.user)
    endpoint = url("workflows:job-client", pk=client_job.pk)

    assert api.get(endpoint).status_code == 405
    assert api.post(endpoint, {}, format="json").status_code == 405
    assert api.patch(endpoint, {}, format="json").status_code == 405
    assert api.delete(endpoint).status_code == 405


# --- Reason rule (R3) ---------------------------------------------------------------------

ACTIONS = {
    "client_only": {"kind": "client", "client_id": "beta"},
    "kind_only": {"kind": "internal", "client_id": None},
}


def run_action(api, job, action, beta, reason):
    spec = ACTIONS[action]
    client_id = beta.pk if spec["client_id"] == "beta" else spec["client_id"]
    return put(api, job, kind=spec["kind"], client_id=client_id, reason=reason)


@pytest.mark.parametrize("action", ACTIONS)
@pytest.mark.parametrize("session_state", ["open", "closed", "rejected", "approved"])
def test_a_reason_is_required_when_any_session_exists(
    client_for, manager, pending_job, beta, add_session, action, session_state
):
    add_session(pending_job, session_state)
    before = state(pending_job)

    missing = run_action(client_for(manager.user), pending_job, action, beta, "")
    blank = run_action(client_for(manager.user), pending_job, action, beta, "   \t\n ")

    for response in (missing, blank):
        assert response.status_code == 400
        assert error(response)["code"] == "client_change_reason_required"
        assert error(response)["details"] == {
            "reason": ["This field is required for jobs with attendance."]
        }
    assert state(pending_job) == before
    assert rows(pending_job) == []

    ok = run_action(client_for(manager.user), pending_job, action, beta, "  Contract moved  ")
    assert ok.status_code == 200
    assert rows(pending_job)[0].reason == "Contract moved"  # stored stripped


@pytest.mark.parametrize("action", ACTIONS)
def test_no_reason_is_needed_without_sessions(
    client_for, manager, pending_job, beta, make_assignment, make_employee, action
):
    make_assignment(employee=make_employee(), job=pending_job)  # attendance never happened

    response = run_action(client_for(manager.user), pending_job, action, beta, "")

    assert response.status_code == 200
    assert rows(pending_job)[0].reason == ""


def test_a_given_reason_is_stored_even_without_sessions(client_for, manager, pending_job, beta):
    assert (
        run_action(
            client_for(manager.user), pending_job, "client_only", beta, "Why not"
        ).status_code
        == 200
    )

    assert rows(pending_job)[0].reason == "Why not"


def test_the_reason_rule_is_decided_by_the_server_not_the_displayed_flag(
    client_for, manager, client_job, beta, add_session
):
    """The flag the app saw before may be stale: a session appears, and the server enforces it."""
    api = client_for(manager.user)
    flag = api.get(url("jobs:detail", pk=client_job.pk)).json()["client_change_requires_reason"]
    assert flag is False
    add_session(client_job, "open")

    response = put(api, client_job, client_id=beta.pk, reason="")

    assert response.status_code == 400
    assert error(response)["code"] == "client_change_reason_required"


def test_the_inactive_client_error_comes_before_the_reason_error(
    client_for, manager, client_job, inactive_client, add_session
):
    add_session(client_job, "closed")

    response = put(client_for(manager.user), client_job, client_id=inactive_client.pk)

    assert error(response)["code"] == "client_inactive"


# --- Audit rows ---------------------------------------------------------------------------


def test_each_actual_change_writes_exactly_one_row_with_every_field(
    client_for, manager, leadhand, client_job, acme, beta
):
    before = timezone.now()

    put(client_for(leadhand.user), client_job, client_id=beta.pk, reason="First")
    put(client_for(manager.user), client_job, kind="internal", reason="Second")
    put(client_for(manager.user), client_job, kind="internal", reason="No-op, not stored")
    put(client_for(manager.user), client_job, client_id=acme.pk, reason="Third")

    first, second, third = rows(client_job)
    assert JobClientChange.objects.count() == 3
    assert [
        (
            r.job_id,
            r.old_kind,
            r.new_kind,
            r.old_client_id,
            r.new_client_id,
            r.changed_by_id,
            r.reason,
        )
        for r in (first, second, third)
    ] == [
        (client_job.pk, "client", "client", acme.pk, beta.pk, leadhand.user.pk, "First"),
        (client_job.pk, "client", "internal", beta.pk, None, manager.user.pk, "Second"),
        (client_job.pk, "internal", "client", None, acme.pk, manager.user.pk, "Third"),
    ]
    assert all(before <= r.changed_at <= timezone.now() for r in (first, second, third))


def test_the_response_matches_the_job_detail_payload(client_for, manager, client_job, beta):
    api = client_for(manager.user)

    response = put(api, client_job, client_id=beta.pk)

    assert response.json() == api.get(url("jobs:detail", pk=client_job.pk)).json()
    assert response.json()["client_change_requires_reason"] is False


def test_no_client_manager_contact_data_in_the_response(
    client_for, manager, client_job, acme, beta
):
    for client in (acme, beta):
        ClientManager.objects.create(
            client=client, name="Jane Contact", email="jane@example.com", phone="555-0100"
        )

    beta.uses_client_managers = True
    beta.save()
    body = put(client_for(manager.user), client_job, client_id=beta.pk).json()
    text = json.dumps(body)

    for leaked in ("jane@example.com", "555-0100", '"email"', '"phone"'):
        assert leaked not in text
    assert [set(m) for m in body["client_managers"]] == [{"id", "name"}]  # names only (K7)


def test_changing_the_client_leaves_attendance_and_assignments_untouched(
    client_for, manager, client_job, beta, add_session
):
    session = add_session(client_job, "closed")
    assignments = JobAssignment.objects.filter(job=client_job).count()

    put(client_for(manager.user), client_job, client_id=beta.pk, reason="Move")

    session.refresh_from_db()
    assert (session.session_status, session.review_status) == ("closed", "not_required")
    assert JobAssignment.objects.filter(job=client_job).count() == assignments


# --- Transactions -------------------------------------------------------------------------


def test_a_failure_while_writing_the_audit_row_rolls_back_the_job_change(
    manager, client_job, acme, beta
):
    with (
        mock.patch.object(JobClientChange.objects, "create", side_effect=RuntimeError("boom")),
        pytest.raises(RuntimeError),
    ):
        change_job_client(
            actor=manager.user, job_id=client_job.pk, kind="client", client_id=beta.pk, reason=""
        )

    assert state(client_job) == ("client", acme.pk)
    assert JobClientChange.objects.count() == 0


def test_a_failure_after_both_writes_rolls_back_job_and_audit_together(
    manager, client_job, acme, beta
):
    def change_then_fail():
        with transaction.atomic():
            change_job_client(
                actor=manager.user,
                job_id=client_job.pk,
                kind="client",
                client_id=beta.pk,
                reason="",
            )
            assert JobClientChange.objects.count() == 1  # both written inside the transaction
            raise RuntimeError("late failure")

    with pytest.raises(RuntimeError):
        change_then_fail()

    assert state(client_job) == ("client", acme.pk)
    assert JobClientChange.objects.count() == 0


def test_a_refused_change_leaves_nothing_behind(client_for, manager, client_job, acme, add_session):
    add_session(client_job, "closed")
    before = Job.objects.values().get(pk=client_job.pk)

    response = put(client_for(manager.user), client_job, kind="internal", reason="")

    assert response.status_code == 400
    assert Job.objects.values().get(pk=client_job.pk) == before
    assert JobClientChange.objects.count() == 0


def test_the_service_refuses_to_run_outside_a_transaction(manager, client_job):
    from apps.jobs.services.client_changes import apply_client_change

    with mock.patch(
        "apps.jobs.services.client_changes.transaction.get_connection"
    ) as get_connection:
        get_connection.return_value.in_atomic_block = False
        with pytest.raises(RuntimeError):
            apply_client_change(
                actor=manager.user, job=client_job, kind="client", client_id=None, reason=""
            )


def test_job_clients_are_independent_of_other_jobs(
    client_for, manager, client_job, other_job, beta
):
    put(client_for(manager.user), client_job, client_id=beta.pk)

    assert Client.objects.get(pk=beta.pk).jobs.count() == 1
    assert state(other_job) == ("client", None)
