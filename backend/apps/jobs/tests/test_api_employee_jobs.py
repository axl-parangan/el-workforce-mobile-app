"""Employee job creation (2026-11-21): a normal job with no LeadHand and no assignments."""

import pytest

from apps.jobs.models import Job, JobAssignment
from apps.jobs.selectors.scope import can_record_attendance_for_others, can_view_crew, manages_job

from .conftest import url

pytestmark = pytest.mark.django_db

NEW_JOB = {
    "job_number": "J-EMP",
    "name": "Found a new site",
    "address": "5 Dock Rd",
    "start_date": "2026-12-01",
    "end_date": None,
}


def create(client, body=None):
    return client.post(url("jobs:list"), body or NEW_JOB, format="json")


def test_employee_creates_a_job_without_designation_or_assignment(client_for, worker):
    response = create(client_for(worker.user))

    assert response.status_code == 201
    body = response.json()
    job = Job.objects.get(pk=body["id"])
    assert job.created_by == worker.user
    assert job.lead_hand is None
    assert not JobAssignment.objects.filter(job=job).exists()
    assert body["lead_hand"] is None
    assert body["viewer"] == {"manages_job": False, "is_lead_hand": False, "my_assignment_id": None}
    assert body["created_by"]["id"] == worker.user.pk


def test_employee_gains_no_management(client_for, worker):
    job = Job.objects.get(pk=create(client_for(worker.user)).json()["id"])
    client = client_for(worker.user)

    assert not manages_job(worker.user, job)
    assert not can_view_crew(worker.user, job)
    assert not can_record_attendance_for_others(worker.user, job)
    assert (
        client.patch(url("jobs:detail", pk=job.pk), {"name": "x"}, format="json").status_code == 403
    )
    assert client.get(url("jobs:assignments", pk=job.pk)).status_code == 403
    assert client.get(url("timekeeping:crew-status", job_id=job.pk)).status_code == 403
    assert (
        client.put(
            url("jobs:lead-hand", pk=job.pk), {"employee_id": worker.pk}, format="json"
        ).status_code
        == 403
    )
    assert (
        client.post(
            url("jobs:assignments", pk=job.pk), {"employee_ids": [worker.pk]}, format="json"
        ).status_code
        == 403
    )


@pytest.mark.parametrize(
    "field",
    ["status", "latitude", "geofence_radius_meters", "lead_hand_id"],
)
def test_employee_may_only_set_creation_fields(client_for, worker, field):
    value = {
        "status": "planned",
        "latitude": "43.1",
        "geofence_radius_meters": 50,
        "lead_hand_id": worker.pk,
    }[field]
    body = {**NEW_JOB, field: value}
    if field == "latitude":
        body["longitude"] = "-79.1"

    response = create(client_for(worker.user), body)

    assert response.status_code == 403
    assert response.json()["error"]["code"] == "field_not_editable"
    assert not Job.objects.filter(job_number="J-EMP").exists()


def test_created_job_is_visible_to_its_creator_and_staff_only(
    client_for, worker, make_employee, manager, admin
):
    job_id = create(client_for(worker.user)).json()["id"]
    another_worker = make_employee(name="Someone else")

    def numbers(employee):
        return [
            j["job_number"]
            for j in client_for(employee.user).get(url("jobs:list")).json()["results"]
        ]

    assert "J-EMP" in numbers(worker)
    assert "J-EMP" in numbers(manager)
    assert "J-EMP" in numbers(admin)
    assert "J-EMP" not in numbers(another_worker)
    assert client_for(another_worker.user).get(url("jobs:detail", pk=job_id)).status_code == 404
    # Not shown as assigned to the creator.
    assigned = client_for(worker.user).get(url("jobs:list"), {"assigned_to_me": "true"}).json()
    assert assigned["results"] == []


def test_employee_still_sees_only_own_assignments(client_for, worker, managed_job):
    create(client_for(worker.user))
    body = client_for(worker.user).get(url("assignments:list"), {"status": "all"}).json()
    assert body["results"] == []


def test_manager_then_staffs_the_job(client_for, worker, manager, leadhand):
    job_id = create(client_for(worker.user)).json()["id"]
    staff = client_for(manager.user)

    designated = staff.put(
        url("jobs:lead-hand", pk=job_id), {"employee_id": leadhand.pk}, format="json"
    )
    assigned = staff.post(
        url("jobs:assignments", pk=job_id), {"employee_ids": [worker.pk]}, format="json"
    )

    assert designated.status_code == 200
    assert designated.json()["lead_hand"]["employee_id"] == leadhand.pk
    assert assigned.json()["results"][0]["status"] == "assigned"
    job = Job.objects.get(pk=job_id)
    assert manages_job(leadhand.user, job)
    # Now the creator is assigned, it shows as such.
    viewer = client_for(worker.user).get(url("jobs:detail", pk=job_id)).json()["viewer"]
    assert viewer["my_assignment_id"] is not None
    assert viewer["manages_job"] is False


def test_leadhand_creation_is_unchanged(client_for, leadhand):
    body = create(client_for(leadhand.user), {**NEW_JOB, "job_number": "J-LH"}).json()

    assert body["lead_hand"]["employee_id"] == leadhand.pk
    assert body["viewer"]["manages_job"] is True
    assert JobAssignment.objects.filter(job_id=body["id"], employee=leadhand).exists()


@pytest.mark.parametrize("role", ["manager", "admin"])
def test_company_wide_creation_is_unchanged(request, client_for, role):
    creator = request.getfixturevalue(role)
    body = create(
        client_for(creator.user), {**NEW_JOB, "job_number": f"J-{role}", "status": "planned"}
    ).json()

    assert body["status"] == "planned"
    assert body["lead_hand"] is None
    assert not JobAssignment.objects.filter(job_id=body["id"]).exists()
