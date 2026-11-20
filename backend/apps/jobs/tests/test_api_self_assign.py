"""LeadHand self-assignment (2026-11-21): join any assignable job as an ordinary crew member."""

import pytest

from apps.accounts.models import Role
from apps.jobs.models import AssignmentStatus, JobAssignment, JobStatus
from apps.jobs.selectors.scope import (
    can_record_attendance_for_others,
    can_view_crew,
    jobs_editable_by,
    manages_job,
)

from .conftest import url

pytestmark = pytest.mark.django_db


def self_assign(client, job, body=None):
    return client.post(url("jobs:self-assign", pk=job.pk), body or {}, format="json")


def test_leadhand_joins_another_job_as_ordinary_crew(client_for, leadhand, managed_job, other_job):
    response = self_assign(client_for(leadhand.user), other_job)

    assert response.status_code == 201
    [result] = response.json()["results"]
    assert result["employee_id"] == leadhand.pk
    assert result["status"] == "assigned"
    assignment = JobAssignment.objects.get(pk=result["assignment"]["id"])
    # A normal assignment: active, no dates, made by the LeadHand themselves.
    assert assignment.employee == leadhand
    assert assignment.status == AssignmentStatus.ACTIVE
    assert (assignment.start_date, assignment.end_date) == (None, None)
    assert assignment.assigned_by == leadhand.user
    assert result["assignment"]["is_lead_hand"] is False


def test_self_assignment_grants_no_management(client_for, leadhand, managed_job, other_job):
    lead_before = other_job.lead_hand_id
    self_assign(client_for(leadhand.user), other_job)
    other_job.refresh_from_db()
    managed_job.refresh_from_db()

    user = leadhand.user
    assert other_job.lead_hand_id == lead_before  # not designated
    assert managed_job.lead_hand == leadhand  # own designation untouched
    assert not manages_job(user, other_job)
    assert not can_view_crew(user, other_job)
    assert not can_record_attendance_for_others(user, other_job)
    assert not jobs_editable_by(user).filter(pk=other_job.pk).exists()
    # Still manages their own job.
    assert manages_job(user, managed_job)

    client = client_for(user)
    viewer = client.get(url("jobs:detail", pk=other_job.pk)).json()["viewer"]
    assert viewer["manages_job"] is False
    assert viewer["my_assignment_id"] is not None
    assert client.get(url("jobs:assignments", pk=other_job.pk)).status_code == 404
    assert client.get(url("timekeeping:crew-status", job_id=other_job.pk)).status_code == 404
    edit = client.patch(url("jobs:detail", pk=other_job.pk), {"name": "x"}, format="json")
    assert edit.status_code == 403


def test_crew_is_not_brought_along(client_for, leadhand, managed_job, other_job, make_employee):
    crew_member = make_employee(name="Crew member")
    JobAssignment.objects.create(employee=crew_member, job=managed_job, assigned_by=leadhand.user)

    self_assign(client_for(leadhand.user), other_job)

    assert not JobAssignment.objects.filter(employee=crew_member, job=other_job).exists()


def test_cannot_assign_anyone_else(client_for, leadhand, other_job, worker):
    response = self_assign(client_for(leadhand.user), other_job, {"employee_ids": [worker.pk]})

    assert response.status_code == 400
    assert not JobAssignment.objects.filter(employee=worker, job=other_job).exists()
    # The bulk endpoint stays Manager/Admin-only.
    bulk = client_for(leadhand.user).post(
        url("jobs:assignments", pk=other_job.pk), {"employee_ids": [worker.pk]}, format="json"
    )
    assert bulk.status_code == 403


def test_duplicate_active_assignment_is_prevented(client_for, leadhand, other_job):
    client = client_for(leadhand.user)
    first = self_assign(client, other_job).json()["results"][0]
    second = self_assign(client, other_job).json()["results"][0]

    assert second["status"] == "rejected"
    assert second["code"] == "already_assigned"
    assert second["assignment"]["id"] == first["assignment"]["id"]
    assert (
        JobAssignment.objects.filter(
            employee=leadhand, job=other_job, status=AssignmentStatus.ACTIVE
        ).count()
        == 1
    )


def test_history_is_kept_when_rejoining(client_for, leadhand, other_job, manager):
    client = client_for(leadhand.user)
    first_id = self_assign(client, other_job).json()["results"][0]["assignment"]["id"]
    client_for(manager.user).post(url("assignments:end", pk=first_id), {}, format="json")

    rejoined = self_assign(client, other_job).json()["results"][0]

    assert rejoined["status"] == "assigned"
    history = client.get(url("assignments:mine"), {"status": "all", "job_id": other_job.pk}).json()
    assert {a["status"] for a in history["results"]} == {"active", "ended"}


@pytest.mark.parametrize("status", [JobStatus.COMPLETED, JobStatus.CANCELLED])
def test_job_must_accept_assignments(client_for, leadhand, make_job, status):
    job = make_job(status=status)

    response = self_assign(client_for(leadhand.user), job)

    assert response.status_code == 409
    assert response.json()["error"]["code"] == "job_not_assignable"
    assert not JobAssignment.objects.filter(employee=leadhand, job=job).exists()


@pytest.mark.parametrize("status", [JobStatus.PLANNED, JobStatus.ON_HOLD])
def test_planned_and_on_hold_jobs_accept_self_assignment(client_for, leadhand, make_job, status):
    response = self_assign(client_for(leadhand.user), make_job(status=status))

    assert response.json()["results"][0]["status"] == "assigned"


def test_inactive_leadhand_is_rejected(client_for, leadhand, other_job):
    leadhand.is_active = False
    leadhand.save()

    result = self_assign(client_for(leadhand.user), other_job).json()["results"][0]

    assert result == {
        "employee_id": leadhand.pk,
        "status": "rejected",
        "code": "employee_inactive",
        "message": "The employee is inactive.",
        "assignment": None,
    }


@pytest.mark.parametrize("role", ["worker", "manager", "admin"])
def test_other_roles_cannot_self_assign(request, client_for, other_job, role):
    """Employees may not; Managers and Admins use the bulk assignment endpoint instead."""
    employee = request.getfixturevalue(role)

    response = self_assign(client_for(employee.user), other_job)

    assert response.status_code == 403
    assert not JobAssignment.objects.filter(employee=employee, job=other_job).exists()


def test_leadhand_without_employee_record(api_client, make_user, other_job):
    api_client.force_authenticate(make_user(role=Role.LEADHAND))

    response = self_assign(api_client, other_job)

    assert response.status_code == 403
    assert response.json()["error"]["code"] == "no_employee_profile"


def test_self_assigned_leadhand_can_clock_in_there(client_for, leadhand, other_job):
    client = client_for(leadhand.user)
    self_assign(client, other_job)

    response = client.post(
        url("timekeeping:clock-in"),
        {
            "event_id": "6f1c1d2e-4b0a-4f57-9d55-1d0f3a2b7c10",
            "job_id": other_job.pk,
            "captured_at": "2026-03-10T08:00:00-04:00",
        },
        format="json",
    )

    assert response.status_code == 201
    assert response.json()["results"][0]["code"] == "clocked_in"


def test_manager_bulk_assignment_still_works(client_for, manager, other_job, worker):
    response = client_for(manager.user).post(
        url("jobs:assignments", pk=other_job.pk), {"employee_ids": [worker.pk]}, format="json"
    )

    assert response.status_code == 201
    assert response.json()["results"][0]["status"] == "assigned"
