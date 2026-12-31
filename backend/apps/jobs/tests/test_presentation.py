"""Job and assignment presentation (ADR 012, C2): the moved functions keep their output."""

from datetime import date
from decimal import Decimal

import pytest

from apps.jobs.selectors import jobs as selectors
from apps.jobs.selectors import presentation
from apps.jobs.selectors.jobs import for_display

pytestmark = pytest.mark.django_db

JOB_KEYS = {
    "id",
    "job_number",
    "name",
    "address",
    "status",
    "start_date",
    "end_date",
    "geofence",
    "lead_hand",
    "viewer",
    "kind",
    "client",
    "client_managers",  # Phase 4 (K7): names only
    "client_pending",
    "site",
    "client_change_requires_reason",  # Phase 2b-2
    "can_view_notes",  # ADR 017
    "notes_count",
    "created_by",
    "updated_by",
    "created_at",
    "updated_at",
}


def test_job_data_shape_and_values(make_job, make_user, acme):
    user = make_user()
    job = make_job(
        job_number="J-7",
        name="Warehouse",
        address="1 Main St",
        latitude=Decimal("43.642600"),
        longitude=Decimal("-79.387100"),
        start_date=date(2026, 11, 1),
        client=acme,
        site="Tower B",
    )
    job = for_display(type(job).objects.filter(pk=job.pk)).get()

    data = presentation.job_data(job, selectors.viewer_context(user, [job]))

    assert set(data) == JOB_KEYS
    assert data["geofence"] == {
        "configured": True,
        "latitude": "43.642600",
        "longitude": "-79.387100",
        "radius_meters": 100,
    }
    assert data["start_date"] == "2026-11-01"
    assert data["client"] == {"id": acme.pk, "name": acme.name, "uses_client_managers": True}
    assert (data["kind"], data["client_pending"], data["site"]) == ("client", False, "Tower B")
    assert data["viewer"] == {"manages_job": False, "is_lead_hand": False, "my_assignment_id": None}
    assert data["client_change_requires_reason"] is None  # an Employee may not change clients
    assert (data["can_view_notes"], data["notes_count"]) == (False, 0)  # not assigned
    assert data["created_at"].endswith(("-05:00", "-04:00"))  # company timezone, as before


def test_client_summary_is_the_only_client_shape(acme):
    assert presentation.client_summary(None) is None
    assert set(presentation.client_summary(acme)) == {"id", "name", "uses_client_managers"}


def test_assignment_data_job_includes_the_client(make_assignment, make_job, acme):
    assignment = make_assignment(job=make_job(client=acme))

    data = presentation.assignment_data(assignment)

    assert set(data["job"]) == {"id", "job_number", "name", "client", "client_managers"}
    assert data["job"]["client"]["id"] == acme.pk
